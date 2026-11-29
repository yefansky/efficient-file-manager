"""Render a bounded Mermaid diagram offline using a trusted, pinned local asset.

The document is passed as data to Mermaid, not inserted as JavaScript. Chrome is
run in an isolated G-drive temporary profile. This is not a general browser.
"""
from __future__ import annotations
import base64
import hashlib
import json
import os
import re
from pathlib import Path
import subprocess
import sys
import tempfile
import time

MERMAID_JS = Path(r'C:\Users\yefan1\.vscode\extensions\shd101wyy.markdown-preview-enhanced-0.8.40\crossnote\dependencies\mermaid\mermaid.min.js')
MERMAID_SHA256 = '28fca7ae6ebc7ed7bb63bde63136a74bfef14f296a57e403657eeb8b32836073'
CHROME = Path(r'C:\Program Files\Google\Chrome\Application\chrome.exe')
TEMP_ROOT = Path(r'G:\private_brain\私人文件夹\mission\2026-11-26-我的私有文件管理器\tasks\2026-11-27-图形原型实施与验证\测试临时\vfs\tmp')
MAX_SOURCE_BYTES = 20000
MAX_OUTPUT_BYTES = 8 * 1024 * 1024

class MermaidError(RuntimeError):
    """A visible, recoverable diagram rendering error."""


class MermaidCancelled(MermaidError):
    """The caller no longer needs this diagram."""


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
    script = MERMAID_JS.read_bytes()
    if hashlib.sha256(script).hexdigest() != MERMAID_SHA256:
        raise MermaidError('本机 Mermaid 资源版本已变化，拒绝执行；请重新核验')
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
    if not MERMAID_JS.is_file() or not CHROME.is_file():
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
        wire = json.dumps({'source': source}, ensure_ascii=False).encode('utf-8')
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
