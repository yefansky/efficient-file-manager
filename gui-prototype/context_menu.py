"""Context menu and explicit external-tool actions for the Windows prototype.

The caller supplies a frozen target and owns selection/focus and confirmations.
No external process is started until the corresponding menu command is invoked.
"""
from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import subprocess
import queue
import threading
import xml.etree.ElementTree as ET
import tkinter as tk
from tkinter import messagebox
from shortcut_settings import DEFAULTS, display_shortcuts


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


def find_tortoise_git():
    return _discover('TortoiseGitProc.exe', [Path('TortoiseGit/bin/TortoiseGitProc.exe')])


# These are documented TortoiseProc commands, not arbitrary shell commands.
SVN_ACTIONS = (('查看修改 / 状态', 'repostatus'), ('日志', 'log'), ('比较修改', 'diff'),
               ('提交…', 'commit'), ('更新…', 'update'), ('清理…', 'cleanup'),
               ('添加…', 'add'), ('还原…', 'revert'), ('解决冲突…', 'resolve'),
               ('仓库浏览器', 'repobrowser'), ('切换…', 'switch'), ('合并…', 'merge'),
               ('逐行追溯', 'blame'), ('检出到此目录…', 'checkout'),
               ('编辑冲突…', 'conflicteditor'), ('版本图', 'revisiongraph'),
               ('分支 / 标签…', 'copy'), ('重命名…', 'rename'), ('版本控制删除…', 'remove'),
               ('获取锁…', 'lock'), ('释放锁…', 'unlock'), ('SVN 属性…', 'properties'),
               ('创建补丁…', 'createpatch'), ('导出…', 'export'), ('重新定位…', 'relocate'))
GIT_ACTIONS = (('查看修改 / 状态', 'repostatus'), ('日志', 'log'), ('比较修改', 'diff'),
               ('提交…', 'commit'), ('拉取…', 'pull'), ('推送…', 'push'), ('抓取…', 'fetch'),
               ('清理…', 'cleanup'), ('添加…', 'add'), ('还原…', 'revert'),
               ('切换分支…', 'switch'), ('合并…', 'merge'), ('变基…', 'rebase'),
               ('创建分支…', 'branch'), ('标签…', 'tag'), ('储藏更改…', 'stashsave'),
               ('仓库浏览器', 'repobrowser'), ('逐行追溯', 'blame'), ('克隆到此目录…', 'clone'),
               ('编辑冲突…', 'conflicteditor'), ('标记冲突已解决…', 'resolve'),
               ('重命名…', 'rename'), ('版本控制删除…', 'remove'), ('加入忽略列表…', 'ignore'),
               ('应用最近储藏…', 'stashapply'), ('弹出最近储藏…', 'stashpop'),
               ('更新子模块…', 'subupdate'), ('同步子模块…', 'subsync'),
               ('引用日志', 'reflog'), ('引用浏览器', 'refbrowse'), ('版本图', 'revisiongraph'),
               ('工作树列表', 'worktreelist'))
# Some Tortoise commands can start changing the working copy immediately.
CONFIRM_ACTIONS = frozenset(('commit', 'update', 'cleanup', 'add', 'revert', 'resolve', 'switch', 'merge',
                             'pull', 'push', 'fetch', 'rebase', 'branch', 'tag', 'stashsave',
                             'checkout', 'clone', 'conflicteditor', 'copy', 'rename', 'remove',
                             'lock', 'unlock', 'properties', 'createpatch', 'export', 'relocate',
                             'ignore', 'stashapply', 'stashpop', 'subupdate', 'subsync'))
SVN_NETWORK_ACTIONS = frozenset(('log', 'blame', 'repobrowser', 'revisiongraph'))
DIRECTORY_ONLY_ACTIONS = {'svn': frozenset(('checkout', 'relocate')),
                          'git': frozenset(('clone', 'subupdate', 'subsync', 'worktreelist'))}


def find_beyond_compare():
    return _discover('BCompare.exe', [Path('Beyond Compare 5/BCompare.exe'), Path('Beyond Compare 4/BCompare.exe')])


