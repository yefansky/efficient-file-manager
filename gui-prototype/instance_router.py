"""Conservatively route a second Windows launch to the existing writer."""
import ctypes
import os
from pathlib import Path


def _openers(path):
    """Return OS-reported openers; this is not itself proof of lock ownership."""
    import msvcrt
    class IOStatus(ctypes.Structure):
        _fields_ = [('status', ctypes.c_void_p), ('information', ctypes.c_size_t)]
    with open(path, 'rb') as f:
        query = ctypes.windll.ntdll.NtQueryInformationFile
        query.argtypes = [ctypes.c_void_p, ctypes.POINTER(IOStatus), ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int]
        query.restype = ctypes.c_long
        buf = ctypes.create_string_buffer(65536)
        status = IOStatus()
        result = query(msvcrt.get_osfhandle(f.fileno()), ctypes.byref(status), buf, len(buf), 47)
        if result != 0:
            return set()
        count = ctypes.c_ulong.from_buffer(buf).value
        step = ctypes.sizeof(ctypes.c_void_p)
        if count > (len(buf) - step) // step:
            return set()
        return {ctypes.c_size_t.from_buffer(buf, step + i * step).value for i in range(count)} - {os.getpid()}


def route_existing(session_path):
    """Activate only an unambiguous existing app; return False on uncertainty."""
    if os.name != 'nt':
        return False
    try:
        lock = str(Path(session_path)) + '.lock'
        pids = _openers(lock)
        if len(pids) != 1:
            return False
        pid = next(iter(pids))
        # A Python executable and window title alone do not identify our app.
        # When process inspection is unavailable, leave the normal warning in place.
        import psutil
        inspected = psutil.Process(pid)
        created = inspected.create_time()
        cwd = Path(inspected.cwd())
        allowed = {Path(__file__).with_name('gui_start.pyw').resolve(), Path(__file__).with_name('app.py').resolve()}
        arguments = inspected.cmdline()[1:]
        if not any((Path(arg) if Path(arg).is_absolute() else cwd / arg).resolve() in allowed for arg in arguments):
            return False
        user = ctypes.windll.user32
        kernel = ctypes.windll.kernel32
        kernel.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
        kernel.OpenProcess.restype = ctypes.c_void_p
        kernel.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel.QueryFullProcessImageNameW.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_ulong)]
        process = kernel.OpenProcess(0x1000, False, pid)
        if not process:
            return False
        try:
            name = ctypes.create_unicode_buffer(32768)
            size = ctypes.c_ulong(len(name))
            if not kernel.QueryFullProcessImageNameW(process, 0, name, ctypes.byref(size)) or Path(name.value).name.lower() not in ('pythonw.exe', 'python.exe'):
                return False
            matches = []
            callback_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
            user.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
            user.IsWindowVisible.argtypes = [ctypes.c_void_p]
            user.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
            @callback_type
            def visit(hwnd, _):
                owner = ctypes.c_ulong()
                user.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
                title = ctypes.create_unicode_buffer(256)
                user.GetWindowTextW(hwnd, title, len(title))
                if owner.value == pid and user.IsWindowVisible(hwnd) and title.value == '高效文件管理器':
                    matches.append(hwnd)
                return True
            user.EnumWindows.argtypes = [callback_type, ctypes.c_void_p]
            user.EnumWindows(visit, None)
            if len(matches) != 1 or _openers(lock) != {pid} or not inspected.is_running() or inspected.create_time() != created:
                return False
            hwnd = matches[0]
            owner = ctypes.c_ulong()
            user.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
            if owner.value != pid:
                return False
            user.IsIconic.argtypes = [ctypes.c_void_p]
            user.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
            user.SetForegroundWindow.argtypes = [ctypes.c_void_p]
            if user.IsIconic(hwnd):
                user.ShowWindow(hwnd, 9)
            return bool(user.SetForegroundWindow(hwnd))
        finally:
            kernel.CloseHandle(process)
    except Exception:
        return False
