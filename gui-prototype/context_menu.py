"""Context menu and explicit external-tool actions for the Windows prototype.

The caller supplies a frozen target and owns selection/focus and confirmations.
No external process is started until the corresponding menu command is invoked.
"""
from dataclasses import dataclass
import base64
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
import xml.etree.ElementTree as ET
import tkinter as tk
from tkinter import messagebox
from shortcut_settings import DEFAULTS, display_shortcuts
from vcs_icons import native_icons
from workspace_icons import menu_art
from open_here import (OpenHereError, cached_tools, executable_icon_png, launch_tool,
                       refresh_tools_async)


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


def _association_argv(path):
    """Resolve only simple executable + document associations via Windows APIs."""
    import ctypes
    from ctypes import wintypes
    query = ctypes.windll.shlwapi.AssocQueryStringW
    query.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.LPCWSTR,
                      wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    query.restype = ctypes.c_long
    size = wintypes.DWORD(0)
    query(0, 1, path.suffix, 'open', None, ctypes.byref(size))
    if not 1 < size.value <= 32768:
        raise ExternalToolError('系统没有可用的默认程序，请使用“选择外部程序打开”。')
    buf = ctypes.create_unicode_buffer(size.value)
    if query(0, 1, path.suffix, 'open', buf, ctypes.byref(size)) != 0:
        raise ExternalToolError('无法读取系统默认程序，请使用“选择外部程序打开”。')
    shell = ctypes.windll.shell32
    shell.CommandLineToArgvW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_int)]
    shell.CommandLineToArgvW.restype = ctypes.POINTER(wintypes.LPWSTR)
    count = ctypes.c_int()
    ptr = shell.CommandLineToArgvW(buf.value, ctypes.byref(count))
    if not ptr:
        raise ExternalToolError('系统默认程序命令无法解析。')
    try:
        args = [ptr[i] for i in range(count.value)]
    finally:
        ctypes.windll.kernel32.LocalFree.argtypes = [wintypes.HLOCAL]
        ctypes.windll.kernel32.LocalFree.restype = wintypes.HLOCAL
        ctypes.windll.kernel32.LocalFree(ptr)
    return _validated_association_args(args, path)


def _validated_association_args(args, path):
    # Only a literal executable and a single file placeholder are safe here.
    # Complex shell, DDE, URI and packaged-app commands stay with the Shell.
    if (len(args) != 2 or args[1].lower() not in ('%1', '%l')
            or '%' in args[0] or Path(args[0]).suffix.lower() != '.exe'
            or not Path(args[0]).is_file()):
        raise ExternalToolError('系统默认程序使用复杂启动方式，请使用“选择外部程序打开”。')
    return [args[0], str(path)]


def _open_with(path):
    """Show Windows Open With, letting the Shell execute the selected app."""
    import ctypes
    from ctypes import wintypes

    class OpenAsInfo(ctypes.Structure):
        _fields_ = [('file', wintypes.LPCWSTR), ('class_name', wintypes.LPCWSTR),
                    ('flags', wintypes.DWORD)]

    dialog = ctypes.windll.shell32.SHOpenWithDialog
    dialog.argtypes = [wintypes.HWND, ctypes.POINTER(OpenAsInfo)]
    dialog.restype = ctypes.c_long
    info = OpenAsInfo(str(path), None, 4)  # OAIF_EXEC, no forced registration
    active = ctypes.windll.user32.GetActiveWindow
    active.restype = wintypes.HWND
    ole = ctypes.windll.ole32
    initialized = ole.CoInitialize(None)
    try:
        hr = dialog(active(), ctypes.byref(info))
    finally:
        if initialized >= 0:
            ole.CoUninitialize()
    if hr < 0 and (hr & 0xffffffff) != 0x800704C7:  # user cancelled
        return _choose_executable(path)


