"""Context menu and explicit external-tool actions for the Windows prototype.

The caller supplies a frozen target and owns selection/focus and confirmations.
No external process is started until the corresponding menu command is invoked.
"""
from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import subprocess
import tkinter as tk
from tkinter import messagebox


class ExternalToolError(Exception):
    pass


def _discover(executable, relative_candidates):
    found = shutil.which(executable)
    if found and Path(found).is_file():
        return Path(found)
    for key in ('ProgramW6432', 'ProgramFiles', 'ProgramFiles(x86)'):
        base = os.environ.get(key)
        if base:
            for candidate in relative_candidates:
                path = Path(base) / candidate
                if path.is_file():
                    return path
    return None


def find_tortoise():
    return _discover('TortoiseProc.exe', [Path('TortoiseSVN/bin/TortoiseProc.exe')])


def find_beyond_compare():
    return _discover('BCompare.exe', [Path('Beyond Compare 5/BCompare.exe'), Path('Beyond Compare 4/BCompare.exe')])


def _existing(path):
    path = Path(path)
    if not path.exists():
        raise ExternalToolError(f'对象不存在或不可访问：{path}')
    return path


def launch_svn(path, action, executable=None, *, popen=None):
    path = _existing(path)
    if action not in ('log', 'repostatus'):
        raise ExternalToolError('不支持的 SVN 操作')
    exe = Path(executable) if executable is not None else find_tortoise()
    if exe is None or not exe.is_file():
        raise ExternalToolError('未找到 TortoiseSVN，请先安装或检查程序位置')
    try:
        return (popen or subprocess.Popen)([str(exe), f'/command:{action}', f'/path:{path}'], shell=False)
    except OSError as exc:
        raise ExternalToolError(f'无法启动 TortoiseSVN：{exc}') from exc


@dataclass
class ComparisonSelection:
    first: Path | None = None

    def select_first(self, path):
        self.first = _existing(path)
        return self.first

    def clear(self):
        self.first = None

    def compare(self, path, executable=None, *, popen=None):
        if self.first is None:
            raise ExternalToolError('请先选择比较的第一项')
        first = _existing(self.first)
        second = _existing(path)
        if first.is_dir() != second.is_dir():
            raise ExternalToolError('比较对象类型不一致：请同时选择两个文件或两个文件夹')
        exe = Path(executable) if executable is not None else find_beyond_compare()
        if exe is None or not exe.is_file():
            raise ExternalToolError('未找到 Beyond Compare，请先安装或检查程序位置')
        try:
            return (popen or subprocess.Popen)([str(exe), str(first), str(second)], shell=False)
        except OSError as exc:
            raise ExternalToolError(f'无法启动 Beyond Compare：{exc}') from exc


def reveal_in_explorer(path, *, popen=None):
    path = _existing(path)
    try:
        return (popen or subprocess.Popen)(['explorer.exe', '/select,' + str(path)], shell=False)
    except OSError as exc:
        raise ExternalToolError(f'无法打开 Windows 资源管理器：{exc}') from exc


def show_properties(path):
    path = _existing(path)
    if os.name != 'nt':
        raise ExternalToolError('文件属性入口仅支持 Windows')
    try:
        os.startfile(str(path), 'properties')
    except OSError as exc:
        raise ExternalToolError(f'无法显示属性：{exc}') from exc


class ContextMenu:
    """Create a fresh menu per invocation; callbacks receive the captured path.

    `callbacks`: open(path), enter(path), copy(path), move(path), refresh(),
    comparison_changed(path_or_none). Each callback is optional; missing actions
    are disabled. Comparison state may be shared across panel menus by passing
    the same ComparisonSelection instance.
    """
    def __init__(self, parent, callbacks, comparison=None):
        self.parent = parent
        self.callbacks = callbacks
        self.comparison = comparison if comparison is not None else ComparisonSelection()

    def _notice(self, action):
        try:
            action()
        except ExternalToolError as exc:
            messagebox.showerror('无法执行操作', str(exc), parent=self.parent)

    def _callback(self, name, *args):
        callback = self.callbacks.get(name)
        if callback is not None:
            callback(*args)

    def create(self, path=None, is_dir=False):
        # Path instance and type are bound now, not looked up from current focus.
        frozen = Path(path) if path is not None else None
        directory = bool(is_dir)
        palette = getattr(self.parent, '_workspace_palette', None)
        colors = {} if palette is None else {
            'background': palette['surface'], 'foreground': palette['text'],
            'activebackground': palette['selected'], 'activeforeground': palette['on_selected'],
        }
        menu = tk.Menu(self.parent, tearoff=False, **colors)
        def add(label, callback, enabled=True):
            menu.add_command(label=label, command=callback, state='normal' if enabled else 'disabled')
        if frozen is not None:
            action = 'enter' if directory else 'open'
            add('打开 / 进入  Enter', lambda: self._callback(action, frozen), action in self.callbacks)
            add('复制到另一侧  F5', lambda: self._callback('copy', frozen), 'copy' in self.callbacks)
            add('剪切迁移到另一侧  F6', lambda: self._callback('move', frozen), not directory and 'move' in self.callbacks)
            menu.add_separator()
            def choose():
                value = self.comparison.select_first(frozen)
                self._callback('comparison_changed', value)
            add('选为比较第一项  Ctrl+Shift+1', lambda: self._notice(choose))
            add('与第一项比较  Ctrl+Shift+2', lambda: self._notice(lambda: self.comparison.compare(frozen)), self.comparison.first is not None)
            if self.comparison.first is not None:
                def clear():
                    self.comparison.clear(); self._callback('comparison_changed', None)
                add('取消比较第一项', clear)
            menu.add_separator()
            add('SVN 查看修改', lambda: self._notice(lambda: launch_svn(frozen, 'repostatus')))
            add('SVN 日志', lambda: self._notice(lambda: launch_svn(frozen, 'log')))
            menu.add_separator()
            add('在资源管理器中定位', lambda: self._notice(lambda: reveal_in_explorer(frozen)))
            add('属性', lambda: self._notice(lambda: show_properties(frozen)))
            menu.add_separator()
        add('刷新  Ctrl+R', lambda: self._callback('refresh'), 'refresh' in self.callbacks)
        return menu

    def show(self, x, y, path=None, is_dir=False):
        menu = self.create(path, is_dir)
        try:
            menu.tk_popup(x, y)
        finally:
            menu.grab_release()
