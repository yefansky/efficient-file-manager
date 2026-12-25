"""GUI wiring for rename, copy-name and open-here. Isolated TEMP directories."""
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
import tkinter as tk

from app import App
from core import list_directory
from open_here import OpenHereTool, set_cached_tools
from shortcut_settings import DEFAULTS, ShortcutStore


class Service:
    def list_directory(self, path):
        return list_directory(path)

    def close(self):
        pass


def pump(root, predicate, timeout=8):
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        root.update()
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError('GUI state did not converge')


def temp_root():
    return tempfile.TemporaryDirectory(dir=os.environ.get('TEMP') or os.environ['PROTOTYPE_TEST_ROOT'])


class RenameOpenHereGuiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = temp_root()
        base = Path(self.tmp.name)
        self.left = base / '左 栏'
        self.right = base / '右 栏'
        self.left.mkdir(); self.right.mkdir()
        self.file = self.left / '报告 最终.txt'
        self.file.write_text('data', encoding='utf-8')
        self.folder = self.left / '资料目录'
        self.folder.mkdir()
        self.other = self.left / '另一文件.txt'
        self.other.write_text('other', encoding='utf-8')
        self.root = tk.Tk(); self.root.withdraw()
        self.app = App(self.root, self.left, self.right, Service())
        pump(self.root, lambda: self.app.left.current_path == self.left and not self.app.left.nav_pending)
        self.app.set_active(self.app.left)

    def tearDown(self):
        self.app.close(); self.tmp.cleanup()

    def select_name(self, name):
        pane = self.app.left
        index = next(i for i, entry in enumerate(pane.entries) if entry.name == name)
        pane.list.selection_clear(0, 'end')
        pane.list.selection_set(index + 1)
        pane.list.activate(index + 1)
        pane.selection_changed()
        return pane.entries[index]

    def test_f2_renames_file_and_reselects_after_refresh(self):
        self.select_name(self.file.name)
        dialog = Mock(); dialog.result = '新报告.txt'
        with patch('app.RenameDialog', return_value=dialog):
            self.assertEqual(self.app.rename_shortcut(SimpleNamespace(widget=self.app.left.list)), 'break')
        pump(self.root, lambda: (self.left / '新报告.txt').exists() and not self.app.left.nav_pending
             and self.app.left.selected() is not None
             and self.app.left.selected().name == '新报告.txt')
        self.assertFalse(self.file.exists())
        self.assertEqual((self.left / '新报告.txt').read_text(encoding='utf-8'), 'data')

    def test_rename_cancel_and_overwrite_leave_original(self):
        item = self.select_name(self.file.name)
        dialog = Mock(); dialog.result = None
        with patch('app.RenameDialog', return_value=dialog):
            self.app.rename_entry(self.app.left, item.path)
        self.assertTrue(self.file.exists())
        dialog.result = self.other.name
        with patch('app.RenameDialog', return_value=dialog), patch('app.messagebox.showerror') as error:
            self.app.rename_entry(self.app.left, item.path)
            error.assert_called()
        self.assertTrue(self.file.exists())
        self.assertEqual(self.other.read_text(encoding='utf-8'), 'other')

    def test_copy_names_for_multi_selection_keeps_extensions(self):
        pane = self.app.left
        names = {self.file.name, self.other.name}
        pane.list.selection_clear(0, 'end')
        for index, entry in enumerate(pane.entries):
            if entry.name in names:
                pane.list.selection_set(index + 1)
        copied = []
        with patch.object(self.root, 'clipboard_clear'), patch.object(self.root, 'clipboard_append', side_effect=copied.append):
            self.app.copy_entry_names(self.app.selected_file_paths(pane))
        self.assertEqual(set(copied[0].split('\n')), names)

    def test_blank_and_path_open_here_use_clicked_pane_directory(self):
        self.select_name(self.file.name)
        captures = []

        class FakeMenu:
            def __init__(inner, parent, callbacks, comparison):
                inner.callbacks = callbacks
            def show(inner, x, y, path, is_dir, *, multi=False, **kwargs):
                captures.append({'path': path, 'open_dir': kwargs.get('open_dir'),
                                 'is_dir': is_dir, 'multi': multi,
                                 'callbacks': inner.callbacks, 'names': kwargs.get('names'),
                                 'background': kwargs.get('background', False)})

        with patch('app.ContextMenu', FakeMenu):
            self.app.show_context_menu(self.app.left, None, SimpleNamespace(x_root=1, y_root=2))
            self.app.path_context_menu(SimpleNamespace(widget=self.app.left.trail, x_root=3, y_root=4))
            self.app.set_active(self.app.right)
            self.app.path_context_menu(SimpleNamespace(widget=self.app.right.path_entry, x_root=5, y_root=6))
        dangerous = ('rename', 'copy', 'move', 'copy_files', 'cut_files',
                     'recycle_files', 'delete_files')
        from context_menu import ContextMenu
        for capture, directory in ((captures[0], self.left), (captures[1], self.left),
                                   (captures[2], self.right)):
            self.assertEqual(capture['path'], directory)
            self.assertTrue(capture['is_dir'])
            self.assertTrue(capture['background'])
            self.assertEqual(capture['open_dir'], directory)
            self.assertFalse(capture['multi'])
            self.assertIn('paste_files', capture['callbacks'])
            self.assertIn('refresh', capture['callbacks'])
            self.assertIn('copy_names', capture['callbacks'])
            for name in dangerous:
                self.assertNotIn(name, capture['callbacks'])
            menu = ContextMenu(self.root, capture['callbacks'], self.app.comparison).create(
                capture['path'], capture['is_dir'], multi=capture['multi'],
                open_dir=capture['open_dir'], names=capture['names'],
                background=capture['background'])
            try:
                labels = [menu.entrycget(i, 'label') for i in range(menu.index('end') + 1)
                          if menu.type(i) != 'separator']
                for kept in ('复制名称', 'SVN 操作', 'GIT 操作', '粘贴', '在此打开', '刷新', '控制台'):
                    self.assertTrue(any(kept in label for label in labels), kept)
                for forbidden in ('重命名', '剪切', '移动', '删除'):
                    self.assertFalse(any(forbidden in label for label in labels), forbidden)
            finally:
                menu.destroy()

    def test_file_and_folder_open_here_targets(self):
        captures = []

        class FakeMenu:
            def __init__(inner, parent, callbacks, comparison):
                pass
            def show(inner, x, y, path, is_dir, *, multi=False, **kwargs):
                captures.append((path, is_dir, kwargs.get('open_dir')))

        file_item = self.select_name(self.file.name)
        folder_item = next(entry for entry in self.app.left.entries if entry.name == self.folder.name)
        with patch('app.ContextMenu', FakeMenu):
            self.app.show_context_menu(self.app.left, file_item, SimpleNamespace(x_root=1, y_root=2))
            self.app.show_context_menu(self.app.left, folder_item, SimpleNamespace(x_root=1, y_root=2))
        self.assertEqual(captures[0], (self.file, False, self.left))
        self.assertEqual(captures[1], (self.folder, True, self.folder))

    def test_copy_names_uses_clicked_item_when_outside_selection(self):
        pane = self.app.left
        names = {self.file.name, self.other.name}
        pane.list.selection_clear(0, 'end')
        for index, entry in enumerate(pane.entries):
            if entry.name in names:
                pane.list.selection_set(index + 1)
        folder_item = next(entry for entry in pane.entries if entry.name == self.folder.name)
        captures = []

        class FakeMenu:
            def __init__(inner, parent, callbacks, comparison):
                inner.callbacks = callbacks
            def show(inner, x, y, path, is_dir, *, multi=False, **kwargs):
                captures.append({'path': path, 'multi': multi, 'names': kwargs.get('names'),
                                 'callbacks': inner.callbacks})

        with patch('app.ContextMenu', FakeMenu):
            self.app.show_context_menu(pane, folder_item, SimpleNamespace(x_root=1, y_root=2))
            file_item = next(entry for entry in pane.entries if entry.name == self.file.name)
            self.app.show_context_menu(pane, file_item, SimpleNamespace(x_root=1, y_root=2))
        self.assertEqual(captures[0]['path'], self.folder)
        self.assertFalse(captures[0]['multi'])
        self.assertEqual(tuple(captures[0]['names']), (self.folder,))
        self.assertTrue(captures[1]['multi'])
        self.assertEqual(set(captures[1]['names']), {self.file, self.other})

    def test_open_here_menu_lists_cached_tools_without_launching(self):
        from context_menu import ContextMenu
        exe = Path(self.tmp.name) / 'fake-code.exe'
        exe.write_bytes(b'x')
        tool = OpenHereTool('vscode', 'VS Code', exe, pass_path=True, use_cwd=True)
        set_cached_tools((tool,))
        menu = ContextMenu(self.root, {'manage_open_here': lambda: None, 'refresh': lambda: None})
        created = menu.create(self.folder, True, open_dir=self.folder)
        index = next(i for i in range(created.index('end') + 1)
                     if created.type(i) == 'cascade' and created.entrycget(i, 'label') == '在此打开')
        submenu = self.root.nametowidget(created.entrycget(index, 'menu'))
        self.assertEqual(submenu.entrycget(0, 'label'), self.folder.name)
        self.assertEqual(submenu.entrycget(0, 'state'), 'disabled')
        sublabels = [submenu.entrycget(i, 'label') for i in range(submenu.index('end') + 1)
                     if submenu.type(i) == 'command']
        self.assertIn('VS Code', sublabels)
        self.assertIn('管理工具入口…', sublabels)
        vscode = next(i for i in range(submenu.index('end') + 1)
                      if submenu.type(i) == 'command' and submenu.entrycget(i, 'label') == 'VS Code')
        with patch('context_menu.launch_tool') as launch:
            submenu.invoke(vscode)
            launch.assert_called_once_with(tool, self.folder)
        created.destroy()

    def test_open_here_menu_separates_editors_and_terminals(self):
        from context_menu import ContextMenu
        editor = Path(self.tmp.name) / 'fake-code.exe'
        terminal = Path(self.tmp.name) / 'fake-wt.exe'
        editor.write_bytes(b'x'); terminal.write_bytes(b'x')
        tools = (OpenHereTool('vscode', 'VS Code', editor, pass_path=True, use_cwd=True),
                 OpenHereTool('wt', 'Windows Terminal', terminal, args=('-d',),
                              pass_path=True, use_cwd=True))
        set_cached_tools(tools)
        menu = ContextMenu(self.root, {'refresh': lambda: None})
        created = menu.create(None, open_dir=self.left)
        index = next(i for i in range(created.index('end') + 1)
                     if created.type(i) == 'cascade' and created.entrycget(i, 'label') == '在此打开')
        submenu = self.root.nametowidget(created.entrycget(index, 'menu'))
        rows = [(submenu.type(i), submenu.entrycget(i, 'label') if submenu.type(i) != 'separator' else '')
                for i in range(submenu.index('end') + 1)]
        self.assertEqual(rows[0], ('command', self.left.name))
        self.assertEqual(submenu.entrycget(0, 'state'), 'disabled')
        labels = [label for kind, label in rows if kind == 'command']
        self.assertLess(labels.index('VS Code'), labels.index('Windows Terminal'))
        vscode = next(i for i, (kind, label) in enumerate(rows) if label == 'VS Code')
        term = next(i for i, (kind, label) in enumerate(rows) if label == 'Windows Terminal')
        self.assertTrue(any(kind == 'separator' for kind, _ in rows[vscode + 1:term]))
        created.destroy()

    def test_rename_dialog_is_marked_open_before_wait(self):
        item = self.select_name(self.file.name)
        seen = []

        def factory(parent, path, is_dir):
            seen.append(self.app._rename_dialog is not None)
            seen.append(self.app.rename_shortcut(SimpleNamespace(widget=self.app.left.list)))
            dialog = Mock(); dialog.result = None
            return dialog

        with patch('app.RenameDialog', side_effect=factory):
            self.app.rename_entry(self.app.left, item.path)
        self.assertEqual(seen, [True, 'break'])
        self.assertIsNone(self.app._rename_dialog)
        self.assertTrue(self.file.exists())

    def test_legacy_f2_switch_migrates_without_rewriting_until_save(self):
        session = Path(self.tmp.name) / 'session.json'
        legacy = {key: value for key, value in DEFAULTS.items() if key != 'rename'}
        legacy['switch_pane'] = 'F2'
        path = session.with_name('shortcuts.json')
        path.write_text(json.dumps({'version': 1, 'shortcuts': legacy}, ensure_ascii=False), encoding='utf-8')
        original = path.read_bytes()
        loaded = ShortcutStore(path, writable=True)
        mapping = loaded.load()
        self.assertEqual(mapping['rename'], 'F2')
        self.assertEqual(mapping['switch_pane'], 'F4')
        self.assertEqual(path.read_bytes(), original)

    def test_default_shortcuts_bind_f2_rename_and_keep_f4_switch(self):
        self.assertEqual(self.app.shortcuts['rename'], 'F2')
        self.assertEqual(self.app.shortcuts['switch_pane'], 'F4')
        self.assertTrue(self.root.bind('<F2>'))
        self.assertTrue(self.root.bind('<F4>'))
        self.assertIn('F4', self.app.switch_button.cget('text'))
        self.assertNotIn('F2', self.app.switch_button.cget('text'))
        current = self.app.active
        self.app.switch_pane_shortcut()
        self.assertIsNot(self.app.active, current)


if __name__ == '__main__':
    unittest.main(verbosity=2)
