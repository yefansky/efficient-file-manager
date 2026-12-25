"""GUI file operations and context-menu integration on isolated directories."""
import os
import tempfile
import time
import unittest
import re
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
        self.app.left.list.selection_set(1); self.app.set_active(self.app.left)
    def tearDown(self):
        if self.app.operation_running:
            with patch('app.messagebox.showerror'):
                pump(self.root, lambda: not self.app.operation_running)
        self.app.close(); self.temp.cleanup()
    def test_daily_clipboard_and_cancelled_delete(self):
        pane = self.app.left
        with patch('app.write_clipboard') as write:
            self.app.daily_file_action(pane, 'cut')
            self.assertEqual(write.call_args.args[0], (self.source,))
            self.assertTrue(write.call_args.kwargs['cut'])
        for action in ('recycle', 'delete'):
            for response in (False, None):
                with patch('app.messagebox.askyesnocancel', return_value=response) as confirm, patch('app.perform') as perform:
                    self.app.daily_file_action(pane, action)
                    self.assertEqual(confirm.call_args.kwargs['default'], 'yes')
                    perform.assert_not_called()
                    self.assertTrue(self.source.exists())

    def test_daily_paste_cut_uses_frozen_directory_and_refreshes(self):
        pane = self.app.right
        with patch('app.read_clipboard', return_value=((self.source,), True, 42)), \
             patch('app.perform') as perform, patch('app.clear_if_unchanged') as clear:
            self.app.daily_file_action(pane, 'paste')
            pump(self.root, lambda: not self.app.operation_running)
            self.assertEqual(perform.call_args.args[:3], ('move', (self.source,), self.right))
            clear.assert_called_once_with(42)

    def test_daily_recycle_and_permanent_are_distinct(self):
        pane = self.app.left
        for action in ('recycle', 'delete'):
            with patch('app.messagebox.askyesnocancel', return_value=True) as confirm, patch('app.perform') as perform:
                self.app.daily_file_action(pane, action)
                pump(self.root, lambda: not self.app.operation_running)
                self.assertEqual(perform.call_args.args[0], action)
                self.assertEqual(confirm.call_args.kwargs['default'], 'yes')
                pump(self.root, lambda: not pane.nav_pending)
                pane.list.selection_clear(0, 'end'); pane.list.selection_set(1)

    def test_confirmed_copy_shows_source_target_and_preserves_source(self):
        with patch('app.messagebox.askyesnocancel',return_value=True) as confirm, patch('app.messagebox.showerror') as error:
            self.app.operate_active('copy')
            pump(self.root,lambda:(self.right/self.source.name).exists())
            text=confirm.call_args.args[1]
            self.assertIn(str(self.source),text); self.assertIn(str(self.right/self.source.name),text)
            self.assertEqual(self.source.read_text(encoding='utf-8'),'user-data')
            self.assertEqual((self.right/self.source.name).read_text(encoding='utf-8'),'user-data')
            pump(self.root,lambda:self.app.operation_results.empty())
            error.assert_not_called()
    def test_cancel_and_existing_target_never_overwrite(self):
        with patch('app.messagebox.askyesnocancel',return_value=False): self.app.operate_active('copy')
        self.assertFalse((self.right/self.source.name).exists()); self.assertTrue(self.source.exists())
        with patch('app.messagebox.askyesnocancel',return_value=None) as confirm:
            self.app.operate_active('move')
            self.assertEqual(confirm.call_args.kwargs['default'], 'no')
        self.assertFalse((self.right/self.source.name).exists()); self.assertEqual(self.source.read_text(encoding='utf-8'), 'user-data')
        target=self.right/self.source.name; target.write_text('keep',encoding='utf-8')
        with patch('app.messagebox.askyesnocancel') as confirm, patch('app.messagebox.showerror') as error:
            self.app.operate_active('copy'); error.assert_called_once(); confirm.assert_not_called()
        self.assertEqual(target.read_text(encoding='utf-8'),'keep')
    @unittest.skipUnless(os.name=='nt','Windows move semantics')
    def test_confirmed_move(self):
        with patch('app.messagebox.askyesnocancel',return_value=True), patch('app.messagebox.showerror') as error:
            self.app.operate_active('move'); pump(self.root,lambda:(self.right/self.source.name).exists())
            self.assertFalse(self.source.exists()); self.assertEqual((self.right/self.source.name).read_text(encoding='utf-8'),'user-data')
            pump(self.root,lambda:self.app.operation_results.empty()); error.assert_not_called()
    def test_menu_freezes_clicked_pane_item_and_destination(self):
        captured={}
        class FakeMenu:
            def __init__(inner,parent,callbacks,comparison): captured['callbacks']=callbacks
            def show(inner,x,y,path,is_dir,**kwargs): captured.update(path=path,is_dir=is_dir)
        item=self.app.left.entries[0]
        with patch('app.ContextMenu',FakeMenu), patch('app.messagebox.askyesnocancel',return_value=True), patch('app.messagebox.showerror') as error:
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
        for key in ('<F5>','<F6>','<Shift-F10>','<Control-Shift-exclam>','<Control-Shift-at>'):
            self.assertTrue(self.root.bind(key),f'missing {key}')
        # Windows Tk maps shifted digits to exclam/at keysyms. Invoke each
        # registered Tcl callback with Tk's event fields: a withdrawn Tk window
        # may lack keyboard focus after previous tests, so event_generate would
        # otherwise silently discard its synthetic key events.
        with patch.object(self.app, 'compare_choose') as first, patch.object(self.app, 'compare_second') as second:
            for sequence, keysym in (('<Control-Shift-exclam>', 'exclam'), ('<Control-Shift-at>', 'at')):
                script = self.root.bind(sequence)
                command = re.search(r'\[(\S+)', script).group(1)
                fields = ['0'] * 19; fields[5] = '5'; fields[12] = keysym
                fields[14] = self.root._w; fields[15] = '2'
                self.root.tk.call(command, *fields)
            first.assert_called_once(); second.assert_called_once()
        captured={}
        class FakeMenu:
            def __init__(inner,parent,callbacks,comparison): captured['callbacks']=callbacks
            def show(inner,x,y,path,is_dir,**kwargs): captured.update(path=path,is_dir=is_dir)
        with patch('app.ContextMenu',FakeMenu):
            self.assertEqual(self.app.keyboard_context_menu(),'break')
        self.assertEqual(captured['path'],self.source)
        self.assertIn('copy',captured['callbacks']);self.assertIn('move',captured['callbacks'])

    def test_shift_range_control_toggle_and_multi_operation_guard(self):
        (self.left/'a.txt').write_text('a')
        (self.left/'b.txt').write_text('b')
        (self.left/'folder').mkdir()
        pane = self.app.left
        pane.navigate(self.left)
        pump(self.root, lambda: not pane.nav_pending and len(pane.entries) == 4)
        self.root.geometry('1000x700-20000-20000'); self.root.deiconify(); self.root.update()
        def click(row, modifiers=0):
            box = pane.list.bbox(row)
            self.assertIsNotNone(box)
            x, y = box[0] + 5, box[1] + box[3] // 2
            pane.list.event_generate('<ButtonPress-1>', x=x, y=y, state=modifiers)
            pane.list.event_generate('<ButtonRelease-1>', x=x, y=y, state=modifiers)
            self.root.update()
        click(1)
        click(3, 1)  # Shift: contiguous rows, including files and directories.
        self.assertEqual(pane.list.curselection(), (1, 2, 3))
        click(2, 4)  # Ctrl: toggle one without discarding the rest.
        self.assertEqual(pane.list.curselection(), (1, 3))
        click(4, 4)
        self.assertEqual(pane.list.curselection(), (1, 3, 4))
        pane.list.activate(3)
        self.assertEqual(pane.selected().path, pane.entries[pane.visible_indices[2]].path)
        with patch('app.messagebox.showinfo') as notice, patch.object(self.app, 'start_operation') as operation:
            self.app.operate_active('copy')
            notice.assert_called_once(); operation.assert_not_called()
        with patch('app.messagebox.showinfo') as notice, patch('app.ContextMenu') as menu:
            self.app.show_context_menu(pane, pane.selected(), SimpleNamespace(x_root=0, y_root=0))
            notice.assert_not_called(); menu.return_value.show.assert_called_once()
        click(1)
        click(0, 1)
        self.assertNotIn(0, pane.list.curselection())

    def test_arrow_selection_and_tab_focus_recovery(self):
        (self.left/'a.txt').write_text('a'); (self.left/'b.txt').write_text('b')
        pane=self.app.left; pane.navigate(self.left)
        pump(self.root, lambda:not pane.nav_pending and len(pane.entries)==3)
        pane.list.selection_clear(0,'end'); pane.list.selection_set(1); pane.list.activate(1)
        event=SimpleNamespace(keysym='Down',state=0,char='')
        self.assertEqual(pane.on_list_key(event),'break')
        self.assertEqual(pane.list.curselection(),(2,)); self.assertEqual(pane.list.index('active'),2)
        event.keysym='Up'; pane.on_list_key(event); self.assertEqual(pane.list.curselection(),(1,))
        event.state=1; self.assertIsNone(pane.on_list_key(event))
        pane.new_tab(self.other); pump(self.root,lambda:pane.current_path==self.other)
        with patch.object(pane.list,'focus_set') as focus:
            pane.tab_bar.select(0); pane.change_tab(); focus.assert_called()
        self.assertEqual(pane.tab_index,0)

    def test_file_preview_keyboard_and_image_zoom(self):
        from preview_registry import PreviewResult
        from PIL import Image
        import io
        pane=self.app.left; self.app.set_active(pane); self.app.toggle_focus_mode()
        with patch.object(self.app, 'focus_file_preview') as focus:
            pane.on_list_key(SimpleNamespace(keysym='Right', state=0, char=''))
            pane.on_list_key(SimpleNamespace(keysym='space', state=0, char=' '))
            pane.open_selected(SimpleNamespace(keysym='Return'))
            self.assertEqual(focus.call_count,3)
        with patch.object(pane,'up') as up, patch.object(pane.list,'focus_set') as focus:
            for key in ('Left','Escape','BackSpace'):
                self.assertEqual(self.app.preview_back(SimpleNamespace(keysym=key,state=0)),'break')
            up.assert_not_called(); self.assertEqual(focus.call_count,3)
        raw=io.BytesIO(); Image.new('RGB',(20,10),'red').save(raw,format='PNG')
        self.app.set_format_preview(PreviewResult(kind='image', text='sample', image_png=raw.getvalue()))
        self.assertEqual(self.app.preview_image_zoom(1),'break')
        self.assertEqual(self.app._preview_image.width(),25)
        self.assertIn('125%', self.app.status.get())
        self.assertEqual(self.app.preview_image_zoom(0),'break')
        self.assertEqual(self.app._preview_image.width(),20)
        self.app.preview_image_zoom(1)
        self.assertEqual(self.app.preview_image_zoom(-1),'break')
        self.assertEqual(self.app._preview_image.width(),20)
        self.app.set_preview('text')
        self.assertIsNone(self.app.preview_image_zoom(1))

    def select_directory(self):
        folder=self.left/'资料目录'; folder.mkdir()
        (folder/'嵌套').mkdir(); (folder/'嵌套'/'文件.txt').write_text('nested',encoding='utf-8')
        (folder/'空目录').mkdir()
        self.app.left.navigate(self.left)
        pump(self.root,lambda:not self.app.left.nav_pending and any(e.name==folder.name for e in self.app.left.entries))
        index=next(i for i,e in enumerate(self.app.left.entries) if e.name==folder.name)
        self.app.left.list.selection_clear(0,'end'); self.app.left.list.selection_set(index + 1)
        self.app.set_active(self.app.left)
        return folder

    @unittest.skipUnless(os.name=='nt','Windows no-replace directory rename')
    def test_directory_gui_copy_nested_and_confirmation(self):
        folder=self.select_directory()
        with patch('app.messagebox.askyesnocancel',return_value=True) as confirm, patch('app.messagebox.showerror') as error:
            self.app.operate_active('copy')
            dest=self.right/folder.name
            pump(self.root,lambda:(dest/'嵌套'/'文件.txt').exists())
            message=confirm.call_args.args[1]
            self.assertIn(str(folder),message); self.assertIn(str(dest),message)
            self.assertIn('目录大小需扫描',message); self.assertIn('不会覆盖',message)
            self.assertEqual((dest/'嵌套'/'文件.txt').read_text(encoding='utf-8'),'nested')
            self.assertTrue((dest/'空目录').is_dir()); self.assertTrue(folder.is_dir())
            pump(self.root,lambda:self.app.operation_results.empty()); error.assert_not_called()

    @unittest.skipUnless(os.name=='nt','Windows no-replace directory rename')
    def test_directory_move_and_copy_cancelled(self):
        folder=self.select_directory()
        with patch('app.messagebox.askyesnocancel',return_value=False) as confirm:
            self.app.operate_active('copy'); confirm.assert_called_once()
        self.assertTrue((folder/'嵌套'/'文件.txt').exists())
        self.assertFalse((self.right/folder.name).exists())
        with patch('app.messagebox.askyesnocancel',return_value=True) as confirm, patch('app.messagebox.showerror') as error:
            self.app.operate_active('move')
            pump(self.root,lambda:not self.app.operation_running and (self.right/folder.name/'嵌套'/'文件.txt').exists())
            confirm.assert_called_once(); error.assert_not_called()
            self.assertIn('相对链接', confirm.call_args.args[1])
            self.assertIn('空间不会自动释放', confirm.call_args.args[1])
        self.assertFalse(folder.exists())
        self.assertEqual((self.right/folder.name/'嵌套'/'文件.txt').read_text(encoding='utf-8'),'nested')

    @unittest.skipUnless(os.name=='nt','Windows no-replace directory rename')
    def test_directory_context_menu_copy_uses_captured_target(self):
        folder=self.select_directory(); item=self.app.left.selected(); captured={}
        class FakeMenu:
            def __init__(inner,parent,callbacks,comparison): captured['callbacks']=callbacks
            def show(inner,x,y,path,is_dir,**kwargs): captured.update(path=path,is_dir=is_dir)
        with patch('app.ContextMenu',FakeMenu), patch('app.messagebox.askyesnocancel',return_value=True), patch('app.messagebox.showerror') as error:
            self.app.show_context_menu(self.app.left,item,SimpleNamespace(x_root=2,y_root=3))
            self.assertEqual(captured['path'],folder); self.assertTrue(captured['is_dir'])
            self.app.right.navigate(self.other); pump(self.root,lambda:self.app.right.current_path==self.other)
            captured['callbacks']['copy'](captured['path'])
            pump(self.root,lambda:(self.right/folder.name/'嵌套'/'文件.txt').exists())
            self.assertFalse((self.other/folder.name).exists()); error.assert_not_called()

    def test_blank_area_context_menu_equals_current_directory_menu(self):
        from context_menu import ContextMenu
        pane = self.app.left
        folder = self.left / '资料目录'; folder.mkdir()
        pane.navigate(self.left)
        pump(self.root, lambda: not pane.nav_pending and any(e.name == folder.name for e in pane.entries))
        index = next(i for i, e in enumerate(pane.entries) if e.name == folder.name)
        pane.list.selection_clear(0, 'end'); pane.list.selection_set(index + 1); pane.list.activate(index + 1)
        folder_item = pane.entries[index]
        captures = []
        class FakeMenu:
            def __init__(inner, parent, callbacks, comparison): inner.callbacks = callbacks
            def show(inner, x, y, path, is_dir, *, multi=False, **kwargs):
                captures.append({'path': path, 'is_dir': is_dir, 'multi': multi, 'callbacks': inner.callbacks,
                                 'open_dir': kwargs.get('open_dir'), 'names': kwargs.get('names'),
                                 'background': kwargs.get('background', False)})
        with patch('app.ContextMenu', FakeMenu):
            self.app.show_context_menu(pane, folder_item, SimpleNamespace(x_root=2, y_root=3))
            self.app.show_context_menu(pane, None, SimpleNamespace(x_root=2, y_root=3))
        folder_capture, blank_capture = captures
        def describe(capture):
            menu = ContextMenu(self.root, capture['callbacks'], self.app.comparison).create(
                capture['path'], capture['is_dir'], multi=capture['multi'],
                open_dir=capture['open_dir'], names=capture['names'],
                background=capture['background'])
            try:
                rows = []
                for i in range(menu.index('end') + 1):
                    kind = menu.type(i)
                    if kind == 'separator':
                        rows.append(('separator',))
                    else:
                        values = [kind, menu.entrycget(i, 'label')]
                        if kind == 'command':
                            values.append(menu.entrycget(i, 'state'))
                        if kind == 'cascade':
                            submenu = self.root.nametowidget(menu.entrycget(i, 'menu'))
                            values.append(tuple(submenu.entrycget(j, 'label')
                                                for j in range(submenu.index('end') + 1)
                                                if submenu.type(j) != 'separator'))
                        rows.append(tuple(values))
                return rows
            finally:
                menu.destroy()
        folder_rows = describe(folder_capture)
        blank_rows = describe(blank_capture)
        self.assertEqual(blank_capture['path'], self.left)
        self.assertTrue(blank_capture['is_dir'])
        self.assertFalse(blank_capture['multi'])
        self.assertTrue(blank_capture['background'])
        self.assertFalse(folder_capture['background'])
        self.assertEqual(folder_capture['path'], folder)
        folder_labels = [row[1] for row in folder_rows if len(row) > 1]
        labels = [row[1] for row in blank_rows if len(row) > 1]
        for hint in ('Ctrl+Shift+1', 'Ctrl+Shift+2', 'Ctrl+V', 'Ctrl+R'):
            with self.subTest(hint=hint):
                self.assertTrue(any(hint in label for label in labels), hint)
        for kept in ('复制名称', 'SVN 操作', 'GIT 操作', '在此打开', '在当前目录打开控制台', '刷新'):
            with self.subTest(kept=kept):
                self.assertTrue(any(kept in label for label in labels), kept)
        for forbidden in ('重命名', 'F5', 'F6', 'Ctrl+X', 'Ctrl+C', 'Delete', 'Shift+Delete'):
            with self.subTest(forbidden=forbidden):
                self.assertFalse(any(forbidden in label for label in labels), forbidden)
        for kept in ('重命名', 'F5', 'F6', 'Ctrl+X', 'Delete'):
            with self.subTest(item=kept):
                self.assertTrue(any(kept in label for label in folder_labels), kept)
        svn = next(row for row in blank_rows if len(row) > 1 and row[1] == 'SVN 操作')
        self.assertIn('更新…', svn[2])
        self.assertIn('提交…', svn[2])
        git = next(row for row in blank_rows if len(row) > 1 and row[1] == 'GIT 操作')
        self.assertIn('拉取…', git[2])
        self.assertIn('提交…', git[2])

    def test_blank_click_and_keyboard_context_menu_without_selection_target_current_directory(self):
        pane = self.app.left
        captured = []
        class FakeMenu:
            def __init__(inner, parent, callbacks, comparison): pass
            def show(inner, x, y, path, is_dir, *, multi=False, **kwargs):
                captured.append((path, is_dir, multi))
        pane.list.selection_clear(0, 'end')
        with patch.object(pane.list, 'nearest', return_value=-1), \
             patch.object(pane.list, 'bbox', return_value=None), patch('app.ContextMenu', FakeMenu):
            self.assertEqual(pane.context_click(SimpleNamespace(y=9999, x_root=1, y_root=2)), 'break')
            self.assertEqual(self.app.keyboard_context_menu(), 'break')
        self.assertEqual(captured, [(self.left, True, False), (self.left, True, False)])

if __name__=='__main__':unittest.main(verbosity=2)
