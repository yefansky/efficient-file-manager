"""Explicit, single-writer storage for directory tabs; never checks path availability.

Constructing a store does not write files. Call acquire(), then load(), then
save(). A failed/invalid load never grants permission to overwrite a file.
"""
import hashlib
import json
import ntpath
import os
from pathlib import Path
import tempfile
import errno


class SessionError(Exception):
    pass


class SessionLocked(SessionError):
    pass


class SessionChanged(SessionError):
    pass


def validate(data):
    if not isinstance(data, dict) or set(data) != {'version', 'left', 'right'} or data['version'] not in (1, 2) or type(data['version']) is not int:
        raise SessionError('标签记录格式或版本不支持')
    for side in ('left', 'right'):
        group = data[side]
        if not isinstance(group, dict) or set(group) != {'tabs', 'active'}:
            raise SessionError(f'{side} 标签组格式错误')
        tabs, active = group['tabs'], group['active']
        if not isinstance(tabs, list) or not 1 <= len(tabs) <= 1000 or type(active) is not int or not 0 <= active < len(tabs):
            raise SessionError(f'{side} 标签数量或活动标签错误')
        for tab in tabs:
            if not isinstance(tab, dict) or set(tab) != ({'path', 'name', 'pinned'} if data['version'] == 1 else {'path', 'name', 'pinned', 'lock_mode', 'lock_root'}):
                raise SessionError('标签格式错误')
            path, name, pinned = tab['path'], tab['name'], tab['pinned']
            if not isinstance(path, str) or not path or '\x00' in path or len(path) > 32767 or not ntpath.isabs(path) or not ntpath.splitdrive(path)[0]:
                raise SessionError('标签路径必须是完整 Windows 路径')
            if name is not None and (not isinstance(name, str) or '\x00' in name or len(name) > 255):
                raise SessionError('标签名称格式错误')
            if type(pinned) is not bool:
                raise SessionError('固定状态格式错误')
            if data['version'] == 2:
                mode, root = tab['lock_mode'], tab['lock_root']
                if mode not in (None, 'fixed', 'changeable') or pinned != (mode is not None):
                    raise SessionError('锁定模式格式错误')
                if mode is None and root is not None:
                    raise SessionError('未锁定标签不能带锁定根目录')
                if mode is not None and (not isinstance(root, str) or not root or '\x00' in root or len(root) > 32767 or not ntpath.isabs(root) or not ntpath.splitdrive(root)[0]):
                    raise SessionError('锁定根目录格式错误')
    return data


def _digest(data):
    return None if data is None else hashlib.sha256(data).digest()


class SessionStore:
    def __init__(self, path):
        self.path = Path(path)
        self._lock_file = None
        self._loaded = False
        self._expected = None

    def acquire(self):
        """Acquire a non-blocking OS file lock; failure prohibits saving."""
        if self._lock_file is not None:
            return
        handle = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            handle = open(str(self.path) + '.lock', 'a+b')
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b'0'); handle.flush()
            handle.seek(0)
        except OSError as exc:
            if handle is not None:
                handle.close()
            raise SessionError(f'无法访问标签记录锁文件：{exc}') from exc
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            self._lock_file = handle
        except OSError as exc:
            if handle is not None:
                handle.close()
            if exc.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                raise SessionLocked(f'标签记录正被其他进程使用：{exc}') from exc
            raise SessionError(f'无法取得标签记录写入锁：{exc}') from exc

    def _read(self):
        try:
            return self.path.read_bytes()
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise SessionError(f'无法读取标签记录：{exc}') from exc

    def load(self):
        if self._lock_file is None:
            raise SessionError('未取得标签记录写入锁')
        self._loaded = False
        raw = self._read()
        if raw is None:
            self._expected = None
            self._loaded = True
            return None
        try:
            if len(raw) > 4 * 1024 * 1024:
                raise SessionError('标签记录过大')
            data = validate(json.loads(raw.decode('utf-8')))
        except (UnicodeError, ValueError, TypeError) as exc:
            raise SessionError(f'标签记录损坏，不会覆盖：{exc}') from exc
        self._expected = _digest(raw)
        self._loaded = True
        return data

    def save(self, data):
        if self._lock_file is None or not self._loaded:
            raise SessionError('必须先取得锁并成功读取旧记录')
        validate(data)
        payload = (json.dumps(data, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
        if len(payload) > 4 * 1024 * 1024:
            raise SessionError('标签记录过大')
        if _digest(self._read()) != self._expected:
            self._loaded = False
            raise SessionChanged('标签记录已被外部更改，不会覆盖')
        tmp = None
        try:
            fd, tmp = tempfile.mkstemp(prefix='.tabs-', suffix='.tmp', dir=self.path.parent)
            with os.fdopen(fd, 'wb') as out:
                out.write(payload); out.flush(); os.fsync(out.fileno())
            # A non-cooperating writer may have changed the file during staging.
            if _digest(self._read()) != self._expected:
                self._loaded = False
                raise SessionChanged('标签记录已被外部更改，不会覆盖')
            os.replace(tmp, self.path)
            tmp = None
            self._expected = _digest(payload)
        except SessionError:
            raise
        except OSError as exc:
            raise SessionError(f'保存标签记录失败，原记录保留：{exc}') from exc
        finally:
            if tmp is not None:
                try:
                    os.unlink(tmp)
                except FileNotFoundError:
                    pass
                except OSError:
                    pass  # original save failure remains visible; temp may remain

    def backup_original(self):
        """Preserve loaded bytes before a one-time session migration."""
        if self._lock_file is None or not self._loaded:
            raise SessionError('必须先取得锁并成功读取旧记录')
        raw = self._read()
        if raw is None or _digest(raw) != self._expected:
            self._loaded = False
            raise SessionChanged('标签记录已被外部更改，不会覆盖')
        tmp = None
        try:
            fd, tmp = tempfile.mkstemp(prefix='tabs-before-dedup-', suffix='.json', dir=self.path.parent)
            with os.fdopen(fd, 'wb') as out:
                out.write(raw); out.flush(); os.fsync(out.fileno())
            if _digest(self._read()) != self._expected:
                self._loaded = False
                raise SessionChanged('标签记录已被外部更改，不会覆盖')
            return Path(tmp)
        except SessionError:
            raise
        except OSError as exc:
            raise SessionError(f'标签备份失败，原记录不会覆盖：{exc}') from exc

    def close(self):
        if self._lock_file is None:
            return
        handle, self._lock_file = self._lock_file, None
        self._loaded = False
        try:
            handle.seek(0)
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        finally:
            handle.close()
