"""Focus spacing, depth and hit geometry for the floating shelf."""
from types import SimpleNamespace
import os
from pathlib import Path
import tempfile
import unittest

from shelf_layout import on_canvas, plan, pose_at, visible_span


def _temp_root():
    return os.environ.get('TEMP') or os.environ.get('TMP') or tempfile.gettempdir()


def _visible(layout, count, offset=0.0):
    items = []
    for i in visible_span(offset, layout, count):
        pose = pose_at(i, offset, layout)
        if on_canvas(pose, layout):
            items.append((i, pose))
    return items


def _cards(placed):
    return {card.i: card for card in placed}


def _gap(left, right):
    return (right.x - right.a) - (left.x + left.a)


def _row_cards(placed, row, group=0):
    cards = [card for card in placed
             if round(card.pose.row) == row and card.pose.group == group]
    cards.sort(key=lambda card: card.pose.col)
    return cards


class FocusPlaceTests(unittest.TestCase):
    def setUp(self):
        from shelf_focus import BACK, FRONT, place_visible
        self.place_visible = place_visible
        self.back = BACK
        self.front = FRONT
        self.layout = plan(580, 680, 40, 1.0)
        self.count = 40
        self.visible = _visible(self.layout, self.count)

    def place(self, weights, layout=None, visible=None):
        layout = self.layout if layout is None else layout
        visible = self.visible if visible is None else visible
        return self.place_visible(visible, layout, weights)

    def test_other_rows_recede_without_leaving_pose_columns(self):
        placed = _cards(self.place({0: 1.0}))
        idle = self.layout.a * self.back
        for i, pose in self.visible:
            if round(pose.row) == 0:
                continue
            card = placed[i]
            self.assertAlmostEqual(card.a, idle, places=4)
            self.assertLess(card.y, pose.y + 0.2)
            self.assertLess(abs(card.x - pose.x), 0.08 * self.layout.a)
            self.assertLess(abs(card.y - pose.y), 0.08 * self.layout.a)

    def test_focus_enlarges_and_comes_forward(self):
        pose = pose_at(3, 0, self.layout)
        card = _cards(self.place({3: 1.0}))[3]
        idle = _cards(self.place({3: 1.0}))[2]
        self.assertGreaterEqual(card.a, self.layout.a * 1.38)
        self.assertLessEqual(card.a, self.layout.a * 1.50)
        self.assertAlmostEqual(idle.a, self.layout.a * self.back, places=4)
        ratio = card.a / idle.a
        self.assertGreaterEqual(ratio, 1.40)
        self.assertLessEqual(ratio, 1.50)
        self.assertLess(card.x, pose.x - 0.04 * self.layout.a)
        self.assertGreater(card.y, pose.y + 0.04 * self.layout.a)
        self.assertLess(idle.y, pose_at(2, 0, self.layout).y + 0.01)
        self.assertLess(idle.a, self.layout.a)

    def test_selected_has_side_gaps_and_unselected_stay_compact(self):
        placed = self.place({3: 1.0})
        row = _row_cards(placed, 0)
        focused = next(card for card in row if card.i == 3)
        left = next(card for card in row if card.i == 2)
        right = next(card for card in row if card.i == 4)
        idle_gap = _gap(row[0], row[1])
        self.assertGreater(_gap(left, focused), idle_gap + 5.0)
        self.assertGreater(_gap(focused, right), idle_gap + 5.0)
        self.assertLess(idle_gap, 8.0)
        self.assertGreaterEqual(idle_gap, -3.6)
        for a, b in zip(row, row[1:]):
            if focused in (a, b):
                continue
            self.assertLess(_gap(a, b), 8.0)
            self.assertGreaterEqual(_gap(a, b), -3.6)

    def test_first_and_last_keep_outer_and_inner_gaps(self):
        layout = self.layout
        first_pose = pose_at(0, 0, layout)
        first_row = _row_cards(self.place({0: 1.0}), 0)
        first = first_row[0]
        self.assertGreaterEqual(first.x - first.a, 2.99)
        self.assertGreater(_gap(first, first_row[1]), 5.0)
        self.assertGreaterEqual(first.x, first_pose.x - 0.08 * layout.a - 0.6)
        last_index = min(layout.per, self.count) - 1
        last_pose = pose_at(last_index, 0, layout)
        last_row = _row_cards(self.place({last_index: 1.0}), 0)
        last = last_row[-1]
        self.assertLessEqual(last.x + last.a, layout.width - 3.0)
        self.assertGreater(_gap(last_row[-2], last), 5.0)
        self.assertLessEqual(last.x, last_pose.x + 0.02 * layout.a)
        self.assertGreater(last.y, last_pose.y + 0.02 * layout.a)

    def test_cards_stay_in_pane_and_do_not_cover_neighbors(self):
        layout = self.layout
        for focus in (0, 3, 6, 10):
            placed = self.place({focus: 1.0})
            for card in placed:
                self.assertGreaterEqual(card.x - card.a, 0.99, card.i)
                self.assertLessEqual(card.x + card.a, layout.width - 0.99, card.i)
                self.assertGreaterEqual(card.y - card.half - 0.50 * card.a, layout.header - 2.0)
                self.assertLessEqual(card.y + card.half + 0.50 * card.a,
                                     layout.height - layout.footer + 2.0)
            rows = {}
            for card in placed:
                rows.setdefault((round(card.pose.row), card.pose.group), []).append(card)
            for group in rows.values():
                group.sort(key=lambda card: card.x)
                for left, right in zip(group, group[1:]):
                    self.assertGreaterEqual(_gap(left, right), -3.6)

    def test_groups_do_not_collide(self):
        layout = plan(1852, 1814, 80, 1.0)
        self.assertEqual(layout.groups, 2)
        visible = _visible(layout, 80)
        placed = self.place({6: 1.0}, layout, visible)
        left = [card for card in placed if card.pose.group == 0 and round(card.pose.row) == 0]
        right = [card for card in placed if card.pose.group == 1 and round(card.pose.row) == 0]
        self.assertTrue(left and right)
        self.assertLess(max(card.x + card.a for card in left),
                        min(card.x - card.a for card in right) - 4.0)

    def test_weight_handover_is_smooth(self):
        from shelf_focus import card_half
        start = _cards(self.place({0: 1.0}))
        mid = _cards(self.place({0: 0.5, 1: 0.5}))
        end = _cards(self.place({1: 1.0}))
        self.assertAlmostEqual(mid[0].a, card_half(self.layout.a, 0.5), delta=0.6)
        self.assertAlmostEqual(mid[1].a, card_half(self.layout.a, 0.5), delta=0.6)
        self.assertGreater(start[0].a, mid[0].a)
        self.assertGreater(end[1].a, mid[1].a)
        self.assertLess(abs(mid[0].x - start[0].x), abs(end[0].x - start[0].x) + 1.0)
        near = _cards(self.place({0: 0.52, 1: 0.48}))
        cross = _cards(self.place({0: 0.48, 1: 0.52}))
        self.assertLess(abs(near[0].x - mid[0].x), 4.0)
        self.assertLess(abs(near[1].a - mid[1].a), 1.0)
        self.assertLess(abs(cross[0].x - mid[0].x), 4.0)
        self.assertLess(abs(cross[1].x - mid[1].x), 4.0)

    def test_row_switch_does_not_jump(self):
        row_end = self.layout.per - 1
        next_row = self.layout.per
        start = _cards(self.place({row_end: 1.0}))
        mid = _cards(self.place({row_end: 0.5, next_row: 0.5}))
        end = _cards(self.place({next_row: 1.0}))
        near = _cards(self.place({row_end: 0.48, next_row: 0.52}))
        for index in (row_end, next_row, 0, next_row + 1):
            self.assertLess(abs(near[index].x - mid[index].x), 3.0, index)
            self.assertLess(abs(near[index].y - mid[index].y), 2.0, index)
            self.assertLess(abs(near[index].a - mid[index].a), 1.0, index)
        self.assertLess(abs(mid[row_end].a - start[row_end].a),
                        abs(end[row_end].a - start[row_end].a) + 0.4)
        self.assertGreater(start[row_end].a, end[row_end].a)
        self.assertGreater(end[next_row].a, start[next_row].a)
        fade = _cards(self.place({row_end: 0.02}))
        rest = _cards(self.place({}))
        self.assertLess(abs(fade[row_end].x - rest[row_end].x), 2.5)
        self.assertLess(abs(fade[0].x - rest[0].x), 2.5)

    def test_long_name_room_follows_focus_scale(self):
        from shelf_cover import cover_width
        focused = _cards(self.place({3: 1.0}))[3]
        idle = _cards(self.place({3: 1.0}))[2]
        self.assertGreater(cover_width(focused.a, self.layout.name_w, focused.f),
                           cover_width(idle.a, self.layout.name_w, idle.f))
        self.assertGreater(focused.a, idle.a * 1.40)
        row = _row_cards(self.place({3: 1.0}), 0)
        focused_card = next(card for card in row if card.i == 3)
        neighbor = next(card for card in row if card.i == 4)
        name_right = focused_card.x + 0.86 * focused_card.a
        self.assertLess(name_right, neighbor.x - neighbor.a + 1.0)

    def test_visible_capacity_is_unchanged(self):
        placed = self.place({3: 1.0})
        self.assertEqual(len(placed), len(self.visible))
        self.assertEqual({card.i for card in placed}, {i for i, _ in self.visible})
        self.assertGreaterEqual(len(placed), self.layout.visible)


