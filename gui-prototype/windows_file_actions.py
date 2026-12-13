"""Windows file clipboard and Shell operations used by list actions."""
import ctypes
from ctypes import wintypes
from pathlib import Path
import os

class ShellOperationError(Exception):
    pass

if os.name == 'nt':
    user = ctypes.WinDLL('user32', use_last_error=True)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    shell = ctypes.WinDLL('shell32', use_last_error=True)
    kernel.GlobalAlloc.argtypes = (wintypes.UINT, ctypes.c_size_t); kernel.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel.GlobalLock.argtypes = (wintypes.HGLOBAL,); kernel.GlobalLock.restype = ctypes.c_void_p
    kernel.GlobalUnlock.argtypes = (wintypes.HGLOBAL,)
    kernel.GlobalFree.argtypes = (wintypes.HGLOBAL,)
    kernel.GlobalSize.argtypes = (wintypes.HGLOBAL,); kernel.GlobalSize.restype = ctypes.c_size_t
    user.OpenClipboard.argtypes = (wintypes.HWND,); user.OpenClipboard.restype = wintypes.BOOL
    user.GetClipboardData.argtypes = (wintypes.UINT,); user.GetClipboardData.restype = wintypes.HANDLE
    user.SetClipboardData.argtypes = (wintypes.UINT, wintypes.HANDLE); user.SetClipboardData.restype = wintypes.HANDLE
    user.RegisterClipboardFormatW.argtypes = (wintypes.LPCWSTR,); user.RegisterClipboardFormatW.restype = wintypes.UINT
    shell.DragQueryFileW.argtypes = (wintypes.HANDLE, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT); shell.DragQueryFileW.restype = wintypes.UINT

class DROPFILES(ctypes.Structure):
    _fields_ = [('pFiles', wintypes.DWORD), ('x', wintypes.LONG), ('y', wintypes.LONG), ('fNC', wintypes.BOOL), ('fWide', wintypes.BOOL)]

class SHFILEOPSTRUCT(ctypes.Structure):
    _fields_ = [('hwnd', wintypes.HWND), ('wFunc', wintypes.UINT), ('pFrom', wintypes.LPCWSTR), ('pTo', wintypes.LPCWSTR), ('fFlags', wintypes.WORD), ('fAnyOperationsAborted', wintypes.BOOL), ('hNameMappings', ctypes.c_void_p), ('lpszProgressTitle', wintypes.LPCWSTR)]

def _check_windows():
    if os.name != 'nt': raise ShellOperationError('此操作需要 Windows。')

def _put(fmt, data):
    handle = kernel.GlobalAlloc(0x42, len(data))
    if not handle: raise ShellOperationError('无法分配剪贴板内存')
    ptr = kernel.GlobalLock(handle)
    if not ptr:
        kernel.GlobalFree(handle); raise ShellOperationError('无法访问剪贴板内存')
    ctypes.memmove(ptr, data, len(data)); kernel.GlobalUnlock(handle)
    if not user.SetClipboardData(fmt, handle):
        kernel.GlobalFree(handle); raise ShellOperationError('无法写入剪贴板')

def write_clipboard(paths, cut=False, hwnd=0):
    _check_windows()
    paths = tuple(str(Path(p).absolute()) for p in paths)
    if not paths: raise ShellOperationError('请先选择文件或文件夹')
    payload = ('\0'.join(paths) + '\0\0').encode('utf-16-le')
    header = DROPFILES(); header.pFiles = ctypes.sizeof(DROPFILES); header.fWide = True
    if not user.OpenClipboard(hwnd): raise ShellOperationError('剪贴板正被其他程序使用')
    try:
        if not user.EmptyClipboard(): raise ShellOperationError('无法清空剪贴板')
        _put(15, bytes(header) + payload)
        _put(user.RegisterClipboardFormatW('Preferred DropEffect'), (2 if cut else 1).to_bytes(4, 'little'))
    finally: user.CloseClipboard()

def read_clipboard():
    _check_windows()
    if not user.OpenClipboard(None): raise ShellOperationError('剪贴板正被其他程序使用')
    try:
        handle = user.GetClipboardData(15)
        if not handle: raise ShellOperationError('剪贴板中没有文件或文件夹')
        count = shell.DragQueryFileW(handle, 0xffffffff, None, 0)
        paths = []
        for i in range(count):
            n = shell.DragQueryFileW(handle, i, None, 0)
            buf = ctypes.create_unicode_buffer(n + 1)
            shell.DragQueryFileW(handle, i, buf, n + 1); paths.append(Path(buf.value))
        effect = 1
        h = user.GetClipboardData(user.RegisterClipboardFormatW('Preferred DropEffect'))
        if h and kernel.GlobalSize(h) >= 4:
            ptr = kernel.GlobalLock(h)
            if ptr:
                effect = ctypes.c_uint32.from_address(ptr).value; kernel.GlobalUnlock(h)
        return tuple(paths), bool(effect & 2), user.GetClipboardSequenceNumber()
    finally: user.CloseClipboard()

def clear_if_unchanged(sequence):
    if user.GetClipboardSequenceNumber() != sequence: return
    if user.OpenClipboard(None):
        try:
            if user.GetClipboardSequenceNumber() == sequence: user.EmptyClipboard()
        finally: user.CloseClipboard()

def perform(kind, paths, target=None, hwnd=0):
    _check_windows()
    paths = tuple(str(Path(p).absolute()) for p in paths)
    if not paths: raise ShellOperationError('请先选择文件或文件夹')
    if any(not os.path.lexists(p) for p in paths): raise ShellOperationError('部分源文件已不存在，请刷新后重试')
    if kind not in ('copy', 'move', 'recycle', 'delete'): raise ShellOperationError('未知操作')
    if kind in ('copy', 'move') and (target is None or not Path(target).is_dir()): raise ShellOperationError('目标文件夹不可用')
    source = '\0'.join(paths) + '\0\0'
    dest = str(Path(target).absolute()) + '\0\0' if target is not None else None
    op = SHFILEOPSTRUCT(); op.hwnd = hwnd; op.wFunc = {'move':1, 'copy':2, 'recycle':3, 'delete':3}[kind]; op.pFrom = source; op.pTo = dest
    op.fFlags = (0x40 | 0x4000) if kind == 'recycle' else 0  # Allow undo; warn if recycling is unavailable.
    shell.SHFileOperationW.argtypes = (ctypes.POINTER(SHFILEOPSTRUCT),); shell.SHFileOperationW.restype = ctypes.c_int
    ole = ctypes.OleDLL('ole32')
    initialized = ole.CoInitializeEx(None, 2)
    try:
        result = shell.SHFileOperationW(ctypes.byref(op))
    finally:
        if initialized in (0, 1): ole.CoUninitialize()
    if result or op.fAnyOperationsAborted: raise ShellOperationError(f'操作未全部完成（系统代码 {result}，取消：{bool(op.fAnyOperationsAborted)}）；请检查源和目标。')
