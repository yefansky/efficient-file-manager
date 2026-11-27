"""List Backspace behavior: independent, withdrawn-Tk callback regression."""
import os
import re
import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path

from app import App
from core import list_directory


class Service:
    def list_directory(self, path): return list_directory(path)
    def close(self): pass


def pump(root, predicate, timeout=6):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        root.update()
        if predicate(): return
        time.sleep(.01)
    raise AssertionError('state did not converge')


def invoke_key(widget, sequence, keysym='BackSpace', state=0):
    script = widget.bind(sequence)
    if not script: raise AssertionError('missing binding ' + sequence)
    match = re.search(r'\[([^ ]+) ', script)
    if not match: raise AssertionError(script)
    args = ['0'] * 19
    args[11] = str(state)
    args[12], args[14], args[15] = keysym, str(widget), '2'
    return widget.tk.call(match.group(1), *args)


class IndependentListBackspaceQA(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT'])
        self.base = Path(self.temp.name)
        self.left = self.base / '左'; self.right = self.base / '右'
        self.left.mkdir(); self.right.mkdir()
        self.inner = self.left / '子目录'; self.inner.mkdir()
        (self.inner / 'a.txt').write_text('x', encoding='utf-8')
        self.root = tk.Tk(); self.root.withdraw()
        self.app = App(self.root, self.inner, self.right, Service())
        pump(self.root, lambda: self.app.left.current_path == self.inner and self.app.right.current_path == self.right)

    def tearDown(self):
        self.app.close(); self.temp.cleanup()

    def send_backspace(self, pane):
        # Tk invokes the widget bindtag before its Listbox class and toplevel.
        # Use the actual registered Tcl callback: a withdrawn window has no
        # desktop keyboard focus and physical event generation is discarded.
        sequence = '<BackSpace>' if pane.list.bind('<BackSpace>') else '<KeyPress>'
        return invoke_key(pane.list, sequence)

    def test_list_back_in_both_layouts(self):
        pane = self.app.left
        self.send_backspace(pane)
        pump(self.root, lambda: pane.current_path == self.left)
        pane.navigate(self.inner); pump(self.root, lambda: pane.current_path == self.inner)
        self.app.set_active(pane); self.app.toggle_focus_mode()
        self.send_backspace(pane)
        pump(self.root, lambda: pane.current_path == self.left)
        self.assertTrue(self.app.focus_mode)
        self.assertEqual(self.app.right.current_path, self.right)

    def test_fixed_tab_keeps_original_and_reuses_existing_parent(self):
        pane = self.app.left
        pane.new_tab()  # fixes the current directory without opening a dialog
        self.assertTrue(pane.tab_states[0]['pinned'])
        self.send_backspace(pane)
        pump(self.root, lambda: pane.current_path == self.left and not pane.nav_pending)
        self.assertEqual(len(pane.tab_states), 2)
        self.assertEqual(pane.tab_states[0]['path'], self.inner)
        pane.tab_bar.select(0)
        pump(self.root, lambda: pane.current_path == self.inner and not pane.nav_pending)
        self.send_backspace(pane)
        pump(self.root, lambda: pane.current_path == self.left and not pane.nav_pending)
        self.assertEqual(len(pane.tab_states), 2)
        self.assertEqual(self.app.right.current_path, self.right)

    def test_escape_search_then_back_preserves_editing(self):
        pane = self.app.left
        pane.query.set('abc'); pane.search.icursor('end')
        self.root.tk.call('tk::EntryBackspace', pane.search._w)
        self.assertEqual(pane.query.get(), 'ab')
        invoke_key(pane.search, '<Escape>', 'Escape')
        self.assertEqual(pane.query.get(), '')
        self.send_backspace(pane)
        pump(self.root, lambda: pane.current_path == self.left)


if __name__ == '__main__': unittest.main(verbosity=2)
