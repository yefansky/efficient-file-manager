"""Conservative, explicitly confirmed file operations for the GUI prototype.

Files only. No overwrites, directories or cross-volume moves. Copy publishes a
completed temporary file with a no-replace hard link in the target directory.
"""
from dataclasses import dataclass
from pathlib import Path
import os
import stat
import sys
import tempfile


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
class OperationPlan:
    kind: str
    source: Path
    destination: Path
    size: int
    source_identity: tuple


def _identity(st):
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_mode)


def _normal_file(path):
    st = path.lstat()
    if not stat.S_ISREG(st.st_mode) or getattr(st, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400):
        raise OperationError('仅支持普通文件，不支持目录、链接或重解析点')
    return st


def plan_operation(kind, source_path, destination_dir):
    """Freeze and validate operands; this function never writes any files."""
    if kind not in ('copy', 'move'):
        raise OperationError('不支持的文件操作')
    try:
        raw_source = Path(source_path).absolute()
        source_stat = _normal_file(raw_source)
        source = raw_source.parent.resolve(strict=True) / raw_source.name
        target_dir = Path(destination_dir).resolve(strict=True)
        if not target_dir.is_dir():
            raise OperationError('目标不是目录')
        destination = target_dir / source.name
        if os.path.normcase(str(source)) == os.path.normcase(str(destination)):
            raise OperationError('源和目标相同')
        if os.path.lexists(destination):
            raise ConflictError(f'目标已存在，不会覆盖或自动改名：{destination}')
        return OperationPlan(kind, source, destination, source_stat.st_size, _identity(source_stat))
    except OperationError:
        raise
    except OSError as exc:
        raise OperationError(f'无法准备文件操作：{exc}') from exc


def _check_source(plan):
    try:
        if _identity(_normal_file(plan.source)) != plan.source_identity:
            raise OperationError('源文件自确认后发生变化，请重新确认')
    except OSError as exc:
        raise OperationError(f'源文件不可用：{exc}') from exc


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
            raise OperationError(f'移动失败（跨盘移动尚不支持）：{exc}') from exc
    if plan.kind != 'copy':
        raise OperationError('不支持的文件操作')
    temporary = None
    published = False
    try:
        with plan.source.open('rb') as source:
            if _identity(os.fstat(source.fileno())) != plan.source_identity:
                raise OperationError('源文件自确认后发生变化，请重新确认')
            fd, temporary = tempfile.mkstemp(prefix='.private-file-manager-', suffix='.tmp', dir=plan.destination.parent)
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
            os.link(temporary, plan.destination)
            published = True
        except FileExistsError as exc:
            raise ConflictError(f'目标已存在，不会覆盖：{plan.destination}') from exc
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
