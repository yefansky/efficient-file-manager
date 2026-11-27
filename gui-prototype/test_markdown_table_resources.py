"""Independent regressions for table rich resources and their safety budgets."""
import io
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import tkinter as tk
from PIL import Image
from markdown_preview import prepare_markdown, render_markdown, MAX_RICH_ITEMS
from markdown_math_table import _open_link
from themes import THEMES


def png():
    output = io.BytesIO(); Image.new('RGB', (3, 3), 'white').save(output, 'PNG')
    return output.getvalue()


def table(blocks):
    return next(block for block in blocks if isinstance(block, dict) and block.get('kind') == 'table')


class TableResources(unittest.TestCase):
    def test_formula_order_and_relative_image_with_chinese_path(self):
        with tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT']) as directory:
            base = Path(directory); folder = base / '图片 目录'; folder.mkdir()
            Image.new('RGB', (10, 10), 'red').save(folder / '示例.png')
            source = '前 $x$\n\n| 图片 | 公式 |\n| --- | --- |\n| ![测试](图片%20目录/示例.png) | $y$ |\n\n后 $z$'
            with patch('markdown_math_table.render_formulas_png', side_effect=lambda items, **kw: [(png(), None) for _ in items]) as render:
                blocks = prepare_markdown(source, document_path=base / '正文.md')
            self.assertEqual(render.call_args.args[0], [('x', False), ('y', False), ('z', False)])
            cells = table(blocks)['cells'][1]
            self.assertEqual(cells[0][0]['role'], 'graphic')
            self.assertEqual(cells[1][0]['role'], 'formula')
            self.assertEqual([b['role'] for b in blocks if isinstance(b, dict) and b.get('role')], ['formula', 'formula'])

    def test_remote_and_missing_images_are_not_loaded_and_errors_visible(self):
        source = '| 网络 | 缺失 |\n| --- | --- |\n| ![远程](https://example.com/a.png) | ![缺失](absent.png) |'
        with tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT']) as directory:
            with patch('urllib.request.urlopen', side_effect=AssertionError('不应访问网络')) as network:
                blocks = prepare_markdown(source, document_path=Path(directory) / '文.md')
            self.assertFalse(network.called)
            cells = table(blocks)['cells'][1]
            self.assertIn('无法渲染', cells[0][0][0]); self.assertIn('无法渲染', cells[1][0][0])

    def test_table_and_body_share_resource_budget(self):
        source = '\n\n'.join('![图](same.png)' for _ in range(MAX_RICH_ITEMS - 1))
        source += '\n\n| 一 | 二 |\n| --- | --- |\n| ![图](same.png) | ![图](same.png) |'
        with patch('markdown_preview._load_local_image', return_value=Image.new('RGB', (2, 2))) as loader:
            blocks = prepare_markdown(source, document_path=Path('G:/test/文.md'))
        self.assertEqual(loader.call_count, MAX_RICH_ITEMS)
        cells = table(blocks)['cells'][1]
        self.assertEqual(cells[0][0]['kind'], 'image')
        self.assertIn('超过', cells[1][0][0])

    def test_link_security_requires_explicit_activation(self):
        root = tk.Tk(); root.withdraw(); widget = tk.Text(root)
        try:
            source = '| 链接 |\n| --- |\n| [网页](https://example.org/a) |'
            with patch('webbrowser.open') as browser:
                render_markdown(widget, prepare_markdown(source, document_path=Path('G:/test/doc.md')))
                root.update_idletasks()
                browser.assert_not_called()
                _open_link('https://example.org/a', Path('G:/test/doc.md'), root)
                browser.assert_called_once_with('https://example.org/a')
            with patch('webbrowser.open') as browser, patch('tkinter.messagebox.showwarning') as warning:
                for bad in ('javascript:alert(1)', 'file:///C:/Windows/a.txt', '//server/share/a.txt'):
                    _open_link(bad, Path('G:/test/doc.md'), root)
                browser.assert_not_called()
                self.assertEqual(warning.call_count, 3)
        finally:
            root.update_idletasks(); root.destroy()

    def test_multiple_links_keyboard_and_mouse_target_correctly(self):
        root = tk.Tk(); root.withdraw(); widget = tk.Text(root)
        def invoke(widget, binding):
            command = re.search(r'\[([^ ]+) ', binding).group(1)
            args = ['0'] * 19
            args[14], args[15] = str(widget), '2'
            widget.tk.call(command, *args)
        def walk(widget):
            for child in widget.winfo_children():
                yield child
                yield from walk(child)
        try:
            source = '| 链接 | 文本 |\n| --- | --- |\n| [甲](https://a.test) 和 [乙](https://b.test) | **粗体** |'
            with patch('markdown_math_table._open_link') as opened:
                render_markdown(widget, prepare_markdown(source), incremental=False)
                root.update_idletasks()
                cells = [child for child in walk(widget) if isinstance(child, tk.Text)]
                links = next(child for child in cells if child.tag_ranges('link_target_1'))
                bold = next(child for child in cells if child.tag_ranges('strong') and not child.tag_ranges('link'))
                self.assertFalse(bold.bind('<Return>'))
                opened.assert_not_called()
                invoke(links, links.bind('<FocusIn>'))
                invoke(links, links.bind('<Right>'))
                invoke(links, links.bind('<Return>'))
                self.assertEqual(opened.call_args.args[0], 'https://b.test')
                invoke(links, links.tk.call(links._w, 'tag', 'bind', 'link_target_0', '<ButtonPress-1>'))
                invoke(links, links.tk.call(links._w, 'tag', 'bind', 'link_target_0', '<ButtonRelease-1>'))
                self.assertEqual(opened.call_args.args[0], 'https://a.test')
        finally:
            root.update_idletasks(); root.destroy()

    def test_incremental_destroy_and_theme_rerender_cancel_callbacks(self):
        root = tk.Tk(); root.withdraw(); widget = tk.Text(root)
        errors = []
        root.report_callback_exception = lambda *args: errors.append(args)
        source = '| A | B |\n| --- | --- |\n' + ''.join(f'| {i} | **text** |\n' for i in range(50))
        blocks = prepare_markdown(source)
        try:
            render_markdown(widget, blocks, palette=THEMES['石墨'], incremental=True)
            old = widget._rich_windows[0]
            widget.delete('1.0', 'end')
            render_markdown(widget, blocks, palette=THEMES['纸白'], incremental=True)
            self.assertFalse(old.winfo_exists())
            widget.destroy()
            for _ in range(5): root.update()
            self.assertEqual(errors, [])
        finally:
            root.update_idletasks(); root.destroy()

    def test_anchor_navigation_and_images_remain_visible_across_themes(self):
        root = tk.Tk(); root.withdraw(); widget = tk.Text(root)
        try:
            source = '# 目标标题\n\n| 公式 |\n| --- |\n| $x$ |'
            with patch('markdown_math_table.render_formulas_png', return_value=[(png(), None)]):
                blocks = prepare_markdown(source)
            for palette in THEMES.values():
                widget.delete('1.0', 'end')
                render_markdown(widget, blocks, palette=palette)
                root.update_idletasks()
                self.assertTrue(widget._rich_windows)
                self.assertTrue(widget.tag_ranges('h1'))
                def descendants(parent):
                    for child in parent.winfo_children():
                        yield child
                        yield from descendants(child)
                self.assertTrue(any(getattr(child, '_rich_images', []) for child in descendants(widget)))
                with patch.object(widget, 'see', wraps=widget.see) as see:
                    _open_link('#目标标题', None, root, widget)
                see.assert_called_once()
        finally:
            root.update_idletasks(); root.destroy()


if __name__ == '__main__': unittest.main(verbosity=2)
