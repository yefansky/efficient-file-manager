"""Portable directory-tab exchange. No filesystem paths are opened while importing.

A single-panel export is imported into the chosen panel. A two-panel export
preserves left/right. Validation is completed before callers alter live state.
"""
from copy import deepcopy
import json
import os
from pathlib import Path
import tempfile

from session_store import SessionError, validate

MAX_BYTES = 4 * 1024 * 1024


def _check_group(group):
    # Use the existing session validation as the single authority for tab data.
    tabs = group.get('tabs', []) if isinstance(group, dict) else []
    version = 2 if tabs and isinstance(tabs[0], dict) and 'lock_mode' in tabs[0] else 1
    validate({'version': version, 'left': group, 'right': group})
    return deepcopy(group)


def export_data(snapshot, side=None):
    validate(snapshot)
    if side is None:
        return {'format': 'yazi-gui-tabs', 'version': 1, 'scope': 'both',
                'left': deepcopy(snapshot['left']), 'right': deepcopy(snapshot['right'])}
    if side not in ('left', 'right'):
        raise SessionError('无效的标签栏')
    return {'format': 'yazi-gui-tabs', 'version': 1, 'scope': 'single',
            'tabs': deepcopy(snapshot[side])}


def validate_exchange(data):
    if not isinstance(data, dict) or data.get('format') != 'yazi-gui-tabs' or type(data.get('version')) is not int or data['version'] != 1:
        raise SessionError('标签导入文件格式或版本不支持')
    if data.get('scope') == 'single' and set(data) == {'format', 'version', 'scope', 'tabs'}:
        return {'scope': 'single', 'tabs': _check_group(data['tabs'])}
    if data.get('scope') == 'both' and set(data) == {'format', 'version', 'scope', 'left', 'right'}:
        return {'scope': 'both', 'left': _check_group(data['left']), 'right': _check_group(data['right'])}
    raise SessionError('标签导入文件内容不完整')


def read_exchange(path):
    try:
        with open(path, 'rb') as source:
            raw = source.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise SessionError('标签导入文件过大')
        return validate_exchange(json.loads(raw.decode('utf-8-sig')))
    except (OSError, UnicodeError, ValueError, TypeError) as exc:
        raise SessionError(f'无法读取标签导入文件：{exc}') from exc


def write_exchange(path, data):
    # Validate even data received from callers before touching the destination.
    valid = validate_exchange(data)
    wire = {'format': 'yazi-gui-tabs', 'version': 1, **valid}
    payload = (json.dumps(wire, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
    if len(payload) > MAX_BYTES:
        raise SessionError('标签导出文件过大')
    dest = Path(path)
    if dest.is_symlink():
        raise SessionError('不能覆盖符号链接，请选择普通文件')
    temp = None
    try:
        fd, temp = tempfile.mkstemp(prefix='.tab-export-', suffix='.tmp', dir=dest.parent)
        with os.fdopen(fd, 'wb') as out:
            out.write(payload); out.flush(); os.fsync(out.fileno())
        os.replace(temp, dest)
        temp = None
    except OSError as exc:
        raise SessionError(f'导出标签失败，原文件保留：{exc}') from exc
    finally:
        if temp:
            try: os.unlink(temp)
            except OSError: pass


def merge_import(snapshot, imported, target, replace=False):
    """Return validated new snapshot, without changing supplied snapshot.

    target controls only single-panel exports. Both-panel exports restore both
    panels. Appending preserves existing active tabs; replace uses imported
    active tabs. No directory existence test is made (offline paths survive).
    """
    validate(snapshot)
    if target not in ('left', 'right'):
        raise SessionError('无效的目标标签栏')
    if not isinstance(imported, dict):
        raise SessionError('标签导入内容无效')
    # Accept only the validated representation produced by read_exchange.
    wire = {'format': 'yazi-gui-tabs', 'version': 1, **imported}
    source = validate_exchange(wire)
    result = deepcopy(snapshot)
    incoming = {target: source['tabs']} if source['scope'] == 'single' else {side: source[side] for side in ('left', 'right')}
    for side, group in incoming.items():
        group = deepcopy(group)
        for tab in group['tabs']:
            if result['version'] == 2 and 'lock_mode' not in tab:
                tab['lock_mode'] = 'fixed' if tab['pinned'] else None
                tab['lock_root'] = tab['path'] if tab['pinned'] else None
            elif result['version'] == 1 and 'lock_mode' in tab:
                tab.pop('lock_mode'); tab.pop('lock_root')
        if replace:
            result[side] = deepcopy(group)
        else:
            result[side]['tabs'].extend(deepcopy(group['tabs']))
    validate(result)  # includes maximum count; input and live state remain intact on error
    return result
