"""Rendering and input invariants for the daily Windows workspace."""
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from workspace_icons import EXTENSIONS, artwork, badge, file_kind, symbol, text_tile
from workspace_ui import elide


class WorkspaceIconTests(unittest.TestCase):
    def test_case_and_folder_precedence(self):
        item = SimpleNamespace(path=Path('sample.JPG'), is_dir=True)
        self.assertEqual(file_kind(item), 'folder')
        item.is_dir = False
        for ext, expected in (('.jpeg', 'image'), ('.JpG', 'image'), ('.WAV', 'audio'),
                              ('.Mp4', 'video'), ('.mD', 'markdown'), ('.xlsx', 'sheet'),
                              ('.tar.gz', 'archive'), ('.ps1', 'terminal'), ('', 'file')):
            item.path = Path('sample'+ext)
            self.assertEqual(file_kind(item), expected)

    def test_distinct_controls_and_inner_file_marks(self):
        commands = ('copy', 'move', 'compare', 'search', 'filter', 'settings', 'console',
                    'plugins', 'shelf', 'list', 'preview', 'single', 'dual', 'return', 'switch', 'more', 'tabs', 'up')
        tiles = [symbol(command, '#223344', 20) for command in commands]
        self.assertEqual(len(set(t.tobytes() for t in tiles)), len(tiles))
        for tile in tiles:
            self.assertTrue(tile.getbbox())
            self.assertEqual(tile.size, (20, 20))
        icons = [artwork(kind, 22) for kind in (*EXTENSIONS, 'folder', 'file')]
        # Distinguish the white marks even when the colored base is ignored.
        shapes = {bytes(1 if min(r, g, b, a) >= 185 else 0 for r, g, b, a in tile.getdata())
                  for tile in icons}
        self.assertGreaterEqual(len(shapes), 17)
        states = ('modified', 'clean', 'added', 'conflict', 'unknown', 'untracked', 'ignored', 'deleted')
        self.assertEqual(len({badge(s, 14).tobytes() for s in states}), len(states))

    def test_long_name_keeps_version_and_native_unicode_fallback(self):
        label = elide('界面与交互细节说明第十五轮 - 1223.pdf', 14, len)
        self.assertTrue(label.startswith('界面'))
        self.assertTrue(label.endswith('223.pdf'))
        self.assertLessEqual(len(label), 14)
        self.assertIsNone(text_tile('日本語と😊', '#112233', 14))
        with patch('workspace_icons._face', side_effect=OSError):
            self.assertIsNone(text_tile('中文.md', '#112233', 14))


if __name__ == '__main__':
    unittest.main()
