"""Layout and caption checks for the multi-row floating shelf."""
import tkinter as tk
from tkinter import font
import unittest

from shelf_layout import (CARD_H, SELECT, SLOPE, SPAN, on_canvas, plan, pose_at,
                          pose_int, rack_end, visible_span)
from shelf_names import caption_lines, cover_lines, file_suffix, shorten


def _selected_box(pose, layout):
    a = layout.a * SELECT
    half = a * CARD_H
    x = pose.x + 0.05 * layout.a
    y = pose.y + 0.05 * layout.a
    return (x - a, y - half - SLOPE * a, x + a, y + half + SLOPE * a)


class LayoutTests(unittest.TestCase):
    def test_dual_pane_targets_three_rows_of_seven(self):
        layout = plan(550, 515, 80, 1.0)
        self.assertEqual(layout.groups, 1)
        self.assertEqual(layout.per, SPAN)
        self.assertGreaterEqual(layout.rows, 3)
        self.assertGreaterEqual(layout.visible, 21)
        self.assertGreaterEqual(layout.a, 26)

    def test_wide_pane_uses_two_groups_and_seventy_slots(self):
        layout = plan(1852, 1814, 80, 1.0)
        self.assertEqual(layout.groups, 2)
        self.assertEqual(layout.per, 14)
        self.assertGreaterEqual(layout.rows, 5)
        self.assertGreaterEqual(layout.visible, 70)
        self.assertGreaterEqual(layout.a, 40)

    def test_density_changes_capacity_without_leaving_the_pane(self):
        sparse = plan(550, 515, 80, 0.8)
        dense = plan(550, 515, 80, 1.4)
        self.assertGreaterEqual(sparse.a, dense.a)
        self.assertGreaterEqual(dense.visible, sparse.visible)
        self.assertLessEqual(dense.rows * dense.row_h, 515)

    def test_rack_slides_only_after_the_seventh_item(self):
        self.assertEqual(rack_end(6, 0, 40, 21), 0)
        self.assertEqual(rack_end(7, 0, 40, 21), 1)
        self.assertEqual(rack_end(3, 0, 12, 21), 0)
        pose = pose_int(8, 1, plan(550, 515, 40, 1.0))
        self.assertEqual((pose.row, pose.col, pose.group), (1, 0, 0))

    def test_visible_span_stays_near_the_offset(self):
        layout = plan(550, 515, 80, 1.0)
        span = visible_span(4, layout, 80)
        self.assertLessEqual(len(span), layout.visible + 3)
        self.assertIn(4, span)
        self.assertNotIn(79, span)

    def test_default_pane_fills_width_with_readable_cards(self):
        layout = plan(550, 515, 80, 1.0)
        first = pose_int(0, 0, layout)
        last = pose_int(SPAN - 1, 0, layout)
        used = (last.x + layout.a) - (first.x - layout.a)
        self.assertEqual(layout.rows, 3)
        self.assertEqual(layout.visible, 21)
        self.assertGreaterEqual(layout.font_size, 11)
        self.assertGreaterEqual(layout.a, 30)
        self.assertGreaterEqual(used, 500)
        self.assertGreaterEqual(layout.dx, 1.88 * layout.a)
        self.assertLessEqual(layout.name_w, layout.dx - 4)
        self.assertLess(last.y, first.y)
        top = _selected_box(pose_at(SPAN - 1, 0, layout), layout)[1]
        bottom = _selected_box(pose_at(layout.visible - SPAN, 0, layout), layout)[3]
        self.assertGreaterEqual(top, layout.header)
        self.assertLessEqual(bottom, layout.height - layout.footer)

    def test_wide_pane_spreads_fourteen_cards_across_both_groups(self):
        layout = plan(1852, 1814, 200, 1.0)
        left = pose_int(0, 0, layout)
        right = pose_int(13, 0, layout)
        used = (right.x + layout.a) - (left.x - layout.a)
        self.assertEqual(layout.per, 14)
        self.assertGreaterEqual(layout.visible, 70)
        self.assertGreaterEqual(used, 1700)
        self.assertAlmostEqual(layout.dx / layout.a, 2.0, delta=0.25)
        self.assertLess(pose_int(6, 0, layout).y, left.y)

    def test_last_row_stays_on_canvas_and_the_next_row_does_not(self):
        for size, count in (((550, 515), 80), ((1852, 1814), 200)):
            layout = plan(size[0], size[1], count, 1.0)
            for index in range(layout.visible):
                self.assertTrue(on_canvas(pose_at(index, 0, layout), layout), index)
            leaked = pose_at(layout.visible, 0, layout)
            self.assertGreaterEqual(leaked.row, layout.rows)
            self.assertFalse(on_canvas(leaked, layout))

    def test_density_can_grow_and_shrink_without_dropping_the_focus(self):
        sparse = plan(550, 515, 80, 0.8)
        normal = plan(550, 515, 80, 1.0)
        dense = plan(550, 515, 80, 1.4)
        self.assertGreater(sparse.a, normal.a)
        self.assertGreater(normal.a, dense.a)
        self.assertGreaterEqual(dense.visible, sparse.visible)
        wide_sparse = plan(1852, 1814, 80, 0.8)
        wide_dense = plan(1852, 1814, 80, 1.4)
        self.assertGreater(wide_sparse.a, wide_dense.a)
        for layout in (sparse, normal, dense, wide_sparse, wide_dense):
            self.assertTrue(on_canvas(pose_at(0, 0, layout), layout))
            last = min(layout.visible, 80) - 1
            self.assertTrue(on_canvas(pose_at(last, 0, layout), layout))


class NameTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.face = font.Font(self.root, family='Microsoft YaHei UI', size=-12, weight='bold')

    def tearDown(self):
        self.root.destroy()

    def test_short_names_stay_intact(self):
        self.assertEqual(cover_lines('alpha', self.face.measure, 120, False), ['alpha'])
        self.assertEqual(cover_lines('资料', self.face.measure, 120, True), ['资料'])

    def test_long_file_keeps_head_tail_and_suffix(self):
        name = 'very-long-archive-name-for-shelf.txt'
        text = shorten(name, self.face.measure, 90, file_suffix(name, False))
        self.assertTrue(text.endswith('.txt'))
        self.assertIn('…', text)
        self.assertTrue(text.startswith('very'))
        lines = cover_lines(name, self.face.measure, 70, False)
        self.assertLessEqual(len(lines), 2)
        self.assertTrue(any(line.endswith('.txt') or '.txt' in line or '…' in line for line in lines))

    def test_selected_caption_prefers_the_full_name(self):
        name = '项目验收材料-最终版'
        lines = caption_lines(name, self.face.measure, 240, 2)
        self.assertEqual(''.join(lines), name)


if __name__ == '__main__':
    unittest.main()
