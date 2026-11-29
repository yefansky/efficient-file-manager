"""Exercise shortcut effects using real Tk widgets on a private Windows desktop."""
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import queue
import tempfile
import threading
import tkinter as tk
import traceback
import unittest
import uuid
from unittest.mock import patch

from app import App
from test_backspace_native import Service, pump


@unittest.skipUnless(os.name == 'nt', 'requires a private Windows desktop')
class ShortcutBehaviorQA(unittest.TestCase):
    def test_navigation_tabs_and_modes(self):
        user32 = ctypes.WinDLL('user32', use_last_error=True)
        user32.CreateDesktopW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p,
                                          wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
        user32.CreateDesktopW.restype = wintypes.HANDLE
        user32.SetThreadDesktop.argtypes = [wintypes.HANDLE]
        user32.SetThreadDesktop.restype = wintypes.BOOL
        user32.CloseDesktop.argtypes = [wintypes.HANDLE]
        desktop = user32.CreateDesktopW('PrivateBrainQA_' + uuid.uuid4().hex, None, None, 0, 0x1ff, None)
        self.assertTrue(desktop)
        result = queue.Queue()

        def worker():
            root = None
            try:
                if not user32.SetThreadDesktop(desktop):
                    raise OSError(ctypes.get_last_error(), 'SetThreadDesktop')
                with tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT']) as tmp:
                    base = Path(tmp); left = base / 'left'; right = base / 'right'; child = left / 'child'
                    child.mkdir(parents=True); right.mkdir(); (child / 'sample.txt').write_text('qa', encoding='utf-8')
                    root = tk.Tk(); app = App(root, left, right, Service())
                    try:
                        pump(root, lambda: app.left.current_path == left and app.right.current_path == right)
                        pane = app.left; pane.list.focus_force(); root.update()
                        def key(name, state=0):
                            focus = root.focus_get(); assert focus is not None
                            focus.event_generate('<KeyPress-' + name + '>', state=state, when='now'); root.update()

                        # Ctrl+T duplicates the current path into a new independent tab.
                        key('t', 4)
                        pump(root, lambda: pane.tab_index == 1 and pane.current_path == left and not pane.nav_pending)
                        assert len(pane.tab_states) == 2
                        pane.tab_states[0]['pinned'] = True
                        pane.list.selection_clear(0, 'end'); pane.list.selection_set(1); pane.list.activate(1)
                        key('Right')
                        pump(root, lambda: pane.current_path == child and not pane.nav_pending)
                        assert len(pane.tab_states) == 2
                        key('Tab', 4)
                        pump(root, lambda: pane.current_path == left and not pane.nav_pending)
                        with patch('app.messagebox.askyesno', return_value=False) as confirmation:
                            key('w', 4)
                            assert confirmation.call_count == 1 and len(pane.tab_states) == 2
                            assert pane.current_path == left
                        key('Tab', 4)
                        pump(root, lambda: pane.current_path == child and not pane.nav_pending)
                        key('w', 4)
                        pump(root, lambda: len(pane.tab_states) == 1 and pane.current_path == left and not pane.nav_pending)
                        # An attempt to close the last pinned tab must not remove it.
                        key('w', 4); assert len(pane.tab_states) == 1
                        key('F4'); assert app.active is app.right
                        key('F4'); assert app.active is pane
                        key('m', 4); assert app.focus_mode
                        key('m', 4); assert not app.focus_mode
                        key('r', 4); pump(root, lambda: pane.current_path == left and not pane.nav_pending)
                        result.put(None)
                    finally:
                        app.close(); root = None
            except BaseException:
                result.put(traceback.format_exc())
                if root is not None:
                    try: root.destroy()
                    except Exception: pass

        thread = threading.Thread(target=worker, daemon=True); thread.start(); thread.join(40)
        try:
            self.assertFalse(thread.is_alive(), 'private desktop test timed out')
            self.assertIsNone(result.get_nowait())
        finally:
            if not thread.is_alive(): user32.CloseDesktop(desktop)


if __name__ == '__main__': unittest.main(verbosity=2)
