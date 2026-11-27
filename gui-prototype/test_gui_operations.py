"""GUI file operations and context-menu integration on isolated directories."""
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import tkinter as tk

from app import App
from core import list_directory

class LocalService:
    def list_directory(self, path): return list_directory(path)
    def close(self): pass

def pump(root, condition, timeout=8):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        root.update()
        if condition(): return
        time.sleep(.01)
    raise AssertionError('async state did not settle')

class GuiOperationsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT'])
        self.base = Path(self.temp.name)
        self.left = self.base/'左 目录'; self.right = self.base/'右 目录'; self.other=self.base/'其他目录'
        self.left.mkdir(); self.right.mkdir(); self.other.mkdir()
        self.source = self.left/'中文 测试.txt'; self.source.write_text('user-data',encoding='utf-8')
        self.root=tk.Tk(); self.root.withdraw(); self.app=App(self.root,self.left,self.right,LocalService())
        pump(self.root, lambda:self.app.left.current_path is not None and self.app.right.current_path is not None)
        self.app.left.list.selection_set(0); self.app.set_active(self.app.left)
    def tearDown(self):
        self.app.close(); self.temp.cleanup()
    def test_confirmed_copy_shows_source_target_and_preserves_source(self):
        with patch('app.messagebox.askyesno',return_value=True) as confirm, patch('app.messagebox.showerror') as error:
            self.app.operate_active('copy')
            pump(self.root,lambda:(self.right/self.source.name).exists())
            text=confirm.call_args.args[1]
            self.assertIn(str(self.source),text); self.assertIn(str(self.right/self.source.name),text)
            self.assertEqual(self.source.read_text(encoding='utf-8'),'user-data')
            self.assertEqual((self.right/self.source.name).read_text(encoding='utf-8'),'user-data')
            pump(self.root,lambda:self.app.operation_results.empty())
            error.assert_not_called()
    def test_cancel_and_existing_target_never_overwrite(self):
        with patch('app.messagebox.askyesno',return_value=False): self.app.operate_active('copy')
        self.assertFalse((self.right/self.source.name).exists()); self.assertTrue(self.source.exists())
        target=self.right/self.source.name; target.write_text('keep',encoding='utf-8')
        with patch('app.messagebox.askyesno') as confirm, patch('app.messagebox.showerror') as error:
            self.app.operate_active('copy'); error.assert_called_once(); confirm.assert_not_called()
        self.assertEqual(target.read_text(encoding='utf-8'),'keep')
    @unittest.skipUnless(os.name=='nt','Windows move semantics')
    def test_confirmed_move(self):
        with patch('app.messagebox.askyesno',return_value=True), patch('app.messagebox.showerror') as error:
            self.app.operate_active('move'); pump(self.root,lambda:(self.right/self.source.name).exists())
            self.assertFalse(self.source.exists()); self.assertEqual((self.right/self.source.name).read_text(encoding='utf-8'),'user-data')
            pump(self.root,lambda:self.app.operation_results.empty()); error.assert_not_called()
    def test_menu_freezes_clicked_pane_item_and_destination(self):
        captured={}
        class FakeMenu:
            def __init__(inner,parent,callbacks,comparison): captured['callbacks']=callbacks
            def show(inner,x,y,path,is_dir): captured.update(path=path,is_dir=is_dir)
        item=self.app.left.entries[0]
        with patch('app.ContextMenu',FakeMenu), patch('app.messagebox.askyesno',return_value=True), patch('app.messagebox.showerror') as error:
            self.app.show_context_menu(self.app.left,item,SimpleNamespace(x_root=2,y_root=3))
            self.assertEqual(captured['path'],self.source); self.assertFalse(captured['is_dir'])
            self.app.set_active(self.app.right)
            self.app.right.navigate(self.other); pump(self.root,lambda:self.app.right.current_path==self.other)
            captured['callbacks']['copy'](captured['path'])
            pump(self.root,lambda:(self.right/self.source.name).exists())
            self.assertFalse((self.other/self.source.name).exists())
            self.assertEqual((self.right/self.source.name).read_text(encoding='utf-8'),'user-data')
            pump(self.root,lambda:self.app.operation_results.empty()); error.assert_not_called()
    def test_keyboard_shortcuts_and_menu_objects(self):
        for key in ('<F5>','<F6>','<Shift-F10>','<Control-Shift-KeyPress-1>','<Control-Shift-KeyPress-2>'):
            self.assertTrue(self.root.bind(key),f'missing {key}')
        captured={}
        class FakeMenu:
            def __init__(inner,parent,callbacks,comparison): captured['callbacks']=callbacks
            def show(inner,x,y,path,is_dir): captured.update(path=path,is_dir=is_dir)
        with patch('app.ContextMenu',FakeMenu):
            self.assertEqual(self.app.keyboard_context_menu(),'break')
        self.assertEqual(captured['path'],self.source)
        self.assertIn('copy',captured['callbacks']);self.assertIn('move',captured['callbacks'])

if __name__=='__main__':unittest.main(verbosity=2)
