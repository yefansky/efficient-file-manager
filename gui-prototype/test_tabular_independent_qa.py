"""Independent .tab alignment, lifecycle, and late-index checks with synthetic data."""
import os
import tempfile
import threading
import time
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

from app import App
from core import list_directory
from tabular_preview import TabularPreview


class Service:
    def list_directory(self, path): return list_directory(path)
    def close(self): pass


def pump(root, predicate, timeout=12):
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        root.update()
        if predicate(): return
        time.sleep(.01)
    raise AssertionError('table state did not converge')


class TabularQA(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT'])
        self.base = Path(self.tmp.name); self.left = self.base / '左'; self.right = self.base / '右'
        self.left.mkdir(); self.right.mkdir()
        self.file = self.left / '合成.tab'
        with self.file.open('wb') as stream:
            stream.write(('编号\t' + '\t'.join(f'字段{j}' for j in range(45)) + '\r\n').encode('gbk'))
            for i in range(500):
                stream.write((str(i) + '\t' + '\t'.join(f'第{i}行列{j}' for j in range(45)) + '\r\n').encode('gbk'))
        self.plain = self.left / '其他.txt'; self.plain.write_text('LATEST_QA', encoding='utf-8')
        self.root = tk.Tk(); self.root.withdraw(); self.app = App(self.root, self.left, self.right, Service())
        pump(self.root, lambda: self.app.left.current_path == self.left and self.app.right.current_path == self.right)

    def tearDown(self):
        self.app.close(); self.tmp.cleanup()

    def select(self, path):
        pane = self.app.left
        row = next(i for i, entry in enumerate(pane.entries) if entry.path == path)
        pane.list.selection_clear(0, 'end'); pane.list.selection_set(row + 1)
        self.app.update_preview(pane)

    def loaded(self, view):
        return bool(view.first.get_children()) and '正在' not in view.status.get()

    def assert_aligned(self, view):
        first, rest = view.first.get_children(), view.rest.get_children()
        self.assertEqual(len(first), len(rest))
        for a, b in zip(first, rest):
            row = int(view.first.item(a)['values'][0])
            values = view.rest.item(b)['values']
            if values: self.assertEqual(str(values[0]), f'第{row}行列{view.col_start - 1}')

    def test_preview_scroll_filter_preserves_id_and_aligned_columns(self):
        self.app.set_active(self.app.left); self.app.toggle_focus_mode(); self.select(self.file)
        pump(self.root, lambda: self.app._tabular_view is not None and self.loaded(self.app._tabular_view))
        view = self.app._tabular_view
        self.assertEqual(view.first.heading('id')['text'], '编号')
        self.assert_aligned(view)
        view.scroll_rows('moveto', .6); view.scroll_columns('moveto', .5)
        pump(self.root, lambda: view.row_start > 0 and view.col_start > 1 and self.loaded(view))
        self.assertEqual(view.first.heading('id')['text'], '编号')
        self.assertEqual(view.rest.heading('c0')['text'], f'字段{view.col_start - 1}')
        self.assert_aligned(view)
        view.query.set('第432行列44')
        pump(self.root, lambda: view.filtered is not None and len(view.filtered) == 1 and self.loaded(view))
        self.assertEqual(int(view.first.item(view.first.get_children()[0])['values'][0]), 432)
        self.assert_aligned(view)
        self.assertTrue(view.first.bind('<Tab>')); self.assertTrue(view.first.bind('<Shift-Tab>'))

    def test_stale_index_cannot_replace_new_preview(self):
        import tabular_preview
        started, release, cancelled = threading.Event(), threading.Event(), threading.Event()
        original = tabular_preview.build_index
        def slow(path, stop=lambda: False, on_first_page=None):
            started.set(); release.wait(3)
            if stop(): cancelled.set()
            return original(path, stop, on_first_page)
        try:
            with patch('tabular_preview.build_index', side_effect=slow):
                self.app.set_active(self.app.left); self.app.toggle_focus_mode(); self.select(self.file)
                pump(self.root, started.is_set); old = self.app._tabular_view
                self.select(self.plain); pump(self.root, lambda: 'LATEST_QA' in self.app.preview.get('1.0', 'end'))
                self.assertTrue(old.closed); release.set(); pump(self.root, cancelled.is_set)
                self.assertIsNone(self.app._tabular_view)
                self.assertIn('LATEST_QA', self.app.preview.get('1.0', 'end'))
        finally: release.set()

    def test_reading_return_preserves_single_view_and_closes_index(self):
        self.app.set_active(self.app.left); self.app.toggle_focus_mode(); self.app.open_file(self.file)
        frame = self.app.tabs[str(self.file)]
        view = next(child for child in frame.winfo_children() if isinstance(child, TabularPreview))
        pump(self.root, lambda: self.loaded(view))
        self.assertTrue(view.first.bind('<BackSpace>')); self.assertTrue(view.first.bind('<Escape>'))
        self.assert_aligned(view)
        self.app.close_current_tab()
        self.assertTrue(view.closed); self.assertTrue(self.app.focus_mode)
        self.assertEqual(self.app.panels.winfo_manager(), 'pack')

    def test_eight_columns_can_scroll_to_last_column(self):
        small = self.left / '八列.tab'
        small.write_bytes(('ID\t' + '\t'.join(f'字段{j}' for j in range(7)) + '\n1\t' +
                          '\t'.join(f'值{j}' for j in range(7)) + '\n').encode('gbk'))
        view = TabularPreview(self.root, small); view.pack()
        try:
            pump(self.root, lambda: self.loaded(view))
            before_column, before_x = view.col_start, view.rest.xview()[0]
            view.scroll_columns('moveto', 1.0)
            pump(self.root, lambda: self.loaded(view))
            self.assertTrue(view.col_start > before_column or view.rest.xview()[0] > before_x,
                            '八列横向内容无法向右移动，窄窗口会看不到末列')
        finally: view.destroy()

    def test_twenty_four_columns_can_scroll_to_last_column(self):
        path = self.left / '二十四列.tab'
        path.write_bytes(('ID\t' + '\t'.join(f'字段{j}' for j in range(23)) + '\n1\t' +
                          '\t'.join(f'值{j}' for j in range(23)) + '\n').encode('gbk'))
        view = TabularPreview(self.root, path); view.pack()
        try:
            pump(self.root, lambda: self.loaded(view))
            before_column, before_x = view.col_start, view.rest.xview()[0]
            view.scroll_columns('moveto', 1.0)
            pump(self.root, lambda: self.loaded(view))
            self.assertTrue(view.col_start > before_column or view.rest.xview()[0] > before_x,
                            '24列横向内容无法向右移动，窄窗口会看不到末列')
            self.assertIn('字段22', [view.rest.heading(key)['text'] for key in view.rest['columns']])
        finally: view.destroy()

    def test_right_pane_preview_retains_left_directory(self):
        right_file = self.right / '右侧.tab'
        right_file.write_bytes('ID\t说明\nR1\t右侧数据\n'.encode('gbk'))
        self.app.right.navigate(self.right)
        pump(self.root, lambda: any(item.path == right_file for item in self.app.right.entries))
        self.app.set_active(self.app.right); self.app.toggle_focus_mode()
        pane = self.app.right
        index = next(i for i, item in enumerate(pane.entries) if item.path == right_file)
        pane.list.selection_clear(0, 'end'); pane.list.selection_set(index + 1); self.app.update_preview(pane)
        pump(self.root, lambda: self.app._tabular_view is not None and self.loaded(self.app._tabular_view))
        self.assertEqual(str(self.app._tabular_view.first.item(self.app._tabular_view.first.get_children()[0])['values'][0]), 'R1')
        self.assertEqual(self.app.left.current_path, self.left)
        self.assertIs(self.app.active, self.app.right)


if __name__ == '__main__': unittest.main(verbosity=2)
