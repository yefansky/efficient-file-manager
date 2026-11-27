"""Conservative, explicitly confirmed file operations for the GUI prototype.

No overwrites. File copies publish via a no-replace hard
link; directory copies stage separately and publish via no-replace rename.
"""
from dataclasses import dataclass
from pathlib import Path
import os
import errno
import stat
import sys
import tempfile
import hashlib
import uuid
import ctypes
from link_support import UnsupportedLinkError, inspect_link, copy_link, verify_link


class OperationError(Exception):
    pass


class ConflictError(OperationError):
    pass


class OperationCancelled(OperationError):
    pass


class PublishedCleanupError(OperationError):
    """Copy was published but its staging file could not be removed."""
    pass


@dataclass(frozen=True)
class CrossVolumeMoveResult:
    destination: Path
    backup: Path


@dataclass(frozen=True)
class OperationPlan:
    kind: str
    source: Path
    destination: Path
    size: int
    source_identity: tuple
    is_directory: bool = False


def _identity(st):
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_mode)


def _normal_file(path):
    st = path.lstat()
    if not stat.S_ISREG(st.st_mode) or getattr(st, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400):
        raise OperationError('仅支持普通文件，不支持目录、链接或重解析点')
    return st


def _normal_source(path):
    st = path.lstat()
    if getattr(st, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400):
        raise OperationError('不支持链接或重解析点')
    if not (stat.S_ISREG(st.st_mode) or stat.S_ISDIR(st.st_mode)):
        raise OperationError('仅支持普通文件和目录')
    return st


def plan_operation(kind, source_path, destination_dir):
    """Freeze and validate operands; this function never writes any files."""
    if kind not in ('copy', 'move'):
        raise OperationError('不支持的文件操作')
    try:
        raw_source = Path(source_path).absolute()
        source_stat = _normal_source(raw_source)
        source = raw_source.parent.resolve(strict=True) / raw_source.name
        is_directory = stat.S_ISDIR(source_stat.st_mode)
        target_dir = Path(destination_dir).resolve(strict=True)
        if not target_dir.is_dir():
            raise OperationError('目标不是目录')
        destination = target_dir / source.name
        if is_directory:
            try:
                within_source = os.path.commonpath((os.path.normcase(str(source)), os.path.normcase(str(target_dir)))) == os.path.normcase(str(source))
            except ValueError:  # Different Windows volumes cannot be parent/child.
                within_source = False
            if within_source:
                raise OperationError('不能把目录复制或移动到自身或其子目录')
        if os.path.normcase(str(source)) == os.path.normcase(str(destination)):
            raise OperationError('源和目标相同')
        if os.path.lexists(destination):
            raise ConflictError(f'目标已存在，不会覆盖或自动改名：{destination}')
        return OperationPlan(kind, source, destination, source_stat.st_size, _identity(source_stat), is_directory)
    except OperationError:
        raise
    except (OSError, ValueError) as exc:
        raise OperationError(f'无法准备文件操作：{exc}') from exc


def _check_source(plan):
    try:
        if _identity(_normal_source(plan.source)) != plan.source_identity:
            raise OperationError('源文件自确认后发生变化，请重新确认')
    except OSError as exc:
        raise OperationError(f'源文件不可用：{exc}') from exc


def _copy_file_windows(source, target, cancel_event, *, fail_if_exists):
    """Use Windows copy to preserve supported streams and file attributes.

    ACLs and directory metadata are not yet proven equivalent; callers must
    still retain the source when moving across volumes.
    """
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    progress_type = ctypes.WINFUNCTYPE(ctypes.c_uint32, ctypes.c_longlong,
        ctypes.c_longlong, ctypes.c_longlong, ctypes.c_longlong,
        ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_void_p,
        ctypes.c_void_p)
    @progress_type
    def progress(_total, _transferred, _stream_size, _stream_transferred,
                 _stream_no, _reason, _source, _dest, _data):
        return 1 if cancel_event is not None and cancel_event.is_set() else 0
    copy = kernel.CopyFileExW
    copy.argtypes = (ctypes.c_wchar_p, ctypes.c_wchar_p, progress_type,
                     ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32)
    copy.restype = ctypes.c_int
    if cancel_event is not None and cancel_event.is_set():
        raise OperationCancelled('操作已取消')
    if not copy(str(source), str(target), progress, None, None, 1 if fail_if_exists else 0):
        error = ctypes.get_last_error()
        if error == 1235 or (cancel_event is not None and cancel_event.is_set()):
            raise OperationCancelled('操作已取消')
        if error in (80, 183):
            raise ConflictError(f'目标已存在，不会覆盖：{target}')
        raise ctypes.WinError(error)