class FocusDrawTests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk
        from test_themes import Service, pump
        tmp = tempfile.TemporaryDirectory(dir=_temp_root())
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        names = [
            'alpha', 'beta-folder', 'gamma', 'delta',
            '很长的文件夹名称需要完整显示', 'epsilon', 'zeta-long-name',
            'row-two-a', 'row-two-b', 'row-two-c', 'row-two-d',
        ]
        for name in names:
            (self.base / name).mkdir()
        for i in range(24):
            (self.base / f'item-{i:02d}').mkdir()
        self.root = tk.Tk()
        self.root.withdraw()
        self.app = __import__('app').App(self.root, self.base, self.base, Service())
        self.addCleanup(self.app.close)
        self.pane = self.app.left
        self.shelf = self.pane.shelf
        self.pump = pump
        pump(self.root, lambda: self.pane.current_path and self.app.right.current_path)

    def show_shelf(self):
        self.app.views.select(True)
        self.root.geometry('1200x790')
        self.root.deiconify()
        self.root.update()
        self.pump(self.root, lambda: self.shelf.layout is not None and self.shelf.winfo_width() >= 10)
        self.pump(self.root, lambda: self.shelf.job is None)
        self.root.update()
        return self.shelf.layout

    def test_draw_and_hit_follow_focused_cards(self):
        from shelf_focus import BACK, FRONT
        layout = self.show_shelf()
        shelf = self.shelf
        shelf.choose(0)
        self.pump(self.root, lambda: shelf.job is None)
        self.root.update()
        cards = {item[0]: item for item in shelf.cards}
        self.assertIn(0, cards)
        focused = cards[0]
        self.assertGreater(focused[3], layout.a * 1.30)
        self.assertLessEqual(focused[3], layout.a * FRONT + 0.8)
        hit = shelf.hit(SimpleNamespace(x=focused[1], y=focused[2]))
        self.assertEqual(hit, 0)
        neighbor = cards[1]
        self.assertGreater((neighbor[1] - neighbor[3]) - (focused[1] + focused[3]), 4.0)
        hit_neighbor = shelf.hit(SimpleNamespace(x=neighbor[1], y=neighbor[2]))
        self.assertEqual(hit_neighbor, 1)
        other = next(item for item in shelf.cards if item[0] >= layout.per)
        from shelf_layout import pose_int
        pose = pose_int(other[0], int(shelf.offset + 1e-9), shelf.layout)
        self.assertAlmostEqual(other[3], layout.a * BACK, delta=1.2)
        self.assertLess(abs(other[1] - pose.x), 0.10 * layout.a)
        self.assertLess(abs(other[2] - pose.y), 0.10 * layout.a)

    def test_arrow_handover_moves_focus_gap(self):
        self.show_shelf()
        shelf = self.shelf
        shelf.choose(0)
        self.pump(self.root, lambda: shelf.job is None)
        before = {item[0]: item for item in shelf.cards}
        shelf.key(SimpleNamespace(keysym='Right', state=0))
        self.pump(self.root, lambda: shelf.job is None)
        self.root.update()
        after = {item[0]: item for item in shelf.cards}
        self.assertEqual(shelf.target, 1)
        self.assertGreater(after[1][3], after[0][3] + 4.0)
        gap_before = (before[1][1] - before[1][3]) - (before[0][1] + before[0][3])
        gap_after = (after[1][1] - after[1][3]) - (after[0][1] + after[0][3])
        self.assertGreater(gap_after, 4.0)
        self.assertGreater(gap_before, 4.0)


if __name__ == '__main__':
    unittest.main()
