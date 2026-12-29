"""Read-only file access and navigation for the GUI experiment."""
from dataclasses import dataclass
from pathlib import Path
from functools import lru_cache
import re
import time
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


@lru_cache(maxsize=16384)
def _pinyin_chunk(name):
    # Context-sensitive readings support ordinary full pinyin and initials.
    full = lazy_pinyin(name, style=Style.NORMAL, errors='default')
    initials = lazy_pinyin(name, style=Style.FIRST_LETTER, errors='default')
    return ''.join(full).casefold(), ''.join(initials).casefold()


def _pinyin_forms(name):
    # Preserve adjacent Chinese characters for contextual readings. A series
    # of numbered reports can share the readings of the same words.
    chunks = [((part, part) if part.isascii() else _pinyin_chunk(part))
              for part in re.findall(r'[\x00-\x7f]+|[^\x00-\x7f]+', name.casefold())]
    return (''.join(parts) for parts in zip(*chunks))


def locate(entries, query, *, cancelled=None):
    needle = query.casefold()
    if not needle:
        return []
    use_pinyin = needle.isascii() and any(c.isalpha() for c in needle)
    matches = []
    for i, item in enumerate(entries):
        if cancelled and i % 64 == 0:
            if cancelled():
                return []
            # Long pinyin scans must yield the interpreter to the UI thread.
            time.sleep(0)
        if needle in item.name.casefold():
            matches.append(i)
        elif use_pinyin and not item.name.isascii() and any(needle in form for form in _pinyin_forms(item.name)):
            matches.append(i)
    return matches


def read_preview(path, *, limit=MAX_PREVIEW_BYTES):
    file = Path(path).resolve(strict=True)
    if not file.is_file():
        raise ValueError('不是普通文件')
    with file.open('rb') as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f'文件超过 {limit // (1024 * 1024)} MiB，原型暂不读取')
    if b'\x00' in data and not data.startswith((b'\xff\xfe', b'\xfe\xff')):
        raise ValueError('可能是二进制文件，无法预览')
    if data.startswith((b'\xff\xfe', b'\xfe\xff')):
        return data.decode('utf-16'), 'utf-16'
    # Some legacy exporters prefix GBK payloads with a UTF-8 signature.
    payload = data.removeprefix(b'\xef\xbb\xbf')
    for encoding in ('utf-8', 'gbk'):
        try:
            text = payload.decode(encoding)
        except UnicodeDecodeError:
            continue
        return text, encoding + (' + BOM' if payload != data else '')
    raise ValueError('无法按 UTF-8、GBK 或带 BOM 的 UTF-16 解码；原文件未修改')
