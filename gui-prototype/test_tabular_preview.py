import os
from pathlib import Path
import tempfile
import time
import tkinter as tk
import unittest

from tabular_preview import TabularPreview, build_index, filter_rows, read_window, TabularError, VISIBLE_ROWS
from app import App
from core import list_directory


class Service:
    def list_directory(self, path): return list_directory(path)
    def close(self): pass


def pump(root, predicate, timeout=15):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        root.update()
        if predicate(): return
        time.sleep(.01)
    raise AssertionError('异步表格没有完成')


class TabularPreviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT'])
        self.base = Path(self.tmp.name)

    def tearDown(self): self.tmp.cleanup()

    def test_large_gbk_index_and_filter(self):
        path = self.base / '大 表.tab'
        with path.open('wb') as out:
            out.write('ID\t名字\t说明\n'.encode('gbk'))
            for i in range(200000):
                out.write(f'{i}\t角色{i}\t合成数据\n'.encode('gbk'))
        self.assertGreater(path.stat().st_size, 2 * 1024 * 1024)
        columns, offsets, signature = build_index(path)
        self.assertEqual(columns, ['ID', '名字', '说明']); self.assertEqual(len(offsets), 200000)
        matched = filter_rows(path, offsets, '角色199999', signature)
        self.assertEqual(list(matched), [199999])
        rows, clipped = read_window(path, offsets, matched, 0, 80, signature)
        self.assertEqual(rows[0], ['199999', '角色199999', '合成数据']); self.assertFalse(clipped)
        self.assertIsNone(build_index(path, lambda: True))

    def test_window_scroll_filter_and_destroy(self):
        path = self.base / '表格.tab'
        path.write_bytes(('\t'.join(['ID'] + [f'字段{i}' for i in range(40)]) + '\n' +
            ''.join('\t'.join([str(i)] + [f'值{i}-{j}' for j in range(40)]) + '\n' for i in range(200))).encode('gbk'))
        root = tk.Tk(); root.withdraw(); view = TabularPreview(root, path); view.pack()
        try:
            pump(root, lambda: len(view.first.get_children()) == VISIBLE_ROWS)
            self.assertEqual(view.first.heading('id')['text'], 'ID')
            view.scroll_rows('moveto', '0.5'); view.scroll_columns('moveto', '0.5')
            pump(root, lambda: view.row_start > 0 and view.col_start > 1 and '正在' not in view.status.get())
            self.assertEqual(view.first.heading('id')['text'], 'ID')
            view.query.set('值199-39')
            pump(root, lambda: view.filtered is not None and len(view.filtered) == 1 and '正在' not in view.status.get())
            self.assertEqual(view.first.item(view.first.get_children()[0])['values'][0], 199)
            view.clear_filter(); pump(root, lambda: view.filtered is None and '正在' not in view.status.get())
        finally:
            view.destroy(); root.update_idletasks(); root.destroy()

    def test_bad_gbk_and_modified_file_are_visible_errors(self):
        bad = self.base / 'bad.tab'; bad.write_bytes(b'ID\tname\n1\t\xff\n')
        with self.assertRaisesRegex(TabularError, 'GBK'): build_index(bad)
        path = self.base / 'changed.tab'; path.write_bytes(b'ID\tname\n1\told\n')
        _, offsets, signature = build_index(path)
        path.write_bytes(b'ID\tname\n2\tnew content\n')
        with self.assertRaisesRegex(TabularError, '变化'): read_window(path, offsets, None, 0, 10, signature)

    def test_literal_quotes_trailing_empty_crlf_and_irregular_rows(self):
        path = self.base / '不规则.tab'
        path.write_bytes('编号\t名称\t末列\r\n1\t"原样"\t\r\n2\t短\r\n3\t长\t末\t额外\r\n'.encode('gbk'))
        columns, offsets, signature = build_index(path)
        self.assertEqual(columns, ['编号', '名称', '末列', '未命名列 4'])
        rows, _ = read_window(path, offsets, None, 0, 20, signature)
        self.assertEqual(rows, [['1', '"原样"', ''], ['2', '短'], ['3', '长', '末', '额外']])
        indices = filter_rows(path, offsets, '"原样"', signature)
        rows, _ = read_window(path, offsets, indices, 0, 10, signature)
        self.assertEqual(rows[0][0], '1'); self.assertEqual(rows[0][1], '"原样"')

    def test_long_cell_has_visible_truncation_notice(self):
        path = self.base / '长单元格.tab'
        path.write_bytes(('ID\t内容\n1\t' + '字' * 5000 + '\n').encode('gbk'))
        root = tk.Tk(); root.withdraw(); view = TabularPreview(root, path); view.pack()
        try:
            pump(root, lambda: '长单元格' in view.status.get())
            self.assertTrue(str(view.rest.item(view.rest.get_children()[0])['values'][0]).endswith('…'))
        finally:
            view.destroy(); root.update_idletasks(); root.destroy()

    def test_app_preview_reading_and_cancel_on_switch(self):
        left, right = self.base / '左', self.base / '右'; left.mkdir(); right.mkdir()
        path = left / '数据.tab'; path.write_bytes('ID\t姓名\n1\t叶子\n2\t测试\n'.encode('gbk'))
        (left / '其他.txt').write_text('other marker', encoding='utf-8')
        root = tk.Tk(); root.withdraw(); app = App(root, left, right, Service())
        try:
            pump(root, lambda: app.left.current_path == left and app.right.current_path == right)
            app.set_active(app.left); app.toggle_focus_mode()
            index = next(i for i, item in enumerate(app.left.entries) if item.path == path)
            app.left.list.selection_clear(0, 'end'); app.left.list.selection_set(index + 1); app.update_preview(app.left)
            pump(root, lambda: app._tabular_view is not None and len(app._tabular_view.first.get_children()) == 2)
            first_view = app._tabular_view
            app.open_file(path)
            self.assertTrue(first_view.closed)
            frame = app.tabs[str(path)]
            view = next(w for w in frame.winfo_children() if isinstance(w, TabularPreview))
            pump(root, lambda: len(view.first.get_children()) == 2)
            app.reading_back()
            pump(root, lambda: app._tabular_view is not None and len(app._tabular_view.first.get_children()) == 2)
            other = next(i for i, item in enumerate(app.left.entries) if item.name == '其他.txt')
            previous = app._tabular_view
            app.left.list.selection_clear(0, 'end'); app.left.list.selection_set(other + 1); app.update_preview(app.left)
            self.assertTrue(previous.closed)
            pump(root, lambda: 'other marker' in app.preview.get('1.0', 'end'))
            self.assertIsNone(app._tabular_view)
        finally:
            app.close()

    def test_narrow_viewport_reaches_last_column_and_keeps_id(self):
        # Withdrawn Tk windows report 1 px; simulate a real 304 px data pane
        # (two 150 px columns) while exercising actual Treeview/scrollbar state.
        for count in (8, 24, 30):
            with self.subTest(columns=count):
                path = self.base / f'宽表{count}.tab'
                headers = ['ID'] + [f'字段{i}' for i in range(1, count)]
                values = ['固定编号'] + [f'值{i}' for i in range(1, count)]
                path.write_bytes(('\t'.join(headers) + '\n' + '\t'.join(values) + '\n').encode('gbk'))
                root = tk.Tk(); root.withdraw(); view = TabularPreview(root, path); view.pack()
                try:
                    view.rest.winfo_width = lambda: 304
                    pump(root, lambda: not view.indexing and len(view.first.get_children()) == 1)
                    self.assertLess(view.hscroll.get()[1], 1.0, '窄窗口必须允许横向滚动')
                    view.scroll_columns('moveto', '1.0')
                    pump(root, lambda: '正在' not in view.status.get())
                    self.assertEqual(view.first.heading('id')['text'], 'ID')
                    self.assertEqual(view.first.item(view.first.get_children()[0])['values'][0], '固定编号')
                    self.assertAlmostEqual(view.hscroll.get()[1], 1.0)
                    last_key = view.rest['columns'][-1]
                    self.assertEqual(view.rest.heading(last_key)['text'], headers[-1])
                    self.assertEqual(view.rest.item(view.rest.get_children()[0])['values'][-1], values[-1])
                    before = view.col_start
                    view.scroll_columns('scroll', '-1', 'pages')
                    self.assertEqual(view.col_start, before - 2)
                finally:
                    view.destroy(); root.update_idletasks(); root.destroy()

    def test_frozen_id_and_data_selection_are_synchronized(self):
        path = self.base / '选择.tab'; path.write_bytes('ID\t名称\n1\t甲\n2\t乙\n'.encode('gbk'))
        root = tk.Tk(); root.withdraw(); view = TabularPreview(root, path); view.pack()
        try:
            pump(root, lambda: not view.indexing and len(view.first.get_children()) == 2)
            left, right = view.first.get_children(), view.rest.get_children()
            view.first.selection_set(left[1]); pump(root, lambda: view.rest.selection() == (right[1],))
            view.rest.selection_set(right[0]); pump(root, lambda: view.first.selection() == (left[0],))
        finally:
            view.destroy(); root.update_idletasks(); root.destroy()


if __name__ == '__main__': unittest.main(verbosity=2)
