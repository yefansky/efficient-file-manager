"""Exercise the real Tk workspace with an isolated directory service."""
from types import SimpleNamespace
import os
from pathlib import Path
import tempfile
import tkinter as tk
import unittest

from app import App
from shelf_layout import pose_int
from test_themes import Service, pump


def _temp_root():
    return os.environ.get('TEMP') or os.environ.get('TMP') or tempfile.gettempdir()


class ShelfTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=_temp_root())
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        for name in ('alpha', 'beta', 'gamma', 'release'):
            (self.base / name).mkdir()
        (self.base / 'file.txt').touch()
        self.root = tk.Tk()
        self.root.withdraw()
        self.app = App(self.root, self.base, self.base, Service())
        self.addCleanup(self.app.close)
        self.pane = self.app.left
        self.shelf = self.pane.shelf
        pump(self.root, lambda: self.pane.current_path and self.app.right.current_path)

    def fill_entries(self, count):
        for i in range(count):
            (self.base / f'item-{i:02d}').mkdir()
        self.pane.navigate(self.base)
        pump(self.root, lambda: (not self.pane.nav_pending
                                 and len(self.pane.visible_indices) >= count + 5))

    def show_shelf(self, geometry='1200x790'):
        self.app.views.select(True)
        self.root.geometry(geometry)
        self.root.deiconify()
        self.root.update()
        pump(self.root, lambda: self.shelf.layout is not None and self.shelf.winfo_width() >= 10)
        return self.shelf.layout

    def settle_shelf(self):
        pump(self.root, lambda: self.shelf.job is None)
        self.root.update()

    def shelf_pose(self, index=None):
        shelf = self.shelf
        layout = shelf.layout
        self.assertIsNotNone(layout)
        return pose_int(shelf.target if index is None else index, int(shelf.offset + 1e-9), layout)

    def test_wheel_preserves_multiple_selection(self):
        box = self.pane.list
        box.selection_clear(0, 'end')
        box.selection_set(1, 2)
        self.shelf.wheel(SimpleNamespace(delta=-120, state=0))
        self.assertEqual(self.shelf.target, 1)
        self.assertEqual(box.curselection(), (1, 2))
        self.shelf.wheel(SimpleNamespace(delta=-120, state=4))
        self.assertEqual(self.shelf.target, 1)
        self.app.apply_theme('纸白')
        self.assertEqual(box.curselection(), (1, 2))

    def test_visible_rows_and_return(self):
        pane, shelf = self.pane, self.shelf
        pane.visible_indices = [next(i for i,e in enumerate(pane.entries) if e.name == name)
                                for name in ('file.txt', 'gamma', 'beta')]
        pane.render_entries()
        self.assertEqual(list(shelf.rows), [1, 2, 3])
        shelf.cards = [(2, 200, 65, 40, 25)]
        event = SimpleNamespace(x=200, y=65)
        shelf.click(event)
        self.assertEqual(pane.selected().name, 'beta')
        self.assertEqual(shelf.target, 2)
        shelf.open_card(event)
        pump(self.root, lambda: pane.current_path == self.base/'beta')
        self.assertFalse(shelf.rows)
        pane.up()
        pump(self.root, lambda: pane.current_path == self.base)
        self.assertEqual(pane.selected().name, 'beta')
        self.assertEqual(shelf.rows[shelf.target], pane.list.curselection()[0])

    def test_pending_navigation_and_tab_reset(self):
        pane, shelf = self.pane, self.shelf
        shelf.cards = [(2, 200, 65, 40, 25)]
        before = pane.list.curselection()
        pane.nav_pending = True
        shelf.click(SimpleNamespace(x=200, y=65))
        self.assertEqual(pane.list.curselection(), before)
        pane.nav_pending = False
        pane.load_tab(0)
        self.assertFalse(shelf.rows)
        pump(self.root, lambda: pane.current_path == self.base)
        self.assertEqual(len(shelf.rows), 5)

    def test_views_replace_each_other_and_preserve_selection(self):
        for pane in (self.app.left, self.app.right):
            pane.list.selection_clear(0, 'end')
            pane.list.selection_set(5)
        for floating in (True, False, True, False):
            self.app.views.select(floating)
            for pane in (self.app.left, self.app.right):
                self.assertEqual(bool(pane.shelf.winfo_manager()), floating)
                self.assertEqual(bool(pane.list.winfo_manager()), not floating)
                self.assertEqual(bool(pane.shelf.bar.winfo_manager()), not floating)
                self.assertEqual(pane.selected().name, 'file.txt')
                self.assertEqual(pane.shelf.entry(pane.shelf.target).name, 'file.txt')

    def test_file_activation_and_range_in_floating_view(self):
        from unittest.mock import patch
        self.app.views.select(True)
        shelf = self.shelf
        shelf.choose(1)
        shelf.key(SimpleNamespace(keysym="Right", state=1))
        self.assertEqual(self.pane.list.curselection(), (2, 3))
        shelf.key(SimpleNamespace(keysym="End", state=0))
        with patch.object(self.app, "open_file") as open_file:
            shelf.enter(SimpleNamespace(keysym="Return"))
            open_file.assert_called_once_with(self.base / "file.txt")
        self.app.views.select(False)
        self.assertEqual(self.pane.list.curselection(), (5,))

    def test_arrows_page_and_cover_names(self):
        self.app.views.select(True)
        shelf = self.shelf
        self.root.geometry('1200x790')
        self.root.deiconify()
        self.root.update()
        shelf.key(SimpleNamespace(keysym='Right', state=0))
        self.assertEqual(shelf.target, 1)
        shelf.key(SimpleNamespace(keysym='Down', state=0))
        self.assertEqual(shelf.target, 1)
        shelf.key(SimpleNamespace(keysym='Left', state=0))
        self.assertEqual(shelf.target, 0)
        shelf.key(SimpleNamespace(keysym='Up', state=0))
        self.assertEqual(shelf.target, 0)
        shelf.key(SimpleNamespace(keysym='Next', state=0))
        self.assertEqual(shelf.target, min(7, len(shelf.rows)-1))
        shelf.key(SimpleNamespace(keysym='Prior', state=0))
        self.assertEqual(shelf.target, 0)
        texts = [shelf.itemcget(item, 'text') for item in shelf.find_all()
                 if shelf.type(item) == 'text']
        joined = ' '.join(texts)
        self.assertIn('alpha', joined)
        self.assertNotRegex(joined, r'\b0[1-9]\b')
        self.assertTrue(any(card[0] == shelf.target for card in shelf.cards))

    def test_filter_density_and_interrupt_animation(self):
        pane, shelf = self.pane, self.shelf
        self.app.views.select(True)
        pane.query.set('a')
        pane.toggle_filter()
        self.root.update()
        names = [shelf.entry(i).name for i in range(len(shelf.rows))]
        self.assertTrue(names)
        self.assertTrue(all('a' in name for name in names))
        before = shelf.density
        shelf.nudge_density(0.1)
        self.assertGreater(shelf.density, before)
        shelf.choose(0)
        shelf.move_to(min(3, len(shelf.rows)-1))
        shelf.move_to(min(1, len(shelf.rows)-1))
        self.assertEqual(shelf.target, min(1, len(shelf.rows)-1))
        pane.toggle_filter()

    def test_up_down_follow_layout_columns(self):
        self.fill_entries(24)
        layout = self.show_shelf()
        shelf = self.shelf
        self.assertGreaterEqual(layout.rows, 2)
        self.assertGreaterEqual(len(shelf.rows), layout.per + 3)
        shelf.choose(2)
        self.settle_shelf()
        start = self.shelf_pose()
        shelf.key(SimpleNamespace(keysym='Down', state=0))
        self.settle_shelf()
        down = self.shelf_pose()
        self.assertEqual(shelf.target, 2 + layout.per)
        self.assertEqual((down.group, down.col), (start.group, start.col))
        self.assertEqual(down.row, start.row + 1)
        shelf.key(SimpleNamespace(keysym='Up', state=0))
        self.settle_shelf()
        up = self.shelf_pose()
        self.assertEqual(shelf.target, 2)
        self.assertEqual((up.group, up.col, up.row), (start.group, start.col, start.row))
        shelf.choose(1)
        shelf.key(SimpleNamespace(keysym='Up', state=0))
        self.assertEqual(shelf.target, 1)
        last = len(shelf.rows) - 1
        last_pose = pose_int(last, int(shelf.offset + 1e-9), shelf.layout)
        shelf.choose(last)
        shelf.key(SimpleNamespace(keysym='Down', state=0))
        self.assertEqual(shelf.target, last)
        missing_col = last_pose.col + 1
        if missing_col < layout.per:
            shelf.choose(missing_col)
            self.settle_shelf()
            before = self.shelf_pose()
            shelf.key(SimpleNamespace(keysym='Down', state=0))
            self.settle_shelf()
            after = self.shelf_pose()
            dest = missing_col + layout.per
            if dest < len(shelf.rows):
                self.assertEqual(shelf.target, dest)
                self.assertEqual((after.group, after.col), (before.group, before.col))
            elif before.row >= last_pose.row:
                self.assertEqual(shelf.target, missing_col)
            else:
                self.assertEqual(shelf.target, last)

    def test_up_down_scroll_and_keep_horizontal_keys(self):
        self.fill_entries(40)
        layout = self.show_shelf()
        shelf = self.shelf
        self.assertGreater(len(shelf.rows), layout.visible)
        shelf.choose(0)
        self.settle_shelf()
        origin = self.shelf_pose()
        shelf.key(SimpleNamespace(keysym='Right', state=0))
        self.assertEqual(shelf.target, 1)
        shelf.key(SimpleNamespace(keysym='Left', state=0))
        self.assertEqual(shelf.target, 0)
        shelf.key(SimpleNamespace(keysym='Down', state=0))
        self.settle_shelf()
        self.assertEqual(shelf.target, layout.per)
        self.assertEqual(self.shelf_pose().col, origin.col)
        guard = 0
        while shelf.target + layout.per < len(shelf.rows) and guard < 20:
            shelf.key(SimpleNamespace(keysym='Down', state=0))
            self.settle_shelf()
            guard += 1
        self.assertGreater(shelf.offset, 0)
        self.assertLessEqual(shelf.offset, shelf.target)
        self.assertLess(shelf.target, shelf.offset + shelf.layout.visible)
        visible_pose = self.shelf_pose()
        self.assertGreaterEqual(visible_pose.row, 0)
        self.assertLess(visible_pose.row, shelf.layout.rows)
        shelf.key(SimpleNamespace(keysym='Up', state=0))
        self.settle_shelf()
        self.assertEqual(self.shelf_pose().col, visible_pose.col)
        before = shelf.target
        shelf.key(SimpleNamespace(keysym='Right', state=0))
        self.assertEqual(shelf.target, min(len(shelf.rows) - 1, before + 1))

    def test_wide_groups_shift_alt_up_and_pending_queue(self):
        self.fill_entries(40)
        if not self.app.focus_mode:
            self.app.toggle_focus_mode()
        layout = self.show_shelf('3200x1200')
        shelf = self.shelf
        if layout.groups < 2:
            self.root.geometry('3600x1400')
            self.root.update()
            pump(self.root, lambda: self.shelf.layout is not None)
            layout = shelf.layout
        self.assertEqual(layout.groups, 2)
        self.assertEqual(layout.per, 14)
        shelf.choose(7)
        self.settle_shelf()
        start = self.shelf_pose()
        self.assertEqual((start.group, start.col), (1, 0))
        shelf.key(SimpleNamespace(keysym='Down', state=0))
        self.settle_shelf()
        down = self.shelf_pose()
        self.assertEqual(shelf.target, 7 + layout.per)
        self.assertEqual((down.group, down.col), (1, 0))
        shelf.key(SimpleNamespace(keysym='Right', state=0))
        self.assertEqual(shelf.target, 8 + layout.per)
        shelf.choose(3)
        shelf.key(SimpleNamespace(keysym='Down', state=1))
        selected = self.pane.list.curselection()
        self.assertEqual(selected[0], 4)
        self.assertEqual(selected[-1], 4 + layout.per)
        before = shelf.target
        shelf.key(SimpleNamespace(keysym='Up', state=0x20000))
        self.assertEqual(shelf.target, before)
        self.pane.nav_pending = True
        self.pane._nav_moves = []
        shelf.key(SimpleNamespace(keysym='Down', state=0))
        shelf.key(SimpleNamespace(keysym='Up', state=0))
        self.assertEqual(self.pane._nav_moves, [layout.per, -layout.per])
        self.pane.nav_pending = False
        texts = [shelf.itemcget(item, 'text') for item in shelf.find_all()
                 if shelf.type(item) == 'text']
        hint = ' '.join(texts)
        self.assertIn('↑↓', hint)
        self.assertNotIn('←↑', hint)
        self.assertNotIn('→↓', hint)
