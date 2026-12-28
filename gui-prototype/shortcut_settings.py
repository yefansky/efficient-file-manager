"""Configurable global shortcuts for the GUI; fixed context keys stay explicit.

Storage is separate from tab data. The caller must hold the session writer lock.
Invalid or concurrently edited records are never overwritten.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
import tkinter as tk
from tkinter import ttk, messagebox


# id: (visible label, default). Context-sensitive keys (Tab/Esc/etc.) are not
# rebindable: their meanings depend on the focused editor, list, or preview.
ACTIONS = {
    'switch_pane': ('切换活动栏', 'F4'),
    'rename': ('重命名', 'F2'),
    'toggle_mode': ('单双栏切换', 'F3'),
    'pin_tab': ('新建标签', 'Ctrl+T'),
    'close_tab': ('关闭标签或文件', 'Ctrl+W'),
    'next_tab': ('切换标签', 'Ctrl+Tab'),
    'drive': ('选择盘符', 'Alt+D'),
    'copy': ('复制至另一栏', 'F5'),
    'move': ('移动至另一栏', 'F6'),
    'context': ('打开右键菜单', 'Shift+F10'),
    'compare_first': ('选择比较第一项', 'Ctrl+Shift+1'),
    'compare_second': ('选择比较第二项', 'Ctrl+Shift+2'),
    'compare_clear': ('取消比较', 'Ctrl+Shift+0'),
    'refresh': ('刷新', 'Ctrl+R'),
    'plugin': ('适配插件', 'Ctrl+P'),
    'filter': ('过滤非命中项', 'Ctrl+S'),
    'theme': ('配色选择', 'Alt+H'),
    'search': ('定位搜索', 'Ctrl+F'),
    'html': ('HTML 页面 / 源码', 'Ctrl+Shift+H'),
    'zoom_in': ('放大界面', 'Ctrl+Plus'),
    'zoom_out': ('缩小界面', 'Ctrl+Minus'),
    'zoom_reset': ('恢复默认缩放', 'Ctrl+0'),
}
FIXED = (
    ('打开设置', 'F1'),
    ('文件复制 / 剪切 / 粘贴', 'Ctrl+C / Ctrl+X / Ctrl+V'),
    ('文件删除到回收站 / 永久删除', 'Delete / Shift+Delete'),
    ('切换活动栏（未被其他自定义快捷键占用时）', 'F4'),
    ('重命名（未被其他自定义快捷键占用时）', 'F2'),
    ('复制当前标签到对面', 'Ctrl+Shift+Y'),
    ('关闭其他所有标签', 'Ctrl+Shift+W'),
    ('切换列表 / 预览或左右栏', 'Tab / Shift+Tab'),
    ('上级目录 / 编辑搜索词', 'Backspace'),
    ('退出搜索 / 返回阅读前界面', 'Esc'),
    ('进入 / 返回目录', '方向键 → / ←'),
    ('选择预览链接 / 打开', 'Alt+←/→ / Enter'),
    ('表格翻页', 'Ctrl+PageUp / Ctrl+PageDown'),
    ('鼠标调整缩放', 'Ctrl+鼠标滚轮'),
    ('交互网页联网开关（与自定义冲突时仅按钮）', 'Alt+N'),
    ('交互网页后退 / 前进', 'Alt+← / Alt+→'),
    ('交互网页刷新（与自定义冲突时仅按钮）', 'Ctrl+Shift+R'),
)
DEFAULTS = {key: value[1] for key, value in ACTIONS.items()}
_LEGACY_ACTIONS = frozenset(set(ACTIONS) - {'rename'})
_SWITCH_FALLBACKS = ('F4', 'F7', 'F8', 'F9', 'F11', 'F12')
_RENAME_FALLBACKS = ('F2', 'Ctrl+F2', 'Ctrl+Shift+F2', 'F7', 'F8', 'F9', 'F11', 'F12')


def display_shortcuts(label, mapping):
    """Translate existing user-visible shortcut hints without modifying prose."""
    values = sorted(((old, mapping.get(action, old)) for action, old in DEFAULTS.items()),
                    key=lambda pair: len(pair[0]), reverse=True)
    for index, (old, new) in enumerate(values):
        # A temporary marker avoids a later replacement modifying an earlier one.
        label = label.replace(old, f'\u0001{index}\u0002')
    for index, (_, new) in enumerate(values): label = label.replace(f'\u0001{index}\u0002', new)
    return label


def relabel_shortcuts(label, previous, mapping):
    values = sorted(((previous[action], mapping[action]) for action in ACTIONS),
                    key=lambda pair: len(pair[0]), reverse=True)
    for index, (old, _) in enumerate(values): label = label.replace(old, f'\u0001{index}\u0002')
    for index, (_, new) in enumerate(values): label = label.replace(f'\u0001{index}\u0002', new)
    return label
_MODS = ('Ctrl', 'Alt', 'Shift')
_KEYS = {f'F{i}' for i in range(1, 13)} | set('ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789') | {'Tab', 'Plus', 'Minus'}
_RESERVED = {'F1', 'Alt+F4', 'Ctrl+Alt+Delete', 'Ctrl+PageUp', 'Ctrl+PageDown',
             'Ctrl+C', 'Ctrl+V', 'Ctrl+X', 'Ctrl+A', 'Ctrl+Z', 'Ctrl+Y',
             'Alt+Up', 'Alt+Left', 'Alt+Right', 'Alt+Tab', 'Ctrl+Shift+Tab', 'Ctrl+Tab', 'Shift+Tab'}
# Ctrl+Tab is a supported action default, not available to other actions.
_RESERVED.remove('Ctrl+Tab')


class ShortcutError(ValueError):
    pass


def normalize(value):
    if not isinstance(value, str) or len(value) > 64:
        raise ShortcutError('快捷键格式无效')
    pieces = [p.strip() for p in value.split('+')]
    if not pieces or any(not p for p in pieces):
        raise ShortcutError('使用例如 Ctrl+Shift+K 或 F4 的格式；加号写 Plus')
    aliases = {'control': 'Ctrl', 'ctrl': 'Ctrl', 'alt': 'Alt', 'shift': 'Shift',
               'tab': 'Tab', 'plus': 'Plus', 'minus': 'Minus'}
    mods, key = set(), None
    for part in pieces:
        name = aliases.get(part.casefold(), part.upper())
        if name in _MODS:
            if name in mods: raise ShortcutError('修饰键重复')
            mods.add(name)
        elif key is None and name in _KEYS: key = name
        else: raise ShortcutError('只支持字母、数字、F1–F12、Tab、Plus、Minus')
    if key is None or (not mods and not key.startswith('F')):
        raise ShortcutError('普通字符必须搭配 Ctrl 或 Alt，避免干扰输入')
    if not key.startswith('F') and not ({'Ctrl', 'Alt'} & mods):
        raise ShortcutError('普通字符必须搭配 Ctrl 或 Alt，避免干扰输入')
    result = '+'.join([m for m in _MODS if m in mods] + [key])
    if result in _RESERVED:
        raise ShortcutError('该快捷键用于系统、文本编辑或固定导航，不能占用')
    return result


def _first_free(used, candidates):
    for key in candidates:
        if key not in used:
            return key
    return None


def migrate_legacy(mapping):
    """Upgrade records that still use F2 to switch panes and have no rename action."""
    if not isinstance(mapping, dict):
        return mapping
    keys = set(mapping)
    if keys == set(ACTIONS) or keys != _LEGACY_ACTIONS:
        return mapping
    migrated = dict(mapping)
    used = set(migrated.values())
    if migrated.get('switch_pane') == 'F2':
        replacement = _first_free(used - {'F2'}, _SWITCH_FALLBACKS)
        if replacement is None:
            raise ShortcutError('旧配置用 F2 切换活动栏，且没有空闲按键可改绑，原记录不会覆盖')
        migrated['switch_pane'] = replacement
        used.discard('F2')
        used.add(replacement)
    rename = _first_free(used, _RENAME_FALLBACKS)
    if rename is None:
        raise ShortcutError('无法为重命名分配快捷键，原记录不会覆盖')
    migrated['rename'] = rename
    return migrated


def validate(mapping):
    mapping = migrate_legacy(mapping)
    if not isinstance(mapping, dict) or set(mapping) != set(ACTIONS):
        raise ShortcutError('快捷键配置不完整或版本不支持')
    clean = {key: normalize(value) for key, value in mapping.items()}
    reverse = {}
    for key, value in clean.items():
        if value in reverse:
            raise ShortcutError(f'{ACTIONS[key][0]} 与 {ACTIONS[reverse[value]][0]} 都使用 {value}')
        reverse[value] = key
    return clean


def tk_sequences(value):
    """Return Tcl/Tk spellings including Windows shifted-digit keysyms."""
    parts = normalize(value).split('+')
    mods, key = parts[:-1], parts[-1]
    tkmods = ['Control' if item == 'Ctrl' else item for item in mods]
    canonical = {'Plus':'plus', 'Minus':'minus', 'Tab':'Tab'}.get(key, key.lower() if len(key) == 1 and key.isalpha() else key)
    seq = '<' + '-'.join(tkmods + [canonical]) + '>'
    result = [seq]
    if len(key) == 1 and key.isalpha() and 'Shift' in mods:
        result.append('<' + '-'.join(tkmods + [key.upper()]) + '>')
    if 'Shift' in mods and key.isdigit():
        symbol = {'0':'parenright','1':'exclam','2':'at','3':'numbersign','4':'dollar',
                  '5':'percent','6':'asciicircum','7':'ampersand','8':'asterisk','9':'parenleft'}[key]
        result.append('<' + '-'.join(tkmods + [symbol]) + '>')
    if key == 'Plus' and 'Shift' not in mods:
        # On standard keyboards '+' is Shift+'='; Ctrl+= is the common zoom-in alias.
        result.extend(['<' + '-'.join(tkmods + ['equal']) + '>', '<' + '-'.join(tkmods + ['KP_Add']) + '>'])
    if key == 'Minus': result.append('<' + '-'.join(tkmods + ['KP_Subtract']) + '>')
    if key == '0': result.append('<' + '-'.join(tkmods + ['KP_0']) + '>')
    return tuple(dict.fromkeys(result))


def _digest(raw):
    return None if raw is None else hashlib.sha256(raw).digest()


class ShortcutStore:
    def __init__(self, path, *, writable):
        self.path = Path(path) if path is not None else None
        self.writable = bool(writable and path is not None)
        self.expected = None
        self.loaded = False

    def _read(self):
        if self.path is None: return None
        try: return self.path.read_bytes()
        except FileNotFoundError: return None

    def load(self):
        self.loaded = False
        try:
            raw = self._read()
            if raw is None: result = dict(DEFAULTS)
            else:
                if len(raw) > 64 * 1024: raise ShortcutError('快捷键记录过大')
                data = json.loads(raw.decode('utf-8'))
                if not isinstance(data, dict) or set(data) != {'version', 'shortcuts'} or data['version'] != 1:
                    raise ShortcutError('快捷键记录格式或版本不支持')
                result = validate(migrate_legacy(data['shortcuts']))
            self.expected = _digest(raw); self.loaded = True
            return result
        except (OSError, UnicodeError, ValueError, TypeError) as exc:
            raise ShortcutError(f'快捷键记录无法读取，原文件不会覆盖：{exc}') from exc

    def save(self, mapping):
        clean = validate(mapping)
        if not self.writable or not self.loaded:
            raise ShortcutError('未取得运行数据写入锁或记录不可读，不能保存')
        temp = None
        try:
            if _digest(self._read()) != self.expected:
                self.loaded = False; raise ShortcutError('快捷键记录已被外部更改，不能覆盖')
            payload = (json.dumps({'version':1, 'shortcuts':clean}, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
            fd, temp = tempfile.mkstemp(prefix='.shortcuts-', suffix='.tmp', dir=self.path.parent)
            with os.fdopen(fd, 'wb') as out:
                out.write(payload); out.flush(); os.fsync(out.fileno())
            if _digest(self._read()) != self.expected:
                self.loaded = False; raise ShortcutError('快捷键记录已被外部更改，不能覆盖')
            os.replace(temp, self.path); temp = None; self.expected = _digest(payload)
        except OSError as exc:
            raise ShortcutError(f'保存失败，原记录保留：{exc}') from exc
        finally:
            if temp:
                try: os.unlink(temp)
                except OSError: pass
        return clean


class ShortcutDialog(tk.Toplevel):
    """Edit a draft; only Apply mutates bindings or persistence."""
    def __init__(self, parent, mapping, apply, *, theme=None, appearance=None):
        super().__init__(parent)
        self.title('高效文件管理器 · 设置'); self.geometry('700x580'); self.transient(parent)
        self.draft = dict(mapping); self.apply_callback = apply
        self.selected_action = None
        if appearance:
            box = tk.LabelFrame(self, text='显示（立即生效）')
            box.pack(fill='x', padx=12, pady=(8, 0))
            tk.Label(box, text='配色').pack(side='left', padx=6)
            choice = ttk.Combobox(box, state='readonly', width=8, values=appearance['themes'])
            choice.set(appearance['theme'])
            choice.bind('<<ComboboxSelected>>', lambda event: appearance['set_theme'](choice.get()))
            choice.pack(side='left')
            tk.Label(box, text='界面缩放').pack(side='left', padx=(16, 4))
            self.zoom_label = tk.Label(box, text=appearance['zoom_value']())
            def zoom(delta):
                appearance['zoom_change'](delta)
                self.zoom_label.config(text=appearance['zoom_value']())
            tk.Button(box, text='－', command=lambda: zoom(-1)).pack(side='left')
            self.zoom_label.pack(side='left', padx=5)
            tk.Button(box, text='＋', command=lambda: zoom(1)).pack(side='left')
            def reset_zoom():
                appearance['zoom_reset'](); self.zoom_label.config(text=appearance['zoom_value']())
            tk.Button(box, text='恢复缩放', command=reset_zoom).pack(side='left', padx=8)
            if appearance.get('code_button'):
                row = tk.Frame(self)
                row.pack(fill='x', padx=12, pady=(6, 0))
                tk.Label(row, text='代码主题').pack(side='left', padx=6)
                appearance['code_button'](row).pack(side='left')
                tk.Label(row, text='即时生效，可在菜单中自定义底色').pack(side='left', padx=10)
        tk.Label(self, text='选择操作，输入快捷键后点“设定”；冲突会提示。', anchor='w').pack(fill='x', padx=12, pady=8)
        self.tree = ttk.Treeview(self, columns=('action', 'key'), show='headings', height=17)
        self.tree.heading('action', text='操作'); self.tree.heading('key', text='快捷键')
        self.tree.column('action', width=390); self.tree.column('key', width=180)
        self.tree.pack(fill='both', expand=True, padx=12)
        self.tree.bind('<<TreeviewSelect>>', self._selected)
        line = tk.Frame(self); line.pack(fill='x', padx=12, pady=8)
        tk.Label(line, text='新快捷键').pack(side='left')
        self.entry = tk.Entry(line); self.entry.pack(side='left', fill='x', expand=True, padx=8)
        self.entry.bind('<Return>', lambda event: self.set_value())
        tk.Button(line, text='设定', command=self.set_value).pack(side='left')
        fixed = '；'.join(f'{label}：{value}' for label, value in FIXED)
        tk.Label(self, text='固定操作（避免与输入和导航冲突）：' + fixed, wraplength=660, justify='left', anchor='w').pack(fill='x', padx=12)
        bottom = tk.Frame(self); bottom.pack(fill='x', padx=12, pady=12)
        tk.Button(bottom, text='恢复默认', command=self.reset).pack(side='left')
        tk.Button(bottom, text='取消', command=self.destroy).pack(side='right')
        tk.Button(bottom, text='保存并应用', command=self.save).pack(side='right', padx=8)
        self.refresh()
        self.bind('<Escape>', lambda event: self.destroy())
        self.tree.focus_set()
        self.tree.focus(next(iter(ACTIONS)))
        self.tree.selection_set(self.tree.focus())
        self.tree.bind('<Return>', self.edit_selected)

    def edit_selected(self, event=None):
        self.entry.focus_set()
        self.entry.selection_range(0, 'end')
        return 'break'

    def refresh(self):
        selection = self.selected_action
        self.tree.delete(*self.tree.get_children())
        for key, (label, _) in ACTIONS.items(): self.tree.insert('', 'end', iid=key, values=(label, self.draft[key]))
        if selection: self.tree.selection_set(selection)

    def _selected(self, event=None):
        selected = self.tree.selection()
        if selected:
            self.selected_action = selected[0]
            self.entry.delete(0, 'end')
            self.entry.insert(0, self.draft[self.selected_action])

    def set_value(self):
        if not self.selected_action:
            messagebox.showwarning('快捷键', '请先选择一个操作', parent=self); return
        try:
            proposed = dict(self.draft); proposed[self.selected_action] = normalize(self.entry.get())
            self.draft = validate(proposed)
        except ShortcutError as exc:
            messagebox.showerror('快捷键冲突或无效', str(exc), parent=self); return
        self.refresh()

    def reset(self):
        self.draft = dict(DEFAULTS); self.refresh()

    def save(self):
        try: self.apply_callback(validate(self.draft))
        except (ShortcutError, OSError) as exc:
            messagebox.showerror('无法保存快捷键', str(exc), parent=self); return
        self.destroy()
