"""Independent launch/discovery checks for open_here.

Uses a Popen stand-in so user tools are never started. Temporary files stay
under the environment TEMP directory.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest import mock

import open_here


TEMP_ROOT = Path(os.environ['TEMP'])


def _tools_by_id():
    return {tool.id: tool for tool in open_here.detect_builtin_tools()}


class RecordingPopen:
    def __init__(self):
        self.calls = []

    def __call__(self, argv, **kwargs):
        self.calls.append((list(argv), dict(kwargs)))
        return mock.Mock(pid=1)


class OpenHereLaunchTests(unittest.TestCase):
    def setUp(self):
        self._cwd = os.getcwd()
        self._tmpdir = Path(tempfile.mkdtemp(prefix='oh launch ', dir=str(TEMP_ROOT)))
        self.special_dir = self._tmpdir / '空 格 & 中文 ^ (dir)'
        self.special_dir.mkdir()
        self.popen = RecordingPopen()

    def tearDown(self):
        os.chdir(self._cwd)
        shutil.rmtree(self._tmpdir, ignore_errors=True)

    def test_windows_discovery_uses_native_exe_not_cmd_wrappers(self):
        tools = _tools_by_id()
        self.assertIn('cursor', tools)
        self.assertIn('vscode', tools)
        cursor = tools['cursor'].executable
        code = tools['vscode'].executable
        self.assertEqual(cursor.suffix.lower(), '.exe')
        self.assertEqual(code.suffix.lower(), '.exe')
        self.assertEqual(cursor.name.lower(), 'cursor.exe')
        self.assertEqual(code.name.lower(), 'code.exe')
        self.assertNotIn('.cmd', str(cursor).lower())
        self.assertNotIn('.bat', str(cursor).lower())
        self.assertNotIn('.cmd', str(code).lower())
        self.assertNotIn('.bat', str(code).lower())
        self.assertTrue(cursor.is_file())
        self.assertTrue(code.is_file())

    def test_windows_discovery_prefers_system_powershell_and_wt_alias(self):
        tools = _tools_by_id()
        self.assertIn('powershell', tools)
        self.assertIn('wt', tools)
        powershell = tools['powershell'].executable
        terminal = tools['wt'].executable
        self.assertEqual(powershell.name.lower(), 'powershell.exe')
        self.assertIn('windowspowershell', str(powershell).lower())
        self.assertIn('system32', str(powershell).lower())
        self.assertEqual(terminal.name.lower(), 'wt.exe')
        self.assertTrue(terminal.is_file())

    def test_wt_fallback_accepts_single_windowsapps_path(self):
        real_which = shutil.which

        def hide_wt(name, *args, **kwargs):
            if str(name).lower() in {'wt', 'wt.exe'}:
                return None
            return real_which(name, *args, **kwargs)

        with mock.patch('open_here.shutil.which', side_effect=hide_wt):
            tools = _tools_by_id()
        self.assertIn('wt', tools)
        terminal = tools['wt'].executable
        expected = Path(os.environ['LOCALAPPDATA']) / 'Microsoft' / 'WindowsApps' / 'wt.exe'
        self.assertEqual(terminal.resolve(), expected.resolve())

    def test_discovery_ignores_cwd_program_and_cmd(self):
        planted_exe = self._tmpdir / 'Cursor.exe'
        planted_cmd = self._tmpdir / 'cursor.cmd'
        planted_exe.write_bytes(b'MZ planted')
        planted_cmd.write_text('@echo planted\n', encoding='utf-8')
        os.chdir(self._tmpdir)
        tools = _tools_by_id()
        self.assertIn('cursor', tools)
        discovered = tools['cursor'].executable.resolve()
        self.assertNotEqual(discovered, planted_exe.resolve())
        self.assertNotEqual(discovered, planted_cmd.resolve())
        self.assertEqual(discovered.suffix.lower(), '.exe')
        self.assertNotEqual(discovered.parent.resolve(), self._tmpdir.resolve())

    def test_launch_uses_argv_array_and_special_directory(self):
        tools = _tools_by_id()
        for tool_id in ('cursor', 'vscode', 'wt', 'powershell', 'gitbash'):
            if tool_id not in tools:
                continue
            self.popen.calls.clear()
            open_here.launch_tool(tools[tool_id], self.special_dir, popen=self.popen)
            self.assertEqual(len(self.popen.calls), 1)
            argv, kwargs = self.popen.calls[0]
            self.assertIsInstance(argv, list)
            self.assertGreaterEqual(len(argv), 1)
            self.assertTrue(all(isinstance(part, str) for part in argv))
            self.assertEqual(Path(argv[0]).suffix.lower(), '.exe')
            self.assertFalse(kwargs.get('shell', False))
            self.assertEqual(kwargs.get('cwd'), str(self.special_dir))
            joined = ' '.join(argv)
            self.assertNotIn('cmd.exe', joined.lower())
            if tools[tool_id].pass_path:
                self.assertIn(str(self.special_dir), argv)

    def test_git_bash_launch_sets_actual_working_directory(self):
        tools = _tools_by_id()
        self.assertIn('gitbash', tools)
        open_here.launch_tool(tools['gitbash'], self.special_dir, popen=self.popen)
        argv, kwargs = self.popen.calls[0]
        self.assertEqual(Path(argv[0]).name.lower(), 'git-bash.exe')
        self.assertIn('--cd', argv)
        self.assertEqual(argv[argv.index('--cd') + 1], str(self.special_dir))
        self.assertEqual(kwargs.get('cwd'), str(self.special_dir))
        self.assertFalse(kwargs.get('shell', False))

    def test_custom_tools_allow_only_absolute_exe(self):
        good = Path(sys.executable).resolve()
        self.assertEqual(good.suffix.lower(), '.exe')
        relative = Path('relative-tool.exe')
        cmd_path = self._tmpdir / 'custom.cmd'
        bat_path = self._tmpdir / 'custom.bat'
        cmd_path.write_text('@echo off\n', encoding='utf-8')
        bat_path.write_text('@echo off\n', encoding='utf-8')
        store_path = self._tmpdir / 'open-here-tools.json'
        store_path.write_text(json.dumps({
            'version': 1,
            'tools': [
                {'id': 'rel', 'label': 'relative', 'executable': str(relative)},
                {'id': 'cmd', 'label': 'cmd', 'executable': str(cmd_path.resolve())},
                {'id': 'bat', 'label': 'bat', 'executable': str(bat_path.resolve())},
                {'id': 'ok', 'label': 'python', 'executable': str(good),
                 'args': ['-c', 'print(1)'], 'pass_path': True, 'use_cwd': True},
            ],
        }, ensure_ascii=False), encoding='utf-8')
        loaded = open_here.OpenHereStore(store_path, writable=False).load()
        self.assertEqual([tool.id for tool in loaded], ['ok'])
        self.assertEqual(Path(loaded[0].executable).resolve(), good)

        rejected = open_here.OpenHereTool(
            'cmd', 'cmd', cmd_path.resolve(), pass_path=True, custom=True)
        with self.assertRaises(open_here.OpenHereError):
            open_here.launch_tool(rejected, self.special_dir, popen=self.popen)
        self.assertEqual(self.popen.calls, [])

        relative_tool = open_here.OpenHereTool(
            'rel', 'rel', relative, pass_path=True, custom=True)
        with self.assertRaises(open_here.OpenHereError):
            open_here.launch_tool(relative_tool, self.special_dir, popen=self.popen)
        self.assertEqual(self.popen.calls, [])

        open_here.launch_tool(loaded[0], self.special_dir, popen=self.popen)
        argv, kwargs = self.popen.calls[0]
        self.assertEqual(argv[0], str(good))
        self.assertEqual(argv[1:3], ['-c', 'print(1)'])
        self.assertEqual(argv[-1], str(self.special_dir))
        self.assertEqual(kwargs.get('cwd'), str(self.special_dir))
        self.assertFalse(kwargs.get('shell', False))


if __name__ == '__main__':
    unittest.main()
