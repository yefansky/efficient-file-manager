"""Open a directory in an external tool without blocking the UI.

Detection is cached and refreshed in the background. Launch uses an argument
array and an explicit working directory; paths are never interpolated into a
shell command. Custom programs can be added by the user.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk


class OpenHereError(Exception):
    pass


@dataclass(frozen=True)
class OpenHereTool:
    id: str
    label: str
    executable: Path
    args: tuple[str, ...] = ()
    pass_path: bool = False
    use_cwd: bool = True
    new_console: bool = False
    custom: bool = False


_CACHE_TTL = 20
_cache_lock = threading.Lock()
_cache = {'at': 0.0, 'tools': (), 'pending': False}
_icon_cache = {}
_icon_lock = threading.Lock()


def _existing_file(path):
    path = Path(path) if path else None
    return path if path is not None and path.is_file() else None


def _is_cwd_program(path):
    try:
        return path.resolve().parent == Path.cwd().resolve()
    except OSError:
        try:
            return path.absolute().parent == Path.cwd().absolute()
        except OSError:
            return True


def _native_exe(path, *, allow_cwd=False):
    found = _existing_file(path)
    if found is None or found.suffix.lower() != '.exe':
        return None
    if not allow_cwd and _is_cwd_program(found):
        return None
    return found


def _as_candidates(candidates):
    if candidates is None:
        return ()
    if isinstance(candidates, (str, os.PathLike)):
        return (candidates,)
    return candidates


def _first_file(candidates):
    for candidate in _as_candidates(candidates):
        found = _existing_file(candidate)
        if found is not None:
            return found
    return None


def _first_native(candidates):
    for candidate in _as_candidates(candidates):
        found = _native_exe(candidate)
        if found is not None:
            return found
    return None


def _which(name):
    found = shutil.which(name)
    return _existing_file(found)


def _which_native(name):
    return _native_exe(shutil.which(name))


def _program_roots():
    roots = []
    for key in ('LOCALAPPDATA', 'ProgramW6432', 'ProgramFiles', 'ProgramFiles(x86)'):
        value = os.environ.get(key)
        if value:
            roots.append(Path(value))
    return roots


def _system_powershell():
    system_root = Path(os.environ.get('SystemRoot', r'C:\Windows'))
    return _native_exe(system_root / 'System32' / 'WindowsPowerShell' / 'v1.0' / 'powershell.exe')


def _custom_executable(path):
    path = Path(path) if path else None
    if path is None or not path.is_absolute() or path.suffix.lower() != '.exe':
        return None
    return path


def detect_builtin_tools():
    """Locate installed editors and terminals. Safe to call off the UI thread."""
    tools = []
    cursor = _first_native(
        root / 'Programs' / 'cursor' / 'Cursor.exe' for root in _program_roots()
    ) or _first_native(
        root / 'Cursor' / 'Cursor.exe' for root in _program_roots()
    ) or _which_native('Cursor.exe')
    if cursor:
        tools.append(OpenHereTool('cursor', 'Cursor', cursor, pass_path=True, use_cwd=True))
    code = _first_native(
        candidate
        for root in _program_roots()
        for candidate in (root / 'Programs' / 'Microsoft VS Code' / 'Code.exe',
                          root / 'Microsoft VS Code' / 'Code.exe')
    ) or _which_native('Code.exe')
    if code:
        tools.append(OpenHereTool('vscode', 'VS Code', code, pass_path=True, use_cwd=True))
    local_app = os.environ.get('LOCALAPPDATA', '')
    terminal = _first_native(
        Path(local_app) / 'Microsoft' / 'WindowsApps' / 'wt.exe' if local_app else None
    ) or _which_native('wt.exe') or _which_native('wt')
    if terminal:
        tools.append(OpenHereTool('wt', 'Windows Terminal', terminal, args=('-d',),
                                  pass_path=True, use_cwd=True))
    powershell = _system_powershell() or _which_native('powershell.exe')
    if powershell:
        tools.append(OpenHereTool('powershell', 'PowerShell', powershell, args=('-NoExit',),
                                  use_cwd=True, new_console=True))
    git_bash = _first_native(
        candidate
        for root in _program_roots()
        for candidate in (root / 'Git' / 'git-bash.exe',
                          root / 'Programs' / 'Git' / 'git-bash.exe'))
    git_bash = git_bash or _which_native('git-bash.exe')
    if git_bash:
        tools.append(OpenHereTool('gitbash', 'Git Bash', git_bash, args=('--cd',),
                                  pass_path=True, use_cwd=True, new_console=True))
    return tuple(tools)


def _directory(path):
    path = Path(path)
    if not path.is_absolute() or not path.is_dir():
        raise OpenHereError('请选择可访问的绝对目录')
    return path


def launch_tool(tool, directory, *, popen=None):
    directory = _directory(directory)
    if tool.custom:
        custom = _custom_executable(tool.executable)
        if custom is None:
            raise OpenHereError(f'自定义程序必须是绝对路径的 .exe：{tool.label}')
        executable = _native_exe(custom, allow_cwd=True)
    else:
        executable = _native_exe(tool.executable)
    if executable is None:
        raise OpenHereError(f'未找到程序：{tool.label}')
    argv = [str(executable), *tool.args]
    if tool.pass_path:
        argv.append(str(directory))
    kwargs = {'shell': False}
    if tool.use_cwd:
        kwargs['cwd'] = str(directory)
    if tool.new_console:
        kwargs['creationflags'] = getattr(subprocess, 'CREATE_NEW_CONSOLE', 0x10)
    try:
        return (popen or subprocess.Popen)(argv, **kwargs)
    except OSError as exc:
        raise OpenHereError(f'无法启动 {tool.label}：{exc}') from exc


def cached_tools():
    with _cache_lock:
        return _cache['tools']


def refresh_tools_async(custom=()):
    """Refresh detection without blocking the caller."""
    custom = tuple(custom)
    with _cache_lock:
        fresh = time.monotonic() - _cache['at'] < _CACHE_TTL and _cache['tools']
        if _cache['pending'] or fresh:
            return
        _cache['pending'] = True

    def worker():
        try:
            tools = detect_builtin_tools() + custom
            with _cache_lock:
                _cache['tools'] = tools
                _cache['at'] = time.monotonic()
        finally:
            with _cache_lock:
                _cache['pending'] = False

    try:
        threading.Thread(target=worker, daemon=True, name='open-here-detect').start()
    except RuntimeError:
        with _cache_lock:
            _cache['pending'] = False


def set_cached_tools(tools):
    """Test helper: replace the detection cache without launching anything."""
    with _cache_lock:
        _cache['tools'] = tuple(tools)
        _cache['at'] = time.monotonic()
        _cache['pending'] = False


def executable_icon_png(executable, size=16):
    """Return a small native icon for an executable, or None."""
    executable = _existing_file(executable)
    if executable is None or os.name != 'nt':
        return None
    try:
        stamp = executable.stat().st_mtime_ns
    except OSError:
        return None
    key = (str(executable), stamp, size)
    with _icon_lock:
        cached = _icon_cache.get(key)
    if cached is not None:
        return cached or None
    png = _extract_exe_icon(executable, size)
    with _icon_lock:
        if len(_icon_cache) >= 64:
            _icon_cache.pop(next(iter(_icon_cache)))
        _icon_cache[key] = png or b''
    return png


def _extract_exe_icon(executable, size):
    import ctypes
    from ctypes import wintypes
    try:
        from PIL import Image
    except ImportError:
        return None

    class SHFILEINFO(ctypes.Structure):
        _fields_ = [('hIcon', wintypes.HANDLE), ('iIcon', ctypes.c_int),
                    ('dwAttributes', wintypes.DWORD),
                    ('szDisplayName', wintypes.WCHAR * 260),
                    ('szTypeName', wintypes.WCHAR * 80)]

    class ICONINFO(ctypes.Structure):
        _fields_ = [('fIcon', wintypes.BOOL), ('xHotspot', wintypes.DWORD),
                    ('yHotspot', wintypes.DWORD), ('hbmMask', wintypes.HBITMAP),
                    ('hbmColor', wintypes.HBITMAP)]

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [('biSize', wintypes.DWORD), ('biWidth', wintypes.LONG),
                    ('biHeight', wintypes.LONG), ('biPlanes', wintypes.WORD),
                    ('biBitCount', wintypes.WORD), ('biCompression', wintypes.DWORD),
                    ('biSizeImage', wintypes.DWORD), ('biXPelsPerMeter', wintypes.LONG),
                    ('biYPelsPerMeter', wintypes.LONG), ('biClrUsed', wintypes.DWORD),
                    ('biClrImportant', wintypes.DWORD)]

    shell32 = ctypes.WinDLL('shell32', use_last_error=True)
    user32 = ctypes.WinDLL('user32', use_last_error=True)
    gdi32 = ctypes.WinDLL('gdi32', use_last_error=True)
    info = SHFILEINFO()
    if not shell32.SHGetFileInfoW(str(executable), 0, ctypes.byref(info), ctypes.sizeof(info), 0x100 | 0x1):
        return None
    if not info.hIcon:
        return None
    icon = ICONINFO()
    hdc = user32.GetDC(None)
    hdc_mem = gdi32.CreateCompatibleDC(hdc)
    bitmap = gdi32.CreateCompatibleBitmap(hdc, size, size)
    old = gdi32.SelectObject(hdc_mem, bitmap)
    try:
        gdi32.PatBlt(hdc_mem, 0, 0, size, size, 0x00000042)
        user32.DrawIconEx(hdc_mem, 0, 0, info.hIcon, size, size, 0, None, 0x0003)
        header = BITMAPINFOHEADER(biSize=ctypes.sizeof(BITMAPINFOHEADER), biWidth=size,
                                  biHeight=-size, biPlanes=1, biBitCount=32, biCompression=0)
        buf = (ctypes.c_char * (size * size * 4))()
        gdi32.GetDIBits(hdc_mem, bitmap, 0, size, buf, ctypes.byref(header), 0)
        image = Image.frombuffer('RGBA', (size, size), bytes(buf), 'raw', 'BGRA', 0, 1)
        from io import BytesIO
        output = BytesIO()
        image.save(output, format='PNG')
        return output.getvalue()
    except (OSError, ValueError):
        return None
    finally:
        gdi32.SelectObject(hdc_mem, old)
        gdi32.DeleteObject(bitmap)
        gdi32.DeleteDC(hdc_mem)
        user32.ReleaseDC(None, hdc)
        user32.DestroyIcon(info.hIcon)
        if icon.hbmColor:
            gdi32.DeleteObject(icon.hbmColor)
        if icon.hbmMask:
            gdi32.DeleteObject(icon.hbmMask)


class OpenHereStore:
    def __init__(self, path, *, writable):
        self.path = Path(path) if path is not None else None
        self.writable = bool(writable and path is not None)
        self.tools = []

    def load(self):
        self.tools = []
        if self.path is None or not self.path.is_file():
            return []
        try:
            data = json.loads(self.path.read_text(encoding='utf-8'))
        except (OSError, UnicodeError, ValueError) as exc:
            raise OpenHereError(f'工具入口记录无法读取，原文件不会覆盖：{exc}') from exc
        if not isinstance(data, dict) or data.get('version') != 1 or not isinstance(data.get('tools'), list):
            raise OpenHereError('工具入口记录格式或版本不支持')
        tools = []
        for item in data['tools']:
            tool = _custom_from_record(item)
            if tool is not None:
                tools.append(tool)
        self.tools = tools
        return list(tools)

    def save(self, tools):
        if not self.writable:
            raise OpenHereError('未取得运行数据写入锁，不能保存工具入口')
        records = [_record_from_tool(tool) for tool in tools]
        payload = json.dumps({'version': 1, 'tools': records}, ensure_ascii=False, indent=2) + '\n'
        temporary = self.path.with_name(self.path.name + '.tmp')
        try:
            temporary.write_text(payload, encoding='utf-8')
            os.replace(temporary, self.path)
        except OSError as exc:
            raise OpenHereError(f'保存失败，原记录保留：{exc}') from exc
        finally:
            if temporary.exists():
                try:
                    temporary.unlink()
                except OSError:
                    pass
        self.tools = list(tools)
        return list(tools)


def _custom_from_record(item):
    if not isinstance(item, dict):
        return None
    label = str(item.get('label') or '').strip()
    executable = str(item.get('executable') or '').strip()
    path = _custom_executable(executable)
    if not label or path is None:
        return None
    args = item.get('args') or []
    if not isinstance(args, list) or any(not isinstance(arg, str) for arg in args):
        return None
    identity = str(item.get('id') or hashlib.sha256(f'{label}\0{executable}'.encode()).hexdigest()[:12])
    return OpenHereTool(identity, label, path, tuple(args),
                        pass_path=bool(item.get('pass_path', True)),
                        use_cwd=bool(item.get('use_cwd', True)), custom=True)


def _record_from_tool(tool):
    return {'id': tool.id, 'label': tool.label, 'executable': str(tool.executable),
            'args': list(tool.args), 'pass_path': tool.pass_path, 'use_cwd': tool.use_cwd}


class OpenHereManager(tk.Toplevel):
    def __init__(self, parent, tools, save):
        super().__init__(parent)
        self.title('管理工具入口')
        self.transient(parent)
        self.geometry('640x360')
        self.tools = list(tools)
        self.save_callback = save
        self.tree = ttk.Treeview(self, columns=('label', 'executable'), show='headings', height=10)
        self.tree.heading('label', text='名称')
        self.tree.heading('executable', text='程序')
        self.tree.column('label', width=160)
        self.tree.column('executable', width=420)
        self.tree.pack(fill='both', expand=True, padx=12, pady=12)
        buttons = tk.Frame(self)
        buttons.pack(fill='x', padx=12, pady=(0, 12))
        tk.Button(buttons, text='添加程序…', command=self.add).pack(side='left')
        tk.Button(buttons, text='移除', command=self.remove).pack(side='left', padx=8)
        tk.Button(buttons, text='关闭', command=self.destroy).pack(side='right')
        self.refresh()
        self.bind('<Escape>', lambda event: self.destroy())

    def refresh(self):
        self.tree.delete(*self.tree.get_children())
        for tool in self.tools:
            self.tree.insert('', 'end', iid=tool.id, values=(tool.label, str(tool.executable)))

    def add(self):
        executable = filedialog.askopenfilename(parent=self, title='选择程序',
                                                filetypes=(('程序', '*.exe'), ('所有文件', '*.*')))
        if not executable:
            return
        path = _custom_executable(executable)
        if path is None:
            messagebox.showerror('无法添加工具入口', '请选择绝对路径的 .exe 程序', parent=self)
            return
        label = path.stem
        identity = hashlib.sha256(f'{label}\0{path}\0{time.time()}'.encode()).hexdigest()[:12]
        self.tools.append(OpenHereTool(identity, label, path, pass_path=True, use_cwd=True, custom=True))
        try:
            self.save_callback(self.tools)
        except OpenHereError as exc:
            self.tools.pop()
            messagebox.showerror('无法保存工具入口', str(exc), parent=self)
            return
        self.refresh()

    def remove(self):
        selected = self.tree.selection()
        if not selected:
            return
        identity = selected[0]
        remaining = [tool for tool in self.tools if tool.id != identity]
        try:
            self.save_callback(remaining)
        except OpenHereError as exc:
            messagebox.showerror('无法保存工具入口', str(exc), parent=self)
            return
        self.tools = remaining
        self.refresh()
