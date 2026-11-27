"""Regression tests for Markdown table fidelity and nested rich blocks."""
import json
import unittest
import tkinter as tk
from unittest.mock import patch
from PIL import Image
from markdown_preview import markdown_segments, prepare_markdown, render_markdown, text_while_loading


class MarkdownTableDetailTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk(); self.root.withdraw()
        self.widget = tk.Text(self.root)

    def tearDown(self):
        self.root.update_idletasks(); self.root.destroy()

    def test_table_alignment_rich_cells_and_escaped_pipe(self):
        source = '| 左 | 中 | 右 |\n| :--- | :---: | ---: |\n| **粗体** | `code` | [链接](https://example.org) |\n| a\\|b |  | ~~删除~~ |\n'
        blocks = prepare_markdown(source)
        table = next(b for b in blocks if isinstance(b, dict) and b['kind'] == 'table')
        self.assertEqual(table['alignments'], ['left','center','right'])
        self.assertEqual(table['rows'][2], ['a|b', '', '删除'])
        self.assertIn(['粗体', ['strong']], table['cells'][1][0])
        self.assertIn(['code', ['code']], table['cells'][1][1])
        self.assertIn(['链接', ['link', 'href@https://example.org']], table['cells'][1][2])
        render_markdown(self.widget, blocks); self.root.update_idletasks()
        def descendants(widget):
            for child in widget.winfo_children():
                yield child
                yield from descendants(child)
        cells = [x for x in descendants(self.widget) if isinstance(x, tk.Text)]
        self.assertTrue(any(x.tag_ranges('strong') for x in cells))
        self.assertTrue(any(x.tag_ranges('code') for x in cells))
        self.assertTrue(any(x.tag_ranges('link') for x in cells))
        self.assertTrue(any(x.tag_ranges('strike') for x in cells))
        self.assertTrue(any(isinstance(x, tk.Label) and x.cget('justify') == 'right' for x in descendants(self.widget)))
        self.assertTrue(self.widget.window_names())

    def test_oversized_table_retains_original_source(self):
        source = '| a | b | c |\n|---|---|---|\n' + '| 一 | 二 | 三 |\n' * 140
        # Use a small artificial safety cap to exercise fallback without
        # allocating a production-sized pathological table.
        with patch('markdown_math_table.MAX_TABLE_CELLS', 400):
            segments = markdown_segments(source)
            loading = text_while_loading(source)
        displayed = ''.join(text for text, _ in segments)
        self.assertIn('表格无法渲染', displayed)
        self.assertIn(source, displayed)
        self.assertIn(source, ''.join(text for text, _ in loading))

    def test_wide_table_horizontal_scroll(self):
        source = '| ' + ('长内容' * 30) + ' | ' + ('长内容' * 30) + ' | ' + ('长内容' * 30) + ' |\n| --- | --- | --- |\n| 甲 | 乙 | 丙 |'
        render_markdown(self.widget, prepare_markdown(source)); self.root.update_idletasks()
        outer = self.widget._rich_windows[0]
        canvas = next(child for child in outer.winfo_children() if isinstance(child, tk.Canvas))
        extent = tuple(map(float, canvas.cget('scrollregion').split()))
        self.assertGreater(extent[2], float(canvas.cget('width')))
        canvas.xview_moveto(1.0); self.root.update_idletasks()
        self.assertGreater(canvas.xview()[0], 0)

    def test_rich_blocks_inside_quote_remain_rich(self):
        with patch('markdown_preview._load_local_image', return_value=Image.new('RGBA', (2, 2))):
            blocks = prepare_markdown('> ![图](a.png)\n>\n> | 一 | 二 |\n> | --- | --- |\n> | 1 | 2 |')
        self.assertTrue(any(isinstance(b, dict) and b['kind'] == 'image' for b in blocks))
        self.assertTrue(any(isinstance(b, dict) and b['kind'] == 'table' for b in blocks))

    def test_normal_strikethrough_is_tagged(self):
        blocks = prepare_markdown('正文 ~~删除~~ 结束')
        render_markdown(self.widget, blocks)
        self.assertEqual(self.widget.get(*self.widget.tag_ranges('strike')), '删除')


if __name__ == '__main__': unittest.main(verbosity=2)
