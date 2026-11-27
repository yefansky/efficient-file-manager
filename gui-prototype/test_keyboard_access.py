"""Hidden Tk checks of shortcut dispatch, focus contexts and visible hints."""
import os
import re
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import tkinter as tk

from app import App
from core import list_directory
from markdown_math_table import insert_table


class Service:
    def list_directory(self, path):
        return list_directory(path)

    def close(self):
        pass


def pump(root, predicate, timeout=6):
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        root.update()
        if predicate(): return
        time.sleep(.01)
    raise AssertionError('GUI state did not converge')


class KeyboardAccessTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT'])
        base = Path(self.tmp.name)
        self.left = base / '左'; self.right = base / '右'
        self.left.mkdir(); self.right.mkdir()
        self.file = self.left / 'read.txt'; self.file.write_text('文本', encoding='utf-8')
        self.root = tk.Tk(); self.root.withdraw()
        self.app = App(self.root, self.left, self.right, Service())
        pump(self.root, lambda: self.app.left.current_path == self.left and self.app.right.current_path == self.right)

    def tearDown(self):
        self.app.close(); self.tmp.cleanup()

    def test_f4_from_multiple_contexts_and_reading(self):
        self.assertTrue(self.root.bind('<F4>'))
        for widget in (self.app.left.list, self.app.left.search,
                       self.app.left.path_entry, self.app.left.drive, self.app.preview):
            with self.subTest(widget=widget):
                current = self.app.active
                before = self.app.left.search.get()
                self.assertEqual(self.app.switch_pane_shortcut(SimpleNamespace(widget=widget)), 'break')
                self.assertIsNot(self.app.active, current)
                self.assertEqual(self.app.left.search.get(), before)
        self.app.open_file(self.file)
        self.assertEqual(self.app.reading.winfo_manager(), 'pack')
        current = self.app.active
        self.app.switch_pane_shortcut(SimpleNamespace(widget=self.app.notebook))
        self.assertEqual(self.app.panels.winfo_manager(), 'pack')
        self.assertIsNot(self.app.active, current)

    def test_tab_in_list_switches_and_input_remains_editable(self):
        with patch.object(self.app.panels, 'winfo_ismapped', return_value=True):
            self.app.set_active(self.app.left)
            self.assertEqual(self.app.switch_pane(SimpleNamespace(widget=self.app.left.list)), 'break')
            self.assertIs(self.app.active, self.app.right)
            self.assertIsNone(self.app.switch_pane(SimpleNamespace(widget=self.app.left.search)))
            self.assertIs(self.app.active, self.app.right)
        self.app.left.search.insert(0, 'abc')
        self.assertEqual(self.app.left.search.get(), 'abc')

    def test_single_pane_tab_switches_preview_and_nested_cell(self):
        self.assertTrue(self.root.bind('<Tab>'))
        self.assertTrue(self.root.bind('<Shift-Tab>'))
        self.assertTrue(self.root.bind('<Control-Tab>'))
        self.app.toggle_focus_mode()
        with patch.object(self.app.preview, 'focus_set') as focus_preview:
            self.assertEqual(self.app.switch_pane(SimpleNamespace(widget=self.app.active.list)), 'break')
            focus_preview.assert_called_once()
        nested = tk.Frame(self.app.preview)
        cell = tk.Text(nested, state='disabled')
        with patch.object(self.app.active.list, 'focus_set') as focus_list:
            self.assertEqual(self.app.switch_pane(SimpleNamespace(widget=self.app.preview)), 'break')
            self.assertEqual(self.app.switch_pane(SimpleNamespace(widget=cell)), 'break')
            self.assertEqual(focus_list.call_count, 2)
            # Text class's default Shift+Tab returns break; invoke the actual
            # preview widget callback to check ours runs before the class.
            for sequence in ('<Tab>', '<Shift-Tab>'):
                binding = self.app.preview.bind(sequence)
                command = re.search(r'\[([^ ]+) ', binding).group(1)
                args = ['0'] * 19
                args[14], args[15] = str(self.app.preview), '2'
                self.app.preview.tk.call(command, *args)
            self.assertEqual(focus_list.call_count, 4)
        self.assertIsNone(self.app.switch_pane(SimpleNamespace(widget=self.app.active.search)))
        def labels(widget):
            result = [str(widget.cget('text'))] if isinstance(widget, tk.Label) else []
            for child in widget.winfo_children(): result.extend(labels(child))
            return result
        self.assertIn('Alt+←/→', '\n'.join(labels(self.app.preview_frame)))

    def test_table_page_shortcuts_target_focused_or_nearest_visible_table(self):
        self.app.toggle_focus_mode()
        self.assertTrue(self.app.preview.bind('<Control-Prior>'))
        self.assertTrue(self.app.preview.bind('<Control-Next>'))
        first = tk.Frame(self.app.preview); second = tk.Frame(self.app.preview)
        for table in (first, second):
            table._table_page = 0; table._table_page_count = 3
            table._show_table_page = lambda index, target=table: setattr(target, '_table_page', index)
        self.app.preview._rich_windows = [first, second]
        nested = tk.Frame(first); cell = tk.Text(nested)
        self.assertEqual(self.app.page_table(SimpleNamespace(widget=cell), 1), 'break')
        self.assertEqual((first._table_page, second._table_page), (1, 0))
        def box(index): return (0, 5 if index == str(first) else 45, 10, 10)
        with patch.object(self.app.preview, 'index', side_effect=lambda x: x), \
             patch.object(self.app.preview, 'bbox', side_effect=box), \
             patch.object(self.app.preview, 'winfo_height', return_value=100):
            self.assertEqual(self.app.page_table(SimpleNamespace(widget=self.app.preview), 1), 'break')
        self.assertEqual((first._table_page, second._table_page), (1, 1))
        with patch.object(self.app.preview, 'index', side_effect=lambda x: x), \
             patch.object(self.app.preview, 'bbox', return_value=None):
            self.app.page_table(SimpleNamespace(widget=self.app.preview), 1)
        self.assertIn('未找到', self.app.status.get())
        self.assertEqual((first._table_page, second._table_page), (1, 1))
        self.assertIsNone(self.app.page_table(SimpleNamespace(widget=self.app.active.search), 1))

    def test_real_table_cell_tab_callbacks_preserve_workspace_and_reading(self):
        def find_cells(parent):
            found = []
            for child in parent.winfo_children():
                if isinstance(child, tk.Text): found.append(child)
                found.extend(find_cells(child))
            return found
        def call(widget, sequence):
            binding = widget.bind(sequence)
            command = re.search(r'\[([^ ]+) ', binding).group(1)
            args = ['0'] * 19; args[14], args[15] = str(widget), '2'
            return widget.tk.call(command, *args)
        rows = [['标题'], ['链接']]
        formatting = [[[]], [[('链接', ('link', 'href@https://example.test'))]]]
        self.app.toggle_focus_mode()
        table = insert_table(self.app.preview, rows, formatting=formatting)
        cell = find_cells(table)[0]
        with patch.object(self.app.active.list, 'focus_set') as focus_list:
            call(cell, '<Tab>'); call(cell, '<Shift-Tab>')
            self.assertEqual(focus_list.call_count, 2)
        reading = tk.Text(self.root, state='normal')
        other_table = insert_table(reading, rows, formatting=formatting)
        other_cell = find_cells(other_table)[0]
        target = tk.Button(self.root)
        with patch.object(other_cell, 'tk_focusNext', return_value=target), \
             patch.object(other_cell, 'tk_focusPrev', return_value=target), \
             patch.object(target, 'focus_set') as focus_target:
            call(other_cell, '<Tab>'); call(other_cell, '<Shift-Tab>')
            self.assertEqual(focus_target.call_count, 2)

    def test_comparison_cancel_binding_and_visible_hints(self):
        self.assertTrue(self.root.bind('<Control-Shift-KeyPress-0>') or self.root.bind('<Control-Shift-parenright>'))
        self.app.comparison.select_first(self.file)
        self.app.compare_clear()
        self.assertIsNone(self.app.comparison.first)
        def texts(widget):
            result = []
            try:
                if 'text' in widget.keys(): result.append(str(widget.cget('text')))
            except tk.TclError: pass
            for child in widget.winfo_children(): result.extend(texts(child))
            return result
        text = '\n'.join(texts(self.root))
        for hint in ('F4', 'Ctrl+Tab', 'Shift+F10', 'Ctrl+R', 'Ctrl+Shift+0'):
            with self.subTest(hint=hint): self.assertIn(hint, text)


if __name__ == '__main__': unittest.main(verbosity=2)
