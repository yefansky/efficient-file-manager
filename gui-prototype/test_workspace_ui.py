"""Interaction checks for both layouts, without touching the user's active session."""
import os
from pathlib import Path
import tempfile
import tkinter as tk
from types import SimpleNamespace
import unittest
from unittest.mock import patch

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

    def test_daily_columns_and_native_target(self):
        pane = self.pane
        self.assertEqual(pane.heading.label.winfo_rootx(), pane.list.winfo_rootx())
        self.assertEqual(pane.column_name.winfo_rootx(), pane.list.winfo_rootx())
        self.assertEqual(pane.path_row.winfo_rootx(), pane.search_row.winfo_rootx())
        self.assertEqual(pane.path_row.winfo_width(), pane.search_row.winfo_width())
        if os.name == 'nt':
            import ctypes
            from ctypes import wintypes
            user = ctypes.WinDLL('user32')
            self.assertFalse(user.IsWindowEnabled(wintypes.HWND(pane.margins.body.winfo_id())))
            target = user.ChildWindowFromPointEx
            target.argtypes = [wintypes.HWND, wintypes.POINT, wintypes.UINT]
            target.restype = wintypes.HWND
            # CWP_SKIPDISABLED must find the real Listbox, even on the text itself.
            self.assertEqual(target(pane.list.winfo_id(), wintypes.POINT(16, 54), 2),
                             pane.list.winfo_id())
        self.assertGreaterEqual(pane.list.bbox(1)[3], 24)
        self.assertEqual(pane.list.winfo_height() % (pane.list.bbox(1)[3]+1), 0)
        self.assertGreaterEqual(pane.margins.bar.winfo_width(), 12)
        self.assertIn('thumb', pane.margins.bar.identify(7, 10))

    def test_multi_select_after_scroll_and_badges(self):
        pane = self.pane
        pane.list.yview_moveto(.45)
        self.root.update()
        first = pane.list.nearest(25)
        def click(target, row, state, when):
            _, top, _, height = pane.list.bbox(row)
            for seq in ('<ButtonPress-1>', '<ButtonRelease-1>'):
                target.event_generate(seq, x=16, y=top+height//2, state=state, time=when)
            self.root.update()
        click(pane.margins.left, first, 0, 1000)
        click(pane.margins.right, first+2, 1, 2000)
        self.assertEqual(pane.list.curselection(), tuple(range(first, first+3)))
        click(pane.list, first+1, 4, 3000)
        pane.apply_vcs_status(pane.nav_generation, pane.current_path, {'\0': 'clean'})
        self.root.update()
        self.assertEqual(pane.list.curselection(), (first, first+2))
        self.assertIn('✓', pane.list.get(first))
        self.assertTrue(any(key[:2] == ('badge', 'clean') for key in pane.margins.icons))
        self.assertFalse(any('✓' in text for text, _, _ in pane.margins.lines))

    def test_directory_preview_and_return(self):
        pane = self.app.right
        self.app.set_active(pane)
        pane.list.selection_set(1)
        pane.list.activate(1)
        self.app.mode_button_action()
        preview = self.app.preview
        pump(self.root, lambda: getattr(preview, '_directory_view', None))
        self.assertIn('条目00.md', preview.get('1.0', 'end'))
        self.assertEqual(len(preview.image_names()), 45)
        self.assertEqual(len(preview._directory_icons), 1)
        self.app.apply_theme('石墨')
        self.root.update()
        self.assertEqual(len(preview.image_names()), 45)
        self.assertEqual(self.app.mode_button._art_key[:2], ('dual', '双栏'))
        self.assertEqual(self.app.mode_button._art_key[5][0], 'F3')
        self.app.mode_button_action()
        self.root.update()
        self.assertEqual(self.app.mode_button._art_key[:2], ('single', '单栏'))
        self.assertEqual(self.app.mode_button._art_key[5][0], 'F3')
        self.assertTrue(self.app.left.list.winfo_ismapped())

    def test_directory_tabs_hit_boxes_after_collapsing_and_resizing(self):
        pane = self.pane
        for index in range(2, 23):
            pane.tab_bar.add(tk.Frame(pane.tab_bar), text=f'文件夹 {index}')
        self.root.geometry('760x540+10000+10000')
        for _ in range(2):
            pane.heading.button.invoke()
            self.root.update()
            bar = pane.tab_bar
            self.assertEqual(len(bar._boxes), 22)
            self.assertEqual({key[-1] for key in bar._tab_shapes}, {True, False})
            self.assertGreaterEqual(len(bar.find_all()), 2*len(bar._boxes))
            i = next(n for n, box in enumerate(bar._boxes) if box[1] > 0)
            x, y, width, height = bar.bbox(i)
            self.assertEqual(bar.index(f'@{int(x+width/2)},{int(y+height/2)}'), i)
            pane.heading.button.invoke()
            self.root.update()
            self.assertFalse(bar.winfo_ismapped())

    def test_toolbar_follows_custom_shortcuts_without_stale_aliases(self):
        app = self.app
        before = app.shortcuts
        remap = dict(before, toggle_mode='Ctrl+U', switch_pane='Alt+K', copy='F4',
                     move='Alt+V', plugin='Ctrl+L', theme='Alt+T')
        app._install_shortcuts(remap)
        app.refresh_shortcut_labels(before)
        self.root.geometry('1680x760+10000+10000')
        self.root.update()
        self.assertFalse(app.navigation_keys)
        self.assertNotIn('F4', app.switch_button.cget('text'))
        self.assertNotIn('Alt+T', self.pane.heading.button._hint)
        for widget in app.toolbar.items:
            name = getattr(widget, '_tool_icon', None)
            expected = {'mode': 'Ctrl+U', 'switch': 'Alt+K', 'copy': 'F4', 'move': 'Alt+V',
                        'plugins': 'Ctrl+L', 'settings': 'F1'}.get(name)
            if expected:
                self.assertIn(expected, widget._art_key[5][0])
        self.assertEqual(app.theme_key._art_key[5][0], 'Alt+T')
        app.mode_button.invoke()
        self.root.update()
        self.assertEqual(app.mode_button._art_key[:2], ('dual', '双栏'))
        self.assertEqual(app.mode_button._art_key[5][0], 'Ctrl+U')
        self.assertNotIn('Tab', app.switch_button.cget('text'))
        app.show_reading()
        self.root.update()
        self.assertEqual(app.mode_button._art_key[:2], ('return', '文件列表'))

    def test_filter_keeps_selected_entries_and_current_row(self):
        pane = self.pane
        pane.list.selection_clear(0, 'end')
        pane.list.selection_set(3, 5)
        pane.list.activate(4)
        pane.toggle_filter()
        self.assertEqual(pane.list.curselection(), (3, 4, 5))
        pane.toggle_filter()
        pane.query.set('1')
        self.root.update()
        pane.list.selection_clear(0, 'end')
        pane.list.selection_set(11, 13)
        pane.list.activate(12)
        for _ in range(2):
            pane.toggle_filter()
            self.assertEqual(pane.selected().name, '条目11.md')
            self.assertEqual(len(pane.list.curselection()), 3)

    def test_double_click_on_both_margins_opens_the_exact_row_once(self):
        pane = self.pane
        pane.list.yview_moveto(.42)
        self.root.update()
        for n, strip in enumerate((pane.margins.left, pane.margins.right)):
            with patch.object(self.app, 'open_file') as opened:
                for stamp in (1000, 1100):
                    for event in ('<ButtonPress-1>', '<ButtonRelease-1>'):
                        strip.event_generate(event, x=15, y=64, time=stamp+n*2000)
                        self.root.update()
                    strip.event_generate('<Motion>', x=16, y=65, time=stamp+n*2000+10)
                row = pane.list.nearest(64)
                opened.assert_called_once_with(pane.entries[pane.visible_indices[row-1]].path)

    def test_quick_clicks_across_refresh_or_modifiers_do_not_open_files(self):
        pane = self.pane
        strip = pane.margins.left
        with patch.object(self.app, 'open_file') as opened:
            for when, state in ((1000, 0), (1100, 1), (1200, 0), (1300, 0)):
                if when == 1300:
                    pane.render_entries()
                    self.root.update()
                for event in ('<ButtonPress-1>', '<ButtonRelease-1>'):
                    strip.event_generate(event, x=15, y=64, time=when, state=state)
                    self.root.update()
            opened.assert_not_called()
