"""Private-desktop Tk dispatch checks; no input to the user's desktop."""
import ctypes
from ctypes import wintypes
import os
import queue
import tempfile
import threading
import tkinter as tk
import traceback
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from app import App
from shortcut_settings import DEFAULTS
from test_backspace_native import Service, pump


@unittest.skipUnless(os.name == 'nt', 'requires Windows')
class ShortcutDispatchQA(unittest.TestCase):
    def test_shortcuts_reach_handlers_across_focus_contexts(self):
        user32 = ctypes.WinDLL('user32', use_last_error=True)
        user32.CreateDesktopW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p,
                                          wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
        user32.CreateDesktopW.restype = wintypes.HANDLE
        user32.SetThreadDesktop.argtypes = [wintypes.HANDLE]
        user32.CloseDesktop.argtypes = [wintypes.HANDLE]
        desktop = user32.CreateDesktopW('ShortcutQA_' + uuid.uuid4().hex, None, None, 0, 0x01ff, None)
        self.assertTrue(desktop)
        result = queue.Queue()
        def work():
            try:
                if not user32.SetThreadDesktop(desktop):
                    raise OSError(ctypes.get_last_error(), 'SetThreadDesktop failed')
                with tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT']) as temp:
                    base = Path(temp); left = base/'left'; right = base/'right'
                    left.mkdir(); right.mkdir()
                    root = tk.Tk(); app = App(root, left, right, Service())
                    try:
                        pump(root, lambda: app.left.current_path == left and app.right.current_path == right)
                        received = []
                        handlers = {action: (lambda e, action=action: received.append(action)) for action in DEFAULTS}
                        with patch.object(app, '_shortcut_handlers', return_value=handlers):
                            app._install_shortcuts(DEFAULTS)
                        button = tk.Button(root, text='fixture'); button.pack()
                        cases = [('F2', 'switch_pane'), ('F4', 'switch_pane'), ('F3', 'toggle_mode'), ('F5', 'copy'), ('F6', 'move'),
                                 ('Control-KeyPress-m', 'toggle_mode'), ('Control-KeyPress-f', 'search'),
                                 ('Control-KeyPress-s', 'filter'), ('Control-KeyPress-r', 'refresh'),
                                 ('Control-KeyPress-t', 'pin_tab'), ('Control-KeyPress-w', 'close_tab'),
                                 ('Control-KeyPress-Tab', 'next_tab'), ('Shift-KeyPress-F10', 'context'),
                                 ('Control-Shift-KeyPress-1', 'compare_first'),
                                 ('Control-KeyPress-0', 'zoom_reset'), ('Control-KeyPress-equal', 'zoom_in'),
                                 ('Control-KeyPress-minus', 'zoom_out'), ('Alt-KeyPress-d', 'drive'),
                                 ('Alt-KeyPress-h', 'theme')]
                        failures = []
                        for widget in (app.left.list, button, app.left.search, app.preview):
                            if widget is app.preview:
                                app.toggle_focus_mode(); root.update()
                            for key, expected in cases:
                                for lock_state in (0, 8):
                                    widget.focus_force(); root.update(); received.clear()
                                    assert root.focus_get() is widget, f'focus not acquired: {widget}'
                                    state = lock_state | (4 if 'Control-' in key else 0) | (1 if 'Shift-' in key else 0) | (0x20000 if 'Alt-' in key else 0)
                                    widget.event_generate('<' + key + '>', state=state, when='now'); root.update()
                                    if expected not in received:
                                        failures.append((str(widget), key, state, tuple(received)))
                        # A dynamically created reading surface must receive the
                        # same binding, and a setting change must remove the old
                        # widget-level binding as well as the root binding.
                        reader = tk.Text(root); reader.pack(); reader.configure(state='disabled')
                        app.bind_reading_back(reader)
                        reader.focus_force(); root.update(); received.clear()
                        reader.event_generate('<Control-KeyPress-Tab>', state=4, when='now'); root.update()
                        if 'next_tab' not in received:
                            failures.append(('reading', 'Control-Tab', 4, tuple(received)))
                        changed = dict(DEFAULTS); changed['next_tab'] = 'Ctrl+G'
                        with patch.object(app, '_shortcut_handlers', return_value=handlers):
                            app._install_shortcuts(changed)
                        for widget in (app.preview, reader):
                            widget.focus_force(); root.update(); received.clear()
                            widget.event_generate('<Control-KeyPress-Tab>', state=4, when='now'); root.update()
                            if 'next_tab' in received:
                                failures.append((str(widget), 'stale Control-Tab', 4, tuple(received)))
                            received.clear()
                            widget.event_generate('<Control-KeyPress-g>', state=4, when='now'); root.update()
                            if 'next_tab' not in received:
                                failures.append((str(widget), 'new Control-G', 4, tuple(received)))
                        edit = tk.Text(root); edit.pack(); edit.focus_force(); root.update()
                        edit.insert('1.0', 'abc'); edit.event_generate('<KeyPress-BackSpace>', when='now'); root.update()
                        if edit.get('1.0', 'end-1c') != 'ab':
                            failures.append(('editable Text', 'BackSpace', 0, 'did not edit'))
                        result.put(failures)
                    finally: app.close()
            except BaseException:
                result.put(traceback.format_exc())
        thread = threading.Thread(target=work, daemon=True); thread.start(); thread.join(30)
        user32.CloseDesktop(desktop)
        self.assertFalse(thread.is_alive())
        failures = result.get_nowait()
        self.assertEqual(failures, [])


if __name__ == '__main__': unittest.main()
