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