def _choose_executable(path):
    from tkinter import filedialog
    selected = filedialog.askopenfilename(title='选择打开文件的应用程序',
                                          filetypes=[('应用程序', '*.exe')])
    if selected:
        exe = Path(selected)
        if not exe.is_absolute() or exe.suffix.lower() != '.exe' or not exe.is_file():
            raise ExternalToolError('请选择有效的应用程序 (.exe)。')
        return subprocess.Popen([str(exe), str(path.absolute())], shell=False)


def _has_file_choice(extension):
    import winreg
    key = r'Software\Microsoft\Windows\CurrentVersion\Explorer\FileExts'
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key + '\\' + extension + r'\UserChoice') as choice:
            return bool(winreg.QueryValueEx(choice, 'ProgId')[0])
    except OSError:
        return False


def _default_browser():
    """Resolve the HTTPS handler without parsing or running registry commands."""
    import ctypes
    from ctypes import wintypes
    query = ctypes.windll.shlwapi.AssocQueryStringW
    query.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.LPCWSTR,
                      wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    query.restype = ctypes.c_long
    buf = ctypes.create_unicode_buffer(32768)
    size = wintypes.DWORD(len(buf))
    # ASSOCF_IS_PROTOCOL, ASSOCSTR_EXECUTABLE
    if query(0x1000, 2, 'https', 'open', buf, ctypes.byref(size)) == 0:
        exe = Path(buf.value)
        if exe.is_absolute() and exe.suffix.lower() == '.exe' and exe.is_file():
            return str(exe)
    return None


