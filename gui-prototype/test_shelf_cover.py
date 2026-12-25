"""Perspective cover-caption geometry, wrapping and cache checks."""
import math
import tkinter as tk
import unittest

from PIL import Image

from shelf_cover import (CACHE_LIMIT, CoverInk, cover_caption, cover_measure, map_plane,
                         raster_count, raster_cover, reset_raster_count)
from shelf_layout import CARD_H, SLOPE
from shelf_names import cover_lines, file_suffix, shorten


def _ink_points(image, alpha=40):
    pixels = image.load()
    width, height = image.size
    points = []
    for y in range(height):
        for x in range(width):
            if pixels[x, y][3] >= alpha:
                points.append((x, y))
    return points


def _column_centers(image, alpha=80):
    pixels = image.load()
    width, height = image.size
    centers = []
    for y in range(height):
        xs = [x for x in range(width) if pixels[x, y][3] >= alpha]
        if xs:
            centers.append((sum(xs) / len(xs), y, min(xs), max(xs)))
    return centers


def _baseline_slope(image, alpha=70):
    pixels = image.load()
    width, height = image.size
    samples = []
    for x in range(width):
        ys = [y for y in range(height) if pixels[x, y][3] >= alpha]
        if ys:
            samples.append((x, max(ys)))
    if len(samples) < 8:
        return None
    n = len(samples)
    sx = sum(x for x, _ in samples)
    sy = sum(y for _, y in samples)
    sxx = sum(x * x for x, _ in samples)
    sxy = sum(x * y for x, y in samples)
    denom = n * sxx - sx * sx
    if abs(denom) < 1e-6:
        return None
    return (n * sxy - sx * sy) / denom


class CoverGeometryTests(unittest.TestCase):
    def test_plane_map_keeps_vertical_columns_and_shears_rows(self):
        mask = Image.new('L', (40, 24), 0)
        for y in range(4, 20):
            mask.putpixel((8, y), 255)
            mask.putpixel((31, y), 255)
        for x in range(8, 32):
            mask.putpixel((x, 18), 255)
        mapped = map_plane(mask, SLOPE, CARD_H)
        pixels = mapped.load()
        left_stem = []
        right_stem = []
        for y in range(mapped.height):
            if pixels[8, y] >= 80:
                left_stem.append(8)
            xs = [x for x in range(mapped.width) if pixels[x, y] >= 80]
            if xs and max(xs) >= 30:
                right_stem.append(max(xs))
        self.assertGreater(len(left_stem), 8)
        self.assertGreater(len(right_stem), 8)
        self.assertEqual(set(left_stem), {8})
        self.assertLessEqual(max(right_stem) - min(right_stem), 1)
        bottoms = []
        for x in range(10, 30):
            ys = [y for y in range(mapped.height) if pixels[x, y] >= 80]
            if ys:
                bottoms.append((x, max(ys)))
        slope = (bottoms[-1][1] - bottoms[0][1]) / (bottoms[-1][0] - bottoms[0][0])
        self.assertAlmostEqual(slope, SLOPE, delta=0.12)

    def test_raster_stems_stay_vertical_unlike_rotation(self):
        sprite = raster_cover(['H'], 28, fill='#ffffff')
        self.assertIsNotNone(sprite)
        pixels = sprite.load()
        width, height = sprite.size
        lefts = []
        for y in range(height // 5, height // 2):
            xs = [x for x in range(width) if pixels[x, y][3] >= 90]
            if xs:
                lefts.append(min(xs))
        self.assertGreater(len(lefts), 4)
        self.assertLessEqual(max(lefts) - min(lefts), 2)
        slope = _baseline_slope(sprite)
        self.assertIsNotNone(slope)
        self.assertAlmostEqual(slope, SLOPE, delta=0.18)
        rotated = sprite.rotate(-math.degrees(math.atan(SLOPE)), expand=True,
                                resample=Image.Resampling.BICUBIC)
        rot = rotated.load()
        rot_lefts = []
        for y in range(rotated.height // 5, rotated.height // 2):
            xs = [x for x in range(rotated.width) if rot[x, y][3] >= 90]
            if xs:
                rot_lefts.append(min(xs))
        self.assertGreater(max(rot_lefts) - min(rot_lefts), max(lefts) - min(lefts) + 2)

    def test_chinese_caption_keeps_the_cover_slope(self):
        sprite = raster_cover(['资料归档'], 16)
        slope = _baseline_slope(sprite)
        self.assertIsNotNone(slope)
        self.assertAlmostEqual(slope, SLOPE, delta=0.22)
        points = _ink_points(sprite)
        self.assertGreater(len(points), 40)


class CoverNameTests(unittest.TestCase):
    def test_long_names_keep_head_and_tail(self):
        measure = cover_measure(12)
        name = 'very-long-archive-name-for-shelf.txt'
        text = shorten(name, measure, 90, file_suffix(name, False))
        self.assertTrue(text.endswith('.txt'))
        self.assertIn('…', text)
        self.assertTrue(text.startswith('very'))
        lines = cover_lines(name, measure, 70, False)
        self.assertLessEqual(len(lines), 2)
        joined = ''.join(lines)
        self.assertTrue(joined.startswith('very') or '…' in joined)

    def test_short_chinese_name_stays_intact(self):
        self.assertEqual(cover_lines('资料', cover_measure(13), 120, True), ['资料'])

    def test_compact_cover_prefers_one_head_tail_line(self):
        measure = cover_measure(10)
        lines = cover_caption('00-alpha', measure, 36, True, two_line=False)
        self.assertEqual(len(lines), 1)
        self.assertTrue(measure(lines[0]) <= 36)
        long_name = 'very-long-archive-name-for-shelf.txt'
        short = cover_caption(long_name, measure, 70, False, two_line=False)[0]
        self.assertTrue(short.endswith('.txt'))
        self.assertIn('…', short)
        self.assertTrue(short.startswith('very'))


class CoverCacheTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.ink = CoverInk(self.root, limit=8)
        reset_raster_count()

    def tearDown(self):
        self.ink.clear()
        self.root.destroy()

    def test_repeated_scroll_frames_reuse_the_same_sprite(self):
        first = self.ink.sprite(['项目验收'], 13, '#ffffff')
        after_first = raster_count()
        self.ink.begin_frame()
        second = self.ink.sprite(['项目验收'], 13, '#ffffff')
        self.assertIs(first, second)
        self.assertEqual(raster_count(), after_first)
        self.assertEqual(after_first, 1)

    def test_cache_stays_bounded(self):
        self.ink.begin_frame()
        held = []
        for index in range(20):
            self.ink.begin_frame()
            held.append(self.ink.sprite([f'n{index}'], 12, '#ffffff'))
        self.assertLessEqual(len(self.ink), 8)
        self.assertLessEqual(CACHE_LIMIT, 256)


if __name__ == '__main__':
    unittest.main()
