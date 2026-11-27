"""Test visible .tab cell copying without changing the real clipboard."""
import ctypes
from ctypes import wintypes
import os
import queue
import tempfile
import threading
import time
import tkinter as tk
import unittest
import uuid
from pathlib import Path
from tabular_preview import TabularPreview


@unittest.skipUnless(os.name == 'nt', 'requires Windows private desktop')
class TabularCopyQA(unittest.TestCase):
    def test_copy_id_and_visible_cells_without_reading_file(self):
        user=ctypes.WinDLL('user32',use_last_error=True)
        user.CreateDesktopW.argtypes=[wintypes.LPCWSTR,wintypes.LPCWSTR,ctypes.c_void_p,wintypes.DWORD,wintypes.DWORD,ctypes.c_void_p]
        user.CreateDesktopW.restype=wintypes.HANDLE
        user.SetThreadDesktop.argtypes=[wintypes.HANDLE]; user.CloseDesktop.argtypes=[wintypes.HANDLE]
        desk=user.CreateDesktopW('TableCopyQA_'+uuid.uuid4().hex,None,None,0,0x1ff,None)
        self.assertTrue(desk); result=queue.Queue()
        def task():
            root=None
            try:
                if not user.SetThreadDesktop(desk): raise OSError(ctypes.get_last_error())
                with tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT']) as tmp:
                    path=Path(tmp)/'table.tab'
                    path.write_bytes(('ID\t名称\t备注\n123\t中文数据\t'+('x'*5000)+'\n').encode('gbk'))
                    root=tk.Tk(); view=TabularPreview(root,path); view.pack(fill='both',expand=True)
                    until=time.monotonic()+10
                    while time.monotonic()<until:
                        root.update()
                        if not view.indexing and view.rest.get_children(): break
                        time.sleep(.01)
                    else: raise AssertionError('table did not load')
                    copied=[]; view.clipboard_clear=lambda: copied.clear(); view.clipboard_append=lambda value: copied.append(value)
                    def click_and_copy(tree,col):
                        iid=tree.get_children()[0]; bounds=tree.bbox(iid, '#'+str(col))
                        if not bounds: raise AssertionError('cell not visible')
                        x,y,w,h=bounds
                        tree.event_generate('<ButtonPress-1>',x=x+min(10,w-1),y=y+h//2,when='now')
                        tree.event_generate('<ButtonRelease-1>',x=x+min(10,w-1),y=y+h//2,when='now'); root.update()
                        tree.focus_force(); root.update(); tree.event_generate('<Control-KeyPress-c>',when='now'); root.update()
                        return copied[-1] if copied else None
                    first=click_and_copy(view.first,1); second=click_and_copy(view.rest,1)
                    long_value=click_and_copy(view.rest,2)
                    view._refresh(); root.update(); stale=view._selected_cell
                    result.put(('ok',first,second,long_value,stale))
            except BaseException as exc: result.put(('error',repr(exc)))
            finally:
                if root is not None: root.destroy()
        t=threading.Thread(target=task); t.start(); t.join(20)
        self.assertFalse(t.is_alive()); user.CloseDesktop(desk)
        out=result.get_nowait(); self.assertEqual(out[0],'ok',out)
        self.assertEqual(out[1],'123'); self.assertEqual(out[2],'中文数据')
        self.assertEqual(out[3],'x'*4096+'…')
        self.assertIsNone(out[4])
