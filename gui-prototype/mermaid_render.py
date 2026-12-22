"""Render a bounded Mermaid diagram offline using a trusted local asset.

The document is passed as data to Mermaid, not inserted as JavaScript. Chrome is
run in an isolated G-drive temporary profile. This is not a general browser.
"""
from __future__ import annotations
import base64
import json
import os
import re
from pathlib import Path
import subprocess
import sys
import tempfile
import time

# Markdown Preview Enhanced stores Mermaid here; the version suffix changes
# whenever the editor updates the extension, so the path cannot be pinned.
MERMAID_RELATIVE = Path('crossnote') / 'dependencies' / 'mermaid' / 'mermaid.min.js'
MERMAID_EXTENSION_PREFIX = 'shd101wyy.markdown-preview-enhanced-'
MIN_SCRIPT_BYTES = 100_000
MAX_SCRIPT_BYTES = 20 * 1024 * 1024
CHROME = Path(r'C:\Program Files\Google\Chrome\Application\chrome.exe')
TEMP_ROOT = Path(r'G:\private_brain\私人文件夹\mission\2026-11-26-我的私有文件管理器\tasks\2026-11-27-图形原型实施与验证\测试临时\vfs\tmp')
MAX_SOURCE_BYTES = 20000
MAX_OUTPUT_BYTES = 8 * 1024 * 1024

class MermaidError(RuntimeError):
    """A visible, recoverable diagram rendering error."""


class MermaidCancelled(MermaidError):
    """The caller no longer needs this diagram."""


def mermaid_search_roots():
    home = Path.home()
    return (
        home / '.vscode' / 'extensions',
        home / '.cursor' / 'extensions',
    )


def _is_trusted_mermaid_js(path: Path, search_roots=None) -> bool:
    try:
        resolved = path.resolve()
    except OSError:
        return False
    if resolved.name != 'mermaid.min.js' or not resolved.is_file():
        return False
    relative = MERMAID_RELATIVE.as_posix()
    if not resolved.as_posix().replace('\\', '/').endswith(relative):
        return False
    roots = tuple(Path(root) for root in (search_roots or mermaid_search_roots()))
    for root in roots:
        try:
            relative_to_root = resolved.relative_to(root.resolve())
        except (OSError, ValueError):
            continue
        parts = relative_to_root.parts
        if parts and parts[0].startswith(MERMAID_EXTENSION_PREFIX):
            return True
    return False


def locate_mermaid_js(search_roots=None) -> Path:
    """Return the newest trusted local Mermaid bundle, or raise MermaidError."""
    roots = tuple(Path(root) for root in (search_roots or mermaid_search_roots()))
    found = []
    for root in roots:
        if not root.is_dir():
            continue
        for folder in root.glob(MERMAID_EXTENSION_PREFIX + '*'):
            candidate = folder / MERMAID_RELATIVE
            if _is_trusted_mermaid_js(candidate, roots):
                found.append(candidate)
    if not found:
        raise MermaidError('缺少本机 Mermaid 资源或 Chrome，无法离线渲染')
    found.sort(key=lambda item: item.stat().st_mtime, reverse=True)
    return found[0]


def _read_mermaid_script(path: Path) -> bytes:
    if not _is_trusted_mermaid_js(path):
        raise MermaidError('本机 Mermaid 资源路径不受信任，拒绝执行')
    script = path.read_bytes()
    if not (MIN_SCRIPT_BYTES <= len(script) <= MAX_SCRIPT_BYTES) or b'mermaid' not in script:
        raise MermaidError('本机 Mermaid 资源无效，拒绝执行')
    return script


class _TemporaryProfile(tempfile.TemporaryDirectory):
    """Allow Windows browser profile handles a brief time to close."""
    def __exit__(self, exc_type, exc_value, traceback):
        for attempt in range(20):
            try:
                self.cleanup()
                return False
            except PermissionError as exc:
                if attempt == 19:
                    raise MermaidError(f'预览临时目录仍被占用，已保留：{self.name}') from exc
                time.sleep(.1)
        return False


