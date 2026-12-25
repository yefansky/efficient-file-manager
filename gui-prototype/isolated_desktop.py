"""Run a local Python command on a new invisible Windows desktop.

The caller stays on the interactive desktop. This process never switches
desktops, never falls back to the current desktop, and never starts a
network listener. Child processes inherit environment, working directory,
and standard handles; the runner waits and returns the child exit code.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
import secrets
import subprocess
import sys


STARTF_USESTDHANDLES = 0x00000100
CREATE_NO_WINDOW = 0x08000000
DUPLICATE_SAME_ACCESS = 0x00000002
INFINITE = 0xFFFFFFFF
DESKTOP_ACCESS = 0x01FF
STD_INPUT_HANDLE = 0xFFFFFFF6
STD_OUTPUT_HANDLE = 0xFFFFFFF5
STD_ERROR_HANDLE = 0xFFFFFFF4
INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value


class STARTUPINFOW(ctypes.Structure):
    _fields_ = [
        ('cb', wintypes.DWORD),
        ('lpReserved', wintypes.LPWSTR),
        ('lpDesktop', wintypes.LPWSTR),
        ('lpTitle', wintypes.LPWSTR),
        ('dwX', wintypes.DWORD),
        ('dwY', wintypes.DWORD),
        ('dwXSize', wintypes.DWORD),
        ('dwYSize', wintypes.DWORD),
        ('dwXCountChars', wintypes.DWORD),
        ('dwYCountChars', wintypes.DWORD),
        ('dwFillAttribute', wintypes.DWORD),
        ('dwFlags', wintypes.DWORD),
        ('wShowWindow', wintypes.WORD),
        ('cbReserved2', wintypes.WORD),
        ('lpReserved2', ctypes.POINTER(wintypes.BYTE)),
        ('hStdInput', wintypes.HANDLE),
        ('hStdOutput', wintypes.HANDLE),
        ('hStdError', wintypes.HANDLE),
    ]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [
        ('hProcess', wintypes.HANDLE),
        ('hThread', wintypes.HANDLE),
        ('dwProcessId', wintypes.DWORD),
        ('dwThreadId', wintypes.DWORD),
    ]


def fail(message, code=1):
    print(message, file=sys.stderr)
    raise SystemExit(code)


def last_error(action):
    err = ctypes.get_last_error()
    fail(f'{action} failed: {err} {ctypes.FormatError(err)}')


def bind_apis():
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    user32 = ctypes.WinDLL('user32', use_last_error=True)

    kernel32.GetStdHandle.argtypes = [wintypes.DWORD]
    kernel32.GetStdHandle.restype = wintypes.HANDLE
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.DuplicateHandle.argtypes = [
        wintypes.HANDLE, wintypes.HANDLE, wintypes.HANDLE,
        ctypes.POINTER(wintypes.HANDLE), wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.DuplicateHandle.restype = wintypes.BOOL
    kernel32.CreateProcessW.argtypes = [
        wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p, ctypes.c_void_p,
        wintypes.BOOL, wintypes.DWORD, wintypes.LPVOID, wintypes.LPCWSTR,
        ctypes.POINTER(STARTUPINFOW), ctypes.POINTER(PROCESS_INFORMATION)]
    kernel32.CreateProcessW.restype = wintypes.BOOL
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.GetExitCodeProcess.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    user32.CreateDesktopW.argtypes = [
        wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p,
        wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
    user32.CreateDesktopW.restype = wintypes.HANDLE
    user32.CloseDesktop.argtypes = [wintypes.HANDLE]
    user32.CloseDesktop.restype = wintypes.BOOL
    user32.GetProcessWindowStation.restype = wintypes.HANDLE
    user32.GetUserObjectInformationW.argtypes = [
        wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD)]
    user32.GetUserObjectInformationW.restype = wintypes.BOOL
    return kernel32, user32


def object_name(user32, handle):
    needed = wintypes.DWORD()
    user32.GetUserObjectInformationW(handle, 2, None, 0, ctypes.byref(needed))
    buf = ctypes.create_unicode_buffer(max(needed.value // 2, 1) + 1)
    if not user32.GetUserObjectInformationW(handle, 2, buf, needed.value, ctypes.byref(needed)):
        last_error('GetUserObjectInformationW')
    return buf.value


def duplicate_inheritable(kernel32, handle):
    if not handle or handle == INVALID_HANDLE_VALUE:
        return handle
    duplicated = wintypes.HANDLE()
    process = kernel32.GetCurrentProcess()
    if not kernel32.DuplicateHandle(
            process, handle, process, ctypes.byref(duplicated),
            0, True, DUPLICATE_SAME_ACCESS):
        last_error('DuplicateHandle')
    return duplicated


def close_handle(kernel32, handle):
    if handle and handle != INVALID_HANDLE_VALUE:
        kernel32.CloseHandle(handle)


def run_on_isolated_desktop(python_args):
    kernel32, user32 = bind_apis()
    desktop_name = f'YaziGuiIso_{os.getpid()}_{secrets.token_hex(8)}'
    desktop = user32.CreateDesktopW(desktop_name, None, None, 0, DESKTOP_ACCESS, None)
    if not desktop:
        last_error('CreateDesktopW')

    std_handles = []
    process_info = PROCESS_INFORMATION()
    try:
        station = user32.GetProcessWindowStation()
        if not station:
            last_error('GetProcessWindowStation')
        desktop_path = object_name(user32, station) + '\\' + desktop_name

        startup = STARTUPINFOW()
        startup.cb = ctypes.sizeof(STARTUPINFOW)
        startup.lpDesktop = desktop_path
        startup.dwFlags = STARTF_USESTDHANDLES
        startup.hStdInput = duplicate_inheritable(kernel32, kernel32.GetStdHandle(STD_INPUT_HANDLE))
        startup.hStdOutput = duplicate_inheritable(kernel32, kernel32.GetStdHandle(STD_OUTPUT_HANDLE))
        startup.hStdError = duplicate_inheritable(kernel32, kernel32.GetStdHandle(STD_ERROR_HANDLE))
        std_handles = [startup.hStdInput, startup.hStdOutput, startup.hStdError]

        command = subprocess.list2cmdline([sys.executable, *python_args])
        command_buf = ctypes.create_unicode_buffer(command)
        created = kernel32.CreateProcessW(
            sys.executable, command_buf, None, None, True, CREATE_NO_WINDOW,
            None, os.getcwd(), ctypes.byref(startup), ctypes.byref(process_info))
        if not created:
            last_error('CreateProcessW')

        waited = kernel32.WaitForSingleObject(process_info.hProcess, INFINITE)
        if waited != 0:
            last_error('WaitForSingleObject')
        exit_code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(process_info.hProcess, ctypes.byref(exit_code)):
            last_error('GetExitCodeProcess')
        return int(exit_code.value)
    finally:
        close_handle(kernel32, process_info.hProcess)
        close_handle(kernel32, process_info.hThread)
        for handle in std_handles:
            close_handle(kernel32, handle)
        user32.CloseDesktop(desktop)


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8')
    if os.name != 'nt':
        fail('isolated_desktop.py requires Windows CreateDesktopW')
    args = sys.argv[1:] if argv is None else list(argv)
    if not args:
        fail('usage: python isolated_desktop.py [-m unittest ...] | [script.py ...]')
    raise SystemExit(run_on_isolated_desktop(args))


if __name__ == '__main__':
    main()
