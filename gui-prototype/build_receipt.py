"""Validate the last completed offline build without invoking Cargo.

The receipt proves which local artifacts were published, not whether every
source file has changed since then. Rebuild explicitly after Rust changes.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from datetime import datetime, timezone


BASE = Path(os.environ['YAZI_GUI_BASE'])
TARGET = BASE / 'target' / 'debug'
RECEIPT = BASE / 'gui-build-receipt.json'
PENDING = BASE / 'gui-build-in-progress'
ARTIFACTS = ('yazi_bridge.exe', 'plugin_runner.exe')


def metadata():
    values = {}
    for name in ARTIFACTS:
        path = TARGET / name
        stat = path.stat()
        if not path.is_file() or not stat.st_size:
            raise ValueError(f'构建产物不可用：{path}')
        values[name] = {'size': stat.st_size, 'mtime_ns': stat.st_mtime_ns}
    return values


def record():
    try:
        revision = subprocess.run(['git', 'rev-parse', '--short=12', 'HEAD'],
                                  capture_output=True, text=True, timeout=3, check=True).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        revision = '未知'
    data = {'version': 1, 'built_at': datetime.now(timezone.utc).isoformat(),
            'source_revision': revision, 'artifacts': metadata()}
    BASE.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        fd, temp = tempfile.mkstemp(prefix='.gui-build-', suffix='.tmp', dir=BASE)
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.flush(); os.fsync(stream.fileno())
        os.replace(temp, RECEIPT); temp = None
        PENDING.unlink(missing_ok=True)
    finally:
        if temp:
            try: os.unlink(temp)
            except OSError: pass


def verify():
    if PENDING.exists():
        raise ValueError('上次构建未完成；请运行“构建高效文件管理器.bat”')
    try:
        data = json.loads(RECEIPT.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise ValueError('没有有效构建记录；请先运行“构建高效文件管理器.bat”') from exc
    if not isinstance(data, dict) or data.get('version') != 1 or data.get('artifacts') != metadata():
        raise ValueError('构建产物已缺失或改变；请运行“构建高效文件管理器.bat”')
    # Do not scan source on startup: builds are intentionally user-triggered.
    print(f"上次构建：{data.get('built_at', '未知')}，源码版本：{data.get('source_revision', '未知')}。Rust 源码变更后请手动构建。")
    try:
        import tkinter, pypinyin, markdown_it, PIL  # noqa: F401
    except ImportError as exc:
        raise ValueError(f'Python 依赖缺失：{exc}') from exc
    try:
        import pygments  # noqa: F401
    except ImportError:
        print('提示：未安装 Pygments，代码预览将显示为纯文本。')


if __name__ == '__main__':
    try:
        {'record': record, 'verify': verify}[sys.argv[1]]()
    except (OSError, ValueError, KeyError, IndexError) as exc:
        print(f'启动准备失败：{exc}', file=sys.stderr)
        raise SystemExit(1)
