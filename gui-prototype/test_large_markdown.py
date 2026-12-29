import gc
import os
from pathlib import Path
import tempfile
import time
import tkinter as tk
import unittest

from core import read_preview
from large_markdown import fast_tables, MARKDOWN_BYTES, PAGE_ROWS
from markdown_preview import render_markdown


class LargeMarkdown(unittest.TestCase):
    def setUp(self):
        self.addCleanup(gc.collect)

    def test_fast_path(self):
        with tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT']) as directory:
            path = Path(directory) / 'table.md'
            path.write_text('# Title\n| id | text |\n|---|---|\n' +
                            ''.join(f'| {i} | abcdefghijklmnop\\|value |\n' for i in range(100000)) +
                            '\nEnd', encoding='utf8')
            with self.assertRaises(ValueError): read_preview(path)
            root = tk.Tk()
            root.withdraw()
            self.addCleanup(root.destroy)
            text = tk.Text(root)
            start = time.perf_counter()
            source, _ = read_preview(path, limit=MARKDOWN_BYTES)
            blocks = fast_tables(source, lambda: False)
            render_markdown(text, blocks)
            root.update()
            elapsed = time.perf_counter() - start
            frame, = text._rich_windows
            self.assertEqual(frame._table_page_count, 100000 // PAGE_ROWS)
            self.assertIn('End', text.get('1.0', 'end'))
            start = time.perf_counter()
            frame._show_table_page(99999)
            root.update()
            print(f'100k rows: initial {elapsed:.3f}s, last page {time.perf_counter()-start:.3f}s')
            grid = next(c for parent in frame.winfo_children() for c in parent.winfo_children()
                        if c.winfo_class() == 'Treeview')
            self.assertEqual(len(grid.get_children()), PAGE_ROWS)
            self.assertEqual(grid.set('99999', '1'), 'abcdefghijklmnop|value')

    def test_skip_code_and_small_tables(self):
        table = 'a|b\n---|---\n' + '1|2\n' * 500
        self.assertIsNone(fast_tables('```\n' + table + '```', lambda: False))
        self.assertIsNone(fast_tables(table[:90], lambda: False))
        self.assertFalse(fast_tables(table, lambda: True))

    def test_many_small_tables_one_live_grid(self):
        from test_interactive_html_app_qa import pump
        root = tk.Tk()
        self.addCleanup(root.destroy)
        text = tk.Text(root)
        text.pack(fill='both', expand=True)
        root.geometry('620x650')
        root.update()
        source = ''.join(f'# Sample {n}\n|name|value|\n|---|---|\n' +
                         f'|{n}|example|\n'*20 + '\n' for n in range(2000))
        blocks = fast_tables(source, lambda: False)
        self.assertEqual(len(blocks), 1)
        render_markdown(text, blocks, incremental=True)
        frame, = text._rich_windows
        grid = next(c for parent in frame.winfo_children() for c in parent.winfo_children()
                    if c.winfo_class() == 'Treeview')
        frame._show_table(15)
        frame._show_table(1999)
        pump(root, lambda: len(grid.get_children()) == 20)
        self.assertEqual(grid.set('0', '0'), '1999')
        self.assertGreaterEqual(grid.bbox('0')[3], 30)
        old = frame.winfo_width()
        root.geometry('1000x650')
        pump(root, lambda: frame.winfo_width() > old + 100)
        frame._show_table(0)
        text.delete('1.0', 'end')
        root.update()
        self.assertFalse(frame.winfo_exists())

    def test_wide_and_long_formula(self):
        from test_interactive_html_app_qa import pump
        root = tk.Tk()
        self.addCleanup(root.destroy)
        text = tk.Text(root)
        text.pack()
        source = '|'.join(f'H{i}' for i in range(80)) + '\n' + '|'.join(['---']*80) + '\n'
        source += '|'.join(['x'*70000] + [str(i) for i in range(1,80)])
        render_markdown(text, fast_tables(source, lambda: False), incremental=True)
        frame, = text._rich_windows
        grid = next(c for parent in frame.winfo_children() for c in parent.winfo_children()
                    if c.winfo_class() == 'Treeview')
        pump(root, lambda: len(grid.get_children()) == 1)
        self.assertLessEqual(len(grid.set('0', '0')), 128)
        self.assertGreaterEqual(grid.column(0, 'width'), 145)
        self.assertTrue(any(child.winfo_class()=='Text' and 4000 <= len(child.get('1.0','end-1c')) <= 4096
                            for parent in frame.winfo_children() for child in parent.winfo_children()))
