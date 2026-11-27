"""Independent routing checks; Tk is withdrawn and no physical input is injected."""
import tkinter as tk
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import test_backspace_context as fixtures


class ShortcutConsistencyQA(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.BackspaceContextTests()
        self.fixture.setUp()
        self.app = self.fixture.app

    def tearDown(self):
        self.fixture.tearDown()

    def test_drive_is_not_an_editable_text_field(self):
        self.app.set_active(self.app.left)
        event = SimpleNamespace(widget=self.app.left.drive, state=8, keysym='BackSpace')
        with patch.object(self.app.left, 'up') as up:
            self.assertEqual(self.app.workspace_backspace(event), 'break')
            up.assert_called_once()

    def test_search_backspace_is_not_navigation(self):
        self.app.set_active(self.app.left)
        event = SimpleNamespace(widget=self.app.left.search, state=8, keysym='BackSpace')
        with patch.object(self.app.left, 'up') as up:
            self.assertIsNone(self.app.workspace_backspace(event))
            up.assert_not_called()

    def test_back_during_pending_navigation_uses_visible_directory(self):
        pane = self.app.left
        previous_generation = pane.nav_generation
        pane.nav_pending = True
        with patch.object(self.app, 'submit_navigation') as submit:
            pane.up()
            self.assertGreater(pane.nav_generation, previous_generation)
            self.assertEqual(submit.call_args.args[2], self.fixture.base)

    def test_preview_modifier_does_not_trigger_parent(self):
        self.app.set_active(self.app.left)
        self.app.toggle_focus_mode()
        with patch.object(self.app.left, 'up') as up:
            for state in (1, 4, 0x20000):
                self.app.preview_back(SimpleNamespace(widget=self.app.preview, state=state, keysym='BackSpace'))
            up.assert_not_called()
            self.app.preview_back(SimpleNamespace(widget=self.app.preview, state=8, keysym='BackSpace'))
            up.assert_called_once()

    def test_toolbar_tab_switches_pane_but_entry_keeps_tab(self):
        self.app.set_active(self.app.left)
        button = tk.Button(self.app.root)
        try:
            self.assertEqual(self.app.switch_pane(SimpleNamespace(widget=button)), 'break')
            self.assertIs(self.app.active, self.app.right)
            self.assertIsNone(self.app.switch_pane(SimpleNamespace(widget=self.app.right.search)))
            self.assertIs(self.app.active, self.app.right)
        finally:
            button.destroy()

    def test_single_preview_and_list_switch_in_both_directions(self):
        self.app.set_active(self.app.left)
        self.app.toggle_focus_mode()
        with patch.object(self.app.preview, 'focus_set') as preview_focus:
            self.assertEqual(self.app.switch_pane(SimpleNamespace(widget=self.app.left.list)), 'break')
            preview_focus.assert_called_once()
        with patch.object(self.app.left.list, 'focus_set') as list_focus:
            self.assertEqual(self.app.switch_pane(SimpleNamespace(widget=self.app.preview)), 'break')
            list_focus.assert_called_once()
        self.assertTrue(self.app.root.bind('<Tab>'))
        self.assertTrue(self.app.root.bind('<Shift-Tab>'))

    def test_single_table_shift_tab_bindings_return_to_list(self):
        pane = self.app.left
        self.app.set_active(pane)
        self.app.toggle_focus_mode()
        index = next(i for i, entry in enumerate(pane.entries) if entry.name == 'table.tab')
        pane.list.selection_clear(0, 'end'); pane.list.selection_set(index + 1)
        self.app.update_preview(pane)
        fixtures.pump(self.fixture.root, lambda: self.app._tabular_view is not None)
        table = self.app._tabular_view
        with patch.object(pane.list, 'focus_set') as focus:
            for tree in (table.first, table.rest):
                for sequence in ('<Tab>', '<Shift-Tab>'):
                    self.assertEqual(fixtures.invoke_widget_binding(tree, sequence), 'break')
            self.assertEqual(focus.call_count, 4)


if __name__ == '__main__':
    unittest.main()
