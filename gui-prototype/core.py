"""Read-only file access and navigation for the GUI experiment."""
from dataclasses import dataclass
from pathlib import Path
from functools import lru_cache
from pypinyin import Style, lazy_pinyin

MAX_PREVIEW_BYTES = 2 * 1024 * 1024

@dataclass(frozen=True)
class Entry:
    name: str
    path: Path
    is_dir: bool


def list_directory(path):
    folder = Path(path).expanduser().resolve(strict=True)
    if not folder.is_dir():
        raise NotADirectoryError(str(folder))
    entries = []
    for item in folder.iterdir():
        entries.append(Entry(item.name, item, item.is_dir()))
    return folder, sorted(entries, key=lambda x: (not x.is_dir, x.name.casefold()))


@lru_cache(maxsize=50000)
def _pinyin_forms(name):
    # Context-sensitive readings support ordinary full pinyin and initials.
    full = lazy_pinyin(name, style=Style.NORMAL, errors='default')
    initials = lazy_pinyin(name, style=Style.FIRST_LETTER, errors='default')
    return ''.join(full).casefold(), ''.join(initials).casefold()


def locate(entries, query):
    needle = query.casefold()
    if not needle:
        return []
    use_pinyin = needle.isascii() and any(c.isalpha() for c in needle)
    matches = []
    for i, item in enumerate(entries):
        if needle in item.name.casefold():
            matches.append(i)
        elif use_pinyin and any(needle in form for form in _pinyin_forms(item.name)):
            matches.append(i)
    return matches


def read_preview(path):
    file = Path(path).resolve(strict=True)
    if not file.is_file():
        raise ValueError('不是普通文件')
    with file.open('rb') as stream:
        data = stream.read(MAX_PREVIEW_BYTES + 1)
    if len(data) > MAX_PREVIEW_BYTES:
        raise ValueError('文件超过 2 MiB，原型暂不读取')
    if b'\x00' in data and not data.startswith((b'\xff\xfe', b'\xfe\xff')):
        raise ValueError('可能是二进制文件，无法预览')
    for encoding in ('utf-8-sig', 'utf-16' if data.startswith((b'\xff\xfe', b'\xfe\xff')) else 'utf-8'):
        try:
            return data.decode(encoding), encoding
        except UnicodeDecodeError:
            continue
    raise ValueError('无法按 UTF-8 或带 BOM 的 UTF-16 解码；原文件未修改')
