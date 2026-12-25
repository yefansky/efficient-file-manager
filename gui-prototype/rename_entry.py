"""Rename a file or directory and copy entry names as text.

Validation rejects overwrite, reserved Windows names, invalid characters and
path traversal. The rename dialog is optional UI around the same checks.
"""
from __future__ import annotations

import os
from pathlib import Path
import tkinter as tk
from tkinter import ttk


class RenameError(Exception):
    pass


_INVALID = set('<>:"/\\|?*')
_RESERVED = frozenset(
    {'CON', 'PRN', 'AUX', 'NUL'}
    | {f'COM{i}' for i in range(1, 10)}
    | {f'LPT{i}' for i in range(1, 10)}
)


def names_text(paths):
    """Return selected names, including extensions, one per line."""
    names = [Path(path).name for path in paths]
    if not names or any(not name for name in names):
        raise RenameError('请先选择文件或文件夹')
    return '\n'.join(names)


def selection_span(name, is_dir):
    """Files select the stem; directories select the whole name."""
    if is_dir or not name:
        return 0, len(name)
    suffix = Path(name).suffix
    if suffix and name != suffix:
        return 0, len(name) - len(suffix)
    return 0, len(name)


def validate_new_name(name):
    if not isinstance(name, str):
        raise RenameError('名称无效')
    if name != name.strip() or not name:
        raise RenameError('名称不能为空，也不能以空格开头或结尾')
    if name in ('.', '..'):
        raise RenameError('名称不能是 . 或 ..')
    if any(char in _INVALID or ord(char) < 32 for char in name):
        raise RenameError('名称包含无效字符')
    if name.endswith('.'):
        raise RenameError('名称不能以点结尾')
    if Path(name).name != name or '/' in name or '\\' in name:
        raise RenameError('名称不能包含路径')
    reserved = name.split('.')[0].upper()
    if reserved in _RESERVED:
        raise RenameError('名称是 Windows 保留名')
    if len(name) > 255:
        raise RenameError('名称不能超过 255 个字符')
    return name


def _same_entry(left, right):
    try:
        return os.path.samefile(left, right)
    except OSError:
        return False


def rename_path(source, new_name):
    """Rename within the same directory. Never overwrites a different entry."""
    source = Path(source)
    new_name = validate_new_name(new_name)
    if not source.exists():
        raise RenameError(f'对象不存在或不可访问：{source}')
    parent = source.parent
    destination = parent / new_name
    try:
        if destination.parent.resolve() != parent.resolve():
            raise RenameError('名称不能包含路径')
    except OSError as exc:
        raise RenameError(f'无法确认目标位置：{exc}') from exc
    if destination.name != new_name:
        raise RenameError('名称不能包含路径')
    if source.name == new_name:
        return source
    if destination.exists() and not _same_entry(source, destination):
        raise RenameError(f'目标已存在，不会覆盖：{destination.name}')
    try:
        os.rename(source, destination)
    except OSError as exc:
        raise RenameError(f'无法重命名：{exc}') from exc
    return destination


class RenameDialog(tk.Toplevel):
    """Ask for a new name. Cancel leaves result as None."""

    def __init__(self, parent, path, is_dir):
        super().__init__(parent)
        self.result = None
        path = Path(path)
        self.title('重命名')
        self.transient(parent)
        self.resizable(False, False)
        tk.Label(self, text=f'将“{path.name}”重命名为：', anchor='w').pack(fill='x', padx=12, pady=(12, 4))
        self.entry = ttk.Entry(self, width=42)
        self.entry.pack(fill='x', padx=12)
        self.entry.insert(0, path.name)
        start, end = selection_span(path.name, is_dir)
        self.entry.selection_range(start, end)
        self.entry.icursor(end)
        buttons = tk.Frame(self)
        buttons.pack(fill='x', padx=12, pady=12)
        tk.Button(buttons, text='取消', command=self._cancel).pack(side='right')
        tk.Button(buttons, text='确定', command=self._accept).pack(side='right', padx=(0, 8))
        self.bind('<Return>', lambda event: self._accept())
        self.bind('<Escape>', lambda event: self._cancel())
        self.protocol('WM_DELETE_WINDOW', self._cancel)
        self.entry.focus_set()
        self.grab_set()
        self.wait_window(self)

    def _accept(self):
        try:
            self.result = validate_new_name(self.entry.get())
        except RenameError as exc:
            from tkinter import messagebox
            messagebox.showerror('无法重命名', str(exc), parent=self)
            return
        self.destroy()

    def _cancel(self):
        self.result = None
        self.destroy()
