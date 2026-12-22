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


def settle(root):
    end = time.monotonic() + .5
    while time.monotonic() < end:
        root.update()
        time.sleep(.01)


@unittest.skipUnless(os.name == 'nt', 'requires a private Windows desktop')
class WorkspaceLayoutTests(unittest.TestCase):
    def test_layout_and_menu_commands(self):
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
                    root = tk.Tk(); app = App(root, left, right, Service())
                    try:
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
        thread.start(); thread.join(30)
        try:
            self.assertFalse(thread.is_alive(), 'private-desktop test timed out')
            self.assertIsNone(results.get_nowait())
        finally:
            if not thread.is_alive(): user32.CloseDesktop(desktop)


if __name__ == '__main__': unittest.main(verbosity=2)
