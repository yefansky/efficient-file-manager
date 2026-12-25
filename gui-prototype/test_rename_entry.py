"""Rename validation, case-only changes and name copying."""
import os
import tempfile
import unittest
from pathlib import Path

from rename_entry import RenameError, names_text, rename_path, selection_span, validate_new_name


def temp_root():
    return tempfile.TemporaryDirectory(dir=os.environ.get('TEMP') or os.environ['PROTOTYPE_TEST_ROOT'])


class RenameEntryTests(unittest.TestCase):
    def test_file_selects_stem_directory_selects_full_name(self):
        self.assertEqual(selection_span('报告 最终.txt', False), (0, 5))
        self.assertEqual(selection_span('archive.tar.gz', False), (0, 11))
        self.assertEqual(selection_span('.gitignore', False), (0, 10))
        self.assertEqual(selection_span('资料目录', True), (0, 4))

    def test_rejects_invalid_reserved_and_traversal_names(self):
        for name in ('', '  a', 'a  ', '.', '..', 'a/b', 'a\\b', 'a:b', 'a?.txt', 'CON', 'nul.txt', 'end.'):
            with self.subTest(name=name), self.assertRaises(RenameError):
                validate_new_name(name)
        self.assertEqual(validate_new_name('中文 & 名称.txt'), '中文 & 名称.txt')

    def test_rename_refuses_overwrite_and_allows_case_only(self):
        with temp_root() as temp:
            root = Path(temp)
            source = root / 'Old Name.txt'
            source.write_text('keep', encoding='utf-8')
            other = root / 'taken.txt'
            other.write_text('other', encoding='utf-8')
            with self.assertRaises(RenameError):
                rename_path(source, 'taken.txt')
            self.assertEqual(source.read_text(encoding='utf-8'), 'keep')
            renamed = rename_path(source, 'OLD NAME.txt')
            self.assertEqual(renamed.name, 'OLD NAME.txt')
            self.assertTrue(renamed.exists())
            self.assertEqual(renamed.read_text(encoding='utf-8'), 'keep')
            folder = root / 'Folder'
            folder.mkdir()
            moved = rename_path(folder, 'folder')
            self.assertEqual(moved.name, 'folder')
            self.assertTrue(moved.is_dir())

    def test_copy_names_keeps_extensions_and_order(self):
        text = names_text([Path('左 侧.txt'), Path('资料目录'), Path('a.b.c')])
        self.assertEqual(text, '左 侧.txt\n资料目录\na.b.c')
        with self.assertRaises(RenameError):
            names_text([])


if __name__ == '__main__':
    unittest.main(verbosity=2)
