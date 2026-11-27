"""Copy Windows symbolic links as links, never as their target contents.

Only the symbolic-link reparse tag is supported. Junctions, cloud placeholders
and unknown reparse points must be rejected rather than silently traversed.
"""
from dataclasses import dataclass
import os
import stat


class UnsupportedLinkError(Exception):
    pass


@dataclass(frozen=True)
class LinkInfo:
    identity: tuple
    target: str
    is_directory: bool


def _identity(st):
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_mode,
            getattr(st, 'st_file_attributes', 0), getattr(st, 'st_reparse_tag', 0))


def inspect_link(path):
    """Return stable link metadata; reject everything but symbolic links."""
    before = os.lstat(path)
    tag = getattr(before, 'st_reparse_tag', 0)
    if not stat.S_ISLNK(before.st_mode) or (os.name == 'nt' and tag != 0xA000000C):
        raise UnsupportedLinkError(f'不支持的链接或重解析点：{path}')
    target = os.readlink(path)
    after = os.lstat(path)
    if _identity(before) != _identity(after):
        raise UnsupportedLinkError(f'读取期间链接发生变化：{path}')
    # The DIRECTORY attribute survives even when the link target is missing.
    is_dir = bool(getattr(before, 'st_file_attributes', 0) & 0x10)
    return LinkInfo(_identity(before), target, is_dir)


def copy_link(source, destination, expected):
    """Recreate a link without opening or copying the object it points to."""
    if inspect_link(source) != expected:
        raise UnsupportedLinkError(f'复制前链接发生变化：{source}')
    os.symlink(expected.target, destination, target_is_directory=expected.is_directory)
    if inspect_link(source) != expected:
        # Leave the staging link in place; the caller owns the staging tree and
        # reports it for inspection, avoiding destructive cleanup on a race.
        raise UnsupportedLinkError(f'复制期间链接发生变化：{source}')
    if not verify_link(destination, expected):
        raise UnsupportedLinkError(f'复制后的链接校验失败：{destination}')


def verify_link(path, expected):
    """Compare link semantics, not identity (the new link has a new inode)."""
    actual = inspect_link(path)
    return actual.target == expected.target and actual.is_directory == expected.is_directory
