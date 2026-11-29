"""Windows Job Object limits for the opt-in 3D preview worker.

The child must wait for a one-byte stdin handshake before parsing any file.
Failure to assign the job aborts the child instead of running unbounded.
"""
import ctypes
from ctypes import wintypes
import os
import subprocess


class _BasicLimits(ctypes.Structure):
    _fields_ = [('PerProcessUserTimeLimit', ctypes.c_int64), ('PerJobUserTimeLimit', ctypes.c_int64),
                ('LimitFlags', wintypes.DWORD), ('MinimumWorkingSetSize', ctypes.c_size_t),
                ('MaximumWorkingSetSize', ctypes.c_size_t), ('ActiveProcessLimit', wintypes.DWORD),
                ('Affinity', ctypes.c_size_t), ('PriorityClass', wintypes.DWORD),
                ('SchedulingClass', wintypes.DWORD)]


class _IoCounters(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint64) for name in ('ReadOperationCount', 'WriteOperationCount',
        'OtherOperationCount', 'ReadTransferCount', 'WriteTransferCount', 'OtherTransferCount')]


class _ExtendedLimits(ctypes.Structure):
    _fields_ = [('BasicLimitInformation', _BasicLimits), ('IoInfo', _IoCounters),
                ('ProcessMemoryLimit', ctypes.c_size_t), ('JobMemoryLimit', ctypes.c_size_t),
                ('PeakProcessMemoryUsed', ctypes.c_size_t), ('PeakJobMemoryUsed', ctypes.c_size_t)]


class _Job:
    def __init__(self, handle, close): self.handle, self._close = handle, close
    def close(self):
        if self.handle:
            self._close(self.handle); self.handle = None


def start_limited(command, *, env, memory_limit=768 * 1024 * 1024):
    if os.name != 'nt':
        raise OSError('3D 安全预览需要 Windows Job Object')
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel.SetInformationJobObject.restype = wintypes.BOOL
    kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel.AssignProcessToJobObject.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]; kernel.CloseHandle.restype = wintypes.BOOL
    handle = kernel.CreateJobObjectW(None, None)
    if not handle: raise ctypes.WinError(ctypes.get_last_error())
    job = _Job(handle, kernel.CloseHandle)
    child = None
    try:
        limits = _ExtendedLimits()
        # Active processes=1, process & job commit memory, kill on job close.
        limits.BasicLimitInformation.LimitFlags = 0x8 | 0x100 | 0x200 | 0x2000
        limits.BasicLimitInformation.ActiveProcessLimit = 1
        limits.ProcessMemoryLimit = memory_limit
        limits.JobMemoryLimit = memory_limit
        if not kernel.SetInformationJobObject(handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            raise ctypes.WinError(ctypes.get_last_error())
        child = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, env=env, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if not kernel.AssignProcessToJobObject(handle, int(child._handle)):
            raise ctypes.WinError(ctypes.get_last_error())
        child.stdin.write(b'1'); child.stdin.close(); child.stdin = None
        return child, job
    except BaseException:
        try:
            if child is not None:
                try:
                    child.kill()
                except OSError:
                    # The worker may already have exited before the handshake.
                    pass
                finally:
                    try:
                        if child.stdin is not None and child.stdin.closed:
                            child.stdin = None
                        child.communicate(timeout=5)
                    except (OSError, ValueError, subprocess.TimeoutExpired):
                        pass
        finally:
            # Closing the job also terminates a child still alive after a
            # failed kill/reap. This must run even if cleanup itself fails.
            job.close()
        raise
