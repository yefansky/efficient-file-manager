import os
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from external_drag import register_external_drag


class FakeTk:
    def __init__(self): self.calls = []
    def call(self, *args): self.calls.append(args)


class FakeList:
    def __init__(self):
        self.tk, self._w = FakeTk(), '.list'
        self.bindings, self.callbacks = {}, {}
    def bind(self, name, callback, **kwargs): self.bindings[name] = callback
    def register(self, callback): self.callbacks['callback'] = callback; return 'callback'
    selection = ()
    def curselection(self): return self.selection
    def size(self): return 3
    def nearest(self, y): return y // 20
    def bbox(self, row): return (0, row * 20, 200, 20)


class DragTests(unittest.TestCase):
    def test_unavailable_dependency_reminds_user_when_attempting_drag(self):
        widget = FakeList(); messages = []
        pane = SimpleNamespace(list=widget, app=SimpleNamespace(status=SimpleNamespace(set=messages.append)),
                               winfo_toplevel=lambda: SimpleNamespace())
        with patch('external_drag.os.name', 'nt'), patch('tkinterdnd2.TkinterDnD._require', side_effect=RuntimeError('依赖缺失')):
            self.assertFalse(register_external_drag(pane))
        self.assertIn('依赖缺失', messages[-1])
        widget.bindings['<B1-Motion>'](SimpleNamespace())
        self.assertIn('依赖缺失', messages[-1])

    def test_real_paths_files_and_directories_and_parent_excluded(self):
        with tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT']) as base:
            directory = Path(base) / '文件夹 空格'; directory.mkdir()
            file = directory / '名称 &.txt'; file.write_text('test', encoding='utf-8')
            widget = FakeList()
            root = SimpleNamespace()
            pane = SimpleNamespace(list=widget, search_pending=False, visible_indices=[0, 1],
                entries=[SimpleNamespace(path=file), SimpleNamespace(path=directory)],
                app=SimpleNamespace(status=SimpleNamespace(set=lambda message: None)),
                winfo_toplevel=lambda: root)
            with patch('external_drag.os.name', 'nt'), patch('tkinterdnd2.TkinterDnD._require'):
                self.assertTrue(register_external_drag(pane))
            capture = widget.bindings['<ButtonPress-1>']
            init = widget.callbacks['callback']
            capture(SimpleNamespace(y=5)); self.assertEqual(init(), 'refuse_drop')
            capture(SimpleNamespace(y=25)); self.assertEqual(init(), (('copy',), ('DND_Files', (str(file),), 'DND_Text', str(file))))
            capture(SimpleNamespace(y=45)); self.assertEqual(init(), (('copy',), ('DND_Files', (str(directory),), 'DND_Text', str(directory))))
            widget.selection = (1, 2)
            capture(SimpleNamespace(y=25)); self.assertEqual(init(), 'refuse_drop')
            widget.selection = (1,)
            pane.search_pending = True
            capture(SimpleNamespace(y=45)); self.assertEqual(init(), 'refuse_drop')
            self.assertTrue(file.exists())
