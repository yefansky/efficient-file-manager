"""Rich Markdown regression: G-drive fixtures and hidden Tk, no foreground input."""
import os
import builtins
import threading
import time
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import tkinter as tk
from PIL import Image
from markdown_preview import prepare_markdown, render_markdown


class MarkdownRichTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT'])
        self.base = Path(self.tmp.name) / '中文 空格'
        self.base.mkdir()
        self.doc = self.base / '说明.md'
        self.doc.write_text('# 预览', encoding='utf-8')
        self.image = self.base / '本地 图片.png'
        Image.new('RGB', (24, 16), (240, 30, 10)).save(self.image)
        self.root = tk.Tk(); self.root.withdraw()
        self.text = tk.Text(self.root)

    def tearDown(self):
        if self.root is not None:
            self.root.destroy()
        self.tmp.cleanup()

    def rendered(self, source):
        blocks = prepare_markdown(source, document_path=self.doc)
        render_markdown(self.text, blocks)
        self.root.update_idletasks()
        return self.text.get('1.0', 'end')

    def test_relative_local_image_with_chinese_space(self):
        text = self.rendered('![本地图片](本地%20图片.png)')
        self.assertTrue(self.text.image_names(), '本地 PNG 应显示在控件内')
        self.assertNotIn('图片：本地图片，预览暂不显示', text)

    def test_parent_relative_local_image(self):
        image = self.base.parent / '邻近.png'
        Image.new('RGB', (16, 16), (20, 90, 160)).save(image)
        self.rendered('![邻近图片](../邻近.png)')
        self.assertTrue(self.text.image_names(), '相邻目录中的本机图片应可预览')

    def test_remote_image_does_not_network(self):
        with patch('socket.socket.connect', side_effect=AssertionError('不得自动访问网络')):
            text = self.rendered('![远程](https://example.com/large.png)')
        self.assertFalse(self.text.image_names())
        self.assertTrue('远程' in text or 'http' in text)

    def test_unc_image_is_not_read(self):
        original = Path.open
        original_open = builtins.open
        def guarded(path, *args, **kwargs):
            if str(path).startswith(('\\\\', '//')):
                raise AssertionError('不得自动读取 UNC 网络共享')
            return original(path, *args, **kwargs)
        def guarded_open(path, *args, **kwargs):
            if isinstance(path, (str, bytes, os.PathLike)) and str(path).startswith(('\\\\', '//')):
                raise AssertionError('不得自动读取 UNC 网络共享')
            return original_open(path, *args, **kwargs)
        with patch.object(Path, 'open', guarded), patch('builtins.open', guarded_open):
            text = self.rendered('![共享图片](//server/share/a.png)')
        self.assertFalse(self.text.image_names())
        self.assertIn('共享图片', text)

    def test_missing_or_invalid_local_image_gives_visible_feedback(self):
        bad = self.base / '坏.png'; bad.write_bytes(b'not a png')
        text = self.rendered('![缺失](缺失.png)\n\n![损坏](坏.png)')
        self.assertFalse(self.text.image_names())
        self.assertIn('缺失', text); self.assertIn('损坏', text)

    def test_tables_preserve_cell_content(self):
        text = self.rendered('| 名称 | 数量 |\n| --- | ---: |\n| 苹果 | 2 |\n| 梨 | 13 |')
        def descendants(widget):
            for child in widget.winfo_children():
                yield child
                yield from descendants(child)
        labels = [w.cget('text') for w in descendants(self.text) if isinstance(w, tk.Label)]
        for value in ('名称', '数量', '苹果', '2', '梨', '13'):
            self.assertIn(value, labels)
        self.assertTrue(self.text.window_names(), '表格应以可阅读的控件呈现')

    def test_equation_and_mermaid_render_or_explicit_failure(self):
        text = self.rendered('行内 $x^2$。\n\n$$\n\\frac{a}{b}\n$$\n\n```mermaid\nflowchart LR\n A[开始] --> B[完成]\n```')
        # Rendered diagrams/formulas are embedded objects; source text alone
        # is not a passing result for the supported basic input.
        objects = len(self.text.image_names()) + len(self.text.window_names())
        self.assertGreaterEqual(objects, 3, '行内公式、块公式和 Mermaid 应分别渲染为可见对象')
        self.assertNotIn('Mermaid无法渲染', text)
        self.assertNotIn('公式无法渲染', text)
        self.assertIn('行内', text)

    def test_invalid_math_and_mermaid_are_visible_and_safe(self):
        text = self.rendered('$$\n\\badcommand{\n$$\n\n```mermaid\nthis is not a graph\n```')
        self.assertTrue(any(s in text for s in ('错误', '无法', '不支持', '失败')), text)

    def test_switching_files_discards_late_markdown_result(self):
        import app as app_module
        from core import list_directory
        class Service:
            def list_directory(self, path): return list_directory(path)
            def close(self): pass
        slow = self.base / '慢.md'; slow.write_text('# 慢结果', encoding='utf-8')
        fast = self.base / '快.md'; fast.write_text('# 快结果', encoding='utf-8')
        right = self.base / '右侧'; right.mkdir()
        app = app_module.App(self.root, self.base, right, Service())
        release, entered = threading.Event(), threading.Event()
        actual_prepare = app_module.prepare_markdown
        def delayed(source, *args, **kwargs):
            if '慢结果' in source:
                entered.set(); release.wait(5)
            return actual_prepare(source, *args, **kwargs)
        def pump(predicate):
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                self.root.update()
                if predicate(): return
                time.sleep(.01)
            raise AssertionError('预览未完成')
        try:
            pump(lambda: app.left.current_path == self.base and app.right.current_path == right)
            app.set_active(app.left)
            app.toggle_focus_mode()
            def select(name):
                index = next(i for i, entry in enumerate(app.left.entries) if entry.name == name)
                app.left.list.selection_clear(0, 'end'); app.left.list.selection_set(index + 1)
                app.update_preview(app.left)
            with patch.object(app_module, 'prepare_markdown', side_effect=delayed):
                select(slow.name); pump(entered.is_set)
                select(fast.name); pump(lambda: '快结果' in app.preview.get('1.0', 'end'))
                release.set()
                deadline = time.monotonic() + .5
                while time.monotonic() < deadline:
                    self.root.update(); time.sleep(.01)
                self.assertIn('快结果', app.preview.get('1.0', 'end'))
                self.assertNotIn('慢结果', app.preview.get('1.0', 'end'))
        finally:
            release.set()
            app.close()
            # App owns and destroys the root here; setUp tearDown must not repeat.
            self.root = None


if __name__ == '__main__': unittest.main(verbosity=2)