def open_external(path, *, choose_application=False):
    """Keep paths as individual arguments, including Unicode and shell characters."""
    path = _existing(path)
    if not path.is_file():
        raise ExternalToolError('外部程序打开只支持文件')
    if os.name != 'nt':
        raise ExternalToolError('外部程序打开仅支持 Windows')
    try:
        if choose_application:
            return _open_with(path)
        extension = path.suffix.lower()
        webpage = extension in ('.htm', '.html')
        if webpage and not _has_file_choice(extension):
            browser = _default_browser()
            if browser:
                return subprocess.Popen([browser, path.absolute().as_uri()], shell=False)
        # A fresh process asks the Shell for the current per-user association;
        # do not parse registry commands or embed the filename in Python code.
        result = subprocess.run(
            [sys.executable, '-c', 'import os,sys\ntry: os.startfile(sys.argv[1], sys.argv[2])\nexcept OSError as e: sys.exit(e.winerror or 1)', str(path), 'open'],
            shell=False, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=15, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if result.returncode == 1155:
            if webpage:
                browser = _default_browser()
                if browser:
                    return subprocess.Popen([browser, path.absolute().as_uri()], shell=False)
            return subprocess.Popen(_association_argv(path), shell=False)
        if result.returncode:
            raise ExternalToolError(f'系统无法打开该文件（错误码 {result.returncode}）。请检查默认应用或使用“选择外部程序打开”。')
        return None
    except subprocess.TimeoutExpired as exc:
        raise ExternalToolError('调用系统打开超时，程序可能仍会启动，请先检查后再重试。') from exc
    except OSError as exc:
        raise ExternalToolError(f'无法通过外部程序打开：{exc}') from exc


def open_console(path, *, popen=None):
    """Open an interactive Windows command prompt with the requested cwd."""
    path = _existing(path)
    if not path.is_absolute() or not path.is_dir():
        raise ExternalToolError('请选择可访问的绝对目录')
    if os.name != 'nt' and popen is None:
        raise ExternalToolError('控制台入口仅支持 Windows')
    if str(path).startswith('\\\\'):
        raise ExternalToolError('命令提示符不支持以网络 UNC 路径作为当前目录，请先映射盘符')
    executable = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32' / 'cmd.exe'
    try:
        return (popen or subprocess.Popen)([str(executable)], cwd=str(path), shell=False,
                                           creationflags=getattr(subprocess, 'CREATE_NEW_CONSOLE', 0x10))
    except OSError as exc:
        raise ExternalToolError(f'无法打开控制台：{exc}') from exc


def show_properties(path):
    path = _existing(path)
    if os.name != 'nt':
        raise ExternalToolError('文件属性入口仅支持 Windows')
    try:
        import ctypes
        from ctypes import wintypes
        # SHOP_FILEPATH uses the shell property sheet even for unassociated files.
        show = ctypes.WinDLL('shell32').SHObjectProperties
        show.argtypes = (wintypes.HWND, wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR)
        show.restype = wintypes.BOOL
        if not show(None, 2, str(path.absolute()), None):
            raise ExternalToolError(f'系统无法显示属性：{path}')
    except (OSError, AttributeError) as exc:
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

    # Do not change native menu entries while a menu is posted: Windows Tk
    # redraws the whole popup, causing visible flashes. Refresh a bounded
    # cache in the background for the next invocation instead.
    _status_cache = {}
    _status_pending = set()
    _status_lock = threading.Lock()
    _status_slots = threading.BoundedSemaphore(2)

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

    def _status_async(self, frozen):
        """Refresh cache without accessing or modifying an open Tk menu."""
        key = str(frozen)
        with self._status_lock:
            cached = self._status_cache.get(key)
            if key in self._status_pending or (cached and time.monotonic() - cached[0] < 3):
                return
            # Never queue a thread per right-click in large directories. A
            # later invocation may retry after one of the two workers exits.
            if not self._status_slots.acquire(blocking=False):
                return
            self._status_pending.add(key)
        def worker():
            try:
                statuses = {kind: local_status(frozen, kind) for kind in ('svn', 'git')}
                with self._status_lock:
                    if len(self._status_cache) >= 128:
                        self._status_cache.pop(next(iter(self._status_cache)))
                    self._status_cache[key] = (time.monotonic(), statuses)
            finally:
                with self._status_lock:
                    self._status_pending.discard(key)
                self._status_slots.release()
        try:
            threading.Thread(target=worker, daemon=True, name='vcs-status').start()
        except RuntimeError:
            with self._status_lock:
                self._status_pending.discard(key)
            self._status_slots.release()

    def create(self, path=None, is_dir=False, *, multi=False, open_dir=None, names=None,
               custom_tools=(), background=False):
        # Path instance and type are bound now, not looked up from current focus.
        frozen = Path(path) if path is not None else None
        directory = bool(is_dir)
        background = bool(background)
        palette = getattr(self.parent, '_workspace_palette', None)
        colors = {} if palette is None else {
            'background': palette['surface'], 'foreground': palette['text'],
            'activebackground': palette['selected'], 'activeforeground': palette['on_selected'],
        }
        menu = tk.Menu(self.parent, tearoff=False, **colors)
        # Keep images alive for the full lifetime of the native popup.
        menu._vcs_icons = {}
        for kind, color in (('svn', '#5d91ca'), ('git', '#e77d5c')):
            icon = tk.PhotoImage(master=menu, width=16, height=16)
            icon.put(color, to=(1, 1, 15, 15))
            icon.put('#ffffff', to=(4, 7, 12, 9))
            if kind == 'git':
                icon.put('#ffffff', to=(7, 4, 9, 12))
            menu._vcs_icons[kind] = icon
        def add(label, callback, enabled=True, *, icon=None):
            current = getattr(self.parent, '_shortcut_values', DEFAULTS)
            menu.add_command(label=display_shortcuts(label, current), command=callback,
                             state='normal' if enabled else 'disabled', **menu_art(menu, icon, enabled))
        def add_copy_text(paths):
            paths = tuple(paths)
            for label, key in (('复制名称', 'copy_names'), ('复制绝对路径', 'copy_paths')):
                add(label, lambda k=key: self._callback(k, paths),
                    bool(paths) and key in self.callbacks, icon='copy')

        if frozen is not None and not multi:
            if not background:
                action = 'enter' if directory else 'open'
                add('打开 / 进入  Enter', lambda: self._callback(action, frozen), action in self.callbacks, icon='open')
                add('重命名  F2', lambda: self._callback('rename', frozen), 'rename' in self.callbacks, icon='open')
                add_copy_text(names or (frozen,))
                add('复制到另一侧  F5', lambda: self._callback('copy', frozen), 'copy' in self.callbacks, icon='copy')
                add('剪切迁移到另一侧  F6', lambda: self._callback('move', frozen), 'move' in self.callbacks, icon='move')
                if not directory:
                    add('用默认程序打开', lambda: self._notice(lambda: open_external(frozen)), icon='external')
                    add('选择外部程序打开…', lambda: self._notice(lambda: open_external(frozen, choose_application=True)), icon='plugins')
                else:
                    add('在此文件夹打开控制台', lambda: self._notice(lambda: open_console(frozen)), icon='console')
            else:
                add_copy_text(names or (frozen,))
                if directory:
                    add('在此文件夹打开控制台', lambda: self._notice(lambda: open_console(frozen)), icon='console')
            menu.add_separator()
            def choose():
                value = self.comparison.select_first(frozen)
                self._callback('comparison_changed', value)
            add('选为比较第一项  Ctrl+Shift+1', lambda: self._notice(choose), icon='pin')
            add('与第一项比较  Ctrl+Shift+2', lambda: self._notice(lambda: self.comparison.compare(frozen)), self.comparison.first is not None, icon='compare')
            if self.comparison.first is not None:
                def clear():
                    self.comparison.clear(); self._callback('comparison_changed', None)
                add('取消比较第一项', clear, icon='clear')
            menu.add_separator()
            with self._status_lock:
                cached = self._status_cache.get(str(frozen))
            vcs_clients = (('svn', SVN_ACTIONS, find_tortoise),
                           ('git', GIT_ACTIONS, find_tortoise_git))
            native_by_kind = {}
            for kind, _actions, finder in vcs_clients:
                try:
                    native_by_kind[kind] = native_icons(kind, finder())
                except Exception:
                    native_by_kind[kind] = {}
            native_photos = {}
            menu._vcs_native_photos = native_photos
            def vcs_icon(kind, command=None):
                key = command if command is not None else ('__folder__' if directory else '__file__')
                data = native_by_kind.get(kind, {}).get(key)
                if data:
                    photo = native_photos.get(data)
                    if photo is None:
                        try:
                            photo = tk.PhotoImage(master=menu, data=base64.b64encode(data))
                        except tk.TclError:
                            photo = False
                        native_photos[data] = photo
                    if photo:
                        return photo
                return menu._vcs_icons[kind]
            for kind, actions, _finder in vcs_clients:
                status = cached[1].get(kind, '状态待更新') if cached else '状态待更新'
                add(f'{kind.upper()}：{status}', lambda: None, False)
                submenu = tk.Menu(menu, tearoff=False, **colors)
                for label, command in actions:
                    enabled = directory or command not in DIRECTORY_ONLY_ACTIONS[kind]
                    submenu.add_command(label=label, image=vcs_icon(kind, command), compound='left', state='normal' if enabled else 'disabled', command=lambda k=kind, l=label, c=command:
                                        self._vcs_action(k, frozen, l, c))
                menu.add_cascade(label=f'{kind.upper()} 操作', image=vcs_icon(kind), compound='left', menu=submenu)
            menu.add_separator()
            add('在资源管理器中定位', lambda: self._notice(lambda: reveal_in_explorer(frozen)), icon='search')
            add('属性', lambda: self._notice(lambda: show_properties(frozen)), icon='info')
            menu.add_separator()
        if multi and not background and ('copy_names' in self.callbacks or 'copy_paths' in self.callbacks):
            add_copy_text(names or ())
        clipboard_actions = (('粘贴  Ctrl+V', 'paste_files', 'paste'),)
        if not background and (frozen is not None or multi):
            clipboard_actions = (('剪切  Ctrl+X', 'cut_files', 'cut'),
                                 ('复制  Ctrl+C', 'copy_files', 'copy'),
                                 ('粘贴  Ctrl+V', 'paste_files', 'paste'),
                                 ('删除到回收站  Delete', 'recycle_files', 'trash'),
                                 ('永久删除  Shift+Delete', 'delete_files', 'delete'))
        for label, name, icon in clipboard_actions:
            if name in self.callbacks:
                add(label, lambda n=name: self._callback(n), icon=icon)
        if 'paste_files' in self.callbacks:
            menu.add_separator()
        if 'console_current' in self.callbacks:
            add('在当前目录打开控制台', lambda: self._callback('console_current'), icon='console')
        target_dir = Path(open_dir) if open_dir is not None else None
        if target_dir is not None:
            self._add_open_here(menu, colors, target_dir, custom_tools)
        add('刷新  Ctrl+R', lambda: self._callback('refresh'), 'refresh' in self.callbacks, icon='refresh')
        return menu

    def _terminal_tool(self, tool):
        if getattr(tool, 'new_console', False):
            return True
        ident = str(getattr(tool, 'id', '')).casefold()
        return ident in ('wt', 'powershell', 'gitbash', 'cmd', 'terminal')

    def _add_open_here_tool(self, submenu, menu, photos, tool, directory):
        photo = None
        data = executable_icon_png(tool.executable)
        if data:
            try:
                photo = tk.PhotoImage(master=menu, data=base64.b64encode(data))
                photos[tool.id] = photo
            except tk.TclError:
                photo = None
        options = {'label': tool.label, 'command': lambda t=tool: self._notice_open(t, directory)}
        if photo is not None:
            options.update(image=photo, compound='left')
        submenu.add_command(**options)

    def _add_open_here(self, menu, colors, directory, custom_tools):
        refresh_tools_async(custom_tools)
        tools = cached_tools() or tuple(custom_tools)
        submenu = tk.Menu(menu, tearoff=False, **colors)
        photos = {}
        menu._open_here_photos = photos
        header = Path(directory).name or str(directory)
        submenu.add_command(label=header, state='disabled')
        if not tools:
            submenu.add_command(label='正在检测可用工具…', state='disabled')
        else:
            editors = [tool for tool in tools if not self._terminal_tool(tool)]
            terminals = [tool for tool in tools if self._terminal_tool(tool)]
            for tool in editors:
                self._add_open_here_tool(submenu, menu, photos, tool, directory)
            if editors and terminals:
                submenu.add_separator()
            for tool in terminals:
                self._add_open_here_tool(submenu, menu, photos, tool, directory)
        if tools:
            submenu.add_separator()
        if 'manage_open_here' in self.callbacks:
            submenu.add_command(label='管理工具入口…', command=lambda: self._callback('manage_open_here'))
        menu.add_cascade(label='在此打开', menu=submenu)

    def _notice_open(self, tool, directory):
        def action():
            try:
                launch_tool(tool, directory)
            except OpenHereError as exc:
                raise ExternalToolError(str(exc)) from exc
        self._notice(action)

    def show(self, x, y, path=None, is_dir=False, *, multi=False, open_dir=None, names=None,
             custom_tools=(), background=False):
        menu = self.create(path, is_dir, multi=multi, open_dir=open_dir, names=names,
                           custom_tools=custom_tools, background=background)
        # Indices belong to this particular invocation, not to the live selection.
        if path is not None:
            self._status_async(Path(path))
        def dismissed(event):
            if event.widget is menu:
                menu.after_idle(menu.destroy)
        menu.bind('<Unmap>', dismissed, add='+')
        try:
            menu.tk_popup(x, y)
        finally:
            menu.grab_release()
