"""Directory navigation and parent-row safety, using isolated hidden windows."""
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import tkinter as tk
from app import App
from core import list_directory

class Service:
    def list_directory(self, path): return list_directory(path)
    def close(self): pass

def pump(root, predicate):
    deadline = time.monotonic() + 6
    while time.monotonic() < deadline:
        root.update()
        if predicate(): return
        time.sleep(.01)
    raise AssertionError('导航未完成')

class NavigationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT'])
        self.base = Path(self.tmp.name)
        self.left = self.base / '左 空格'; self.left.mkdir()
        self.child = self.left / '中文子目录'; self.child.mkdir()
        self.right = self.base / '右'; self.right.mkdir()
        (self.left / '普通.txt').write_text('test', encoding='utf-8')
        self.root = tk.Tk(); self.root.withdraw()
        self.app = App(self.root, self.left, self.right, Service())
        pump(self.root, lambda: self.app.left.current_path == self.left and self.app.right.current_path == self.right)
        self.pane = self.app.left
    def tearDown(self):
        self.app.close(); self.tmp.cleanup()
    def key(self, name, state=0):
        return self.pane.on_list_key(SimpleNamespace(keysym=name, char='', state=state))
    def select(self, name):
        index = next(i for i, e in enumerate(self.pane.entries) if e.name == name)
        self.pane.list.selection_clear(0, 'end'); self.pane.list.selection_set(index + 1)
    def test_right_backspace_left_and_restore_selection(self):
        self.select(self.child.name)
        self.assertEqual(self.key('Right'), 'break')
        pump(self.root, lambda: self.pane.current_path == self.child)
        self.assertEqual(self.app.right.current_path, self.right)
        self.assertEqual(self.key('BackSpace'), 'break')
        pump(self.root, lambda: self.pane.current_path == self.left)
        self.assertEqual(self.pane.selected().path, self.child)
        self.key('Left'); pump(self.root, lambda: self.pane.current_path == self.base)
        self.assertEqual(self.pane.selected().path, self.left)
    def test_parent_row_enter_right_and_no_file_operation(self):
        self.assertIn('..', self.pane.list.get(0))
        self.pane.list.selection_set(0)
        self.assertIsNone(self.pane.selected())
        with patch('app.messagebox.showinfo') as info:
            self.app.operate_active('copy'); info.assert_called_once()
        self.pane.open_selected(); pump(self.root, lambda: self.pane.current_path == self.base)
        self.pane.navigate(self.left); pump(self.root, lambda: self.pane.current_path == self.left)
        self.pane.list.selection_set(0); self.key('Right')
        pump(self.root, lambda: self.pane.current_path == self.base)
    def test_file_right_no_open_modifier_and_focus_mode(self):
        self.select('普通.txt')
        with patch.object(self.app, 'open_file') as opened:
            self.assertEqual(self.key('Right'), 'break'); opened.assert_not_called()
            self.assertIsNone(self.key('Left', state=4))
            self.assertEqual(self.pane.current_path, self.left)
            self.app.set_active(self.pane); self.app.toggle_focus_mode()
            self.key('BackSpace'); pump(self.root, lambda: self.pane.current_path == self.base)
            self.assertTrue(self.app.focus_mode)
            self.assertEqual(self.app.right.current_path, self.right)
    def test_root_parent_is_noop(self):
        self.pane.current_path = Path(self.left.anchor)
        with patch.object(self.pane, 'navigate') as navigate:
            self.key('BackSpace'); self.key('Left'); navigate.assert_not_called()

if __name__ == '__main__': unittest.main(verbosity=2)
