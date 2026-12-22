"""Interaction checks for both layouts, without touching the user's active session."""
import os
from pathlib import Path
import tempfile
import tkinter as tk
from types import SimpleNamespace
import unittest

from app import App
from test_themes import Service, pump


class WorkspaceUITests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT'])
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.left = self.base / '工作区'
        self.left.mkdir()
        for index in range(45):
            (self.left / f'条目{index:02}.md').touch()
        self.root = tk.Tk()
        self.root.geometry('1200x760+10000+10000')
        self.app = App(self.root, self.left, self.base, Service())
        self.root.geometry('1200x760+10000+10000')
        self.addCleanup(self.app.close)
        self.pane = self.app.left
        pump(self.root, lambda: self.pane.current_path and self.app.right.current_path)
        self.root.update()

    def test_toggle_tabs_and_views(self):
        pane = self.pane
        self.assertIn('工作区', pane.heading.label['text'])
        self.assertFalse(pane.tab_bar.winfo_ismapped())
        pane.heading.button.invoke()
        self.root.update()
        self.assertTrue(pane.tab_bar.winfo_ismapped())
        pane.heading.button.invoke()
        self.app.views.select(True)
        self.root.update()
        self.assertFalse(pane.columns.winfo_ismapped())
        self.assertFalse(pane.margins.left.winfo_ismapped())
        self.app.views.select(False)
        self.root.update()
        self.assertTrue(pane.columns.winfo_ismapped())
        self.assertTrue(pane.margins.right.winfo_ismapped())

    def test_path_edit_cancel_and_parent_link(self):
        pane = self.pane
        pane.trail.click(SimpleNamespace(x=pane.trail.winfo_width()-1))
        self.assertFalse(pane.trail.winfo_manager())
        pane.path.set('unfinished')
        pane.trail.cancel(None)
        self.assertEqual(pane.path.get(), str(self.left))
        pane.trail.show()
        self.root.update()
        left, right, path, _ = pane.trail.segments[-1]
        self.assertEqual(path, self.base)
        pane.trail.click(SimpleNamespace(x=(left+right)//2))
        pump(self.root, lambda: pane.current_path == self.base)
        self.assertEqual(pane.heading.label['text'], self.base.name)

    def test_icon_click_after_scroll(self):
        pane = self.pane
        pane.list.yview_moveto(.45)
        self.root.update()
        row = pane.list.nearest(35)
        for seq in ('<ButtonPress-1>', '<ButtonRelease-1>'):
            pane.margins.left.event_generate(seq,x=18,y=35)
        self.root.update()
        self.assertEqual(pane.list.curselection(),(row,))
        self.assertEqual(pane.selected().name, f'条目{row-1:02}.md')

    def test_rounded_controls_follow_theme_and_focus(self):
        pane = self.pane
        for name in ('暖纸', '石墨', '纸白'):
            self.app.apply_theme(name)
            self.root.update()
            palette = self.app.palette
            self.assertEqual(pane._corner_style[:2], (palette['page'],palette['surface']))
            self.assertEqual(pane.search_row._corner_style[:2], (palette['surface'],palette['control']))
            self.app.set_active(self.app.right)
            self.assertEqual(pane.title._corner_style[1], palette['control'])
            self.app.set_active(pane)
            self.assertEqual(pane.title._corner_style[1], palette['primary'])
            self.assertEqual(len(pane._edges), 4)
        self.app.views.buttons[1]._edges[0].event_generate('<ButtonRelease-1>')
        self.root.update()
        self.assertTrue(pane.shelf.winfo_ismapped())
        self.app.views.buttons[0].invoke()
        self.root.update()
        self.assertTrue(pane.shelf.bar.winfo_ismapped())
        self.assertFalse(self.app.right.shelf.bar.winfo_ismapped())
