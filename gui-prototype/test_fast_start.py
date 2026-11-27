"""Fast startup preflight and build-receipt failure paths, isolated on G:."""
import os
from pathlib import Path
import ctypes
import runpy
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
TMP = Path(os.environ['PROTOTYPE_TEST_ROOT'])


class FastStartTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='启动测试 ', dir=TMP)
        self.base = Path(self.tmp.name)
        target = self.base / 'target' / 'debug'; target.mkdir(parents=True)
        (target / 'yazi_bridge.exe').write_bytes(b'test bridge')
        (target / 'plugin_runner.exe').write_bytes(b'test runner')
        self.env = os.environ.copy()
        self.env.update(YAZI_GUI_BASE=str(self.base), YAZI_GUI_NONINTERACTIVE='1',
                        YAZI_GUI_CHECK_ONLY='1', YAZI_GUI_TOOL=str(self.base / 'no-cargo'),
                        YAZI_GUI_CARGO_HOME=str(self.base / 'no-cache'),
                        YAZI_GUI_BUILD_ONLY='0', PYTHONDONTWRITEBYTECODE='1')
        subprocess.run([sys.executable, str(HERE / 'build_receipt.py'), 'record'],
                       cwd=ROOT, env=self.env, check=True, capture_output=True)

    def tearDown(self): self.tmp.cleanup()

    def run_bat(self, name):
        return subprocess.run(['cmd.exe', '/d', '/c', str(HERE / name)],
                              cwd=ROOT, env=self.env, capture_output=True, timeout=10)

    def test_fast_check_succeeds_without_rust_toolchain_or_cache(self):
        for name in ('高效文件管理器.bat', '启动图形原型.bat'):
            result = self.run_bat(name)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertNotIn(b'cargo', result.stdout.lower())
        self.assertFalse((self.base / 'gui-build-in-progress').exists())

    def test_pythonw_is_from_verified_python_not_other_path_entry(self):
        # A conflicting PATH entry must not select a different GUI interpreter.
        decoy = self.base / 'pythonw.cmd'
        decoy.write_text('@echo off\r\nexit /b 99\r\n', encoding='ascii')
        self.env['PATH'] = str(self.base) + os.pathsep + self.env['PATH']
        result = self.run_bat('高效文件管理器.bat')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(str(Path(sys.executable).with_name('pythonw.exe')),
                      result.stdout.decode('utf-8', errors='replace'))

    def test_missing_or_changed_artifact_and_interrupted_build_fail(self):
        artifact = self.base / 'target' / 'debug' / 'plugin_runner.exe'
        artifact.write_bytes(b'changed artifact')
        self.assertNotEqual(self.run_bat('高效文件管理器.bat').returncode, 0)
        artifact.unlink()
        self.assertNotEqual(self.run_bat('高效文件管理器.bat').returncode, 0)
        (self.base / 'gui-build-in-progress').write_text('unfinished', encoding='utf-8')
        self.assertNotEqual(self.run_bat('高效文件管理器.bat').returncode, 0)

    def test_failed_build_marks_unfinished_and_blocks_old_receipt(self):
        result = self.run_bat('构建高效文件管理器.bat')
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue((self.base / 'gui-build-in-progress').exists())
        self.assertNotEqual(self.run_bat('高效文件管理器.bat').returncode, 0)

    def test_bad_receipt_preserved(self):
        receipt = self.base / 'gui-build-receipt.json'
        receipt.write_bytes(b'{broken')
        self.assertNotEqual(self.run_bat('高效文件管理器.bat').returncode, 0)
        self.assertEqual(receipt.read_bytes(), b'{broken')
        receipt.write_bytes(b'[]')
        self.assertNotEqual(self.run_bat('高效文件管理器.bat').returncode, 0)
        self.assertEqual(receipt.read_bytes(), b'[]')

    def test_explicit_build_only_failure_is_not_reported_as_success(self):
        self.env['YAZI_GUI_BUILD_ONLY'] = '1'
        for name in ('高效文件管理器.bat', '启动图形原型.bat'):
            self.assertNotEqual(self.run_bat(name).returncode, 0)

    def test_pythonw_exception_displays_error_and_logs_on_g_drive(self):
        show = Mock()
        source = (HERE / 'gui_start.pyw').read_text(encoding='utf-8')
        with patch.dict(os.environ, {'YAZI_GUI_BASE': str(self.base)}), \
             patch.object(runpy, 'run_path', side_effect=RuntimeError('startup-test-failure')), \
             patch.object(ctypes, 'windll', SimpleNamespace(user32=SimpleNamespace(MessageBoxW=show))):
            exec(compile(source, str(HERE / 'gui_start.pyw'), 'exec'), {'__file__': str(HERE / 'gui_start.pyw')})
        self.assertIn('startup-test-failure', (self.base / 'gui-startup-error.log').read_text(encoding='utf-8'))
        show.assert_called_once()


if __name__ == '__main__': unittest.main(verbosity=2)
