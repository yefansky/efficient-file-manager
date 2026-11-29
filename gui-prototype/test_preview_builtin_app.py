"""End-to-end preview worker and Tk image presentation on an isolated desktop."""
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

from PIL import Image
from app import App
from test_backspace_native import Service, pump


@unittest.skipUnless(os.name == 'nt', 'requires Windows private desktop')
class BuiltinPreviewAppTests(unittest.TestCase):
    def test_image_preview_and_rapid_selection_cancellation(self):
        user32 = ctypes.WinDLL('user32', use_last_error=True)
        user32.CreateDesktopW.argtypes = [wintypes.LPCWSTR,wintypes.LPCWSTR,ctypes.c_void_p,wintypes.DWORD,wintypes.DWORD,ctypes.c_void_p]
        user32.CreateDesktopW.restype = wintypes.HANDLE
        user32.SetThreadDesktop.argtypes = [wintypes.HANDLE]
        user32.CloseDesktop.argtypes = [wintypes.HANDLE]
        desktop = user32.CreateDesktopW('PreviewBuiltin_' + uuid.uuid4().hex, None, None, 0, 0x1ff, None)
        self.assertTrue(desktop); result = queue.Queue()
        def work():
            root = None
            try:
                if not user32.SetThreadDesktop(desktop): raise OSError(ctypes.get_last_error(), 'SetThreadDesktop')
                with tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT']) as tmp:
                    left, right = Path(tmp)/'left', Path(tmp)/'right'; left.mkdir(); right.mkdir()
                    Image.new('RGB',(40,20),'red').save(left/'a.png')
                    (left/'b.txt').write_text('最终文本', encoding='utf-8')
                    root = tk.Tk(); app = App(root, left, right, Service())
                    pump(root, lambda: app.left.current_path == left)
                    app.left.list.selection_set(1); app.toggle_focus_mode(); app.update_preview(app.left)
                    pump(root, lambda: getattr(app, '_preview_image', None) is not None)
                    assert '40 × 20' in app.preview.get('1.0','end')
                    app.left.list.selection_clear(0,'end'); app.left.list.selection_set(2); app.update_preview(app.left)
                    pump(root, lambda: '最终文本' in app.preview.get('1.0','end'))
                    assert getattr(app,'_preview_image',None) is None
                    app.close(); root=None
                result.put(None)
            except BaseException:
                result.put(traceback.format_exc())
                if root is not None:
                    try: root.destroy()
                    except Exception: pass
        thread = threading.Thread(target=work, daemon=True); thread.start(); thread.join(30)
        try:
            self.assertFalse(thread.is_alive(), 'test timed out'); self.assertIsNone(result.get_nowait())
        finally:
            if not thread.is_alive(): user32.CloseDesktop(desktop)


if __name__ == '__main__': unittest.main(verbosity=2)
