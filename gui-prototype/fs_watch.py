"""Windows directory change notifications without polling or recursive scans."""
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import threading
import time

FILE_LIST_DIRECTORY = 0x0001
FILE_SHARE_ALL = 0x00000007
OPEN_EXISTING = 3
FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
FILE_FLAG_OVERLAPPED = 0x40000000
FILE_NOTIFY_FILTER = 0x00000001 | 0x00000002 | 0x00000004 | 0x00000008 | 0x00000010 | 0x00000040
WAIT_OBJECT_0 = 0
WAIT_TIMEOUT = 0x102
WAIT_FAILED = 0xFFFFFFFF
ERROR_NOTIFY_ENUM_DIR = 1022
ERROR_OPERATION_ABORTED = 995
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
_NAME_ACTIONS = {1, 2, 4, 5}
_SVN_META_NAMES = {'wc.db', 'wc.db-wal'}
_RETRY_SECONDS = 0.2


class _OVERLAPPED(ctypes.Structure):
    _fields_ = [('Internal', ctypes.c_size_t), ('InternalHigh', ctypes.c_size_t),
                ('Offset', wintypes.DWORD), ('OffsetHigh', wintypes.DWORD),
                ('hEvent', wintypes.HANDLE)]


class DirectoryWatcher:
    """Watch pane directories and report merged name/content changes."""

    def __init__(self, notify):
        self._notify = notify
        self._lock = threading.Lock()
        self._paths = {}
        self._paths_gen = 0
        self._svn_map = {}
        self._svn_lookup_gen = -1
        self._stop = threading.Event()
        self._thread = None
        self._kernel = None
        self._wake = None
        if os.name == 'nt':
            self._kernel = ctypes.WinDLL('kernel32', use_last_error=True)
            self._configure()
            self._wake = self._kernel.CreateEventW(None, False, False, None)
            self._thread = threading.Thread(target=self._run, daemon=True, name='dir-watch')
            self._thread.start()

    def _configure(self):
        k = self._kernel
        k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                  wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        k.CreateFileW.restype = wintypes.HANDLE
        k.CreateEventW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
        k.CreateEventW.restype = wintypes.HANDLE
        k.ReadDirectoryChangesW.argtypes = [wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD, wintypes.BOOL,
                                            wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                                            ctypes.POINTER(_OVERLAPPED), wintypes.LPVOID]
        k.ReadDirectoryChangesW.restype = wintypes.BOOL
        k.WaitForMultipleObjects.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE),
                                             wintypes.BOOL, wintypes.DWORD]
        k.WaitForMultipleObjects.restype = wintypes.DWORD
        k.GetOverlappedResult.argtypes = [wintypes.HANDLE, ctypes.POINTER(_OVERLAPPED),
                                          ctypes.POINTER(wintypes.DWORD), wintypes.BOOL]
        k.GetOverlappedResult.restype = wintypes.BOOL
        k.CancelIoEx.argtypes = [wintypes.HANDLE, ctypes.POINTER(_OVERLAPPED)]
        k.CancelIoEx.restype = wintypes.BOOL
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        k.CloseHandle.restype = wintypes.BOOL
        k.ResetEvent.argtypes = [wintypes.HANDLE]
        k.ResetEvent.restype = wintypes.BOOL
        k.SetEvent.argtypes = [wintypes.HANDLE]
        k.SetEvent.restype = wintypes.BOOL

    def set_paths(self, paths):
        wanted = {}
        for path in paths:
            if path is None:
                continue
            resolved = Path(path)
            wanted[os.path.normcase(os.path.normpath(str(resolved)))] = resolved
        with self._lock:
            self._paths = wanted
            self._paths_gen += 1
        self._signal()

    def close(self):
        self._stop.set()
        self._signal()
        if self._thread is not None:
            self._thread.join(timeout=2)
            self._thread = None
        if self._kernel is not None and self._wake:
            self._kernel.CloseHandle(self._wake)
            self._wake = None

    def _signal(self):
        if self._kernel is not None and self._wake:
            self._kernel.SetEvent(self._wake)

    def _open(self, path):
        handle = self._kernel.CreateFileW(str(path), FILE_LIST_DIRECTORY, FILE_SHARE_ALL, None,
                                          OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OVERLAPPED, None)
        if not handle or handle == ctypes.c_void_p(-1).value:
            return None
        event = self._kernel.CreateEventW(None, True, False, None)
        if not event:
            self._kernel.CloseHandle(handle)
            return None
        return {'path': path, 'handle': handle, 'event': event, 'buffer': ctypes.create_string_buffer(65536),
                'overlapped': _OVERLAPPED(), 'pending': False, 'kind': 'pane'}

    def _arm(self, watch):
        watch['overlapped'] = _OVERLAPPED()
        watch['overlapped'].hEvent = watch['event']
        self._kernel.ResetEvent(watch['event'])
        ok = self._kernel.ReadDirectoryChangesW(
            watch['handle'], watch['buffer'], len(watch['buffer']), False,
            FILE_NOTIFY_FILTER, None, ctypes.byref(watch['overlapped']), None)
        watch['pending'] = bool(ok)
        return watch['pending']

    def _iter_changes(self, raw, size):
        offset = 0
        while offset + 12 <= size:
            next_offset = int.from_bytes(raw[offset:offset + 4], 'little')
            action = int.from_bytes(raw[offset + 4:offset + 8], 'little')
            name_len = int.from_bytes(raw[offset + 8:offset + 12], 'little')
            start = offset + 12
            name = raw[start:start + name_len].decode('utf-16-le', 'replace') if name_len else ''
            yield action, name
            if not next_offset:
                break
            offset += next_offset

    def _parse_pane(self, raw, size):
        if size == 0:
            return True, True, True
        names_changed = False
        relevant = False
        saw_svn = False
        for action, name in self._iter_changes(raw, size):
            if self._is_svn_admin_name(name):
                saw_svn = True
                continue
            relevant = True
            if action in _NAME_ACTIONS:
                names_changed = True
        return relevant, names_changed, saw_svn

    def _parse_svn_meta(self, raw, size):
        if size == 0:
            return True
        for _action, name in self._iter_changes(raw, size):
            base = name.replace('/', '\\').split('\\')[-1].lower()
            if base in _SVN_META_NAMES:
                return True
        return False

    @staticmethod
    def _is_svn_admin_name(name):
        normalized = name.replace('/', '\\').lower()
        return normalized == '.svn' or normalized.startswith('.svn\\')

    def _complete_io(self, watch, wait):
        transferred = wintypes.DWORD()
        ok = self._kernel.GetOverlappedResult(watch['handle'], ctypes.byref(watch['overlapped']),
                                              ctypes.byref(transferred), bool(wait))
        watch['pending'] = False
        return ok, transferred.value

    def _close_watch(self, watch):
        if watch.get('pending'):
            self._kernel.CancelIoEx(watch['handle'], ctypes.byref(watch['overlapped']))
            self._complete_io(watch, True)
        self._kernel.CloseHandle(watch['handle'])
        self._kernel.CloseHandle(watch['event'])
        watch['handle'] = None
        watch['event'] = None
        watch['buffer'] = None
        watch['overlapped'] = None

    def _drain_watch(self, watch):
        if not watch.get('pending'):
            return None
        event_state = self._kernel.WaitForMultipleObjects(
            1, (wintypes.HANDLE * 1)(watch['event']), False, 0)
        if event_state != WAIT_OBJECT_0:
            return None
        return self._complete_io(watch, False)

    def _svn_stamp(self, root):
        admin = Path(root) / '.svn'
        stamp = []
        for name in ('wc.db', 'wc.db-wal'):
            try:
                info = (admin / name).stat()
                stamp.append((name, info.st_size, info.st_mtime_ns))
            except OSError:
                stamp.append((name, None, None))
        return tuple(stamp)

    def _notify_svn(self, meta):
        stamp = self._svn_stamp(meta['root'])
        if stamp == meta.get('stamp'):
            return
        meta['stamp'] = stamp
        for pane in list(meta.get('panes') or ()):
            self._notify(pane, False)

    def _find_wc_root(self, path):
        try:
            current = Path(os.path.normpath(str(path)))
            if not current.exists():
                current = current.parent
        except OSError:
            return None
        seen = set()
        while True:
            key = os.path.normcase(str(current))
            if key in seen:
                return None
            seen.add(key)
            admin = current / '.svn'
            try:
                if (admin / 'wc.db').is_file() or (admin / 'format').is_file():
                    return current
            except OSError:
                pass
            parent = current.parent
            if parent == current:
                return None
            current = parent

    def _rebuild_svn_map(self):
        with self._lock:
            paths = list(self._paths.values())
            gen = self._paths_gen
            previous = {key: dict(value, panes=list(value.get('panes') or ()))
                        for key, value in self._svn_map.items()}
        mapping = {}
        for pane in paths:
            root = self._find_wc_root(pane)
            if root is None:
                continue
            key = os.path.normcase(os.path.normpath(str(root)))
            entry = mapping.setdefault(key, {'root': root, 'panes': []})
            entry['panes'].append(pane)
        for key, entry in mapping.items():
            old = previous.get(key)
            if old is not None:
                entry['stamp'] = old.get('stamp')
        with self._lock:
            self._svn_map = mapping
            self._svn_lookup_gen = gen

    def _sync_svn_watches(self, svn_active, svn_meta):
        with self._lock:
            mapping = {key: dict(value, panes=list(value.get('panes') or ()))
                       for key, value in self._svn_map.items()}
        for key, meta in mapping.items():
            current = svn_meta.get(key)
            if current is None:
                svn_meta[key] = {'root': meta['root'], 'panes': meta['panes'],
                                 'stamp': self._svn_stamp(meta['root'])}
            else:
                current['panes'] = meta['panes']
                current['root'] = meta['root']
        for key in list(svn_meta):
            if key not in mapping:
                watch = svn_active.pop(key, None)
                if watch is not None:
                    self._close_watch(watch)
                svn_meta.pop(key, None)
        now = time.monotonic()
        for key, meta in svn_meta.items():
            if key in svn_active:
                continue
            retry_at = meta.get('retry_at', 0)
            if now < retry_at:
                continue
            admin = Path(meta['root']) / '.svn'
            opened = self._open(admin)
            if opened is None:
                meta['retry_at'] = now + _RETRY_SECONDS
                continue
            opened['kind'] = 'svn'
            opened['svn_key'] = key
            opened['path'] = admin
            svn_active[key] = opened
            meta.pop('retry_at', None)
            if not self._arm(opened):
                self._close_watch(opened)
                svn_active.pop(key, None)
                meta['retry_at'] = now + _RETRY_SECONDS

    def _handle_watch(self, watch, svn_meta):
        drained = self._complete_io(watch, False)
        ok, size = drained
        if watch.get('kind') == 'svn':
            meta = svn_meta.get(watch.get('svn_key'))
            if ok and meta is not None and self._parse_svn_meta(watch['buffer'].raw, size):
                self._notify_svn(meta)
            elif not ok:
                if meta is not None:
                    meta['retry_at'] = time.monotonic() + _RETRY_SECONDS
            if watch.get('handle') and not self._arm(watch) and meta is not None:
                meta['retry_at'] = time.monotonic() + _RETRY_SECONDS
            return False
        path = watch['path']
        if not ok:
            self._notify(path, True)
            self._arm(watch)
            return False
        relevant, names_changed, saw_svn = self._parse_pane(watch['buffer'].raw, size)
        if relevant:
            self._notify(path, names_changed)
        self._arm(watch)
        return saw_svn

    def _run(self):
        active = {}
        svn_active = {}
        svn_meta = {}
        failed = {}
        last_gen = -1
        while not self._stop.is_set():
            with self._lock:
                wanted = dict(self._paths)
                gen = self._paths_gen
                lookup_gen = self._svn_lookup_gen
            now = time.monotonic()
            for key, path in wanted.items():
                if key in active:
                    continue
                if now < failed.get(key, 0):
                    continue
                opened = self._open(path)
                if opened is None:
                    failed[key] = now + _RETRY_SECONDS
                    continue
                failed.pop(key, None)
                active[key] = opened
                if not self._arm(opened):
                    self._notify(path, True)
            for key, watch in list(active.items()):
                if key not in wanted:
                    drained = self._drain_watch(watch)
                    if drained is not None:
                        self._handle_drained_pane(watch, drained)
                    self._close_watch(watch)
                    del active[key]
                    failed.pop(key, None)
            if gen != last_gen or lookup_gen != gen:
                self._rebuild_svn_map()
                last_gen = gen
            self._sync_svn_watches(svn_active, svn_meta)
            watches = []
            for watch in list(active.values()) + list(svn_active.values()):
                if watch.get('pending') or self._arm(watch):
                    watches.append(watch)
                elif watch.get('kind') == 'pane':
                    self._notify(watch['path'], True)
            handles_list = [self._wake] + [watch['event'] for watch in watches]
            handles = (wintypes.HANDLE * len(handles_list))(*handles_list)
            timeout = 200
            waited = self._kernel.WaitForMultipleObjects(len(handles_list), handles, False, timeout)
            if waited == WAIT_TIMEOUT or waited == WAIT_FAILED:
                continue
            if waited == WAIT_OBJECT_0:
                continue
            index = waited - WAIT_OBJECT_0 - 1
            if index < 0 or index >= len(watches):
                continue
            watch = watches[index]
            saw_svn = self._handle_watch(watch, svn_meta)
            if saw_svn:
                self._rebuild_svn_map()
            if watch.get('kind') == 'svn' and not watch.get('pending'):
                key = watch.get('svn_key')
                if key in svn_active and svn_active[key] is watch:
                    self._close_watch(watch)
                    del svn_active[key]
        for watch in list(active.values()) + list(svn_active.values()):
            drained = self._drain_watch(watch)
            if drained is not None and watch.get('kind') == 'pane':
                self._handle_drained_pane(watch, drained)
            self._close_watch(watch)

    def _handle_drained_pane(self, watch, drained):
        ok, size = drained
        path = watch['path']
        if not ok:
            self._notify(path, True)
            return
        relevant, names_changed, _saw_svn = self._parse_pane(watch['buffer'].raw, size)
        if relevant:
            self._notify(path, names_changed)
