"""Backspace routes by focused surface without touching desktop keyboard focus."""
import os
import re
import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path
from types import SimpleNamespace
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


def invoke_widget_binding(widget, sequence, keysym='BackSpace'):
    """Invoke the Tcl callback registered before the Tk class binding.

    A withdrawn Windows Tk window has no keyboard focus, so physical-key
    event_generate is discarded by Tk. Never force the user's desktop focus.
    """
    script = widget.bind(sequence)
    assert script, (widget, sequence)
    command = re.search(r'\[([^ ]+) ', script).group(1)
    args = ['0'] * 19
    args[12], args[14], args[15] = keysym, str(widget), '2'
    return widget.tk.call(command, *args)


class BackspaceContextTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT'])
        self.base = Path(self.temp.name)
        self.left, self.right = self.base / 'left', self.base / 'right'
        self.left.mkdir(); self.right.mkdir()
        (self.left / 'file.txt').write_text('text', encoding='utf-8')
        (self.left / 'table.tab').write_bytes('ID\t名称\r\n1\t中文\r\n'.encode('gbk'))
        self.root = tk.Tk(); self.root.withdraw()
        self.app = App(self.root, self.left, self.right, Service())
        pump(self.root, lambda: self.app.left.current_path == self.left and self.app.right.current_path == self.right)

    def tearDown(self):
        self.app.close(); self.temp.cleanup()

    def test_list_and_search_escape_use_correct_state(self):
        pane = self.app.left
        pane.query.set('ab'); pane.search.icursor('end')
        self.root.tk.call('tk::EntryBackspace', pane.search._w)
        self.assertEqual(pane.query.get(), 'a')
        self.assertEqual(pane.current_path, self.left)
        invoke_widget_binding(pane.search, '<Escape>', 'Escape')
        self.assertEqual(pane.query.get(), '')
        invoke_widget_binding(pane.list, '<BackSpace>')
        pump(self.root, lambda: pane.current_path == self.base)
        self.assertEqual(self.app.right.current_path, self.right)

    def test_preview_text_and_nested_cells_have_pre_class_binding(self):
        self.app.set_active(self.app.left); self.app.toggle_focus_mode()
        self.assertLess(self.app.preview.bindtags().index(str(self.app.preview)),
                        self.app.preview.bindtags().index('Text'))
        with patch.object(self.app.left, 'up') as up, patch.object(self.app.left.list, 'focus_set') as focus:
            for key in ('BackSpace', 'Escape', 'Left'):
                self.assertEqual(invoke_widget_binding(self.app.preview, f'<{key}>', key), 'break')
            self.assertEqual(focus.call_count, 3)
            up.assert_not_called()
        self.assertTrue(callable(self.app.preview._reading_back))

    def test_table_preview_keys_navigate_without_binding_search_entry(self):
        pane = self.app.left
        self.app.set_active(pane); self.app.toggle_focus_mode()
        index = next(i for i, entry in enumerate(pane.entries) if entry.name == 'table.tab')
        pane.list.selection_clear(0, 'end'); pane.list.selection_set(index + 1)
        self.app.update_preview(pane)
        pump(self.root, lambda: self.app._tabular_view is not None)
        table = self.app._tabular_view
        with patch.object(pane, 'up') as up, patch.object(pane.list, 'focus_set') as focus:
            for tree in (table.first, table.rest):
                for key in ('BackSpace', 'Escape', 'Left'):
                    self.assertEqual(invoke_widget_binding(tree, f'<{key}>', key), 'break')
            self.assertEqual(focus.call_count, 6)
            up.assert_not_called()
        self.assertFalse(table.entry.bind('<BackSpace>'))

    def test_html_navigation_returns_to_visible_file_view(self):
        self.app.set_active(self.app.left); self.app.toggle_focus_mode()
        with patch.object(self.app.left, 'up') as up, patch.object(self.app.left.list, 'focus_force') as focus:
            self.app.html_shortcut(self.app.preview, 'return_backspace')
            up.assert_not_called(); focus.assert_called_once()
            self.app.html_shortcut(self.app.preview, 'return')
            up.assert_not_called(); self.assertEqual(focus.call_count, 2)
        self.app.views.select(True)
        with patch.object(self.app.left.shelf, 'focus_force') as focus:
            for action in ('return', 'area_switch', 'area_switch_reverse'):
                self.app.html_shortcut(self.app.preview, action)
            self.assertEqual(focus.call_count, 3)
            self.app.toggle_focus_mode()
            self.app.html_shortcut(self.app.preview, 'area_switch')
            self.assertEqual(focus.call_count, 3)

    def test_reading_returns_without_closing_and_keeps_single_mode(self):
        self.app.toggle_focus_mode()
        path = self.left / 'file.txt'; self.app.open_file(path)
        frame = self.app.tabs[str(path)]
        widget = next(child for child in frame.winfo_children() if isinstance(child, tk.Text))
        invoke_widget_binding(widget, '<BackSpace>')
        self.assertEqual(self.app.panels.winfo_manager(), 'pack')
        self.assertTrue(self.app.focus_mode)
        self.assertIn(str(path), self.app.tabs)


if __name__ == '__main__': unittest.main(verbosity=2)
