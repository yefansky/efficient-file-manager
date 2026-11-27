"""Isolated read-only requests to the Yazi directory service."""
import itertools
import json
import os
from pathlib import Path
import subprocess
import threading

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


class YaziDirectoryService:
    def __init__(self, executable, timeout=15):
        self.executable = Path(executable)
        self.timeout = timeout
        self._ids = itertools.count(1)
        self._lock = threading.Lock()
        self._children = set()
        self._closed = False

    def list_directory(self, path):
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
            try:
                stdout, stderr = child.communicate(payload.encode('utf-8'), timeout=self.timeout)
            except subprocess.TimeoutExpired as exc:
                child.kill(); child.communicate()
                raise YaziServiceError(f'Yazi 目录请求超时（{self.timeout} 秒）') from exc
        finally:
            with self._lock:
                self._children.discard(child)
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
            for item in items:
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
