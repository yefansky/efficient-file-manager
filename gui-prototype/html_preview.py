"""Bounded offline static HTML preview. No document scripts or network access."""
from __future__ import annotations
import base64
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

MAX_HTML_CHARS = 512 * 1024
MAX_HTML_HEIGHT = 6000
MAX_PNG_BYTES = 12 * 1024 * 1024
MAX_ASSET_BYTES = 3 * 1024 * 1024
_slots = threading.BoundedSemaphore(1)
_TEMP = Path(r'G:\private_brain\私人文件夹\mission\2026-11-26-我的私有文件管理器\tasks\2026-11-27-图形原型实施与验证\测试临时\vfs\tmp')

class HtmlPreviewError(ValueError):
    pass


def _worker(source, document_path):
    from urllib.parse import unquote, urlsplit
    from playwright.sync_api import sync_playwright
    import mimetypes
    root = Path(document_path).parent.resolve(strict=True)
    origin = 'https://preview.invalid/'
    csp = "default-src 'none'; script-src 'none'; style-src 'unsafe-inline' https://preview.invalid; img-src data: https://preview.invalid; font-src data: https://preview.invalid; frame-src 'none'; object-src 'none'; connect-src 'none'; base-uri 'none'"
    allowed = {'.css', '.png', '.jpg', '.jpeg', '.gif', '.webp', '.bmp', '.svg', '.woff', '.woff2', '.ttf', '.otf'}
    total = [0]
    def route_request(route):
        parsed = urlsplit(route.request.url)
        if parsed.scheme != 'https' or parsed.netloc != 'preview.invalid':
            route.abort(); return
        if parsed.path == '/__document__.html':
            route.fulfill(status=200, body=source.encode('utf-8'), headers={'Content-Type':'text/html; charset=utf-8', 'Content-Security-Policy':csp}); return
        try:
            relative = unquote(parsed.path).lstrip('/')
            if not relative or '\\' in relative or '\x00' in relative: raise ValueError()
            candidate = root.joinpath(*relative.split('/'))
            if candidate.suffix.casefold() not in allowed: raise ValueError()
            for p in (candidate, *candidate.parents):
                if p == root: break
                if p.is_symlink() or (hasattr(p, 'isjunction') and p.isjunction()): raise ValueError()
            candidate = candidate.resolve(strict=True)
            if not candidate.is_relative_to(root) or not candidate.is_file(): raise ValueError()
            if candidate.stat().st_size > MAX_ASSET_BYTES or total[0] + candidate.stat().st_size > 12 * 1024 * 1024: raise ValueError()
            data = candidate.read_bytes(); total[0] += len(data)
            route.fulfill(status=200, body=data, content_type=mimetypes.guess_type(candidate.name)[0] or 'application/octet-stream')
        except (OSError, ValueError): route.abort()
    chrome = r'C:\Program Files\Google\Chrome\Application\chrome.exe'
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chrome, headless=True, args=['--disable-gpu','--disable-extensions','--disable-background-networking','--no-first-run','--host-resolver-rules=MAP * ~NOTFOUND'])
        try:
            context = browser.new_context(java_script_enabled=False, viewport={'width':960,'height':800}, device_scale_factor=1)
            page = context.new_page(); page.route('**/*', route_request)
            page.goto(origin + '__document__.html', wait_until='load', timeout=10000)
            height = page.evaluate('Math.max(document.documentElement.scrollHeight, document.body ? document.body.scrollHeight : 0)')
            shown = max(100, min(int(height), MAX_HTML_HEIGHT))
            page.set_viewport_size({'width':960,'height':shown})
            png = page.screenshot(type='png', timeout=10000)
            if len(png) > MAX_PNG_BYTES: raise HtmlPreviewError('页面图像超过大小限制')
            return {'png':base64.b64encode(png).decode('ascii'), 'truncated':height > MAX_HTML_HEIGHT}
        finally: browser.close()


def render_html_preview(source, document_path, cancelled=lambda:False, timeout=15):
    """Run isolated renderer, return (PIL image, truncated); caller is worker thread."""
    import io
    from PIL import Image
    if len(source) > MAX_HTML_CHARS: raise HtmlPreviewError('HTML 超过静态预览大小限制，请查看源码')
    deadline = time.monotonic() + timeout
    while not _slots.acquire(timeout=.1):
        if cancelled(): raise HtmlPreviewError('预览已取消')
        if time.monotonic() >= deadline: raise HtmlPreviewError('预览等待超时')
    child = None
    try:
        if cancelled(): raise HtmlPreviewError('预览已取消')
        _TEMP.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy(); env.pop('YAZI_GUI_API_TOKEN', None); env.pop('YAZI_GUI_API_PORT', None)
        env.update(TEMP=str(_TEMP), TMP=str(_TEMP), PYTHONDONTWRITEBYTECODE='1')
        child = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), '--worker'], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        payload = json.dumps({'source':source, 'path':str(document_path)}, ensure_ascii=False).encode('utf-8')
        first = True
        while True:
            if cancelled() or time.monotonic() >= deadline: raise HtmlPreviewError('预览已取消或超时')
            try:
                out, err = child.communicate(payload if first else None, timeout=.15); break
            except subprocess.TimeoutExpired: first = False
        if child.returncode: raise HtmlPreviewError('页面渲染失败：' + err.decode('utf-8', errors='replace')[-500:])
        record = json.loads(out.decode('utf-8')); png = base64.b64decode(record['png'], validate=True)
        if len(png) > MAX_PNG_BYTES: raise HtmlPreviewError('页面图像超过大小限制')
        with Image.open(io.BytesIO(png)) as image: result = image.convert('RGBA').copy()
        return result, bool(record['truncated'])
    finally:
        if child is not None and child.poll() is None:
            if os.name == 'nt':
                try: subprocess.run(['taskkill','/PID',str(child.pid),'/T','/F'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                except (OSError, subprocess.TimeoutExpired): pass
            if child.poll() is None: child.kill()
            child.communicate()
        _slots.release()


if __name__ == '__main__':
    if len(sys.argv) != 2 or sys.argv[1] != '--worker': raise SystemExit('unsupported mode')
    try:
        request = json.loads(sys.stdin.buffer.read(MAX_HTML_CHARS * 4 + 16384).decode('utf-8'))
        sys.stdout.write(json.dumps(_worker(request['source'], request['path'])))
    except Exception as exc:
        sys.stderr.write(str(exc)); raise SystemExit(1)
