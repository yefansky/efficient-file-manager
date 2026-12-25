"""Headless checks for the isolated Windows desktop runner.

These tests never open GUI windows, never switch the interactive desktop,
and keep temporary files under the environment TEMP directory.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest


ROOT = Path(__file__).resolve().parent
RUNNER = ROOT / 'isolated_desktop.py'
TEMP_ROOT = Path(os.environ['TEMP'])

DESKTOP_NAME_PROBE = textwrap.dedent(r'''
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL('user32', use_last_error=True)
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    user32.GetThreadDesktop.argtypes = [wintypes.DWORD]
    user32.GetThreadDesktop.restype = wintypes.HANDLE
    kernel32.GetCurrentThreadId.restype = wintypes.DWORD
    user32.GetUserObjectInformationW.argtypes = [
        wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD)]
    user32.GetUserObjectInformationW.restype = wintypes.BOOL
    handle = user32.GetThreadDesktop(kernel32.GetCurrentThreadId())
    needed = wintypes.DWORD()
    user32.GetUserObjectInformationW(handle, 2, None, 0, ctypes.byref(needed))
    buf = ctypes.create_unicode_buffer(max(needed.value // 2, 1) + 1)
    if not user32.GetUserObjectInformationW(handle, 2, buf, needed.value, ctypes.byref(needed)):
        raise OSError(ctypes.get_last_error(), 'GetUserObjectInformationW failed')
    print(buf.value)
''').strip()


def current_desktop_name():
    user32 = ctypes.WinDLL('user32', use_last_error=True)
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    user32.GetThreadDesktop.argtypes = [wintypes.DWORD]
    user32.GetThreadDesktop.restype = wintypes.HANDLE
    kernel32.GetCurrentThreadId.restype = wintypes.DWORD
    user32.GetUserObjectInformationW.argtypes = [
        wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD)]
    user32.GetUserObjectInformationW.restype = wintypes.BOOL
    handle = user32.GetThreadDesktop(kernel32.GetCurrentThreadId())
    needed = wintypes.DWORD()
    user32.GetUserObjectInformationW(handle, 2, None, 0, ctypes.byref(needed))
    buf = ctypes.create_unicode_buffer(max(needed.value // 2, 1) + 1)
    if not user32.GetUserObjectInformationW(handle, 2, buf, needed.value, ctypes.byref(needed)):
        raise OSError(ctypes.get_last_error(), 'GetUserObjectInformationW failed')
    return buf.value


def run_runner(args, cwd=None, env=None, timeout=30):
    return subprocess.run(
        [sys.executable, str(RUNNER), *args],
        cwd=cwd, env=env, capture_output=True, text=True, encoding='utf-8',
        timeout=timeout)


@unittest.skipUnless(os.name == 'nt', 'isolated desktop runner is Windows-only')
class IsolatedDesktopTests(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory(prefix='iso desk ', dir=str(TEMP_ROOT))
        self.temp = Path(self._tmpdir.name)

    def tearDown(self):
        self._tmpdir.cleanup()

    def test_child_prints_a_desktop_name_different_from_caller(self):
        before = current_desktop_name()
        result = run_runner(['-c', DESKTOP_NAME_PROBE], cwd=str(self.temp))
        after = current_desktop_name()
        self.assertEqual(result.returncode, 0, result.stderr)
        child_desktop = result.stdout.strip()
        self.assertTrue(child_desktop)
        self.assertNotEqual(child_desktop, before)
        self.assertEqual(after, before)

    def test_inherits_cwd_environment_output_and_exit_code(self):
        marker = 'isolated-desktop-token'
        script = self.temp / 'probe_inherit.py'
        script.write_text(textwrap.dedent('''
            import os, sys
            print('cwd=' + os.getcwd())
            print('env=' + os.environ['ISOLATED_DESKTOP_PROBE'])
            print('stdout-line')
            print('stderr-line', file=sys.stderr)
            raise SystemExit(7)
        '''), encoding='utf-8')
        env = os.environ.copy()
        env['ISOLATED_DESKTOP_PROBE'] = marker
        result = run_runner([str(script)], cwd=str(self.temp), env=env)
        self.assertEqual(result.returncode, 7, result.stderr)
        self.assertIn('cwd=' + str(self.temp), result.stdout)
        self.assertIn('env=' + marker, result.stdout)
        self.assertIn('stdout-line', result.stdout)
        self.assertIn('stderr-line', result.stderr)

    def test_module_unittest_invocation_runs_on_isolated_desktop(self):
        test_file = self.temp / 'test_desktop_probe.py'
        test_file.write_text(textwrap.dedent(f'''
            import unittest
            PROBE = {DESKTOP_NAME_PROBE!r}
            class Probe(unittest.TestCase):
                def test_prints_desktop_name(self):
                    ns = {{}}
                    exec(PROBE, ns)
            if __name__ == '__main__':
                unittest.main()
        '''), encoding='utf-8')
        before = current_desktop_name()
        result = run_runner(['-m', 'unittest', 'test_desktop_probe', '-v'], cwd=str(self.temp))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('test_prints_desktop_name', result.stderr)
        self.assertEqual(current_desktop_name(), before)

    def test_script_arguments_are_forwarded_like_cli_launch(self):
        script = self.temp / 'manager_cli.py'
        script.write_text(textwrap.dedent('''
            import sys
            print('argv=' + ' '.join(sys.argv[1:]))
        '''), encoding='utf-8')
        result = run_runner(
            [str(script), 'launch', '--left', r'G:\测试\左', '--right', r'G:\测试\右'],
            cwd=str(self.temp))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(r'argv=launch --left G:\测试\左 --right G:\测试\右', result.stdout)

    def test_missing_arguments_fail_without_running_on_caller_desktop(self):
        before = current_desktop_name()
        result = run_runner([])
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(result.stderr.strip())
        self.assertEqual(current_desktop_name(), before)

    def test_spawned_grandchild_keeps_isolated_desktop_after_runner_exits(self):
        marker = self.temp / 'grandchild-desktop.txt'
        grandchild = self.temp / 'grandchild.py'
        grandchild.write_text(textwrap.dedent(f'''
            import ctypes
            from ctypes import wintypes
            import time
            from pathlib import Path
            time.sleep(1.0)
            user32 = ctypes.WinDLL('user32', use_last_error=True)
            kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
            user32.GetThreadDesktop.argtypes = [wintypes.DWORD]
            user32.GetThreadDesktop.restype = wintypes.HANDLE
            kernel32.GetCurrentThreadId.restype = wintypes.DWORD
            user32.GetUserObjectInformationW.argtypes = [
                wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD,
                ctypes.POINTER(wintypes.DWORD)]
            handle = user32.GetThreadDesktop(kernel32.GetCurrentThreadId())
            needed = wintypes.DWORD()
            user32.GetUserObjectInformationW(handle, 2, None, 0, ctypes.byref(needed))
            buf = ctypes.create_unicode_buffer(max(needed.value // 2, 1) + 1)
            user32.GetUserObjectInformationW(handle, 2, buf, needed.value, ctypes.byref(needed))
            Path(r'{marker}').write_text(buf.value, encoding='utf-8')
        '''), encoding='utf-8')
        child = self.temp / 'child.py'
        child.write_text(textwrap.dedent(f'''
            import subprocess, sys
            subprocess.Popen([sys.executable, r'{grandchild}'], close_fds=True)
        '''), encoding='utf-8')
        before = current_desktop_name()
        result = run_runner([str(child)], cwd=str(self.temp))
        self.assertEqual(result.returncode, 0, result.stderr)
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline and not marker.exists():
            time.sleep(0.1)
        self.assertTrue(marker.exists(), 'grandchild did not finish on isolated desktop')
        child_desktop = marker.read_text(encoding='utf-8').strip()
        self.assertTrue(child_desktop)
        self.assertNotEqual(child_desktop, before)
        self.assertEqual(current_desktop_name(), before)

    def test_runner_source_creates_desktop_and_never_switches_or_falls_back(self):
        source = RUNNER.read_text(encoding='utf-8')
        self.assertIn('CreateDesktopW', source)
        self.assertIn('CreateProcessW', source)
        self.assertIn('lpDesktop', source)
        self.assertNotIn('SwitchDesktop', source)
        self.assertNotIn('SetThreadDesktop', source)
        self.assertNotIn('OpenInputDesktop', source)


if __name__ == '__main__':
    unittest.main(verbosity=2)
