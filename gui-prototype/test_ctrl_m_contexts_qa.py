"""Verify actual mode transitions under Tk events on a private desktop."""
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

from app import App
from test_backspace_native import Service, pump


@unittest.skipUnless(os.name == 'nt', 'requires private Windows desktop')
class ModeContextQA(unittest.TestCase):
    def test_mode_changes_from_list_search_and_preview(self):
        user32 = ctypes.WinDLL('user32', use_last_error=True)
        user32.CreateDesktopW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
        user32.CreateDesktopW.restype = wintypes.HANDLE
        user32.SetThreadDesktop.argtypes = [wintypes.HANDLE]
        user32.CloseDesktop.argtypes = [wintypes.HANDLE]
        desktop = user32.CreateDesktopW('ModeContext_' + uuid.uuid4().hex, None, None, 0, 0x1ff, None)
        self.assertTrue(desktop)
        result = queue.Queue()
        def work():
            root = None
            try:
                if not user32.SetThreadDesktop(desktop):
                    raise OSError(ctypes.get_last_error(), 'SetThreadDesktop')
                with tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT']) as tmp:
                    left, right = Path(tmp)/'left', Path(tmp)/'right'
                    left.mkdir(); right.mkdir(); (left/'sample.md').write_text('# 预览\n[link](https://example.com)', encoding='utf-8')
                    root = tk.Tk(); app = App(root, left, right, Service())
                    pump(root, lambda: app.left.current_path == left and app.right.current_path == right)
                    for widget in (app.left.list, app.left.search):
                        widget.focus_force(); root.update()
                        widget.event_generate('<KeyPress-m>', state=4, when='now'); root.update()
                        assert app.focus_mode, f'failed to enter focus from {widget}'
                        app.active.list.focus_force(); root.update()
                        app.active.list.event_generate('<KeyPress-m>', state=4, when='now'); root.update()
                        assert not app.focus_mode, 'failed to return to dual'
                    app.left.list.selection_set(1); app.toggle_focus_mode(); root.update()
                    app.preview.focus_force(); root.update()
                    app.preview.event_generate('<KeyPress-m>', state=4, when='now'); root.update()
                    assert not app.focus_mode, 'failed to return to dual from preview'
                    app.close(); root = None
                result.put(None)
            except BaseException:
                result.put(traceback.format_exc())
                if root is not None:
                    try: root.destroy()
                    except Exception: pass
        thread = threading.Thread(target=work, daemon=True); thread.start(); thread.join(40)
        try:
            self.assertFalse(thread.is_alive(), 'test timed out')
            self.assertIsNone(result.get_nowait())
        finally:
            if not thread.is_alive(): user32.CloseDesktop(desktop)


if __name__ == '__main__': unittest.main(verbosity=2)