def _stop_child(child):
    """Reap only the renderer we created, including its browser descendants."""
    if child.poll() is not None:
        return
    try:
        if os.name == 'nt':
            subprocess.run(['taskkill', '/PID', str(child.pid), '/T', '/F'], capture_output=True,
                           timeout=5, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        else:
            child.kill()
    finally:
        if child.poll() is None:
            child.kill()
        child.communicate()
        # taskkill reports before every Chrome descendant releases its profile
        # handles on Windows.  Give the OS a bounded moment to close them.
        if os.name == 'nt':
            time.sleep(.5)


def _worker():
    from playwright.sync_api import sync_playwright
    wire = json.loads(sys.stdin.buffer.read(MAX_SOURCE_BYTES * 3).decode('utf-8'))
    source = wire['source']
    script = _read_mermaid_script(Path(wire['mermaid_js']))
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=str(CHROME), headless=True,
                                     args=['--disable-background-networking', '--disable-breakpad', '--disable-crash-reporter', '--no-first-run'])
        try:
            context = browser.new_context(viewport={'width': 1200, 'height': 900}, device_scale_factor=1)
            page = context.new_page()
            page.route('**/*', lambda route: route.abort())
            page.set_content('''<!doctype html><meta charset="utf-8">
              <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
              <style>body{margin:12px;background:#fff} #diagram{width:1140px} svg{max-width:100%;height:auto}</style><div id="diagram"></div>''')
            page.add_script_tag(content=script.decode('utf-8'))
            result = page.evaluate('''async (source) => {
              mermaid.initialize({startOnLoad:false, securityLevel:'strict', maxTextSize:20000,
                                  maxEdges:300, suppressErrorRendering:true, theme:'default'});
              const timeout = new Promise((_, reject) => setTimeout(() => reject(new Error('渲染超时')), 12000));
              const out = await Promise.race([mermaid.render('safe-diagram', source), timeout]);
              document.getElementById('diagram').innerHTML = out.svg;
              const el = document.querySelector('#diagram svg');
              if (!el) throw new Error('未生成图形');
              const box = el.getBoundingClientRect();
              if (box.width > 1800 || box.height > 2500 || box.width * box.height > 3500000)
                throw new Error('图形过大，无法预览');
              return {width:box.width,height:box.height};
            }''', source)
            if not result['width'] or not result['height']:
                raise MermaidError('图形尺寸无效')
            png = page.locator('#diagram svg').screenshot(type='png', timeout=10000)
            if len(png) > MAX_OUTPUT_BYTES:
                raise MermaidError('图形结果过大')
            sys.stdout.write(json.dumps({'ok': True, 'png': base64.b64encode(png).decode('ascii')}))
        finally:
            browser.close()


def render_mermaid(source: str, *, temp_root: Path | str = TEMP_ROOT, timeout: float = 30,
                   cancelled=None) -> bytes:
    """Return PNG bytes, or raise MermaidError / MermaidCancelled.

    `cancelled`, if provided, is a thread-safe zero-argument predicate. It is
    polled while the isolated renderer runs; cancellation never affects a
    second render or any browser not created by this invocation.
    """
    if cancelled is not None and cancelled():
        raise MermaidCancelled('Mermaid 预览已取消')
    if not isinstance(source, str) or not source.strip() or len(source.encode('utf-8')) > MAX_SOURCE_BYTES:
        raise MermaidError('Mermaid 内容为空或超过大小限制')
    if ('%%{' in source or re.match(r'^\s*---(?:\r?\n|$)', source)
            or re.search(r'(?im)^\s*click\s+', source)
            or re.search(r'(?i)<\s*/?\s*(?:script|img|iframe|object|svg|style|link)\b|javascript\s*:', source)):
        raise MermaidError('图中包含配置指令、点击动作或不安全 HTML，已停止预览')
    mermaid_js = locate_mermaid_js()
    if not mermaid_js.is_file() or not CHROME.is_file():
        raise MermaidError('缺少本机 Mermaid 资源或 Chrome，无法离线渲染')
    root = Path(temp_root).resolve()
    if root.drive.upper() != 'G:':
        raise MermaidError('Mermaid 临时目录必须在 G 盘')
    root.mkdir(parents=True, exist_ok=True)
    with _TemporaryProfile(prefix='mermaid-', dir=root) as tmp:
        if not Path(tmp).resolve().is_relative_to(root):
            raise MermaidError('临时目录不在指定范围')
        env = os.environ.copy()
        env.pop('YAZI_GUI_API_TOKEN', None); env.pop('YAZI_GUI_API_PORT', None)
        env.update(TEMP=tmp, TMP=tmp, PYTHONDONTWRITEBYTECODE='1')
        wire = json.dumps({'source': source, 'mermaid_js': str(mermaid_js.resolve())},
                          ensure_ascii=False).encode('utf-8')
        if cancelled is not None and cancelled():
            raise MermaidCancelled('Mermaid 预览已取消')
        child = subprocess.Popen([sys.executable, '-B', str(Path(__file__).resolve()), '--worker'],
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 env=env, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        deadline = time.monotonic() + timeout
        input_data = wire
        try:
            while True:
                if cancelled is not None and cancelled():
                    _stop_child(child)
                    raise MermaidCancelled('Mermaid 预览已取消')
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    _stop_child(child)
                    raise MermaidError('Mermaid 预览超时')
                try:
                    stdout, stderr = child.communicate(input_data, timeout=min(0.1, remaining))
                    break
                except subprocess.TimeoutExpired:
                    input_data = None  # communicate resumes the same input stream
        except BaseException:
            _stop_child(child)
            raise
        if cancelled is not None and cancelled():
            raise MermaidCancelled('Mermaid 预览已取消')
        if child.returncode:
            detail = stderr.decode('utf-8', errors='replace').strip().splitlines()
            raise MermaidError('Mermaid 渲染失败：' + (detail[-1] if detail else str(child.returncode)))
        try:
            result = json.loads(stdout.decode('utf-8'))
            png = base64.b64decode(result['png'], validate=True)
            if not png.startswith(b'\x89PNG\r\n\x1a\n') or len(png) > MAX_OUTPUT_BYTES:
                raise ValueError('invalid image')
            return png
        except (ValueError, KeyError, TypeError) as exc:
            raise MermaidError('Mermaid 渲染结果无效') from exc

if __name__ == '__main__' and sys.argv[1:] == ['--worker']:
    try:
        _worker()
    except Exception as exc:
        sys.stderr.write(str(exc).splitlines()[0] if str(exc) else type(exc).__name__)
        sys.exit(1)
