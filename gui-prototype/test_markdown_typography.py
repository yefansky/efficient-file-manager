"""Shared reader typography; hidden Tk only, no foreground input."""
import os
import tempfile
import time
import tkinter as tk
from tkinter import font as tkfont
import unittest
from pathlib import Path

from app import App
from core import list_directory
from markdown_preview import prepare_markdown, render_markdown
from zoom import ZoomController


SOURCE = ('# 标题 Heading\n\n'
          + '中文正文与 English words 应有相同的字体和折行间距。' * 20
          + '\n\n**强调**和 *斜体* 与 `inline code`。\n\n'
          + '> 引用中的正文。\n\n- 第一项\n- 第二项\n\n'
          + '```python\nprint("hello")\n```\n')


def pump(root, condition):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        root.update()
        if condition():
            return
        time.sleep(.01)
    raise AssertionError('render did not complete')


def effective_font(widget, index):
    spec = widget.cget('font')
    for tag in widget.tag_names(index):
        spec = widget.tag_cget(tag, 'font') or spec
    return tkfont.Font(root=widget, font=spec).actual()


class Service:
    def list_directory(self, path):
        return list_directory(path)

    def close(self):
        pass


class MarkdownTypographyTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()

    def readers(self, incremental=False):
        preview = tk.Text(self.root, wrap='word', width=50)
        reading = tk.Text(self.root, wrap='word', width=50,
                          font=('Microsoft YaHei UI', 10))
        segments = prepare_markdown(SOURCE * (6 if incremental else 1))
        if incremental:
            self.assertGreater(len(segments), 40, 'exercise multiple render batches')
        for widget in (preview, reading):
            widget.pack()
            render_markdown(widget, segments, incremental=incremental)
        pump(self.root, lambda: all(not getattr(w, '_body_render_job', None)
                                   for w in (preview, reading)))
        return preview, reading

    def assert_same_body(self, preview, reading):
        indices = [w.search('中文正文', '1.0') for w in (preview, reading)]
        self.assertTrue(all(indices))
        self.assertEqual(effective_font(preview, indices[0]),
                         effective_font(reading, indices[1]))
        for widget, index in zip((preview, reading), indices):
            self.assertIn('markdown_body', widget.tag_names(index))
            self.assertGreater(int(widget.tag_cget('markdown_body', 'spacing2')), 0)
        for option in ('spacing1', 'spacing2', 'spacing3'):
            self.assertEqual(preview.tag_cget('markdown_body', option),
                             reading.tag_cget('markdown_body', option))

    def test_default_preview_and_reading_have_same_body_typography(self):
        self.assert_same_body(*self.readers())

    def test_incremental_batches_cover_every_character_and_preserve_semantic_fonts(self):
        preview, reading = self.readers(incremental=True)
        self.assert_same_body(preview, reading)
        for widget in (preview, reading):
            for tag in ('h1', 'strong', 'em', 'code', 'codeblock'):
                index = str(widget.tag_ranges(tag)[0])
                self.assertIn('markdown_body', widget.tag_names(index))
                self.assertEqual(effective_font(widget, index),
                                 tkfont.Font(root=widget,
                                             font=widget.tag_cget(tag, 'font')).actual())
            self.assertEqual(str(widget.tag_ranges('markdown_body')[-1]),
                             widget.index('end-1c'))

    def test_body_scales_with_headings_and_stays_equal_after_rerender(self):
        preview, reading = self.readers()
        zoom = ZoomController(self.root)
        try:
            for percent in (70, 100, 200, 100):
                zoom.set(percent, persist=False)
                self.assert_same_body(preview, reading)
                index = preview.search('中文正文', '1.0')
                self.assertEqual(effective_font(preview, index)['size'],
                                 max(1, round(10 * percent / 100)))
                # Theme changes recreate semantic styles before zoom refresh.
                for widget in (preview, reading):
                    widget.delete('1.0', 'end')
                    render_markdown(widget, prepare_markdown(SOURCE))
                zoom.refresh()
                self.assert_same_body(preview, reading)
        finally:
            zoom.close()

    def test_actual_app_entries_and_plain_directory_reuse(self):
        with tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT']) as tmp:
            base = Path(tmp)
            doc = base / '排版.md'
            doc.write_text(SOURCE, encoding='utf-8')
            app = App(self.root, base, base, Service())
            try:
                app.toggle_focus_mode()
                key = str(doc)
                app.open_markdown(doc, key)
                reading = next(w for w in app.tabs[key].winfo_children()
                               if isinstance(w, tk.Text))
                pump(self.root, lambda: bool(reading.tag_ranges('markdown_body'))
                     and not getattr(reading, '_body_render_job', None))
                app.set_preview('path · 只读\n\n', prepare_markdown(SOURCE))
                pump(self.root, lambda: not getattr(app.preview, '_body_render_job', None))
                self.assert_same_body(app.preview, reading)
                original = app.preview.cget('font')
                app.set_preview('plain text\nsecond line')
                self.assertFalse(app.preview.tag_ranges('markdown_body'))
                self.assertEqual(str(app.preview.cget('font')), str(original))
                app.set_preview('folder contents', directory=True)
                self.assertFalse(app.preview.tag_ranges('markdown_body'))
                self.assertGreater(int(app.preview.cget('spacing1')), 0)
                app.set_preview('', prepare_markdown(SOURCE))
                pump(self.root, lambda: not getattr(app.preview, '_body_render_job', None))
                self.assert_same_body(app.preview, reading)
            finally:
                app.close()
                self.root = None

    def tearDown(self):
        if self.root is not None:
            self.root.update_idletasks()
            self.root.destroy()


if __name__ == '__main__':
    unittest.main()
