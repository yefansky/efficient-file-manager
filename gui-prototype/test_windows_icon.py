"""Windows shell identity and native title-bar/taskbar icon checks."""
import ctypes
import os
import subprocess
import sys
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from app import APP_USER_MODEL_ID, App, apply_windows_window_identity, brand_icon_path
from core import list_directory


class Service:
    def list_directory(self, path): return list_directory(path)
    def close(self): pass


@unittest.skipUnless(os.name == 'nt', 'Windows shell test')
class WindowsIconTests(unittest.TestCase):
    def check_relaunch(self, props):
        exe = Path(__file__).resolve().parent / '.windows' / 'EfficientFileManager.exe'
        if exe.is_file():
            self.assertEqual(props['command'], f'"{exe}"')
            self.assertEqual(props['icon'], f'{exe},0')
            self.assertEqual(props['title'], f'@{exe},-101')
        else:
            self.assertIn('app-v3.ico', props['icon'])

    def test_shell_shortcut_resolves_embedded_icon(self):
        from install_taskbar import exe, install_link, appid
        from win32com.shell import shell, shellcon
        from win32com.propsys import propsys, pscon
        if not exe.is_file():
            self.skipTest('Run install_taskbar.py before testing the installed shortcut')

        def index(path):
            flags = shellcon.SHGFI_SYSICONINDEX | shellcon.SHGFI_LARGEICON
            result, info = shell.SHGetFileInfo(str(path), 0, flags)
            self.assertTrue(result)
            self.assertGreater(info[1], 0, 'Shell returned the default document icon')
            return info[1]

        with tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT']) as td:
            path = Path(td) / 'Launcher.lnk'
            for _ in range(2):
                install_link(path)
                self.assertEqual(index(path), index(exe))
                store = propsys.SHGetPropertyStoreFromParsingName(str(path))
                self.assertEqual(store.GetValue(pscon.PKEY_AppUserModel_ID).GetValue(), appid)
                del store

    def test_icon_has_standard_sizes_and_transparency(self):
        with Image.open(Path(__file__).parent / 'assets' / 'app-v3.ico') as icon:
            self.assertTrue({(16, 16), (24, 24), (32, 32), (48, 48),
                             (64, 64), (128, 128), (256, 256)} <= icon.ico.sizes())
            for size in ((16, 16), (32, 32), (256, 256)):
                alpha = icon.ico.getimage(size).convert('RGBA').getchannel('A')
                self.assertEqual(alpha.getextrema(), (0, 255))

    def test_process_identity_in_isolated_process(self):
        code = """import ctypes
from app import APP_USER_MODEL_ID,set_windows_app_identity
assert set_windows_app_identity()
pointer=ctypes.c_wchar_p()
api=ctypes.windll.shell32.GetCurrentProcessExplicitAppUserModelID
api.argtypes=[ctypes.POINTER(ctypes.c_wchar_p)]
assert api(ctypes.byref(pointer)) == 0
assert pointer.value == APP_USER_MODEL_ID
ctypes.windll.ole32.CoTaskMemFree(pointer)
"""
        result = subprocess.run([sys.executable, '-c', code], cwd=Path(__file__).parent,
                                capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))

    def test_app_wrapper_receives_both_native_icon_sizes(self):
        with tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT']) as temp:
            base = Path(temp); left = base / 'left'; right = base / 'right'
            left.mkdir(); right.mkdir()
            with patch.dict(os.environ, {'YAZI_GUI_SESSION': str(base / 'tabs.json')}):
                root = tk.Tk(); root.withdraw(); app = App(root, left, right, Service())
                try:
                    root.update_idletasks()
                    user32 = ctypes.windll.user32
                    user32.GetParent.argtypes = [ctypes.c_void_p]
                    user32.GetParent.restype = ctypes.c_void_p
                    user32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
                    user32.SendMessageW.restype = ctypes.c_ssize_t
                    wrapper = user32.GetParent(root.winfo_id())
                    self.assertTrue(wrapper)
                    self.assertTrue(user32.SendMessageW(wrapper, 0x7f, 0, 0))
                    self.assertTrue(user32.SendMessageW(wrapper, 0x7f, 1, 0))
                    apply_windows_window_identity(root)
                    props = window_relaunch_properties(wrapper)
                    self.assertEqual(props.get('id'), APP_USER_MODEL_ID)
                    self.check_relaunch(props)
                finally:
                    app.close()

    def test_gui_start_sets_identity_before_loading_app(self):
        source = (Path(__file__).parent / 'gui_start.pyw').read_text(encoding='utf-8')
        identity_at = source.find('set_windows_app_identity')
        run_at = source.find('runpy.run_path')
        self.assertGreaterEqual(identity_at, 0)
        self.assertGreater(run_at, identity_at)
        self.assertTrue(brand_icon_path().is_file())

    def test_pythonw_launch_sets_process_and_window_identity(self):
        pythonw = Path(sys.executable).with_name('pythonw.exe')
        if not pythonw.is_file():
            self.skipTest('pythonw unavailable')
        with tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT']) as temp:
            base = Path(temp)
            left = base / 'left'; right = base / 'right'
            left.mkdir(); right.mkdir()
            env = os.environ.copy()
            env.update(YAZI_GUI_SESSION=str(base / 'tabs.json'),
                       YAZI_GUI_BASE=str(base),
                       PYTHONDONTWRITEBYTECODE='1')
            process = subprocess.Popen(
                [str(pythonw), str(Path(__file__).parent / 'gui_start.pyw'), str(left), str(right)],
                cwd=Path(__file__).parent.parent, env=env)
            try:
                hwnd = wait_for_process_window(process.pid, timeout=12)
                self.assertTrue(hwnd, '独立实例未出现主窗口')
                user32 = ctypes.windll.user32
                user32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
                user32.SendMessageW.restype = ctypes.c_ssize_t
                self.assertTrue(user32.SendMessageW(hwnd, 0x7f, 0, 0))
                self.assertTrue(user32.SendMessageW(hwnd, 0x7f, 1, 0))
                props = window_relaunch_properties(hwnd)
                self.assertEqual(props.get('id'), APP_USER_MODEL_ID)
                self.check_relaunch(props)
            finally:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)


def window_relaunch_properties(hwnd):
    from app import read_window_app_properties
    return read_window_app_properties(hwnd)


def wait_for_process_window(pid, timeout=12):
    user32 = ctypes.windll.user32
    found = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def callback(hwnd, _lparam):
        process_id = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(process_id))
        if process_id.value == pid and user32.IsWindowVisible(hwnd):
            length = user32.GetWindowTextLengthW(hwnd)
            if length:
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                if buf.value == '高效文件管理器':
                    found.append(hwnd)
                    return False
        return True

    deadline = __import__('time').monotonic() + timeout
    while __import__('time').monotonic() < deadline:
        found.clear()
        user32.EnumWindows(callback, 0)
        if found:
            return found[0]
        __import__('time').sleep(.05)
    return None


if __name__ == '__main__': unittest.main(verbosity=2)
