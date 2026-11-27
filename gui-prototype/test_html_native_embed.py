"""Windows native embedding regression; no desktop focus or input."""
import ctypes
import os
from pathlib import Path
import tempfile
import time
import tkinter as tk
import unittest
from interactive_html import InteractiveHtmlHost


@unittest.skipUnless(os.name == 'nt', 'Windows only')
class NativeEmbed(unittest.TestCase):
    def test_native_child_stays_attached_and_hidden_with_parent(self):
        with tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT']) as temp:
            page = Path(temp) / 'page.html'; page.write_text('<button>Hi</button>', encoding='utf-8')
            root = tk.Tk(); root.withdraw()
            frame = tk.Frame(root, width=400, height=260); frame.pack(); root.update()
            errors, ready = [], []
            host = InteractiveHtmlHost(frame, page, on_error=errors.append, on_ready=lambda: ready.append(True), testing=True)
            try:
                host.show(); deadline = time.monotonic() + 20
                while not (ready or errors) and time.monotonic() < deadline:
                    root.update(); time.sleep(.01)
                self.assertFalse(errors, errors); self.assertTrue(ready)
                user = ctypes.windll.user32
                user.GetParent.argtypes = [ctypes.c_void_p]; user.GetParent.restype = ctypes.c_void_p
                user.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]; user.GetWindowLongW.restype = ctypes.c_long
                user.IsWindowVisible.argtypes = [ctypes.c_void_p]; user.IsWindowVisible.restype = ctypes.c_int
                hwnd = host.child_hwnd
                self.assertEqual(user.GetParent(hwnd), frame.winfo_id())
                style = user.GetWindowLongW(hwnd, -16) & 0xffffffff
                self.assertTrue(style & 0x40000000, hex(style))
                self.assertFalse(style & 0x80000000, hex(style))
                self.assertFalse(user.IsWindowVisible(hwnd), 'a withdrawn parent must not show an orphan window')
                host.hide()
                for _ in range(20): root.update(); time.sleep(.01)
                host.show()
                for _ in range(60): root.update(); time.sleep(.01)
                hwnd = host.child_hwnd
                self.assertEqual(user.GetParent(hwnd), frame.winfo_id())
                self.assertFalse(user.IsWindowVisible(hwnd))
            finally:
                proc = host.process; host.close()
                if proc: proc.wait(timeout=10)
                root.destroy()


if __name__ == '__main__': unittest.main(verbosity=2)