def _existing(path):
    path = Path(path)
    if not path.exists():
        raise ExternalToolError(f'对象不存在或不可访问：{path}')
    return path


def launch_svn(path, action, executable=None, *, popen=None):
    path = _existing(path)
    if action not in {command for _, command in SVN_ACTIONS}:
        raise ExternalToolError('不支持的 SVN 操作')
    exe = Path(executable) if executable is not None else find_tortoise()
    if exe is None or not exe.is_file():
        raise ExternalToolError('未找到 TortoiseSVN，请先安装或检查程序位置')
    try:
        return (popen or subprocess.Popen)([str(exe), f'/command:{action}', f'/path:{path}'], shell=False)
    except OSError as exc:
        raise ExternalToolError(f'无法启动 TortoiseSVN：{exc}') from exc


def launch_git(path, action, executable=None, *, popen=None):
    path = _existing(path)
    if action not in {command for _, command in GIT_ACTIONS}:
        raise ExternalToolError('不支持的 Git 操作')
    exe = Path(executable) if executable is not None else find_tortoise_git()
    if exe is None or not exe.is_file():
        raise ExternalToolError('未找到 TortoiseGit，请先安装或检查程序位置')
    try:
        return (popen or subprocess.Popen)([str(exe), f'/command:{action}', f'/path:{path}'], shell=False)
    except OSError as exc:
        raise ExternalToolError(f'无法启动 TortoiseGit：{exc}') from exc


def local_status(path, kind, *, run=None):
    """Bounded local status, intended for a background worker only."""
    path = Path(path)
    run = run or subprocess.run
    exe = shutil.which('git' if kind == 'git' else 'svn')
    if not exe:
        return '状态工具未安装'
    env = os.environ.copy()
    env.update(GIT_OPTIONAL_LOCKS='0', GIT_TERMINAL_PROMPT='0')
    if kind == 'git':
        cwd = path if path.is_dir() else path.parent
        target = '.' if path.is_dir() else path.name
        args = [exe, '-c', 'core.fsmonitor=false', '-C', str(cwd), 'status', '--porcelain=v1',
                '--untracked-files=normal', '--', target]
    elif kind == 'svn':
        # The trailing @ escapes SVN's peg revision syntax in filenames containing @.
        args = [exe, 'status', '--non-interactive', '--xml', '--verbose', '--depth', 'empty', '--', str(path) + '@']
    else:
        return '未知类型'
    try:
        result = run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=3,
                     creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), env=env)
        if result.returncode:
            return '不在工作副本或无法读取'
        if kind == 'git':
            output = result.stdout.decode('utf-8', errors='replace').strip()
            return '有本地更改' if output else '正常或被忽略'
        xml = ET.fromstring(result.stdout)
        status = xml.find('.//wc-status')
        if status is None:
            return '不在工作副本或无法读取'
        state = status.get('item', 'unknown')
        names = {'normal':'正常', 'modified':'已修改', 'added':'已添加', 'deleted':'已删除',
                 'unversioned':'未纳入版本控制', 'ignored':'已忽略', 'conflicted':'冲突',
                 'missing':'缺失', 'replaced':'已替换', 'obstructed':'阻塞', 'incomplete':'不完整'}
        return names.get(state, state)
    except subprocess.TimeoutExpired:
        return '读取超时'
    except (OSError, ET.ParseError):
        return '读取失败'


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


