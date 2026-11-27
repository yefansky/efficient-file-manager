"""Real Tk key events on an isolated Windows desktop; never steals user focus."""
import ctypes
from ctypes import wintypes
import os
import queue
import tempfile
import threading
import time
import tkinter as tk
import traceback
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from app import App
from core import list_directory


class Service:
    def list_directory(self, path): return list_directory(path)
    def close(self): pass


def pump(root, predicate, timeout=6):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        root.update()
        if predicate(): return
        time.sleep(.01)
    raise AssertionError('state did not converge')


@unittest.skipUnless(os.name == 'nt', 'requires a private Windows desktop')
class NativeBackspaceTests(unittest.TestCase):
    def test_real_key_dispatch_and_navigation(self):
        user32 = ctypes.WinDLL('user32', use_last_error=True)
        user32.CreateDesktopW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p,
                                          wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
        user32.CreateDesktopW.restype = wintypes.HANDLE
        user32.SetThreadDesktop.argtypes = [wintypes.HANDLE]
        user32.SetThreadDesktop.restype = wintypes.BOOL
        user32.CloseDesktop.argtypes = [wintypes.HANDLE]
        desktop = user32.CreateDesktopW('PrivateBrainTest_' + uuid.uuid4().hex,
                                        None, None, 0, 0x01ff, None)
        if not desktop: self.fail(f'CreateDesktopW failed: {ctypes.get_last_error()}')
        result = queue.Queue()
        def work():
            root = None
            try:
                if not user32.SetThreadDesktop(desktop):
                    raise OSError(ctypes.get_last_error(), 'SetThreadDesktop failed')
                with tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT']) as temp:
                    base = Path(temp); left = base / 'left'; right = base / 'right'
                    left.mkdir(); right.mkdir(); (left / 'sample.txt').write_text('x', encoding='utf-8')
                    root = tk.Tk(); app = App(root, left, right, Service())
                    try:
                        pump(root, lambda: app.left.current_path == left and app.right.current_path == right)
                        pane = app.left
                        # Mouse selection must transfer focus out of a search input.
                        pane.search.focus_force(); root.update()
                        pane.list.event_generate('<ButtonPress-1>', x=8, y=8, when='now')
                        pane.list.event_generate('<ButtonRelease-1>', x=8, y=8, when='now')
                        root.update()
                        assert root.focus_get() is pane.list, 'list click failed to take focus'
                        pane.list.event_generate('<KeyPress-BackSpace>', when='now'); root.update()
                        pump(root, lambda: pane.current_path == base and not pane.nav_pending)
                        pane.navigate(left); pump(root, lambda: pane.current_path == left and not pane.nav_pending)
                        pane.list.focus_force(); root.update()
                        assert root.focus_get() is pane.list
                        pane.list.event_generate('<KeyPress-BackSpace>', when='now'); root.update()
                        pump(root, lambda: pane.current_path == base)
                        assert app.right.current_path == right

                        # Tk key dispatch into the right pane under Caps
                        # Lock and Num Lock state bits.
                        other = app.right
                        for state in (0x2, 0x8, 0x10):
                            other.list.focus_force(); root.update()
                            assert root.focus_get() is other.list and app.active is other
                            with patch.object(other, 'up', wraps=other.up) as up:
                                other.list.event_generate('<KeyPress-BackSpace>', state=state, when='now')
                                root.update()
                                pump(root, lambda: other.current_path == base and not other.nav_pending)
                                assert up.call_count == 1, up.call_count
                            assert pane.current_path == base
                            other.navigate(right)
                            pump(root, lambda: other.current_path == right and not other.nav_pending)

                        # Alt+Backspace is a different shortcut and must not
                        # navigate, whether list or toolbar holds focus.
                        other.list.focus_force(); root.update()
                        other.list.event_generate('<KeyPress-BackSpace>', state=0x20000, when='now')
                        root.update()
                        assert other.current_path == right and not other.nav_pending
                        alt_button = tk.Button(root, text='alt test'); alt_button.pack()
                        alt_button.focus_force(); root.update()
                        alt_button.event_generate('<KeyPress-BackSpace>', state=0x20000, when='now')
                        root.update()
                        assert other.current_path == right and not other.nav_pending
                        alt_button.destroy()
                        app.set_active(pane)
                        pane.navigate(left); pump(root, lambda: pane.current_path == left and not pane.nav_pending)
                        pane.search.focus_force(); root.update(); pane.search.insert(0, 'ab')
                        pane.search.event_generate('<KeyPress-BackSpace>', state=0x8, when='now'); root.update()
                        assert pane.query.get() == 'a' and pane.current_path == left
                        pane.search.event_generate('<KeyPress-Escape>', when='now'); root.update()
                        assert pane.query.get() == '' and root.focus_get() is pane.list
                        pane.list.event_generate('<KeyPress-BackSpace>', when='now'); root.update()
                        pump(root, lambda: pane.current_path == base)

                        pane.navigate(left); pump(root, lambda: pane.current_path == left and not pane.nav_pending)
                        pane.new_tab(); assert pane.tab_states[pane.tab_index]['pinned']
                        app.toggle_focus_mode(); pane.list.focus_force(); root.update()
                        pane.list.event_generate('<KeyPress-BackSpace>', when='now'); root.update()
                        pump(root, lambda: pane.current_path == base and not pane.nav_pending)
                        assert app.focus_mode and any(state['path'] == left and state['pinned'] for state in pane.tab_states)
                        # Moving back again from the pinned location switches
                        # to the existing parent tab rather than duplicating it.
                        existing_count = len(pane.tab_states)
                        pinned_index = next(i for i, state in enumerate(pane.tab_states) if state['path'] == left and state['pinned'])
                        pane.tab_bar.select(pinned_index)
                        pump(root, lambda: pane.current_path == left and not pane.nav_pending)
                        pane.list.focus_force(); root.update()
                        pane.list.event_generate('<KeyPress-BackSpace>', when='now'); root.update()
                        pump(root, lambda: pane.current_path == base and not pane.nav_pending)
                        assert len(pane.tab_states) == existing_count
                        # A toolbar control can hold focus after a mouse click;
                        # Backspace still applies to the active pane.
                        pane.navigate(left); pump(root, lambda: pane.current_path == left and not pane.nav_pending)
                        button = tk.Button(root, text='test'); button.pack()
                        button.focus_force(); root.update()
                        assert root.focus_get() is button
                        button.event_generate('<KeyPress-BackSpace>', state=0x8, when='now'); root.update()
                        pump(root, lambda: pane.current_path == base and not pane.nav_pending)
                        button.destroy()

                        # Reproduce the reported path exactly with a fake directory
                        # service: no user directory or files are accessed.
                        reported = Path(r'G:\private_brain\实验室\yazi-work\yazi')
                        expected = Path(r'G:\private_brain\实验室\yazi-work')
                        with patch.object(app.service, 'list_directory', side_effect=lambda path: (Path(path), [])), \
                             patch.object(app, 'submit_vcs_status'):
                            pane.navigate(reported)
                            pump(root, lambda: pane.current_path == reported and not pane.nav_pending)
                            pane.list.focus_force(); root.update()
                            pane.list.event_generate('<KeyPress-BackSpace>', when='now'); root.update()
                            pump(root, lambda: pane.current_path == expected and not pane.nav_pending)
                            assert str(pane.current_path) == str(expected)
                        result.put(None)
                    finally:
                        app.close(); root = None
            except BaseException:
                result.put(traceback.format_exc())
                if root is not None:
                    try: root.destroy()
                    except Exception: pass
        thread = threading.Thread(target=work, daemon=True)
        thread.start(); thread.join(30)
        try:
            self.assertFalse(thread.is_alive(), 'private-desktop test timed out')
            self.assertIsNone(result.get_nowait())
        finally:
            if not thread.is_alive(): user32.CloseDesktop(desktop)


if __name__ == '__main__': unittest.main(verbosity=2)
