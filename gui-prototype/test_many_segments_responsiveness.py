"""Anonymous samples for normal multi-section documents that used to fall back."""
import time
import unittest
import test_preview_responsiveness as helpers
from markdown_preview import text_while_loading


def document(section_count, tables):
    text = ['# 测试文档\n\n']
    for index in range(section_count):
        text.append(f'## 章节 {index}\n\n普通段落 **强调{index}** 和 `示例{index}`。\n\n')
        if index < tables:
            text.append('| 第一 | 第二 | 第三 |\n| --- | --- | --- |\n')
            text.extend(f'| 条目{i} | 普通文本 | 值{i} |\n' for i in range(8))
            text.append('\n')
    text.append('\n结束标记 END_OF_DOCUMENT\n')
    return ''.join(text)


class ManySegmentsTests(helpers.PreviewResponsivenessTests):
    def test_realistic_documents_render_in_preview_and_reading(self):
        self.app.set_active(self.app.left)
        self.app.toggle_focus_mode()
        for index, source in enumerate((document(110, 1), document(100, 5))):
            self.assertGreater(len(text_while_loading(source)), 500)
            self.assertLess(len(source), 65536)
            path = self.left / 'slow.md'
            path.write_text(source, encoding='utf-8')
            self.select('slow.md')
            helpers.pump(self.root, lambda: 'END_OF_DOCUMENT' in self.app.preview.get('1.0', 'end'), timeout=12)
            preview_text = self.app.preview.get('1.0', 'end')
            self.assertNotIn('预览显示原文', preview_text)
            self.assertTrue(self.app.preview.tag_ranges('h2'))
            self.assertGreaterEqual(len(self.app.preview._rich_windows), 1)
            self.app.open_file(path)
            helpers.pump(self.root, lambda: bool(self.app._reading_text_widgets()) and
                         'END_OF_DOCUMENT' in self.app._reading_text_widgets()[-1].get('1.0', 'end'), timeout=12)
            widget = self.app._reading_text_widgets()[-1]
            self.assertNotIn('富内容未渲染', widget.get('1.0', 'end'))
            self.assertTrue(widget.tag_ranges('h2'))
            self.app.close_current_tab()
            if not self.app.focus_mode:
                self.app.toggle_focus_mode()
            # Reset the selection between two files with identical paths.
            self.select('latest.txt')
            helpers.pump(self.root, lambda: 'LATEST_CONTENT' in self.app.preview.get('1.0', 'end'))

    def test_many_segments_preserve_switch_heartbeat(self):
        source = document(110, 5)
        (self.left / 'slow.md').write_text(source, encoding='utf-8')
        self.app.set_active(self.app.left); self.app.toggle_focus_mode(); self.select('slow.md')
        requested = time.monotonic() + .2
        switched = []
        def switch():
            switched.append(time.monotonic())
            self.select('latest.txt')
        self.root.after(200, switch)
        helpers.pump(self.root, lambda: switched and 'LATEST_CONTENT' in self.app.preview.get('1.0', 'end'), timeout=12)
        self.assertLess(switched[0] - requested, .8)
        self.assertIsNone(getattr(self.app.preview, '_markdown_blocks', None))


if __name__ == '__main__': unittest.main(verbosity=2)