def execute_operation(plan, *, confirmed=False, cancel_event=None):
    """Execute an immutable plan after explicit user confirmation.

    The caller should run this in a worker thread. An event's is_set() may
    request cancellation until the copy is published; moves are one atomic
    operation and cancellation can only be checked before the rename.
    """
    if not isinstance(plan, OperationPlan):
        raise OperationError('无效操作计划')
    if not confirmed:
        raise OperationError('需要用户明确确认源和目标')
    if cancel_event is not None and cancel_event.is_set():
        raise OperationCancelled('操作已取消')
    _check_source(plan)
    if os.path.lexists(plan.destination):
        raise ConflictError(f'目标已存在，不会覆盖：{plan.destination}')
    if plan.kind == 'move':
        if os.name != 'nt':
            raise OperationError('移动仅支持 Windows 不覆盖重命名')
        try:
            os.rename(plan.source, plan.destination)
            return plan.destination
        except FileExistsError as exc:
            raise ConflictError(f'目标已存在，不会覆盖：{plan.destination}') from exc
        except OSError as exc:
            if exc.errno == errno.EXDEV or getattr(exc, 'winerror', None) == 17:
                return _cross_volume_move(plan, cancel_event)
            raise OperationError(f'移动失败：{exc}') from exc
    if plan.is_directory:
        return _copy_directory(plan, cancel_event)
    if plan.kind != 'copy':
        raise OperationError('不支持的文件操作')
    temporary = None
    published = False
    try:
        with plan.source.open('rb') as source:
            if _identity(os.fstat(source.fileno())) != plan.source_identity:
                raise OperationError('源文件自确认后发生变化，请重新确认')
            fd, temporary = tempfile.mkstemp(prefix='.private-file-manager-', suffix='.tmp', dir=plan.destination.parent)
            if os.name == 'nt':
                os.close(fd)
                _copy_file_windows(plan.source, temporary, cancel_event, fail_if_exists=False)
            else:
                with os.fdopen(fd, 'wb') as target:
                    while True:
                        if cancel_event is not None and cancel_event.is_set():
                            raise OperationCancelled('操作已取消')
                        chunk = source.read(1024 * 1024)
                        if not chunk:
                            break
                        target.write(chunk)
                    target.flush()
                    os.fsync(target.fileno())
            if _identity(os.fstat(source.fileno())) != plan.source_identity:
                raise OperationError('复制期间源文件发生变化，未发布目标')
        _check_source(plan)
        if cancel_event is not None and cancel_event.is_set():
            raise OperationCancelled('操作已取消')
        try:
            if os.name == 'nt' and getattr(Path(temporary).stat(), 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_READONLY', 1):
                # Rename preserves attributes and streams without leaving a
                # read-only hard-linked temporary file behind. Windows rename
                # does not replace an existing destination.
                os.rename(temporary, plan.destination)
                temporary = None
                published = True
                return plan.destination
            os.link(temporary, plan.destination)
            published = True
        except FileExistsError as exc:
            raise ConflictError(f'目标已存在，不会覆盖：{plan.destination}') from exc
        except OSError as exc:
            # FAT/exFAT do not support hard links. Windows rename on the same
            # destination volume is also atomic and never replaces an existing
            # target; do not fall back for arbitrary errors or on POSIX.
            if os.name != 'nt' or not (getattr(exc, 'winerror', None) in (1, 50) or exc.errno in (errno.ENOTSUP, errno.EOPNOTSUPP)):
                raise
            try:
                os.rename(temporary, plan.destination)
            except FileExistsError as conflict:
                raise ConflictError(f'目标已存在，不会覆盖：{plan.destination}') from conflict
            temporary = None
            published = True
        return plan.destination
    except OperationError:
        raise
    except OSError as exc:
        raise OperationError(f'复制失败（目标文件系统须支持硬链接）：{exc}') from exc
    finally:
        prior_error = sys.exc_info()[1]
        if temporary is not None:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
            except OSError as exc:
                if published:
                    raise PublishedCleanupError(
                        f'目标已复制完成：{plan.destination}；临时文件清理失败：{temporary}（{exc}）。请勿盲目重试。'
                    ) from exc
                raise OperationError(
                    f'操作未完成：{prior_error}；临时文件清理失败：{temporary}（{exc}）'
                ) from exc


def _manifest(root, cancel_event):
    """Collect names, object types and identities without following links."""
    result = []
    def walk(folder, relative):
        if cancel_event is not None and cancel_event.is_set():
            raise OperationCancelled('操作已取消')
        info = _normal_source(folder)
        result.append((relative, 'dir', _identity(info)))
        with os.scandir(folder) as iterator:
            entries = sorted(iterator, key=lambda entry: entry.name.casefold())
        for entry in entries:
            if cancel_event is not None and cancel_event.is_set():
                raise OperationCancelled('操作已取消')
            child = folder / entry.name
            rel = relative / entry.name
            st = child.lstat()
            if stat.S_ISLNK(st.st_mode) or getattr(st, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400):
                try:
                    result.append((rel, 'link', inspect_link(child)))
                except (OSError, UnsupportedLinkError) as exc:
                    raise OperationError(f'链接或重解析点无法安全处理：{exc}') from exc
                continue
            st = _normal_source(child)
            if stat.S_ISDIR(st.st_mode):
                walk(child, rel)
            else:
                result.append((rel, 'file', _identity(st)))
    walk(root, Path('.'))
    return tuple(result)


def _copy_directory(plan, cancel_event):
    """Copy a directory to a new staging directory, then publish.

    Failed staging is deliberately retained for inspection: recursive cleanup
    cannot safely prove that concurrent external changes belong to this process.
    """
    if os.name != 'nt':
        raise OperationError('目录复制仅支持 Windows 不覆盖重命名')
    staging = None
    try:
        before = _manifest(plan.source, cancel_event)
        if before[0][2] != plan.source_identity:
            raise OperationError('源目录自确认后发生变化，请重新确认')
        staging = Path(tempfile.mkdtemp(prefix='.private-file-manager-dir-', dir=plan.destination.parent))
        for relative, kind, identity in before[1:]:
            if cancel_event is not None and cancel_event.is_set():
                raise OperationCancelled('操作已取消')
            src, dest = plan.source / relative, staging / relative
            if kind == 'dir':
                dest.mkdir()
                continue
            if kind == 'link':
                try:
                    copy_link(src, dest, identity)
                except (OSError, UnsupportedLinkError) as exc:
                    raise OperationError(f'无法复制链接：{src}（{exc}）') from exc
                continue
            if _identity(_normal_file(src)) != identity:
                raise OperationError(f'源文件发生变化：{src}')
            with src.open('rb') as inp:
                if _identity(os.fstat(inp.fileno())) != identity:
                    raise OperationError(f'源文件发生变化：{src}')
                _copy_file_windows(src, dest, cancel_event, fail_if_exists=True)
                if _identity(os.fstat(inp.fileno())) != identity:
                    raise OperationError(f'复制期间源文件发生变化：{src}')
        if _manifest(plan.source, cancel_event) != before:
            raise OperationError('复制期间源目录内容发生变化，未发布目标')
        if cancel_event is not None and cancel_event.is_set():
            raise OperationCancelled('操作已取消')
        try:
            os.rename(staging, plan.destination)
        except FileExistsError as exc:
            raise ConflictError(f'目标已存在，不会覆盖：{plan.destination}') from exc
        staging = None
        return plan.destination
    except (OSError, OperationError) as exc:
        if staging is None:
            if isinstance(exc, OperationError):
                raise
            raise OperationError(f'目录复制失败：{exc}') from exc
        raise OperationError(f'目录复制未完成：{exc}；暂存目录保留供检查：{staging}。源目录未删除。') from exc


def _digest(path, cancel_event):
    value = hashlib.sha256()
    with path.open('rb') as stream:
        while True:
            if cancel_event is not None and cancel_event.is_set():
                raise OperationCancelled('操作已取消')
            chunk = stream.read(1024 * 1024)
            if not chunk:
                return value.digest()
            value.update(chunk)


def _cross_volume_move(plan, cancel_event):
    """Copy and verify contents; retain source until metadata is provably safe.

    CopyFileEx preserves supported file streams and attributes, but stream
    equivalence across file systems, ACLs, and directory metadata have not
    been comprehensively verified. Retain the complete source as a backup.
    """
    before = _manifest(plan.source, cancel_event) if plan.is_directory else None
    copy_plan = OperationPlan('copy', plan.source, plan.destination, plan.size,
                              plan.source_identity, plan.is_directory)
    execute_operation(copy_plan, confirmed=True, cancel_event=cancel_event)
    try:
        _check_source(plan)
        if plan.is_directory:
            if _manifest(plan.source, cancel_event) != before:
                raise OperationError('源目录在复制期间发生变化')
            for relative, kind, info in before:
                if kind == 'file' and _digest(plan.source / relative, cancel_event) != _digest(plan.destination / relative, cancel_event):
                    raise OperationError(f'文件校验不一致：{relative}')
                if kind == 'link':
                    try:
                        if not verify_link(plan.destination / relative, info):
                            raise OperationError(f'链接校验不一致：{relative}')
                    except (OSError, UnsupportedLinkError) as exc:
                        raise OperationError(f'链接校验失败：{relative}（{exc}）') from exc
            if _manifest(plan.source, cancel_event) != before:
                raise OperationError('源目录在校验期间发生变化')
        elif _digest(plan.source, cancel_event) != _digest(plan.destination, cancel_event):
            raise OperationError('文件校验不一致')
        _check_source(plan)
        if cancel_event is not None and cancel_event.is_set():
            raise OperationCancelled('操作已取消')
        backup = plan.source.parent / ('.private-file-manager-move-' + uuid.uuid4().hex + '-' + plan.source.name)
        os.rename(plan.source, backup)
        return CrossVolumeMoveResult(plan.destination, backup)
    except (OSError, OperationError) as exc:
        raise OperationError(f'跨盘移动未完成：{exc}；源保留在 {plan.source}；已复制目标保留在 {plan.destination}。请核对后再处理。') from exc
