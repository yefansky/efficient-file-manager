"""Shelf row alignment, pending cross-row moves, and density reveal."""
from types import SimpleNamespace
import os
from pathlib import Path
import tempfile
import tkinter as tk
import unittest

from app import App
from shelf_layout import SPAN, plan, pose_int
from test_themes import Service, pump


def _temp_root():
    return os.environ.get('TEMP') or os.environ.get('TMP') or tempfile.gettempdir()


class ShelfAlignmentTests(unittest.TestCase):
    def setUp(self):
        self._session = os.environ.pop('YAZI_GUI_SESSION', None)
        tmp = tempfile.TemporaryDirectory(dir=_temp_root())
        self.addCleanup(tmp.cleanup)
        if self._session is not None:
            self.addCleanup(lambda: os.environ.__setitem__('YAZI_GUI_SESSION', self._session))
        self.base = Path(tmp.name)
        for i in range(22):
            (self.base / f'item-{i:02d}').mkdir()
        self.root = tk.Tk()
        self.root.withdraw()
        self.app = App(self.root, self.base, self.base, Service())
        self.addCleanup(self.app.close)
        self.pane = self.app.left
        self.shelf = self.pane.shelf
        pump(self.root, lambda: (self.pane.current_path == self.base
                                 and not self.pane.nav_pending
                                 and len(self.pane.visible_indices) == 22))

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

    def test_reveal_offset_aligns_last_partial_row(self):
        layout = self.show_shelf()
        shelf = self.shelf
        self.assertEqual(len(shelf.rows), 22)
        self.assertEqual(layout.per, SPAN)
        self.assertEqual(layout.visible, 21)
        self.assertEqual(shelf._reveal_offset(21, 0, 22), 7.0)
        self.assertEqual(shelf._reveal_offset(14, 0, 22), 0.0)
        self.assertEqual(shelf._reveal_offset(0, 7, 22), 0.0)
        self.assertEqual(shelf._reveal_offset(21, 1, 22), 7.0)

    def test_down_from_fifteenth_lands_on_last_row_first_column(self):
        layout = self.show_shelf()
        shelf = self.shelf
        self.assertEqual((len(shelf.rows), layout.per, layout.visible), (22, 7, 21))
        shelf.choose(14)
        self.settle_shelf()
        start = self.shelf_pose()
        self.assertEqual((start.row, start.col), (2, 0))
        shelf.key(SimpleNamespace(keysym='Down', state=0))
        self.settle_shelf()
        pose = self.shelf_pose()
        self.assertEqual(shelf.target, 21)
        self.assertEqual(shelf.offset, 7.0)
        self.assertEqual((pose.row, pose.col, pose.group), (2, 0, 0))
        self.assertNotEqual(shelf.offset, 1.0)
        shelf.key(SimpleNamespace(keysym='Down', state=0))
        self.settle_shelf()
        self.assertEqual(shelf.target, 21)
        self.assertEqual(shelf.offset, 7.0)
        self.assertEqual(self.shelf_pose().col, 0)

    def test_first_row_up_stops_and_last_row_stays_put(self):
        self.show_shelf()
        shelf = self.shelf
        shelf.choose(1)
        self.settle_shelf()
        shelf.key(SimpleNamespace(keysym='Up', state=0))
        self.assertEqual(shelf.target, 1)
        shelf.choose(21)
        self.settle_shelf()
        before = (shelf.target, shelf.offset, self.shelf_pose().col)
        shelf.key(SimpleNamespace(keysym='Down', state=0))
        self.settle_shelf()
        self.assertEqual((shelf.target, shelf.offset, self.shelf_pose().col), before)

    def test_left_right_keep_animation_and_scroll_by_row(self):
        layout = self.show_shelf()
        shelf = self.shelf
        self.assertEqual(layout.visible, 21)
        shelf.choose(0)
        self.settle_shelf()
        shelf.key(SimpleNamespace(keysym='Right', state=0))
        self.assertEqual(shelf.target, 1)
        self.assertIsNotNone(shelf.job)
        self.settle_shelf()
        self.assertEqual(self.shelf_pose().col, 1)
        shelf.choose(20)
        self.settle_shelf()
        shelf.key(SimpleNamespace(keysym='Right', state=0))
        self.assertEqual(shelf.target, 21)
        self.assertIsNotNone(shelf.job)
        self.settle_shelf()
        pose = self.shelf_pose()
        self.assertEqual(shelf.offset, 7.0)
        self.assertEqual((pose.row, pose.col), (2, 0))

    def test_rapid_keys_interrupt_and_keep_row_alignment(self):
        self.show_shelf()
        shelf = self.shelf
        shelf.choose(14)
        self.settle_shelf()
        shelf.key(SimpleNamespace(keysym='Down', state=0))
        shelf.key(SimpleNamespace(keysym='Up', state=0))
        shelf.key(SimpleNamespace(keysym='Down', state=0))
        shelf.key(SimpleNamespace(keysym='Down', state=0))
        self.settle_shelf()
        pose = self.shelf_pose()
        self.assertEqual(shelf.target, 21)
        self.assertEqual(shelf.offset % 7, 0)
        self.assertEqual(pose.col, 0)
        self.assertGreaterEqual(pose.row, 0)
        self.assertLess(pose.row, shelf.layout.rows)
        shelf.key(SimpleNamespace(keysym='Up', state=0))
        shelf.key(SimpleNamespace(keysym='Up', state=0))
        shelf.key(SimpleNamespace(keysym='Up', state=0))
        self.settle_shelf()
        self.assertEqual(shelf.target, 0)
        self.assertEqual(shelf.offset, 0.0)
        self.assertEqual(self.shelf_pose().col, 0)

    def test_density_change_keeps_target_visible_and_aligned(self):
        self.show_shelf()
        shelf = self.shelf
        shelf.choose(21)
        self.settle_shelf()
        shelf.nudge_density(0.2)
        self.root.update()
        pose = self.shelf_pose()
        self.assertEqual(shelf.offset % shelf.layout.per, 0)
        self.assertGreaterEqual(pose.row, 0)
        self.assertLess(pose.row, shelf.layout.rows)
        self.assertEqual(shelf.target, 21)
        shelf.nudge_density(-0.3)
        self.root.update()
        pose = self.shelf_pose()
        self.assertEqual(shelf.offset % shelf.layout.per, 0)
        self.assertGreaterEqual(pose.row, 0)
        self.assertLess(pose.row, shelf.layout.rows)

    def test_pending_shelf_moves_cross_rows_list_keeps_unit_steps(self):
        layout = self.show_shelf()
        shelf = self.shelf
        self.pane.nav_pending = True
        self.pane._nav_moves = []
        shelf.key(SimpleNamespace(keysym='Down', state=0))
        shelf.key(SimpleNamespace(keysym='Up', state=0))
        shelf.key(SimpleNamespace(keysym='Right', state=0))
        shelf.key(SimpleNamespace(keysym='Left', state=0))
        self.assertEqual(self.pane._nav_moves, [layout.per, -layout.per, 1, -1])
        self.pane.nav_pending = False
        self.app.views.select(False)
        self.pane.nav_pending = True
        self.pane._nav_moves = []
        self.pane.on_list_key(SimpleNamespace(keysym='Down', state=0, char=''))
        self.pane.on_list_key(SimpleNamespace(keysym='Up', state=0, char=''))
        self.assertEqual(self.pane._nav_moves, [1, -1])
        self.pane.nav_pending = False

    def test_pending_replay_uses_queued_row_stride(self):
        layout = self.show_shelf()
        shelf = self.shelf
        shelf.choose(0)
        self.settle_shelf()
        self.pane.nav_pending = True
        self.pane._nav_moves = []
        shelf.key(SimpleNamespace(keysym='Down', state=0))
        shelf.key(SimpleNamespace(keysym='Down', state=0))
        self.assertEqual(self.pane._nav_moves, [layout.per, layout.per])
        moves, self.pane._nav_moves = self.pane._nav_moves, []
        self.pane.nav_pending = False
        rows = self.pane.list.curselection()
        minimum = 1
        row = rows[0] if rows else minimum
        for delta in moves:
            row = min(self.pane.list.size() - 1, max(minimum, row + delta))
        self.pane.list.selection_clear(0, 'end')
        self.pane.list.selection_set(row)
        self.pane.list.activate(row)
        self.pane.selection_changed()
        self.settle_shelf()
        self.assertEqual(shelf.target, 2 * layout.per)
        self.assertEqual(self.shelf_pose().col, 0)


if __name__ == '__main__':
    unittest.main()
