import re
import time
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

from markdown_preview import prepare_markdown, render_markdown
from readonly_text import bind_selectable_link
from types import SimpleNamespace


def invoke(widget, binding):
    command = re.search(r'\[([^ ]+) ', binding).group(1)
    args = ['0'] * 19
    args[14], args[15] = str(widget), '2'
    return widget.tk.call(command, *args)


class BodyLinkTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk(); self.root.withdraw()
        self.widget = tk.Text(self.root)

    def tearDown(self):
        self.root.update_idletasks(); self.root.destroy()

    def test_mouse_keyboard_and_split_styled_link(self):
        source = '# 标题\n\n[**前**后](https://example.test/a) 和 [`文档`](子目录/文件.md) [跳转](#标题)'
        with patch('markdown_preview._open_link') as opened:
            render_markdown(self.widget, prepare_markdown(source, Path('G:/test/说明.md')))
            targets = self.widget._body_link_targets
            self.assertEqual([item[1] for item in targets], ['https://example.test/a', '%E5%AD%90%E7%9B%AE%E5%BD%95/%E6%96%87%E4%BB%B6.md', '#%E6%A0%87%E9%A2%98'])
            self.assertEqual(len(self.widget.tag_ranges(targets[0][0])), 2)
            opened.assert_not_called()
            invoke(self.widget, self.widget.bind('<Alt-Right>'))
            invoke(self.widget, self.widget.bind('<Return>'))
            self.assertEqual(opened.call_args.args[:2], ('https://example.test/a', 'G:\\test\\说明.md'))
            invoke(self.widget, self.widget.bind('<Alt-Right>'))
            invoke(self.widget, self.widget.bind('<Return>'))
            self.assertEqual(opened.call_args.args[0], targets[1][1])
            invoke(self.widget, self.widget.tk.call(self.widget._w, 'tag', 'bind', targets[2][0], '<ButtonPress-1>'))
            invoke(self.widget, self.widget.tk.call(self.widget._w, 'tag', 'bind', targets[2][0], '<ButtonRelease-1>'))
            self.assertEqual(opened.call_args.args[0], targets[2][1])

    def test_link_click_opens_but_drag_does_not(self):
        handlers = {}
        class Surface:
            def tag_bind(self, tag, sequence, callback):
                handlers[sequence] = callback
        with patch('webbrowser.open') as opened:
            bind_selectable_link(Surface(), 'link', lambda: opened('https://example.test'))
            handlers['<ButtonPress-1>'](SimpleNamespace(x=10, y=10))
            handlers['<ButtonRelease-1>'](SimpleNamespace(x=35, y=10))
            opened.assert_not_called()
            handlers['<ButtonPress-1>'](SimpleNamespace(x=10, y=10))
            handlers['<ButtonRelease-1>'](SimpleNamespace(x=11, y=10))
            opened.assert_called_once_with('https://example.test')

    def test_replacement_and_incremental_order(self):
        old = prepare_markdown('[旧](https://old.test)\n\n' + ('文字\n\n' * 250))
        new = prepare_markdown('# 新标题\n\n[新](https://new.test)\n\n| 标题 |\n|---|\n| 格 |\n\n表后正文')
        render_markdown(self.widget, old, incremental=True)
        self.widget.delete('1.0', 'end')
        render_markdown(self.widget, new, incremental=True)
        deadline = time.monotonic() + 1
        while time.monotonic() < deadline and self.widget._body_render_job:
            self.root.update(); time.sleep(.005)
        self.assertNotIn('旧', self.widget.get('1.0', 'end'))
        self.assertEqual(self.widget._body_link_targets[0][1], 'https://new.test')
        self.assertIn('表后正文', self.widget.get('1.0', 'end'))
        self.assertEqual(len(self.widget._rich_windows), 1)

    def test_destroy_cancels_pending_batches(self):
        errors = []
        self.root.report_callback_exception = lambda *args: errors.append(args)
        render_markdown(self.widget, prepare_markdown('文字\n\n' * 250), incremental=True)
        self.widget.destroy()
        for _ in range(4): self.root.update()
        self.assertEqual(errors, [])


if __name__ == '__main__': unittest.main(verbosity=2)
