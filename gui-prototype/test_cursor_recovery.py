"""Selection recovery across same-directory refreshes."""
from types import SimpleNamespace
from unittest.mock import patch

from test_gui_operations import GuiOperationsTests, pump


class CursorRecoveryTests(GuiOperationsTests):
    def test_delete_and_focus_recovery(self):
        pane = self.app.left
        for name in ('a.txt', 'b.txt', 'c.txt'):
            (self.left / name).write_text(name)
        pane.navigate(self.left)
        pump(self.root, lambda: not pane.nav_pending and len(pane.entries) == 4)

        def choose(name):
            row = next(i + 1 for i, item in enumerate(pane.entries) if item.name == name)
            pane.list.selection_clear(0, 'end'); pane.list.selection_set(row); pane.list.activate(row)
            pane.selection_changed()

        choose('b.txt')
        pane.list.selection_clear(0, 'end')
        pane.on_list_key(SimpleNamespace(keysym='Down', state=0, char=''))
        self.assertEqual(pane.selected().name, 'b.txt')
        with patch('app.messagebox.askyesnocancel', return_value=True), \
             patch('app.perform', side_effect=lambda action, paths, target, hwnd: paths[0].unlink()):
            self.app.daily_file_action(pane, 'recycle')
            pump(self.root, lambda: not self.app.operation_running and not pane.nav_pending)
        self.assertEqual(pane.selected().name, 'c.txt')
        choose('中文 测试.txt')
        (self.left / '中文 测试.txt').unlink()
        pane.navigate(self.left)
        pump(self.root, lambda: not pane.nav_pending)
        self.assertEqual(pane.selected().name, 'c.txt')
        pane.navigate(self.left)
        pump(self.root, lambda: not pane.nav_pending)
        self.assertEqual(pane.selected().name, 'c.txt')
        for item in self.left.iterdir():
            item.unlink()
        pane.navigate(self.left)
        pump(self.root, lambda: not pane.nav_pending)
        self.assertIsNone(pane.selected())
        pane.on_list_key(SimpleNamespace(keysym='Down', state=0, char=''))
        self.assertEqual(pane.list.curselection(), (0,))
