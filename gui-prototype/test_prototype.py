import os
import tempfile
import unittest
from pathlib import Path
import tkinter as tk
from types import SimpleNamespace
from unittest.mock import patch
from core import list_directory, locate, read_preview, MAX_PREVIEW_BYTES
from app import App

class PrototypeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT'])
        self.base = Path(self.tmp.name)
        self.left = self.base / '左侧 空格'; self.left.mkdir()
        self.right = self.base / '右侧'; self.right.mkdir()
        (self.left / '目录').mkdir()
        (self.left / 'Alpha.txt').write_text('alpha 中文', encoding='utf-8')
        (self.left / '阿尔法.txt').write_text('第二个', encoding='utf-8')

    def tearDown(self):
        self.tmp.cleanup()

    def test_listing_matching_and_empty(self):
        path, entries = list_directory(self.left)
        self.assertEqual(path, self.left.resolve())
        self.assertEqual(entries[0].name, '目录')
        self.assertEqual([entries[i].name for i in locate(entries, 'ALP')], ['Alpha.txt'])
        self.assertEqual([entries[i].name for i in locate(entries, '阿尔')], ['阿尔法.txt'])
        self.assertEqual(locate(entries, '无结果'), [])
        self.assertEqual(list_directory(self.right)[1], [])
        with self.assertRaises(OSError): list_directory(self.base / 'missing')

    def test_read_only_and_rejections(self):
        file = self.left / 'Alpha.txt'; before = file.read_bytes()
        self.assertEqual(read_preview(file)[0], 'alpha 中文')
        self.assertEqual(file.read_bytes(), before)
        binary = self.left / 'binary'; binary.write_bytes(b'\x00\x01')
        with self.assertRaises(ValueError): read_preview(binary)
        large = self.left / 'large'; large.write_bytes(b'x' * (MAX_PREVIEW_BYTES + 1))
        with self.assertRaises(ValueError): read_preview(large)
        invalid = self.left / 'invalid'; invalid.write_bytes(b'\xff')
        with self.assertRaises(ValueError): read_preview(invalid)

    def test_hidden_window_state_and_multiple_tabs(self):
        root = tk.Tk(); root.withdraw()
        try:
            app = App(root, self.left, self.right); root.update_idletasks()
            self.assertEqual(Path(app.left.path.get()), self.left.resolve())
            self.assertEqual(Path(app.right.path.get()), self.right.resolve())
            app.left.query.set('alpha'); self.assertEqual(len(app.left.matches), 1)
            app.left.query.set('无结果'); self.assertEqual(len(app.left.matches), 0)
            app.left.query.set(''); self.assertEqual(app.left.count.cget('text'), '')
            app.left.navigate(self.left / '目录')
            self.assertEqual(Path(app.right.path.get()), self.right.resolve())
            app.left.path.set(str(self.base / 'missing'))
            self.assertFalse(app.left.navigate(app.left.path.get()))
            self.assertEqual(Path(app.left.path.get()), (self.left / '目录').resolve())
            app.left.path.set(str(self.base / 'missing'))
            app.left.up()
            self.assertEqual(Path(app.left.path.get()), self.left.resolve())
            app.open_file(self.left / 'Alpha.txt'); app.open_file(self.left / '阿尔法.txt')
            self.assertEqual(len(app.notebook.tabs()), 2)
            app.open_file(self.left / 'Alpha.txt'); self.assertEqual(len(app.notebook.tabs()), 2)
            app.show_panels()
        finally:
            root.destroy()

    def test_location_and_focus_safety(self):
        (self.left / 'alphabet.txt').write_text('third', encoding='utf-8')
        root = tk.Tk(); root.withdraw()
        try:
            app = App(root, self.left, self.right)
            pane = app.left
            # Key handler accepts printable characters, but never turns Ctrl shortcuts into text.
            self.assertEqual(pane.on_list_key(SimpleNamespace(keysym='a', char='a', state=0)), 'break')
            self.assertEqual(pane.query.get(), 'a')
            pane.on_list_key(SimpleNamespace(keysym='c', char='c', state=4))
            self.assertEqual(pane.query.get(), 'a')
            pane.query.set('alpha')
            self.assertEqual(len(pane.matches), 2)
            first = pane.selected().name
            pane.move_match(1)
            self.assertNotEqual(first, pane.selected().name)
            pane.move_match(1)
            self.assertEqual(first, pane.selected().name)
            pane.query.set('没有匹配')
            self.assertIsNone(pane.selected())
            pane.open_selected()
            self.assertEqual(len(app.notebook.tabs()), 0)
            pane.clear_search()
            self.assertEqual(pane.query.get(), '')

            # The per-pane input widgets must participate in active-pane tracking.
            app.set_active(app.left)
            self.assertTrue(app.right.search.bind('<FocusIn>'))
            self.assertTrue(app.right.path_entry.bind('<FocusIn>'))
            app.right.activate()
            self.assertIs(app.active, app.right)
            with patch.object(app.panels, 'winfo_ismapped', return_value=True):
                self.assertEqual(app.switch_pane(SimpleNamespace(widget=app.right.list)), 'break')
            self.assertIs(app.active, app.left)
        finally:
            root.destroy()

    def test_navigation_open_and_error_keep_other_state(self):
        root = tk.Tk(); root.withdraw()
        try:
            app = App(root, self.left, self.right)
            pane = app.left
            dir_index = next(i for i, entry in enumerate(pane.entries) if entry.name == '目录')
            pane.list.selection_set(dir_index)
            pane.open_selected()
            self.assertEqual(pane.current_path, (self.left / '目录').resolve())
            self.assertEqual(app.right.current_path, self.right.resolve())
            pane.up()
            missing = self.left / 'missing.txt'
            app.open_file(missing)
            self.assertIn('无法阅读', app.status.get())
            self.assertEqual(len(app.notebook.tabs()), 0)
            app.open_file(self.left / 'Alpha.txt')
            app.open_file(self.left / '阿尔法.txt')
            self.assertEqual(len(app.notebook.tabs()), 2)
            self.assertEqual(pane.current_path, self.left.resolve())
            self.assertEqual(app.right.current_path, self.right.resolve())
        finally:
            root.destroy()

    def test_startup_errors_are_visible_per_pane_and_recoverable(self):
        missing_left, missing_right = self.base / 'missing-left', self.base / 'missing-right'
        root = tk.Tk(); root.withdraw()
        try:
            app = App(root, missing_left, self.right)
            self.assertIn('左侧无法打开目录', app.left.error_text.get())
            self.assertIn('左侧无法打开目录', app.status.get())
            self.assertEqual(app.right.error_text.get(), '')
            self.assertIsNone(app.left.current_path)
            self.assertTrue(app.left.navigate(self.left))
            self.assertEqual(app.left.error_text.get(), '')
            self.assertEqual(app.left.current_path, self.left.resolve())
        finally:
            root.destroy()
        root = tk.Tk(); root.withdraw()
        try:
            app = App(root, missing_left, missing_right)
            self.assertIn('左侧无法打开目录', app.left.error_text.get())
            self.assertIn('右侧无法打开目录', app.right.error_text.get())
            self.assertIn('左侧无法打开目录', app.status.get())
            self.assertIn('右侧无法打开目录', app.status.get())
            self.assertTrue(app.right.navigate(self.right))
            self.assertEqual(app.right.error_text.get(), '')
            self.assertIn('左侧无法打开目录', app.left.error_text.get())
        finally:
            root.destroy()

    def test_simulated_permission_and_network_failures_preserve_panes(self):
        root = tk.Tk(); root.withdraw()
        try:
            app = App(root, self.left, self.right)
            left_names = [entry.name for entry in app.left.entries]
            left_rows = app.left.list.get(0, 'end')
            right_names = [entry.name for entry in app.right.entries]
            app.left.query.set('Alpha')
            selected = app.left.selected().name
            for failure in (PermissionError('模拟权限拒绝'), OSError('模拟网络断开')):
                with self.subTest(failure=type(failure).__name__):
                    app.left.path.set(str(self.base / '不可用'))
                    with patch('app.list_directory', side_effect=failure):
                        self.assertFalse(app.left.navigate(app.left.path.get()))
                    self.assertEqual(app.left.current_path, self.left.resolve())
                    self.assertEqual(Path(app.left.path.get()), self.left.resolve())
                    self.assertEqual([entry.name for entry in app.left.entries], left_names)
                    self.assertEqual(app.left.list.get(0, 'end'), left_rows)
                    self.assertEqual(app.left.selected().name, selected)
                    self.assertIn(str(failure), app.left.error_text.get())
                    self.assertIn(str(failure), app.status.get())
                    self.assertEqual(app.right.current_path, self.right.resolve())
                    self.assertEqual([entry.name for entry in app.right.entries], right_names)
                    self.assertEqual(app.right.error_text.get(), '')
                    self.assertTrue(app.left.navigate(self.left))
                    self.assertEqual(app.left.error_text.get(), '')
                    self.assertEqual(app.left.current_path, self.left.resolve())
                    app.left.query.set('Alpha')
        finally:
            root.destroy()

if __name__ == '__main__': unittest.main(verbosity=2)
