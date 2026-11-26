import os
import tempfile
import unittest
from pathlib import Path
import tkinter as tk
from core import list_directory, locate, read_preview, MAX_PREVIEW_BYTES
from app import App

class PrototypeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT'])
        self.base = Path(self.tmp.name)
        self.left = self.base / '左侧 空格'; self.left.mkdir()
        self.right = self.base / '右侧'; self.right.mkdir()
        (self.left / '目录').mkdir()
        (self.left / 'Alpha.txt').write_text('alpha 中文', encoding='utf-8')
        (self.left / '阿尔法.txt').write_text('第二个', encoding='utf-8')

    def tearDown(self):
        self.tmp.cleanup()

    def test_listing_matching_and_empty(self):
        path, entries = list_directory(self.left)
        self.assertEqual(path, self.left.resolve())
        self.assertEqual(entries[0].name, '目录')
        self.assertEqual([entries[i].name for i in locate(entries, 'ALP')], ['Alpha.txt'])
        self.assertEqual([entries[i].name for i in locate(entries, '阿尔')], ['阿尔法.txt'])
        self.assertEqual(locate(entries, '无结果'), [])
        self.assertEqual(list_directory(self.right)[1], [])
        with self.assertRaises(OSError): list_directory(self.base / 'missing')

    def test_read_only_and_rejections(self):
        file = self.left / 'Alpha.txt'; before = file.read_bytes()
        self.assertEqual(read_preview(file)[0], 'alpha 中文')
        self.assertEqual(file.read_bytes(), before)
        binary = self.left / 'binary'; binary.write_bytes(b'\x00\x01')
        with self.assertRaises(ValueError): read_preview(binary)
        large = self.left / 'large'; large.write_bytes(b'x' * (MAX_PREVIEW_BYTES + 1))
        with self.assertRaises(ValueError): read_preview(large)
        invalid = self.left / 'invalid'; invalid.write_bytes(b'\xff')
        with self.assertRaises(ValueError): read_preview(invalid)

    def test_hidden_window_state_and_multiple_tabs(self):
        root = tk.Tk(); root.withdraw()
        try:
            app = App(root, self.left, self.right); root.update_idletasks()
            self.assertEqual(Path(app.left.path.get()), self.left.resolve())
            self.assertEqual(Path(app.right.path.get()), self.right.resolve())
            app.left.query.set('alpha'); self.assertEqual(len(app.left.matches), 1)
            app.left.query.set('无结果'); self.assertEqual(len(app.left.matches), 0)
            app.left.query.set(''); self.assertEqual(app.left.count.cget('text'), '')
            app.left.navigate(self.left / '目录')
            self.assertEqual(Path(app.right.path.get()), self.right.resolve())
            app.left.path.set(str(self.base / 'missing'))
            self.assertFalse(app.left.navigate(app.left.path.get()))
            self.assertEqual(Path(app.left.path.get()), (self.left / '目录').resolve())
            app.left.path.set(str(self.base / 'missing'))
            app.left.up()
            self.assertEqual(Path(app.left.path.get()), self.left.resolve())
            app.open_file(self.left / 'Alpha.txt'); app.open_file(self.left / '阿尔法.txt')
            self.assertEqual(len(app.notebook.tabs()), 2)
            app.open_file(self.left / 'Alpha.txt'); self.assertEqual(len(app.notebook.tabs()), 2)
            app.show_panels()
        finally:
            root.destroy()

if __name__ == '__main__': unittest.main(verbosity=2)
