"""Search editing and return to ordinary directory navigation."""
import os
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
import tkinter as tk
import unittest
from unittest.mock import patch

from app import App
from core import list_directory


class Service:
    def list_directory(self, path): return list_directory(path)
    def close(self): pass


def pump(root, predicate, timeout=6):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        root.update()
        if predicate(): return
        time.sleep(.01)
    raise AssertionError('state did not converge')


class SearchEscapeTests(unittest.TestCase):
    def test_escape_restores_list_filter_selection_and_parent_navigation(self):
        with tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT']) as temp:
            base = Path(temp); left = base / 'left'; right = base / 'right'
            left.mkdir(); right.mkdir(); (left / 'alpha.txt').write_text('a', encoding='utf-8')
            (left / 'other.txt').write_text('b', encoding='utf-8')
            root = tk.Tk(); root.withdraw(); app = App(root, left, right, Service())
            try:
                pump(root, lambda: app.left.current_path == left and app.right.current_path == right)
                pane = app.left
                pane.query.set('alphax'); pane.search.icursor('end')
                # Exercise Tk's real entry Backspace operation without taking focus.
                root.tk.call('tk::EntryBackspace', pane.search._w)
                self.assertEqual(pane.query.get(), 'alpha')
                self.assertEqual(pane.current_path, left)
                pane.toggle_filter(); self.assertTrue(pane.filter_active)
                self.assertEqual(pane.list.size(), 2)
                self.assertEqual(pane.selected().name, 'alpha.txt')
                old_generation = pane.search_generation
                with patch.object(pane.list, 'focus_set') as focus:
                    self.assertEqual(pane.clear_search(), 'break'); focus.assert_called_once()
                self.assertEqual(pane.query.get(), '')
                self.assertFalse(pane.filter_active)
                self.assertEqual(pane.filter_button.cget('text'), '过滤 (Ctrl+S)')
                self.assertEqual(pane.list.size(), 3)
                self.assertEqual(pane.selected().name, 'alpha.txt')
                pane.finish_search(old_generation, [])
                self.assertEqual(pane.selected().name, 'alpha.txt')
                self.assertEqual(pane.on_list_key(SimpleNamespace(keysym='BackSpace', char='', state=0)), 'break')
                pump(root, lambda: pane.current_path == base)
                self.assertEqual(app.right.current_path, right)
            finally:
                app.close()


if __name__ == '__main__': unittest.main(verbosity=2)
