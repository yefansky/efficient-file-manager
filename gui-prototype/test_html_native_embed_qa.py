"""Exercise actual Windows HWND containment without showing or focusing a window."""
import ctypes
import os
import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path

from interactive_html import InteractiveHtmlHost


class RECT(ctypes.Structure):
    _fields_ = [('left', ctypes.c_long), ('top', ctypes.c_long),
                ('right', ctypes.c_long), ('bottom', ctypes.c_long)]


def pump(root, predicate, timeout=15):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        root.update()
        if predicate(): return
        time.sleep(.01)
    raise AssertionError('native browser did not reach requested state')


@unittest.skipUnless(os.name == 'nt', 'Windows native window test')
class NativeEmbeddingQA(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT'])
        self.file = Path(self.tmp.name) / '隔离测试.html'
        self.file.write_text('<!doctype html><button id="test">测试</button>', encoding='utf-8')
        self.root = tk.Tk(); self.root.geometry('650x500'); self.root.withdraw()
        self.frame = tk.Frame(self.root, width=480, height=320); self.frame.pack()
        self.root.update_idletasks()
        self.parent_hwnd = self.frame.winfo_id()
        self.ready, self.errors = [], []
        self.host = InteractiveHtmlHost(self.frame, self.file, testing=True,
                    on_ready=lambda: self.ready.append(True), on_error=self.errors.append)
        self.host.show(); pump(self.root, lambda: self.ready or self.errors)
        self.assertEqual(self.errors, [])
        self.hwnd = self.host.child_hwnd
        self.assertTrue(self.hwnd)
        self.u = ctypes.windll.user32
        self.u.GetParent.argtypes = [ctypes.c_void_p]; self.u.GetParent.restype = ctypes.c_void_p
        self.u.IsWindow.argtypes = [ctypes.c_void_p]; self.u.IsWindow.restype = ctypes.c_int
        self.u.IsWindowVisible.argtypes = [ctypes.c_void_p]; self.u.IsWindowVisible.restype = ctypes.c_int
        self.u.GetClientRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(RECT)]
        self.u.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(RECT)]
        self.get_style = getattr(self.u, 'GetWindowLongPtrW', self.u.GetWindowLongW)
        self.get_style.argtypes = [ctypes.c_void_p, ctypes.c_int]; self.get_style.restype = ctypes.c_ssize_t

    def tearDown(self):
        process = self.host.process
        self.host.close()
        if process is not None: pump(self.root, lambda: process.poll() is not None, timeout=10)
        self.root.destroy(); self.tmp.cleanup()

    def style(self): return self.get_style(self.hwnd, -16) & 0xffffffff

    def assert_contained(self):
        self.assertEqual(self.u.GetParent(self.hwnd), self.parent_hwnd, 'browser must remain a child of its preview frame')
        style = self.style()
        self.assertTrue(style & 0x40000000, 'WS_CHILD must be set')
        self.assertFalse(style & 0x80000000, 'WS_POPUP must not be set')
        self.assertFalse(self.u.IsWindowVisible(self.hwnd), 'a withdrawn parent must never leak a visible browser window')

    def test_containment_and_hidden_parent_after_page_load(self):
        self.assert_contained()
        self.assertTrue(self.style() & 0x10000000, 'child is logically visible while its container is active')
        parent, child = RECT(), RECT()
        self.assertTrue(self.u.GetClientRect(self.parent_hwnd, ctypes.byref(parent)))
        self.assertTrue(self.u.GetWindowRect(self.hwnd, ctypes.byref(child)))
        self.assertEqual(child.right-child.left, max(1, parent.right-parent.left))
        self.assertEqual(child.bottom-child.top, max(1, parent.bottom-parent.top))

    def test_hide_then_show_keeps_native_parent_and_never_escapes(self):
        self.host.hide()
        pump(self.root, lambda: not (self.style() & 0x10000000))
        self.assert_contained()
        old_hwnd = self.hwnd
        self.host.show()
        pump(self.root, lambda: self.host.child_hwnd != old_hwnd or bool(self.style() & 0x10000000))
        self.hwnd = self.host.child_hwnd
        if self.hwnd != old_hwnd:
            self.assertFalse(self.u.IsWindow(old_hwnd), 'replaced native browser handle must be destroyed')
        self.assert_contained()


if __name__ == '__main__': unittest.main(verbosity=2)
