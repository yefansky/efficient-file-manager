"""Isolated shortcut-to-filesystem regression; never uses the user's desktop."""
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import queue
import tempfile
import threading
import time
import tkinter as tk
import traceback
import unittest
import uuid
from unittest.mock import patch

from app import App
from core import list_directory


class Service:
    def list_directory(self, path): return list_directory(path)
    def close(self): pass


def pump(root, predicate, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        root.update()
        if predicate(): return
        time.sleep(.01)
    raise AssertionError('GUI operation timed out')


@unittest.skipUnless(os.name == 'nt', 'private Windows desktop required')
class ShortcutFileE2ETests(unittest.TestCase):
    def test_copy_move_cancel_conflict_and_reverse_direction(self):
        user32 = ctypes.WinDLL('user32', use_last_error=True)
        user32.CreateDesktopW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
        user32.CreateDesktopW.restype = wintypes.HANDLE
        user32.SetThreadDesktop.argtypes = [wintypes.HANDLE]
        user32.SetThreadDesktop.restype = wintypes.BOOL
        user32.CloseDesktop.argtypes = [wintypes.HANDLE]
        desktop = user32.CreateDesktopW('PrivateBrainFile_' + uuid.uuid4().hex, None, None, 0, 0x1ff, None)
        if not desktop: self.fail(f'CreateDesktopW: {ctypes.get_last_error()}')
        results = queue.Queue()

        def work():
            root = app = None
            try:
                if not user32.SetThreadDesktop(desktop):
                    raise OSError(ctypes.get_last_error(), 'SetThreadDesktop')
                with tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT']) as temporary:
                    base = Path(temporary); left = base / 'left'; right = base / 'right'
                    left.mkdir(); right.mkdir()
                    (left / 'copy.txt').write_text('copy-content', encoding='utf-8')
                    (left / 'move.txt').write_text('move-content', encoding='utf-8')
                    (left / 'folder').mkdir()
                    (left / 'folder' / 'nested.txt').write_text('directory-content', encoding='utf-8')
                    root = tk.Tk(); app = App(root, left, right, Service())
                    pump(root, lambda: app.left.current_path == left and app.right.current_path == right)

                    def select(pane, name):
                        pump(root, lambda: not pane.nav_pending and any(e.name == name for e in pane.entries))
                        row = next(i + 1 for i, idx in enumerate(pane.visible_indices) if pane.entries[idx].name == name)
                        pane.list.selection_clear(0, 'end'); pane.list.selection_set(row)
                        pane.list.activate(row); pane.list.focus_force(); app.set_active(pane); root.update()

                    def key(pane, sequence):
                        pane.list.event_generate(sequence, when='now'); root.update()

                    select(app.left, 'copy.txt')
                    with patch('app.messagebox.askyesnocancel', return_value=False) as confirm:
                        key(app.left, '<KeyPress-F5>')
                        assert confirm.call_count == 1 and not (right / 'copy.txt').exists()
                    with patch('app.messagebox.askyesnocancel', return_value=True) as confirm:
                        key(app.left, '<KeyPress-F5>')
                        pump(root, lambda: not app.operation_running and (right / 'copy.txt').exists())
                        assert confirm.call_count == 1
                    assert (left / 'copy.txt').read_text() == (right / 'copy.txt').read_text() == 'copy-content'
                    select(app.left, 'copy.txt')
                    with patch('app.messagebox.askyesnocancel') as confirm, patch('app.messagebox.showerror') as error:
                        key(app.left, '<KeyPress-F5>')
                        assert error.call_count == 1 and confirm.call_count == 0
                    assert (right / 'copy.txt').read_text() == 'copy-content'
                    select(app.left, 'move.txt')
                    with patch('app.messagebox.askyesnocancel', return_value=True) as confirm:
                        key(app.left, '<KeyPress-F6>')
                        pump(root, lambda: not app.operation_running and (right / 'move.txt').exists())
                        assert confirm.call_count == 1
                    assert not (left / 'move.txt').exists() and (right / 'move.txt').read_text() == 'move-content'
                    select(app.right, 'move.txt')
                    with patch('app.messagebox.askyesnocancel', return_value=True):
                        key(app.right, '<KeyPress-F6>')
                        pump(root, lambda: not app.operation_running and (left / 'move.txt').exists())
                    assert not (right / 'move.txt').exists() and (left / 'move.txt').read_text() == 'move-content'
                    select(app.left, 'folder')
                    with patch('app.messagebox.askyesnocancel', return_value=True) as confirm:
                        key(app.left, '<KeyPress-F6>')
                        pump(root, lambda: not app.operation_running and (right / 'folder' / 'nested.txt').exists())
                        assert confirm.call_count == 1
                    assert not (left / 'folder').exists()
                    assert (right / 'folder' / 'nested.txt').read_text() == 'directory-content'
                    app.close(); app = None; root = None
                results.put(None)
            except BaseException:
                results.put(traceback.format_exc())
                if root is not None:
                    try: root.destroy()
                    except Exception: pass

        thread = threading.Thread(target=work); thread.start(); thread.join(45)
        if thread.is_alive(): self.fail('private desktop test timed out')
        user32.CloseDesktop(desktop)
        error = results.get_nowait()
        if error: self.fail(error)


if __name__ == '__main__': unittest.main()
