"""Private desktop selection regression without touching the system clipboard."""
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


@unittest.skipUnless(os.name == 'nt', 'requires Windows private desktop')
class ReadonlySelectionQA(unittest.TestCase):
    def test_disabled_text_mouse_drag_selection(self):
        user = ctypes.WinDLL('user32', use_last_error=True)
        user.CreateDesktopW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
        user.CreateDesktopW.restype = wintypes.HANDLE
        user.SetThreadDesktop.argtypes = [wintypes.HANDLE]
        user.CloseDesktop.argtypes = [wintypes.HANDLE]
        desk = user.CreateDesktopW('PreviewQA_' + uuid.uuid4().hex, None, None, 0, 0x1ff, None)
        self.assertTrue(desk)
        result = queue.Queue()
        def task():
            root = None
            try:
                if not user.SetThreadDesktop(desk): raise OSError(ctypes.get_last_error())
                root = tk.Tk()
                w = tk.Text(root, width=40, height=4)
                w.pack(); w.insert('end', 'hello markdown selection')
                w.config(state='disabled'); root.update()
                x1, y1, _, h = w.bbox('1.0'); x2, y2, _, _ = w.bbox('1.8')
                w.event_generate('<ButtonPress-1>', x=x1+1, y=y1+h//2, when='now')
                w.event_generate('<B1-Motion>', x=x2+1, y=y2+h//2, when='now')
                w.event_generate('<ButtonRelease-1>', x=x2+1, y=y2+h//2, when='now')
                root.update()
                result.put(('ok', str(w.tag_ranges('sel')), w.get('sel.first', 'sel.last') if w.tag_ranges('sel') else '', str(w.bind_class('Text', '<<Copy>>'))))
            except BaseException as e:
                result.put(('error', repr(e)))
            finally:
                if root is not None: root.destroy()
        t = threading.Thread(target=task); t.start(); t.join(10)
        self.assertFalse(t.is_alive())
        user.CloseDesktop(desk)
        outcome = result.get_nowait()
        self.assertEqual(outcome[0], 'ok', outcome)
        print('selection', outcome[1:])
        self.assertTrue(outcome[2], outcome)
        self.assertIn('tk_textCopy', outcome[3])

    def test_application_markdown_drag_and_copy_event(self):
        from app import App
        from core import list_directory
        class Service:
            def list_directory(self, path): return list_directory(path)
            def close(self): pass
        user = ctypes.WinDLL('user32', use_last_error=True)
        user.CreateDesktopW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
        user.CreateDesktopW.restype = wintypes.HANDLE
        user.SetThreadDesktop.argtypes = [wintypes.HANDLE]
        user.CloseDesktop.argtypes = [wintypes.HANDLE]
        desk = user.CreateDesktopW('PreviewAppQA_' + uuid.uuid4().hex, None, None, 0, 0x1ff, None)
        self.assertTrue(desk)
        results = queue.Queue()
        def task():
            root = None
            try:
                if not user.SetThreadDesktop(desk): raise OSError(ctypes.get_last_error())
                with tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT']) as temp:
                    base = Path(temp); left = base / 'left'; right = base / 'right'
                    left.mkdir(); right.mkdir(); (left/'example.md').write_text('# Heading\n\nHello markdown selection\n\n| Name | Value |\n| --- | --- |\n| selectable-cell | hello |\n', encoding='utf-8')
                    root = tk.Tk(); app = App(root, left, right, Service())
                    def pump(predicate):
                        until = time.monotonic() + 10
                        while time.monotonic() < until:
                            root.update()
                            if predicate(): return
                            time.sleep(.01)
                        raise AssertionError('timeout')
                    pump(lambda: app.left.current_path == left and bool(app.left.entries))
                    app.set_active(app.left); app.mode_button_action()
                    app.left.list.selection_set(1); app.left.list.activate(1); app.left.selection_changed()
                    pump(lambda: 'Hello markdown selection' in app.preview.get('1.0','end'))
                    # Let async rich rendering finish before selection and verify it is not replaced later.
                    pump(lambda: not getattr(app.preview, '_body_render_job', None))
                    w = app.preview; w.see('end'); root.update()
                    idx=w.search('Hello markdown selection','1.0',stopindex='end')
                    x1,y1,_,h=w.bbox(idx); x2,y2,_,_=w.bbox(f'{idx}+8c')
                    w.event_generate('<ButtonPress-1>',x=x1+1,y=y1+h//2,when='now')
                    w.event_generate('<B1-Motion>',x=x2+1,y=y2+h//2,when='now')
                    w.event_generate('<ButtonRelease-1>',x=x2+1,y=y2+h//2,when='now'); root.update()
                    before=w.get('sel.first','sel.last') if w.tag_ranges('sel') else ''
                    copied=[]; w.clipboard_clear=lambda: copied.clear(); w.clipboard_append=lambda s: copied.append(s)
                    w.focus_force(); root.update(); w.event_generate('<Control-KeyPress-c>',when='now'); root.update()
                    got_copy = copied == [before]
                    until=time.monotonic()+1
                    while time.monotonic()<until: root.update(); time.sleep(.01)
                    after=w.get('sel.first','sel.last') if w.tag_ranges('sel') else ''
                    def children(node):
                        for child in node.winfo_children():
                            yield child
                            yield from children(child)
                    pump(lambda: any(isinstance(v, tk.Label) and v.cget('text') == 'selectable-cell' for v in children(w)))
                    cell=next(v for v in children(w) if isinstance(v, tk.Label) and v.cget('text') == 'selectable-cell')
                    w.see('end'); root.update()
                    cell.event_generate('<ButtonPress-1>',x=10,y=12,when='now'); root.update()
                    editor=cell._selection_text
                    x2=editor.bbox('1.8')[0]+1
                    cell.event_generate('<B1-Motion>',x=x2,y=12,when='now')
                    cell.event_generate('<ButtonRelease-1>',x=x2,y=12,when='now'); root.update()
                    selected=editor.get('sel.first','sel.last') if editor.tag_ranges('sel') else ''
                    table_copied=[]; editor.clipboard_clear=lambda: table_copied.clear(); editor.clipboard_append=lambda s: table_copied.append(s)
                    editor.focus_force(); root.update(); editor.event_generate('<Control-KeyPress-c>',when='now'); root.update()
                    results.put(('ok', before, after, got_copy, selected, table_copied))
                    app.close()
            except BaseException as exc:
                results.put(('error', repr(exc)))
            finally:
                if root is not None:
                    try: root.destroy()
                    except tk.TclError: pass
        thread=threading.Thread(target=task); thread.start(); thread.join(20)
        self.assertFalse(thread.is_alive()); user.CloseDesktop(desk)
        outcome=results.get_nowait(); print('app selection:', outcome)
        self.assertEqual(outcome[0], 'ok', outcome)
        self.assertTrue(outcome[1], outcome)
        self.assertEqual(outcome[1],outcome[2],outcome)
        self.assertTrue(outcome[3],outcome)
        self.assertTrue(outcome[4],outcome)
        self.assertEqual(outcome[5],[outcome[4]],outcome)
