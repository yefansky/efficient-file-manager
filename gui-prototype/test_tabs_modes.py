"""Hidden-window regression for per-pane tabs, focus mode and context selection."""
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import tkinter as tk

from app import App, entry_icon
from core import Entry, list_directory


def pump(root, predicate, timeout=6):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        root.update()
        if predicate():
            return
        time.sleep(.01)
    raise AssertionError('GUI state did not converge')


class LocalService:
    def __init__(self):
        self.release = threading.Event()
    def list_directory(self, path):
        path = Path(path)
        if path.name == 'slow':
            self.release.wait(4)
            return path, [Entry('stale.txt', path / 'stale.txt', False)]
        if str(path).upper() == 'Z:\\':
            return path, []
        return list_directory(path)
    def close(self):
        self.release.set()


class TabsModesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT'])
        self.base = Path(self.tmp.name)
        self.left = self.base / '左侧'; self.left.mkdir()
        self.right = self.base / '右侧'; self.right.mkdir()
        self.other = self.base / '另一个'; self.other.mkdir()
        (self.left / '甲.py').write_text('first', encoding='utf-8')
        (self.other / '乙.txt').write_text('second', encoding='utf-8')
        (self.right / '右.txt').write_text('right', encoding='utf-8')
        self.root = tk.Tk(); self.root.withdraw()
        self.service = LocalService()
        self.app = App(self.root, self.left, self.right, self.service)
        pump(self.root, lambda: self.app.left.current_path == self.left and self.app.right.current_path == self.right)

    def tearDown(self):
        self.app.close()
        self.tmp.cleanup()

    def select_tab(self, pane, index, path):
        pane.tab_bar.select(index)
        pump(self.root, lambda: pane.tab_index == index and pane.current_path == path and not pane.nav_pending)

    def test_two_sides_preserve_path_and_selection(self):
        left, right = self.app.left, self.app.right
        left.list.selection_set(1)
        left.new_tab(self.other)
        pump(self.root, lambda: left.tab_index == 1 and left.current_path == self.other)
        left.list.selection_set(1)
        self.select_tab(left, 0, self.left)
        self.assertEqual(left.selected().name, '甲.py')
        self.select_tab(left, 1, self.other)
        self.assertEqual(left.selected().name, '乙.txt')
        self.assertEqual(right.current_path, self.right)
        right.new_tab(self.left)
        pump(self.root, lambda: right.tab_index == 1 and right.current_path == self.left)
        self.assertEqual(left.current_path, self.other)
        right.close_tab()
        pump(self.root, lambda: len(right.tab_states) == 1 and right.current_path == self.right)
        self.assertEqual(len(left.tab_states), 2)

    def test_duplicate_target_switches_without_creating_or_changing_other_tab(self):
        pane = self.app.left
        pane.new_tab(self.other)
        pump(self.root, lambda: pane.tab_index == 1 and pane.current_path == self.other)
        pane.new_tab(self.left / '.')
        pump(self.root, lambda: pane.tab_index == 0 and pane.current_path == self.left)
        self.assertEqual(len(pane.tab_states), 2)
        pane.navigate(self.other)
        pump(self.root, lambda: pane.tab_index == 1 and pane.current_path == self.other)
        self.assertEqual([state['path'] for state in pane.tab_states], [self.left, self.other])
        # Same path on the other side is allowed.
        self.app.right.new_tab(self.other)
        pump(self.root, lambda: self.app.right.current_path == self.other)
        self.assertEqual(len(self.app.right.tab_states), 2)

    def test_context_menu_duplicates_clicked_inactive_tab(self):
        pane = self.app.left
        pane.new_tab(self.other)
        pump(self.root, lambda: pane.tab_index == 1 and pane.current_path == self.other)
        with patch.object(pane.tab_bar, 'index', return_value=0), patch.object(pane.tab_menu, 'tk_popup'), patch.object(pane.tab_menu, 'grab_release'):
            pane.tab_context_menu(SimpleNamespace(x=1, y=1, x_root=1, y_root=1))
            pane.tab_menu.invoke(0)
        pump(self.root, lambda: pane.tab_index == 2 and pane.current_path == self.left and not pane.nav_pending)
        self.assertEqual([s['path'] for s in pane.tab_states], [self.left, self.other, self.left])
        self.select_tab(pane, 0, self.left)
        self.select_tab(pane, 2, self.left)

    def test_new_tab_with_no_tabs_defaults_to_c_drive(self):
        pane = self.app.left
        pane.tab_switching = True
        pane.tab_bar.forget(0)
        pane.tab_states = []
        pane.current_path = None
        pane.tab_switching = False
        with patch.object(pane, 'load_tab') as load:
            pane.new_tab()
        self.assertEqual(str(pane.tab_states[0]['path']).upper(), 'C:\\')
        load.assert_called_once_with(0)

    def test_new_tab_saves_current_directory_and_creates_working_tab_on_navigation(self):
        pane = self.app.left
        pane.new_tab()
        pump(self.root, lambda: pane.tab_index == 1 and pane.current_path == self.left and not pane.nav_pending)
        self.assertEqual([x['path'] for x in pane.tab_states], [self.left, self.left])
        pane.navigate(self.other)
        pump(self.root, lambda: pane.tab_index == 1 and pane.current_path == self.other)
        self.assertEqual([x['path'] for x in pane.tab_states], [self.left, self.other])
        pane.navigate(self.left)  # Existing path switches rather than duplicates.
        pump(self.root, lambda: pane.tab_index == 0 and pane.current_path == self.left)
        pane.navigate(self.other)
        pump(self.root, lambda: pane.tab_index == 1 and pane.current_path == self.other)
        self.assertEqual(len(pane.tab_states), 2)
        pane.close_tab()
        pump(self.root, lambda: pane.tab_index == 0 and pane.current_path == self.left)
        pane.close_tab()
        self.assertEqual(len(pane.tab_states), 1)

    def test_fixed_tab_up_and_drive_preserve_directory(self):
        pane = self.app.left
        child = self.left / '子目录'; child.mkdir()
        pane.tab_states[0]['pinned'] = True
        pane.navigate(child)
        pump(self.root, lambda: pane.tab_index == 1 and pane.current_path == child)
        self.assertEqual(pane.tab_states[0]['path'], self.left)
        self.select_tab(pane, 0, self.left)
        pane.up()
        pump(self.root, lambda: pane.tab_index == 2 and pane.current_path == self.base)
        self.assertEqual(pane.tab_states[0]['path'], self.left)
        self.select_tab(pane, 0, self.left)
        pane.drive.configure(values=('Z:\\',))
        pane.drive.set('Z:\\'); pane.choose_drive()
        pump(self.root, lambda: pane.tab_index == 3 and str(pane.current_path).upper() == 'Z:\\')
        self.assertEqual(pane.tab_states[0]['path'], self.left)

    def test_service_canonical_alias_switches_existing_tab(self):
        pane = self.app.left
        alias = self.base / 'alias'
        real_list = self.service.list_directory
        with patch.object(self.service, 'list_directory', side_effect=lambda path:
                          real_list(self.left if Path(path) == alias else path)):
            pane.new_tab(alias)
            pump(self.root, lambda: len(pane.tab_states) == 1 and pane.current_path == self.left and not pane.nav_pending)
            self.assertEqual(pane.tab_states[0]['path'], self.left)

    def test_pinned_tab_can_be_closed_with_confirmation(self):
        pane = self.app.left
        pane.new_tab(self.other)
        pump(self.root, lambda: pane.tab_index == 1 and pane.current_path == self.other)
        pane.tab_states[1]['pinned'] = True
        with patch('app.messagebox.askyesno', return_value=False): pane.close_tab()
        self.assertEqual(len(pane.tab_states), 2)
        with patch('app.messagebox.askyesno', return_value=True): pane.close_tab()
        pump(self.root, lambda: len(pane.tab_states) == 1 and pane.current_path == self.left)

    def test_failed_new_tab_can_be_closed_without_harming_previous(self):
        pane = self.app.left
        missing = self.base / '不存在'
        pane.new_tab(missing)
        pump(self.root, lambda: pane.tab_index == 1 and pane.path_error is not None)
        self.assertEqual(len(pane.tab_states), 2)
        pane.close_tab()
        pump(self.root, lambda: pane.current_path == self.left and not pane.nav_pending)
        self.assertEqual(len(pane.tab_states), 1)
        self.assertEqual(pane.entries[0].name, '甲.py')

    def test_fast_switch_discards_late_navigation(self):
        left = self.app.left
        left.new_tab(self.other)
        pump(self.root, lambda: left.tab_index == 1 and left.current_path == self.other)
        left.navigate(self.base / 'slow')
        self.select_tab(left, 0, self.left)
        self.service.release.set()
        end = time.monotonic() + .3
        while time.monotonic() < end:
            self.root.update(); time.sleep(.01)
        self.assertEqual(left.current_path, self.left)
        self.assertEqual([e.name for e in left.entries], ['甲.py'])
        self.assertEqual(self.app.right.current_path, self.right)

    def test_drive_select_existing_then_new(self):
        pane = self.app.left
        pane.new_tab(self.other)
        pump(self.root, lambda: pane.tab_index == 1 and pane.current_path == self.other)
        pane.drive.configure(values=(self.left.anchor, 'Z:\\'))
        pane.drive.set(self.left.anchor)
        pane.choose_drive()
        pump(self.root, lambda: pane.tab_index == 0 and pane.current_path == self.left)
        self.assertEqual(len(pane.tab_states), 2)
        pane.drive.set('Z:\\')
        pane.choose_drive()
        pump(self.root, lambda: pane.tab_index == 2 and str(pane.current_path).upper() == 'Z:\\')
        self.assertEqual(len(pane.tab_states), 3)
        self.assertEqual(self.app.right.current_path, self.right)

    def test_mode_switch_keeps_context_and_preview(self):
        left = self.app.left
        self.app.set_active(left)
        left.list.selection_set(1)
        self.app.toggle_focus_mode()
        self.assertTrue(self.app.focus_mode)
        self.app.update_preview(left)
        pump(self.root, lambda: 'first' in self.app.preview.get('1.0', 'end'))
        self.app.switch_active_button()
        self.assertIs(self.app.active, self.app.right)
        self.assertTrue(self.app.focus_mode)
        self.app.toggle_focus_mode()
        self.assertFalse(self.app.focus_mode)
        self.assertEqual(left.current_path, self.left)
        self.assertEqual(self.app.right.current_path, self.right)
        self.assertEqual(left.selected().name, '甲.py')

    def test_icons_and_context_click_hit_and_blank(self):
        pane = self.app.left
        self.assertNotEqual(entry_icon(Entry('x', self.base/'x', True)), entry_icon(Entry('x', self.base/'x', False)))
        self.assertNotEqual(entry_icon(Entry('x.py', self.base/'x.py', False)), entry_icon(Entry('x.txt', self.base/'x.txt', False)))
        self.assertNotEqual(entry_icon(Entry('x.png', self.base/'x.png', False)), entry_icon(Entry('x.zip', self.base/'x.zip', False)))
        hits = []
        with patch.object(self.app, 'show_context_menu', side_effect=lambda owner,item,event: hits.append((owner,item))):
            with patch.object(pane.list, 'nearest', return_value=1), patch.object(pane.list, 'bbox', return_value=(0, 0, 100, 20)):
                pane.context_click(SimpleNamespace(y=5))
                self.assertIs(hits[-1][0], pane)
                self.assertEqual(hits[-1][1].name, '甲.py')
                self.assertEqual(pane.selected().name, '甲.py')
                self.assertIs(self.app.active, pane)
                pane.context_click(SimpleNamespace(y=30))
                self.assertIsNone(hits[-1][1])


if __name__ == '__main__':
    unittest.main(verbosity=2)
