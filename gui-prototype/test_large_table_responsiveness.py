"""A realistic table remains rich without making navigation wait on Tk."""
import time
import test_preview_responsiveness as helpers


class LargeTableTests(helpers.PreviewResponsivenessTests):
    def setUp(self):
        super().setUp()
        # 17 rows x 8 columns = 136 cells, without any private document text.
        columns = [f'标题{i}' for i in range(8)]
        source = '| ' + ' | '.join(columns) + ' |\n| ' + ' | '.join(['---'] * 8) + ' |\n'
        source += ''.join('| ' + ' | '.join(f'内容{r}-{c}' for c in range(8)) + ' |\n' for r in range(16))
        (self.left / 'slow.md').write_text(source, encoding='utf-8')

    def test_table_renders_in_preview_and_reading(self):
        self.app.set_active(self.app.left); self.app.toggle_focus_mode(); self.select('slow.md')
        helpers.pump(self.root, lambda: any(isinstance(block, dict) and block.get('kind') == 'table'
                                     for block in (getattr(self.app.preview, '_markdown_blocks', None) or [])))
        self.assertNotIn('预览显示原文', self.app.preview.get('1.0', 'end'))
        self.assertTrue(self.app.preview._rich_windows)
        self.app.open_file(self.left / 'slow.md')
        helpers.pump(self.root, lambda: bool(self.app._reading_text_widgets()) and any(
            isinstance(block, dict) and block.get('kind') == 'table'
            for block in (getattr(self.app._reading_text_widgets()[0], '_markdown_blocks', None) or [])))
        self.assertNotIn('富内容未渲染', self.app._reading_text_widgets()[0].get('1.0', 'end'))

    def test_large_table_does_not_block_switch(self):
        self.app.set_active(self.app.left); self.app.toggle_focus_mode(); self.select('slow.md')
        requested = time.monotonic() + .2
        switched = []
        def switch():
            switched.append(time.monotonic()); self.select('latest.txt')
        self.root.after(200, switch)
        helpers.pump(self.root, lambda: switched and 'LATEST_CONTENT' in self.app.preview.get('1.0', 'end'), timeout=8)
        self.assertLess(switched[0] - requested, .4)
        self.assertEqual(getattr(self.app.preview, '_markdown_blocks', None), None)

    def test_two_reading_tabs_complete_independently(self):
        other = self.left / 'other.md'
        other.write_text((self.left / 'slow.md').read_text(encoding='utf-8'), encoding='utf-8')
        self.app.open_file(self.left / 'slow.md'); self.app.open_file(other)
        def complete():
            widgets = self.app._reading_text_widgets()
            if len(widgets) != 2: return False
            for widget in widgets:
                windows = getattr(widget, '_rich_windows', [])
                if not windows: return False
                if sum(len(window.winfo_children()[0].winfo_children()[0].winfo_children())
                       for window in windows) != 136: return False
            return True
        helpers.pump(self.root, complete, timeout=8)


if __name__ == '__main__':
    import unittest
    unittest.main(verbosity=2)
