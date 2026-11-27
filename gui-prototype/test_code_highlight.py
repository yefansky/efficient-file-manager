import tkinter as tk
import unittest

from code_highlight import prepare_highlight, apply_highlight, MAX_HIGHLIGHT_CHARS, MAX_HIGHLIGHT_SPANS
from markdown_preview import prepare_markdown, render_markdown
from themes import THEMES


class HighlightTests(unittest.TestCase):
    def test_languages_and_cancellation(self):
        for path, source in [('a.py', 'def hello():\n    return "hi"\n'),
                             ('a.cpp', 'int main() { return 1; }'),
                             ('a.lua', 'local x = "hello"'),
                             ('a.js', 'const x = "hello";'),
                             ('a.html', '<div class="x">hello</div>')]:
            spans = prepare_highlight(path, source)
            self.assertTrue(spans, path)
            self.assertTrue(any(tag in ('keyword', 'tag') for tag, _, _ in spans), path)
        self.assertEqual(prepare_highlight('a.unknown', 'hello'), [])
        self.assertEqual(prepare_highlight('a.py', 'def x(): pass', lambda: True), [])
        spans = prepare_highlight('a.py', 'if x: print(1)\n' * MAX_HIGHLIGHT_CHARS)
        self.assertLessEqual(len(spans), MAX_HIGHLIGHT_SPANS)

    def test_code_and_fences_use_current_theme(self):
        root = tk.Tk(); root.withdraw()
        try:
            widget = tk.Text(root)
            source = '😀\nprint("hi")\n'
            widget.insert('1.0', source)
            spans = prepare_highlight('a.py', source)
            apply_highlight(widget, spans, THEMES['石墨'])
            self.assertTrue(widget.tag_ranges('syntax_string'))
            for name in THEMES:
                apply_highlight(widget, spans, THEMES[name])
                self.assertEqual(widget.get('1.0', 'end-1c'), source)
            widget.delete('1.0', 'end')
            blocks = prepare_markdown('说明\n\n```python\ndef f():\n    return "你好"\n```\n\n```js\nconst a = 1;\n```')
            render_markdown(widget, blocks, THEMES['纸白'])
            self.assertGreaterEqual(len(widget.tag_ranges('syntax_keyword')), 4)
            self.assertTrue(widget.tag_ranges('syntax_string'))
            self.assertIn('return "你好"', widget.get('1.0', 'end-1c'))
        finally:
            root.update_idletasks(); root.destroy()


if __name__ == '__main__': unittest.main()
