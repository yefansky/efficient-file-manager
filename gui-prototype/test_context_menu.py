import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
import tkinter as tk

from context_menu import (ComparisonSelection, ContextMenu, ExternalToolError,
                          launch_svn, reveal_in_explorer)

class ContextMenuTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT'])
        self.root = Path(self.tmp.name)
        self.left = self.root / '中文 左空格.txt'; self.left.write_text('left', encoding='utf-8')
        self.right = self.root / '中文 & 右.txt'; self.right.write_text('right', encoding='utf-8')
        self.folder = self.root / '文件夹'; self.folder.mkdir()
        self.exe = self.root / 'tool path.exe'; self.exe.touch()
    def tearDown(self): self.tmp.cleanup()
    def test_svn_parameters_are_argument_array_and_object_frozen(self):
        capture = Mock()
        launch_svn(self.left, 'log', self.exe, popen=capture)
        capture.assert_called_once_with([str(self.exe), '/command:log', f'/path:{self.left}'], shell=False)
        with self.assertRaises(ExternalToolError): launch_svn(self.left, 'unsafe', self.exe, popen=capture)
        with self.assertRaises(ExternalToolError): launch_svn(self.left, 'log', self.root/'missing.exe', popen=capture)
    def test_beyond_compare_order_type_missing_and_clear(self):
        selection = ComparisonSelection(); capture = Mock()
        with self.assertRaises(ExternalToolError): selection.compare(self.right, self.exe, popen=capture)
        selection.select_first(self.left)
        selection.compare(self.right, self.exe, popen=capture)
        capture.assert_called_once_with([str(self.exe), str(self.left), str(self.right)], shell=False)
        with self.assertRaises(ExternalToolError): selection.compare(self.folder, self.exe, popen=capture)
        with self.assertRaises(ExternalToolError): selection.compare(self.right, self.root/'missing.exe', popen=capture)
        self.assertEqual(selection.first, self.left)
        selection.clear(); self.assertIsNone(selection.first)
    def test_reveal_uses_single_object_argument(self):
        capture = Mock(); reveal_in_explorer(self.left, popen=capture)
        capture.assert_called_once_with(['explorer.exe', '/select,' + str(self.left)], shell=False)
    def test_menu_file_directory_blank_and_frozen_target(self):
        root = tk.Tk(); root.withdraw()
        try:
            seen=[]; menu=ContextMenu(root, {'open':lambda p:seen.append(p), 'enter':lambda p:seen.append(p),
                                           'copy':lambda p:seen.append(p), 'move':lambda p:seen.append(p),
                                           'refresh':lambda:seen.append('refresh')})
            filemenu=menu.create(self.left,False)
            filemenu.invoke(0); self.assertEqual(seen[-1],self.left)
            self.assertEqual(filemenu.entrycget(1,'state'),'normal')
            directory=menu.create(self.folder,True)
            self.assertEqual(directory.entrycget(1,'state'),'normal'); self.assertEqual(directory.entrycget(2,'state'),'disabled'); directory.invoke(0); self.assertEqual(seen[-1],self.folder)
            blank=menu.create(); self.assertEqual(blank.index('end'),0); blank.invoke(0); self.assertEqual(seen[-1],'refresh')
        finally: root.destroy()

if __name__ == '__main__': unittest.main(verbosity=2)
