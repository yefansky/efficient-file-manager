"""Workspace layout checks on an isolated Windows desktop, without user focus.

Set PROTOTYPE_TEST_ROOT to an existing G: drive test directory. Menus are
exercised without posting a native popup; physical menu opening is not tested.
"""
import ctypes
from ctypes import wintypes
import gc
import os
import queue
import tempfile
import threading
import time
import tkinter as tk
from tkinter import ttk
import traceback
import unittest
from unittest.mock import patch
import uuid
from pathlib import Path

from app import App
from core import list_directory


class Service:
    def list_directory(self, path): return list_directory(path)
    def close(self): pass


def descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from descendants(child)


def settle(root, seconds=.5):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        root.update()
        time.sleep(.01)


@unittest.skipUnless(os.name == 'nt', 'requires a private Windows desktop')
class WorkspaceLayoutTests(unittest.TestCase):
    def _run_on_desktop(self, check):
        user32 = ctypes.WinDLL('user32', use_last_error=True)
        user32.CreateDesktopW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p,
                                          wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
        user32.CreateDesktopW.restype = wintypes.HANDLE
        user32.SetThreadDesktop.argtypes = [wintypes.HANDLE]
        user32.SetThreadDesktop.restype = wintypes.BOOL
        user32.CloseDesktop.argtypes = [wintypes.HANDLE]
        desktop = user32.CreateDesktopW('PrivateBrainLayout_' + uuid.uuid4().hex,
                                        None, None, 0, 0x01ff, None)
        if not desktop: self.fail(f'CreateDesktopW failed: {ctypes.get_last_error()}')
        results = queue.Queue()

        def check_workspace():
            root = None
            try:
                if not user32.SetThreadDesktop(desktop):
                    raise OSError(ctypes.get_last_error(), 'SetThreadDesktop failed')
                with tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT']) as temp:
                    base = Path(temp); left = base / 'left'; right = base / 'right'
                    left.mkdir(); right.mkdir()
                    for directory in (left, right):
                        for name in ('1.txt', '2.txt', '3.txt', '4.txt', '5.txt'):
                            (directory/name).write_text('keyboard navigation\n'*100, encoding='utf8')
                    root = tk.Tk()
                    with patch.dict(os.environ, {'YAZI_GUI_SESSION': ''}):
                        app = App(root, left, right, Service())
                    try:
                        check(app, root)
                        results.put(None)
                    finally:
                        app.close(); root = None
            except BaseException:
                results.put(traceback.format_exc())
                if root is not None:
                    try: root.destroy()
                    except Exception: pass

        # A destroyed Tk root may still be part of a reference cycle. Collect
        # each interpreter's cycles on its owner thread, including earlier
        # tests' roots, before handing control to another thread.
        def work():
            try:
                check_workspace()
            finally:
                gc.collect()

        gc.collect()
        thread = threading.Thread(target=work, daemon=True)
        thread.start(); thread.join(60)
        try:
            self.assertFalse(thread.is_alive(), 'private-desktop test timed out')
            self.assertIsNone(results.get_nowait())
        finally:
            if not thread.is_alive(): user32.CloseDesktop(desktop)

    def test_layout_and_menu_commands(self):
        self._run_on_desktop(self._check_layout)

    def _check_layout(self, app, root):
        for theme in ('石墨', '纸白', '暖纸'):
            app.apply_theme(theme)
            for width in (760, 1200):
                for zoom in (100, 150):
                    root.geometry(f'{width}x500')
                    app.zoom_controller.set(zoom, persist=False)
                    settle(root)
                    # At very small screen heights, the app respects the
                    # screen limit and cannot guarantee a useful list height.
                    if root.winfo_screenheight() >= (850 if width == 760 and zoom == 150 else 700):
                        for pane in (app.left, app.right):
                            assert pane.search.winfo_ismapped(), (theme, width, zoom, 'search hidden')
                            assert pane.list.winfo_height() >= 50, (theme, width, zoom, pane.list.winfo_height())
                            x = pane.list.winfo_rootx()
                            assert pane.heading.label.winfo_rootx() == x == pane.column_name.winfo_rootx(), (theme, width, zoom, 'name alignment')
                            assert pane.path_row.winfo_width() == pane.search_row.winfo_width(), (theme, width, zoom, 'rail widths')
                    if zoom == 100 and root.winfo_fpixels('1i') < 100:
                        assert app.toolbar.winfo_height() <= 45, (width, theme, 'toolbar wrapped')
                    for child in descendants(root):
                        if not child.winfo_ismapped() or not isinstance(child, (tk.Button, tk.Menubutton, ttk.Combobox)):
                            continue
                        x, y = child.winfo_rootx(), child.winfo_rooty()
                        w, h = child.winfo_width(), child.winfo_height()
                        parent = child.master
                        px, py = parent.winfo_rootx(), parent.winfo_rooty()
                        pw, ph = parent.winfo_width(), parent.winfo_height()
                        assert x >= px and y >= py and x + w <= px + pw + 1 and y + h <= py + ph + 1, (theme, width, zoom, str(child), 'clipped')
                        assert w >= child.winfo_reqwidth() - 2, (theme, width, zoom, str(child), 'text clipped')
        menus = [c for c in descendants(root) if isinstance(c, tk.Menubutton)
                 and c.cget('text') in ('标签 ▾', '比较 ▾')]
        assert sorted(c.cget('text') for c in menus) == ['标签 ▾', '标签 ▾', '比较 ▾']
        for button in menus:
            assert str(button.cget('takefocus')) == '1'
            menu = button.nametowidget(button.cget('menu'))
            root.tk.call(menu.cget('postcommand'))
            count = menu.index('end') + 1
            assert count == (2 if button.cget('text') == '标签 ▾' else 3)
            previous = app.shortcuts.copy()
            try:
                for action, value in previous.items():
                    if value in ('Ctrl+T', 'Ctrl+W', 'Ctrl+Shift+1', 'Ctrl+Shift+2', 'Ctrl+Shift+0'):
                        app.shortcuts[action] = 'Ctrl+J'
                root.tk.call(menu.cget('postcommand'))
                assert all('Ctrl+J' in menu.entrycget(i, 'label') for i in range(count))
            finally:
                app.shortcuts = previous
            called = []
            for i in range(count):
                assert menu.entrycget(i, 'command')
                menu.entryconfigure(i, command=lambda index=i: called.append(index))
                menu.invoke(i)
            assert called == list(range(count))

    def test_continuous_keys_across_panes_reading_and_settings(self):
        self._run_on_desktop(self._check_keyboard)

    def _check_keyboard(self, app, root):
        left, right = app.left, app.right
        errors = []
        root.report_callback_exception = lambda kind, value, tb: errors.append(str(value))
        root.geometry('1200x760')
        settle(root)
        # Acquire focus once, on a separate desktop. Subsequent events must
        # reach the correct widget without any intervening mouse or focus calls.
        left.list.focus_force()
        def press(*keys):
            for key in keys:
                root.event_generate('<' + key + '>')
                settle(root, .04)
                self.assertEqual(errors, [])

        def loaded(pane):
            end = time.monotonic() + 4
            while pane.nav_pending and time.monotonic() < end:
                settle(root, .03)
            self.assertFalse(pane.nav_pending)

        loaded(left)
        loaded(right)
        press('Down', 'Down', 'F3', 'Tab')
        self.assertIs(root.focus_get(), app.preview)
        self.assertTrue(app.preview_heading.focused)
        press('Escape')
        self.assertFalse(app.preview_heading.focused)
        press('F4', 'Down')
        self.assertIs(root.focus_get(), right.list)
        self.assertEqual(right.list.curselection(), (1,))
        press('F3', 'Tab', 'Alt-t')
        self.assertTrue(left.heading.expanded)
        press('Alt-t', 'Alt-v', 'Right')
        self.assertIs(root.focus_get(), left.shelf)
        self.assertEqual(left.list.curselection(), (3,))
        with patch.object(app, 'start_operation') as start:
            press('F5', 'F6')
            self.assertEqual([call.args[0] for call in start.call_args_list], ['copy', 'move'])
        press('Control-s', 'Control-s')
        self.assertEqual(left.list.curselection(), (3,))
        press('Control-f', 'KeyPress-2')
        root.iconify()
        settle(root, .15)
        root.deiconify()
        settle(root, .25)
        self.assertIs(root.focus_get(), left.search)
        press('KeyPress-3', 'F1')
        self.assertIsInstance(root.focus_get(), ttk.Treeview)
        press('Return')
        self.assertIsInstance(root.focus_get(), tk.Entry)
        self.assertTrue(root.focus_get().get())
        press('Escape')
        self.assertIs(root.focus_get(), left.search)
        self.assertEqual(left.query.get(), '23')
        press('Escape', 'Alt-v', 'Control-l')
        self.assertIs(root.focus_get(), left.path_entry)
        press('Return')
        loaded(left)
        self.assertIs(root.focus_get(), left.list)
        press('Alt-h', 'Down', 'Escape', 'Alt-d', 'Down', 'Escape')
        self.assertIs(root.focus_get(), left.list)
        press('Down', 'Return')
        first = root.focus_get()
        self.assertIsInstance(first, tk.Text)
        press('Escape', 'Down', 'Return')
        second = root.focus_get()
        self.assertIsInstance(second, tk.Text)
        self.assertIsNot(first, second)
        press('Control-Tab')
        self.assertIs(root.focus_get(), first)
        press('Control-w')
        self.assertIs(root.focus_get(), second)
        press('Escape', 'F3', 'Control-Shift-Y')
        loaded(right)
        self.assertTrue(right.list.winfo_ismapped())
        self.assertFalse(left.list.winfo_ismapped())
        self.assertIs(root.focus_get(), right.list)
        before = right.list.curselection()[0]
        press('Up')
        self.assertEqual(right.list.curselection(), (before-1,))
        # A delayed directory refresh cannot interrupt subsequent editing.
        press('Control-r', 'Control-f')
        loaded(right)
        self.assertIs(root.focus_get(), right.search)
        press('Escape')
        self.assertIs(root.focus_get(), right.list)

        # Follow the Enter hint while the preview itself owns the keyboard.
        parent = right.current_path
        folder = parent / 'child'
        folder.mkdir()
        press('Control-r')
        loaded(right)
        press(*(['Up'] * right.list.size()), 'Down')
        self.assertEqual(right.selected().path, folder)
        press('Tab')
        self.assertIs(root.focus_get(), app.preview)
        press('Return')
        loaded(right)
        self.assertEqual(right.current_path, folder)
        self.assertIs(root.focus_get(), right.list)
        press('BackSpace')
        loaded(right)
        self.assertEqual(right.current_path, parent)
        self.assertIs(root.focus_get(), right.list)
        press('Down')
        self.assertEqual(right.list.curselection(), (2,))



if __name__ == '__main__': unittest.main(verbosity=2)