def open_external(path, *, choose_application=False, startfile=None):
    """Use the Windows shell's file association or its Open With dialog.

    The path is passed directly to ShellExecute through os.startfile, never
    interpolated into a command line; Unicode and shell metacharacters remain
    part of the filename.
    """
    path = _existing(path)
    if not path.is_file():
        raise ExternalToolError('外部程序打开只支持文件')
    if os.name != 'nt' and startfile is None:
        raise ExternalToolError('外部程序打开仅支持 Windows')
    try:
        return (startfile or os.startfile)(str(path), 'openas' if choose_application else 'open')
    except OSError as exc:
        raise ExternalToolError(f'无法通过外部程序打开：{exc}') from exc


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

    def _vcs_action(self, kind, frozen, label, action):
        detail = ('确认后 TortoiseSVN 将立即更新该目标。' if kind == 'svn' and action == 'update'
                  else '此操作可能修改文件、版本库或访问网络；确认后启动对应工具。')
        needs_confirmation = action in CONFIRM_ACTIONS or (kind == 'svn' and action in SVN_NETWORK_ACTIONS)
        if needs_confirmation and not messagebox.askyesno(
                f'{kind.upper()} 操作确认', f'{label}\n目标：{frozen}\n\n{detail}', parent=self.parent):
            return
        self._notice(lambda: (launch_git if kind == 'git' else launch_svn)(frozen, action))

    def _status_async(self, menu, frozen):
        """Update the open menu only; never call Tk from the worker."""
        results = queue.Queue()
        alive = [True]
        def worker():
            for kind in ('svn', 'git'):
                if not alive[0]: return
                results.put((kind, local_status(frozen, kind)))
        def poll():
            if not alive[0]: return
            try:
                while True:
                    kind, status = results.get_nowait()
                    menu.entryconfigure(menu._status_indices[kind], label=f'{kind.upper()}：{status}')
            except queue.Empty:
                pass
            if alive[0] and menu.winfo_exists():
                menu.after(80, poll)
        threading.Thread(target=worker, daemon=True, name='vcs-status').start()
        menu.after(80, poll)
        return alive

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
        menu._status_indices = {}
        def add(label, callback, enabled=True):
            current = getattr(self.parent, '_shortcut_values', DEFAULTS)
            menu.add_command(label=display_shortcuts(label, current), command=callback, state='normal' if enabled else 'disabled')
        if frozen is not None:
            action = 'enter' if directory else 'open'
            add('打开 / 进入  Enter', lambda: self._callback(action, frozen), action in self.callbacks)
            add('复制到另一侧  F5', lambda: self._callback('copy', frozen), 'copy' in self.callbacks)
            add('剪切迁移到另一侧  F6', lambda: self._callback('move', frozen), not directory and 'move' in self.callbacks)
            if not directory:
                add('用默认外部程序打开', lambda: self._notice(lambda: open_external(frozen)))
                add('选择外部程序打开…', lambda: self._notice(lambda: open_external(frozen, choose_application=True)))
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
            for kind, actions in (('svn', SVN_ACTIONS), ('git', GIT_ACTIONS)):
                add(f'{kind.upper()}：正在读取状态…', lambda: None, False)
                menu._status_indices[kind] = menu.index('end')
                submenu = tk.Menu(menu, tearoff=False, **colors)
                for label, command in actions:
                    enabled = directory or command not in DIRECTORY_ONLY_ACTIONS[kind]
                    submenu.add_command(label=label, state='normal' if enabled else 'disabled', command=lambda k=kind, l=label, c=command:
                                        self._vcs_action(k, frozen, l, c))
                menu.add_cascade(label=f'{kind.upper()} 操作', menu=submenu)
            menu.add_separator()
            add('在资源管理器中定位', lambda: self._notice(lambda: reveal_in_explorer(frozen)))
            add('属性', lambda: self._notice(lambda: show_properties(frozen)))
            menu.add_separator()
        add('刷新  Ctrl+R', lambda: self._callback('refresh'), 'refresh' in self.callbacks)
        return menu

    def show(self, x, y, path=None, is_dir=False):
        menu = self.create(path, is_dir)
        # Indices belong to this particular invocation, not to the live selection.
        alive = self._status_async(menu, Path(path)) if path is not None else None
        def dismissed(event):
            if event.widget is menu:
                if alive is not None: alive[0] = False
                menu.after_idle(menu.destroy)
        menu.bind('<Unmap>', dismissed, add='+')
        try:
            menu.tk_popup(x, y)
        finally:
            menu.grab_release()
