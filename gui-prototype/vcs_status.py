"""Bounded, read-only directory status scans, never one subprocess per entry."""
import os
from pathlib import Path
import shutil
import subprocess
import threading
import time
import xml.etree.ElementTree as ET

STATUS_ICONS = {'clean': '✓', 'modified': '●', 'added': '＋', 'deleted': '－',
                'conflict': '！', 'untracked': '？', 'ignored': '◌', 'unknown': '·'}
_slots = threading.BoundedSemaphore(2)
_MAX_OUTPUT = 8 * 1024 * 1024
_TIMEOUT = 3.0


def _run(args, cwd, cancelled):
    while not _slots.acquire(timeout=.05):
        if cancelled(): return None
    child = None
    try:
        if cancelled(): return None
        env = os.environ.copy()
        env.update(GIT_OPTIONAL_LOCKS='0', GIT_TERMINAL_PROMPT='0', GIT_CONFIG_NOSYSTEM='1')
        # Git uses -C and SVN receives an absolute target, so the subprocess
        # must not hold the browsed directory as its Windows working directory.
        child = subprocess.Popen(args, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env,
                                 creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        chunks, size, too_large = [], [0], threading.Event()
        def read_output():
            while True:
                chunk = child.stdout.read(65536)
                if not chunk: break
                size[0] += len(chunk)
                if size[0] > _MAX_OUTPUT:
                    too_large.set(); break
                chunks.append(chunk)
        reader = threading.Thread(target=read_output, daemon=True, name='vcs-output')
        reader.start()
        deadline = time.monotonic() + _TIMEOUT
        while True:
            if cancelled() or too_large.is_set() or time.monotonic() >= deadline:
                child.kill(); child.wait(); reader.join(timeout=.5); return None
            try:
                child.wait(timeout=.1)
                reader.join(timeout=.5)
                return b''.join(chunks) if child.returncode == 0 and not too_large.is_set() and not reader.is_alive() else None
            except subprocess.TimeoutExpired:
                continue
    except OSError:
        return None
    finally:
        if child is not None and child.poll() is None:
            child.kill(); child.wait()
        if child is not None and child.stdout is not None:
            child.stdout.close()
        _slots.release()


def _svn(path, cancelled):
    exe = shutil.which('svn')
    if not exe: return {}
    out = _run([exe, 'status', '--non-interactive', '--xml', '--verbose', '--no-ignore',
                '--depth', 'immediates', '--', str(path) + '@'], path, cancelled)
    if not out: return {}
    names = {'normal':'clean', 'modified':'modified', 'added':'added', 'deleted':'deleted',
             'missing':'deleted', 'replaced':'modified', 'unversioned':'untracked',
             'ignored':'ignored', 'conflicted':'conflict', 'obstructed':'conflict',
             'incomplete':'unknown', 'external':'unknown'}
    try:
        root = ET.fromstring(out)
        result = {}
        for entry in root.findall('.//entry'):
            raw = entry.get('path', '')
            name = Path(raw).name
            status = entry.find('wc-status')
            candidate = Path(raw) if Path(raw).is_absolute() else path / raw
            if not name or status is None or os.path.normcase(os.path.normpath(str(candidate))) == os.path.normcase(os.path.normpath(str(path))): continue
            item, props = status.get('item', ''), status.get('props', '')
            value = names.get(item, 'unknown')
            if props == 'conflicted': value = 'conflict'
            elif props == 'modified' and value == 'clean': value = 'modified'
            result[name] = value
        if result: result['\0'] = 'unknown'
        return result
    except ET.ParseError:
        return {}


def _git(path, cancelled):
    exe = shutil.which('git')
    if not exe: return {}
    base = [exe, '-c', 'core.fsmonitor=false', '-c', 'core.untrackedCache=false', '-C', str(path)]
    out = _run(base + ['status', '--porcelain=v1', '-z', '--untracked-files=normal',
                       '--ignored=matching', '--', '.'], path, cancelled)
    if out is None or cancelled(): return {}
    # Aggregate tracked children, with bounded output/time. Gitlinks are nested
    # repositories, so a clean parent index does not prove their contents clean.
    tracked = _run(base + ['ls-files', '-z', '--cached', '--stage', '--', '.'], path, cancelled)
    if tracked is None or cancelled(): return {}
    result = {'\0': 'unknown'}
    for record in tracked.decode('utf-8', 'surrogateescape').split('\0'):
        if '\t' not in record: continue
        meta, filename = record.split('\t', 1)
        name = filename.replace('\\', '/').split('/')[0]
        if name and meta.startswith('160000 '): result[name] = 'unknown'
        elif name and name not in result: result[name] = 'clean'
    records = out.decode('utf-8', 'surrogateescape').split('\0')
    i = 0
    priority = {'unknown':0, 'clean':1, 'ignored':2, 'untracked':3, 'added':4,
                'modified':5, 'deleted':6, 'conflict':7}
    while i < len(records):
        record = records[i]; i += 1
        if len(record) < 4: continue
        xy, filename = record[:2], record[3:]
        # Rename/copy records have an additional NUL-delimited old path.
        if 'R' in xy or 'C' in xy: i += 1
        name = filename.replace('\\', '/').split('/')[0]
        if not name: continue
        if xy == '??': state = 'untracked'
        elif xy == '!!': state = 'ignored'
        elif 'U' in xy or xy in ('AA', 'DD'): state = 'conflict'
        elif 'D' in xy: state = 'deleted'
        elif 'A' in xy: state = 'added'
        else: state = 'modified'
        if priority[state] > priority.get(result.get(name, 'unknown'), 0): result[name] = state
    return result


def scan_directory(path, cancelled=lambda: False):
    """Map immediate entry names to verified statuses; absent means unknown."""
    path = Path(path).absolute()
    if cancelled(): return {}
    # SVN may coexist with Git; prefer actual SVN entries, then fill remaining.
    svn = _svn(path, cancelled)
    if cancelled(): return {}
    git = _git(path, cancelled)
    git.update(svn)
    return git
