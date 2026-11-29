"""Real Tk/tkdnd source registration on a private Windows desktop.

This validates the OS drag formats and payload, not an end-to-end mouse drop.
"""
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import queue
import tempfile
import threading
import traceback
import types
import unittest
import uuid


@unittest.skipUnless(os.name == 'nt', 'Windows private desktop required')
class RealDragSourceTests(unittest.TestCase):
    def test_tkdnd_registration_and_native_file_and_text_payload(self):
        user = ctypes.WinDLL('user32', use_last_error=True)
        user.CreateDesktopW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p,
                                        wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
        user.CreateDesktopW.restype = wintypes.HANDLE
        user.SetThreadDesktop.argtypes = [wintypes.HANDLE]; user.SetThreadDesktop.restype = wintypes.BOOL
        user.CloseDesktop.argtypes = [wintypes.HANDLE]
        desktop = user.CreateDesktopW('PbrDragQA_' + uuid.uuid4().hex, None, None, 0, 0x01ff, None)
        self.assertTrue(desktop)
        outcomes = queue.Queue()
        def work():
            root = None
            try:
                if not user.SetThreadDesktop(desktop): raise OSError(ctypes.get_last_error(), 'SetThreadDesktop')
                import tkinter as tk
                from external_drag import register_external_drag
                with tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT']) as tmp:
                    source = Path(tmp) / '中文 & 文件.txt'; source.write_text('safe', encoding='utf-8')
                    root = tk.Tk(); root.geometry('400x300+0+0')
                    widget = tk.Listbox(root, height=3); widget.pack(fill='both', expand=True)
                    widget.insert('end', '.. 上一级', source.name)
                    pane = types.SimpleNamespace(list=widget, search_pending=False, visible_indices=[0],
                        entries=[types.SimpleNamespace(path=source)], app=types.SimpleNamespace(status=tk.StringVar()),
                        winfo_toplevel=lambda:root)
                    self.assertTrue(register_external_drag(pane)); root.update()
                    x, y, width, height = widget.bbox(1)
                    widget.event_generate('<ButtonPress-1>', x=x+2, y=y+height//2); root.update()
                    command = widget.tk.call('bind', widget._w, '<<DragInitCmd>>')
                    data = widget.tk.call('eval', command)
                    action, formats = widget.tk.splitlist(data)
                    self.assertEqual(widget.tk.splitlist(action), ('copy',))
                    types_and_values = widget.tk.splitlist(formats)
                    self.assertEqual(types_and_values[0], 'DND_Files')
                    self.assertEqual(widget.tk.splitlist(types_and_values[1]), (str(source),))
                    self.assertEqual(types_and_values[2:], ('DND_Text', str(source)))
                    native = widget.tk.splitlist(widget.tk.call('tkdnd::platform_specific_types', ('DND_Files', 'DND_Text')))
                    self.assertIn('CF_HDROP', native); self.assertIn('CF_UNICODETEXT', native)
                    self.assertEqual(source.read_text(encoding='utf-8'), 'safe')
                outcomes.put(None)
            except BaseException:
                outcomes.put(traceback.format_exc())
            finally:
                if root is not None: root.destroy()
        worker = threading.Thread(target=work); worker.start(); worker.join(20)
        self.assertFalse(worker.is_alive(), 'private desktop test timed out')
        user.CloseDesktop(desktop)
        self.assertIsNone(outcomes.get_nowait())
