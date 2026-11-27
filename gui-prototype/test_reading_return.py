"""Reading back must restore the actual panel layout, not toggle it."""
import os
import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path
from types import SimpleNamespace

from app import App
from core import list_directory


class Service:
    def list_directory(self, path): return list_directory(path)
    def close(self): pass


def pump(root, predicate, timeout=6):
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        root.update()
        if predicate(): return
        time.sleep(.01)
    raise AssertionError('state did not converge')


class ReadingReturnTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT'])
        self.base = Path(self.tmp.name)
        self.left = self.base / 'left'; self.right = self.base / 'right'
        self.left.mkdir(); self.right.mkdir()
        self.one = self.left / 'one.txt'; self.one.write_text('one', encoding='utf-8')
        self.two = self.left / 'two.md'; self.two.write_text('# two\n', encoding='utf-8')
        self.root = tk.Tk(); self.root.withdraw()
        self.app = App(self.root, self.left, self.right, Service())
        pump(self.root, lambda: self.app.left.current_path == self.left and self.app.right.current_path == self.right)

    def tearDown(self):
        self.app.close(); self.tmp.cleanup()

    def test_close_last_restores_single_and_dual_without_losing_context(self):
        for single in (False, True):
            with self.subTest(single=single):
                if self.app.focus_mode != single: self.app.toggle_focus_mode()
                self.app.open_file(self.one)
                self.assertEqual(self.app.reading.winfo_manager(), 'pack')
                self.app.close_current_tab()
                self.assertEqual(self.app.panels.winfo_manager(), 'pack')
                self.assertEqual(self.app.focus_mode, single)
                self.assertEqual(self.app.left.current_path, self.left)
                self.assertEqual(self.app.right.current_path, self.right)
                self.assertEqual(bool(self.app.preview_frame.winfo_manager()), single)

    def test_back_and_escape_leave_files_open_and_editable_inputs_untouched(self):
        self.app.toggle_focus_mode()
        self.app.open_file(self.one); self.app.open_file(self.two)
        frame = self.app.tabs[str(self.two)]
        widget = next(w for w in frame.winfo_children() if isinstance(w, tk.Text))
        self.assertTrue(widget.bind('<BackSpace>'))
        self.assertTrue(widget.bind('<Escape>'))
        entry = tk.Entry(frame)
        self.assertIsNone(self.app.reading_back(SimpleNamespace(widget=entry)))
        self.assertEqual(self.app.reading.winfo_manager(), 'pack')
        self.assertEqual(self.app.reading_back(SimpleNamespace(widget=widget)), 'break')
        self.assertTrue(self.app.focus_mode)
        self.assertEqual(len(self.app.tabs), 2)
        self.app.show_reading()
        self.assertEqual(self.app.reading_back(SimpleNamespace(widget=widget)), 'break')
        self.assertEqual(self.app.panels.winfo_manager(), 'pack')
        self.app.show_reading()
        self.app.close_current_tab()
        self.assertEqual(self.app.reading.winfo_manager(), 'pack')
        self.assertEqual(len(self.app.tabs), 1)
        self.app.close_current_tab()
        self.assertTrue(self.app.focus_mode)
        self.assertEqual(self.app.panels.winfo_manager(), 'pack')


if __name__ == '__main__': unittest.main(verbosity=2)
