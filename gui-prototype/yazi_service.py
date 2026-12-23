"""Isolated read-only requests to the Yazi directory service."""
import heapq
import itertools
import json
import os
from pathlib import Path
import stat
import subprocess
import threading
import time

from core import Entry


def display_path(value):
    """Avoid Windows extended prefixes for ordinary-length local and UNC paths."""
    if value.startswith('\\\\?\\UNC\\') and len(value) < 248:
        return '\\\\' + value[8:]
    if value.startswith('\\\\?\\') and len(value) < 248:
        return value[4:]
    return value


class YaziServiceError(OSError):
    pass


def _preview_rows(path, limit, cancelled):
    """Bounded local snapshot for display only. Navigation still uses the VFS."""
    total = 0
    def rows():
        nonlocal total
        with os.scandir(path) as stream:
            for item in stream:
                if total % 64 == 0 and cancelled():
                    raise YaziServiceError('目录请求已取消')
                # Let the bridge resolve links, including broken links, with
                # its normal timeout and error handling.
                if item.is_symlink() or (hasattr(item, 'is_junction') and item.is_junction()):
                    raise OSError('目录包含链接')
                total += 1
                yield item.name, item.is_dir(follow_symlinks=False)
    shown = heapq.nsmallest(limit, rows(), key=lambda row: (not row[1], row[0].casefold()))
    return path, [Entry(name, path/name, is_dir) for name, is_dir in shown], total


class YaziDirectoryService:
    def __init__(self, executable, timeout=15):
        self.executable = Path(executable)
        self.timeout = timeout
        self._ids = itertools.count(1)
        self._lock = threading.Lock()
        self._children = set()
        self._closed = False

    def preview_directory(self, path, limit, cancelled):
        # For ordinary fixed-drive folders, don't serialize and rebuild every
        # absolute path just to display the first page. Remote and redirected
        # folders keep process isolation. Never use this snapshot for actions.
        path = Path(path)
        if (os.name == 'nt' and path.is_absolute() and len(path.drive) == 2
                and not self._closed and not cancelled()):
            import ctypes
            try:
                if (ctypes.windll.kernel32.GetDriveTypeW(path.anchor) == 3
                        and not os.lstat(path).st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                    return _preview_rows(path, limit, cancelled)
            except OSError:
                pass
        resolved, entries = self.list_directory(path, cancelled=cancelled)
        return resolved, entries[:limit], len(entries)

    def list_directory(self, path, *, cancelled=None):
        if cancelled and cancelled():
            raise YaziServiceError('目录请求已取消')
        path = Path(path).expanduser().absolute()
        request_id = next(self._ids)
        payload = json.dumps({'id': request_id, 'op': 'list', 'path': str(path)}, ensure_ascii=False) + '\n'
        if not self.executable.is_file():
            raise YaziServiceError(f'找不到 Yazi 服务：{self.executable}，请使用启动脚本构建')
        with self._lock:
            if self._closed:
                raise YaziServiceError('Yazi 服务已关闭')
            try:
                child = subprocess.Popen([str(self.executable)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.PIPE, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            except OSError as exc:
                raise YaziServiceError(f'无法启动 Yazi 服务：{exc}') from exc
            self._children.add(child)
        try:
            # A slow network folder must not keep a subprocess alive for every
            # tab the user has passed. Poll only while a request is outstanding.
            deadline = time.monotonic() + self.timeout
            request = payload.encode('utf-8')
            while True:
                remaining = max(0, deadline-time.monotonic())
                limit = min(.075, remaining) if cancelled else remaining
                try:
                    stdout, stderr = child.communicate(request, timeout=limit)
                    break
                except subprocess.TimeoutExpired as exc:
                    request = None  # communicate retries must not resend stdin.
                    stale = cancelled and cancelled()
                    if not stale and remaining > limit:
                        continue
                    child.kill(); child.communicate()
                    if stale:
                        raise YaziServiceError('目录请求已取消') from exc
                    raise YaziServiceError(f'Yazi 目录请求超时（{self.timeout} 秒）') from exc
        finally:
            with self._lock:
                self._children.discard(child)
        if cancelled and cancelled():
            raise YaziServiceError('目录请求已取消')
        if child.returncode != 0:
            detail = stderr.decode('utf-8', errors='replace').strip()
            raise YaziServiceError(f'Yazi 服务退出（{child.returncode}）：{detail}')
        try:
            response = json.loads(stdout.decode('utf-8'))
            if not isinstance(response, dict) or response.get('id') != request_id:
                raise ValueError('响应编号不匹配')
            if response.get('ok') is not True:
                raise YaziServiceError(str(response.get('error', '未知服务错误')))
            items = response['entries']
            if not isinstance(items, list):
                raise ValueError('目录条目不是列表')
            entries = []
            for index, item in enumerate(items):
                if cancelled and index % 256 == 0 and cancelled():
                    raise YaziServiceError('目录请求已取消')
                if not isinstance(item, dict) or not isinstance(item.get('name'), str) or not isinstance(item.get('path'), str) or type(item.get('is_dir')) is not bool:
                    raise ValueError('目录条目格式错误')
                entries.append(Entry(item['name'], Path(display_path(item['path'])), item['is_dir']))
            resolved = Path(display_path(response['path']))
            if not resolved.is_absolute():
                raise ValueError('服务返回相对路径')
            return resolved, sorted(entries, key=lambda x: (not x.is_dir, x.name.casefold()))
        except YaziServiceError:
            raise
        except (UnicodeError, ValueError, KeyError, TypeError) as exc:
            raise YaziServiceError(f'Yazi 服务响应无效：{exc}') from exc

    def close(self):
        with self._lock:
            self._closed = True
            for child in tuple(self._children):
                try:
                    child.kill()
                except OSError:
                    pass
