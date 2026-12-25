"""Open-here launch uses argv and cwd; tests never start real tools."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from open_here import (OpenHereError, OpenHereStore, OpenHereTool, launch_tool,
                       set_cached_tools, cached_tools)


def temp_root():
    return tempfile.TemporaryDirectory(dir=os.environ.get('TEMP') or os.environ['PROTOTYPE_TEST_ROOT'])


class OpenHereTests(unittest.TestCase):
    def test_launch_passes_directory_as_argument_and_cwd(self):
        with temp_root() as temp:
            folder = Path(temp) / '中文 & 空格'
            folder.mkdir()
            exe = Path(temp) / 'tool path.exe'
            exe.write_bytes(b'fixture')
            tool = OpenHereTool('vscode', 'VS Code', exe, pass_path=True, use_cwd=True)
            capture = Mock()
            launch_tool(tool, folder, popen=capture)
            capture.assert_called_once_with([str(exe), str(folder)], shell=False, cwd=str(folder))

    def test_terminal_uses_separate_dash_d_argument(self):
        with temp_root() as temp:
            folder = Path(temp) / 'dir with space'
            folder.mkdir()
            exe = Path(temp) / 'wt.exe'
            exe.write_bytes(b'fixture')
            tool = OpenHereTool('wt', 'Windows Terminal', exe, args=('-d',), pass_path=True, use_cwd=True)
            capture = Mock()
            launch_tool(tool, folder, popen=capture)
            self.assertEqual(capture.call_args.args[0], [str(exe), '-d', str(folder)])
            self.assertFalse(capture.call_args.kwargs['shell'])
            self.assertEqual(capture.call_args.kwargs['cwd'], str(folder))

    def test_rejects_file_and_missing_program(self):
        with temp_root() as temp:
            file = Path(temp) / 'a.txt'
            file.write_text('x', encoding='utf-8')
            exe = Path(temp) / 'tool.exe'
            exe.write_bytes(b'x')
            tool = OpenHereTool('x', 'X', exe, pass_path=True)
            with self.assertRaises(OpenHereError):
                launch_tool(tool, file, popen=Mock())
            missing = OpenHereTool('y', 'Y', Path(temp) / 'missing.exe')
            folder = Path(temp)
            with self.assertRaises(OpenHereError):
                launch_tool(missing, folder, popen=Mock())

    def test_custom_store_roundtrip_and_cache_injection(self):
        with temp_root() as temp:
            path = Path(temp) / 'open_here.json'
            exe = Path(temp) / 'custom.exe'
            exe.write_bytes(b'x')
            store = OpenHereStore(path, writable=True)
            tool = OpenHereTool('custom1', '自定义', exe, args=('--reuse-window',),
                                pass_path=True, use_cwd=True, custom=True)
            store.save([tool])
            loaded = OpenHereStore(path, writable=False).load()
            self.assertEqual(loaded[0].label, '自定义')
            self.assertEqual(loaded[0].args, ('--reuse-window',))
            set_cached_tools(loaded)
            self.assertEqual(cached_tools()[0].id, 'custom1')


if __name__ == '__main__':
    unittest.main(verbosity=2)
