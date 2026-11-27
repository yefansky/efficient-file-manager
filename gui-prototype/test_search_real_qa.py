"""Search workflow on a private Windows desktop with a real bridge and files."""
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import queue
import tempfile
import threading
import time
import tkinter as tk
import traceback
import unittest
import uuid

from app import App


def pump(root, condition, timeout=15):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        root.update()
        if condition():
            return
        time.sleep(.01)
    raise AssertionError('timed out waiting for GUI state')


@unittest.skipUnless(os.name == 'nt', 'requires Windows private desktop')
class SearchRealWorkflowTests(unittest.TestCase):
    def test_search_filter_edit_escape_and_parent(self):
        bridge = os.environ.get('YAZI_GUI_BRIDGE', '')
        if not bridge or not Path(bridge).is_file():
            self.skipTest('set YAZI_GUI_BRIDGE to the compiled bridge for real-service testing')
        user32 = ctypes.WinDLL('user32', use_last_error=True)
        user32.CreateDesktopW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p,
                                          wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
        user32.CreateDesktopW.restype = wintypes.HANDLE
        user32.SetThreadDesktop.argtypes = [wintypes.HANDLE]
        user32.SetThreadDesktop.restype = wintypes.BOOL
        user32.CloseDesktop.argtypes = [wintypes.HANDLE]
        desktop = user32.CreateDesktopW('PrivateBrainSearch_' + uuid.uuid4().hex,
                                        None, None, 0, 0x01ff, None)
        self.assertTrue(desktop, f'CreateDesktopW failed: {ctypes.get_last_error()}')
        result = queue.Queue()

        def run():
            try:
                if not user32.SetThreadDesktop(desktop):
                    raise OSError(ctypes.get_last_error(), 'SetThreadDesktop failed')
                with tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT']) as temp:
                    base = Path(temp); left = base / 'left'; right = base / 'right'
                    left.mkdir(); right.mkdir()
                    for name in ('中文报告.txt', '资料文档.md', 'alpha.txt'):
                        (left / name).write_text(name, encoding='utf-8')
                    root = tk.Tk(); app = App(root, left, right)
                    try:
                        pane = app.left
                        pump(root, lambda: pane.current_path == left and app.right.current_path == right)
                        self.assertEqual(len(pane.entries), 3)
                        pane.list.focus_force(); root.update()
                        pane.list.event_generate('<Control-KeyPress-f>', when='now'); root.update()
                        self.assertIs(root.focus_get(), pane.search)
                        for char in 'zwbgx':
                            pane.search.event_generate('<KeyPress-' + char + '>', when='now'); root.update()
                        self.assertEqual(pane.query.get(), 'zwbgx')
                        pane.search.event_generate('<KeyPress-BackSpace>', when='now'); root.update()
                        self.assertEqual(pane.query.get(), 'zwbg')
                        pump(root, lambda: not pane.search_pending and pane.selected() is not None)
                        self.assertEqual(pane.selected().name, '中文报告.txt')
                        pane.search.event_generate('<Control-KeyPress-s>', when='now'); root.update()
                        self.assertTrue(pane.filter_active)
                        self.assertEqual(pane.list.size(), 2)
                        self.assertEqual(pane.selected().name, '中文报告.txt')
                        pane.search.event_generate('<KeyPress-Escape>', when='now'); root.update()
                        self.assertEqual(pane.query.get(), '')
                        self.assertFalse(pane.filter_active)
                        self.assertEqual(pane.list.size(), 4)
                        self.assertIs(root.focus_get(), pane.list)
                        pane.list.event_generate('<Control-KeyPress-f>', when='now'); root.update()
                        for char in 'zhongwen':
                            pane.search.event_generate('<KeyPress-' + char + '>', when='now'); root.update()
                        pump(root, lambda: not pane.search_pending and pane.selected() is not None)
                        self.assertEqual(pane.selected().name, '中文报告.txt')
                        pane.search.event_generate('<Control-KeyPress-s>', when='now'); root.update()
                        self.assertEqual(pane.list.size(), 2)
                        pane.search.event_generate('<Control-KeyPress-s>', when='now'); root.update()
                        self.assertEqual(pane.list.size(), 4)
                        pane.search.event_generate('<KeyPress-Escape>', when='now'); root.update()
                        pane.list.event_generate('<KeyPress-BackSpace>', when='now')
                        pump(root, lambda: pane.current_path == base)
                        self.assertEqual(app.right.current_path, right)
                        self.assertEqual((left / '中文报告.txt').read_text(encoding='utf-8'), '中文报告.txt')
                    finally:
                        app.close()
                result.put(None)
            except BaseException:
                result.put(traceback.format_exc())
        thread = threading.Thread(target=run)
        thread.start(); thread.join(45)
        self.assertFalse(thread.is_alive(), 'GUI test did not finish')
        error = result.get_nowait()
        user32.CloseDesktop(desktop)
        if error:
            self.fail(error)


if __name__ == '__main__': unittest.main(verbosity=2)
