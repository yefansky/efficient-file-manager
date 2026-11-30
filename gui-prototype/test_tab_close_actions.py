from unittest.mock import patch
from test_gui_session import GuiSessionTests, pump

class TabCloseTests(GuiSessionTests):
    def test_close_inactive_and_bulk_preserve_active(self):
        app = self.start(); pane = app.left
        pump(self.root, lambda: pane.current_path is not None)
        first = pane.tab_states[0]['id']
        second = self.left / '二'; second.mkdir(); pane.new_tab(second)
        pump(self.root, lambda: pane.current_path == second)
        active = pane.tab_states[1]['id']
        pane.close_tab_at(0)
        self.assertEqual([s['id'] for s in pane.tab_states], [active])
        self.assertEqual(pane.current_path, second)
        pane.close_tab_at(0)
        self.assertEqual(len(pane.tab_states), 1)
        third = self.left / '三'; third.mkdir(); pane.new_tab(third)
        pump(self.root, lambda: pane.current_path == third)
        pane.close_all_tabs(0)
        pump(self.root, lambda: pane.current_path == second)
        self.assertEqual(len(pane.tab_states), 1)
        app.save_session(); app.close(); app = self.start()
        pump(self.root, lambda: app.left.current_path == second)
        self.assertEqual(len(app.left.tab_states), 1)

    def test_duplicate_and_fixed_confirmation(self):
        app = self.start(); pane = app.left
        pump(self.root, lambda: pane.current_path is not None)
        pane.tab_states[0]['pinned'] = True
        pane.new_tab()
        pump(self.root, lambda: pane.tab_index == 1 and pane.current_path is not None)
        with patch('app.messagebox.askyesno', return_value=False) as confirm:
            pane.close_duplicate_tabs()
        self.assertEqual(len(pane.tab_states), 2); confirm.assert_called_once()
        with patch('app.messagebox.askyesno', return_value=True):
            pane.close_duplicate_tabs()
        self.assertEqual(len(pane.tab_states), 1)
        self.assertEqual(pane.current_path, self.left)
