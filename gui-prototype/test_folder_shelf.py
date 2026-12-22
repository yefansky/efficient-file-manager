"""Exercise the real Tk workspace with an isolated directory service."""
from types import SimpleNamespace
import os
from pathlib import Path
import tempfile
import tkinter as tk
import unittest

from app import App
from test_themes import Service, pump


class ShelfTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT'])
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
        self.assertEqual(shelf.rows, [2, 3])
        shelf.cards = [(1, 200, 65, 40, 25)]
        event = SimpleNamespace(x=200, y=65)
        shelf.click(event)
        self.assertEqual(pane.selected().name, 'beta')
        self.assertEqual(shelf.target, 1)
        shelf.open_card(event)
        pump(self.root, lambda: pane.current_path == self.base/'beta')
        self.assertFalse(shelf.rows)
        pane.up()
        pump(self.root, lambda: pane.current_path == self.base)
        self.assertEqual(pane.selected().name, 'beta')
        self.assertEqual(shelf.rows[shelf.target], pane.list.curselection()[0])

    def test_pending_navigation_and_tab_reset(self):
        pane, shelf = self.pane, self.shelf
        shelf.cards = [(1, 200, 65, 40, 25)]
        before = pane.list.curselection()
        pane.nav_pending = True
        shelf.click(SimpleNamespace(x=200, y=65))
        self.assertEqual(pane.list.curselection(), before)
        pane.nav_pending = False
        pane.load_tab(0)
        self.assertFalse(shelf.rows)
        pump(self.root, lambda: pane.current_path == self.base)
        self.assertEqual(len(shelf.rows), 4)
