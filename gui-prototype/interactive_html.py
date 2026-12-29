"""Isolated interactive HTML surface embedded in a Tk frame on Windows.

The child owns Qt/Chromium. The Tk thread never waits for browser startup.
Local assets are served read-only under an unguessable loopback URL; external
network is denied unless explicitly enabled by the caller.
"""
from __future__ import annotations
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
from html_worker_job import HtmlWorkerJob

_TEMP = Path(r'G:\private_brain\私人文件夹\mission\2026-11-26-我的私有文件管理器\tasks\2026-11-27-图形原型实施与验证\测试临时\vfs\tmp')
_SLOTS = threading.BoundedSemaphore(2)
MAX_SOURCE_CHARS = 2 * 1024 * 1024
MAX_LOCAL_RESOURCE_BYTES = 512 * 1024 * 1024
HTML_ACCESS_CONFIG = _TEMP.parents[2] / '运行数据' / 'html-preview-access.json'


def _open_verified_resource(path):
    """Open once and verify the Windows handle still names the allowed path."""
    stream = Path(path).open('rb')
    try:
        if os.name == 'nt':
            import ctypes
            import msvcrt
            kernel = ctypes.WinDLL('kernel32', use_last_error=True)
            get_final = kernel.GetFinalPathNameByHandleW
            get_final.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32]
            get_final.restype = ctypes.c_uint32
            result = ctypes.create_unicode_buffer(32768)
            length = get_final(msvcrt.get_osfhandle(stream.fileno()), result, len(result), 0)
            if not length or length >= len(result): raise ValueError('无法验证本地资源句柄')
            actual = result.value
            if actual.startswith('\\\\?\\UNC\\'):
                actual = '\\\\' + actual[8:]
            elif actual.startswith('\\\\?\\'):
                actual = actual[4:]
            if os.path.normcase(os.path.normpath(actual)) != os.path.normcase(os.path.normpath(str(path))):
                raise ValueError('本地资源路径在打开时发生变化')
        return stream
    except BaseException:
        stream.close()
        raise


def _parent_resource_policy(source):
    """Permit only resources explicitly authorized for this document locally.

    The wider server root lets browser URL resolution keep the secret token
    when a page uses ../data/foo.json. The page itself cannot grant access;
    paths outside its folder require exact per-document entries in the local
    user-owned configuration, which defaults to no additional access.
    """
    source = Path(source).resolve(strict=True)
    folder = source.parent
    root = folder.parent
    allowed = set()
    config = Path(os.environ.get('PBR_GUI_HTML_ACCESS_CONFIG', str(HTML_ACCESS_CONFIG)))
    try:
        if config.is_symlink() or (hasattr(config, 'isjunction') and config.isjunction()) or config.stat().st_size > 1024 * 1024:
            return root, allowed
        raw = json.loads(config.read_text(encoding='utf-8-sig'))
        if not isinstance(raw, dict) or raw.get('version') != 1 or not isinstance(raw.get('documents'), list):
            return root, allowed
        for record in raw['documents'][:512]:
            if not isinstance(record, dict) or not isinstance(record.get('document'), str): continue
            if Path(record['document']).resolve(strict=True) != source: continue
            files = record.get('files')
            if not isinstance(files, list): continue
            for name in files[:512]:
                if not isinstance(name, str): continue
                try:
                    candidate = Path(name)
                    if not candidate.is_absolute(): continue
                    if any(part.is_symlink() or (hasattr(part, 'isjunction') and part.isjunction()) for part in (candidate, *candidate.parents)):
                        continue
                    target = candidate.resolve(strict=True)
                    if target.is_relative_to(root) and target.is_file(): allowed.add(target)
                except (OSError, ValueError):
                    continue
    except (OSError, ValueError, TypeError):
        pass
    return root, allowed

class InteractiveHtmlHost:
    def __init__(self, parent_frame, path, on_error=None, on_ready=None, *, allow_network=False, testing=False, on_shortcut=None):
        self.parent = parent_frame
        self.path = Path(path).absolute()
        self.on_error = on_error or (lambda text: None)
        self.on_ready = on_ready or (lambda: None)
        self.on_shortcut = on_shortcut or (lambda action: None)
        self.allow_network = bool(allow_network)
        self.testing = bool(testing)
        self.process = None
        self._queue = queue.Queue()
        self._closed = False
        self._job = None
        self._callbacks = {}
        self._source_callbacks = {}
        self._serial = 0
        self._launching = False
        self._hidden = False
        self._shortcuts = {}
        self._zoom = 100
        self._focus_requested = False
        self._worker_job = None
        self._worker_job_lock = threading.Lock()
        self._error_reported = False
        self.child_hwnd = None

    def _send(self, obj):
        child = self.process
        if not child or child.poll() is not None or not child.stdin: return
        try:
            child.stdin.write(json.dumps(obj, ensure_ascii=False) + '\n'); child.stdin.flush()
        except (OSError, ValueError): pass

    def show(self):
        if self._closed: return
        self._hidden = False
        if self.process is not None:
            self._send({'op':'show'}); return
        if self._launching: return
        self._launching = True
        try:
            _TEMP.mkdir(parents=True, exist_ok=True)
            env = os.environ.copy()
            env.pop('YAZI_GUI_API_TOKEN', None); env.pop('YAZI_GUI_API_PORT', None)
            env.update(TEMP=str(_TEMP), TMP=str(_TEMP), TMPDIR=str(_TEMP),
                       XDG_CACHE_HOME=str(_TEMP), XDG_CONFIG_HOME=str(_TEMP),
                       PYTHONDONTWRITEBYTECODE='1', PYTHONIOENCODING='utf-8')
            args = [sys.executable, str(Path(__file__).resolve()), '--worker',
                    str(int(self.parent.winfo_id())), str(self.path),
                    '1' if self.allow_network else '0', '1' if self.testing else '0']
        except (OSError, ValueError) as exc:
            self.on_error(f'交互浏览器启动失败：{exc}'); return
        def launch_and_read():
            while not _SLOTS.acquire(timeout=.1):
                if self._closed: return
            child = None
            job = None
            try:
                if self._closed: return
                # A browser may have its own QtWebEngine descendants. Assign
                # the complete tree to an owner-lifetime job before allowing
                # the worker to import Qt or read any user file.
                job = HtmlWorkerJob()
                child = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL, text=True, encoding='utf-8', env=env,
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                job.attach(child)
                with self._worker_job_lock:
                    if self._closed: return
                    self.process = child
                    self._worker_job = job
                    job = None
                    child.stdin.write('START\n'); child.stdin.flush()
                self._send({'op':'shortcuts','mapping':self._shortcuts})
                self._send({'op':'zoom','value':self._zoom})
                if self._hidden: self._send({'op':'hide'})
                if self._focus_requested: self._send({'op':'focus'})
                for line in child.stdout:
                    try: self._queue.put(json.loads(line))
                    except (ValueError, TypeError): pass
            except OSError as exc:
                self._queue.put({'event':'error','message':f'交互浏览器启动失败：{exc}'})
            finally:
                if job is not None:
                    job.close()
                    # Assignment or handshake may have failed before this
                    # child became owned by a job; do not leave it waiting.
                    if child and child.poll() is None:
                        try: child.kill()
                        except OSError: pass
                if child and child.stdin:
                    try: child.stdin.close()
                    except (OSError, ValueError): pass
                if child and child.stdout: child.stdout.close()
                if child and child.poll() is None:
                    try: child.wait(timeout=2)
                    except subprocess.TimeoutExpired: child.kill(); child.wait()
                with self._worker_job_lock:
                    if self._worker_job is not None:
                        self._worker_job.close()
                        self._worker_job = None
                _SLOTS.release()
                self._queue.put({'event':'exit'})
        threading.Thread(target=launch_and_read, name='interactive-html-output', daemon=True).start()
        self._poll()

    def _poll(self):
        self._job = None
        if self._closed: return
        try:
            while True:
                item = self._queue.get_nowait()
                if item.get('event') == 'ready':
                    self.child_hwnd = item.get('hwnd')
                    self.on_ready()
                elif item.get('event') == 'embedded':
                    self.child_hwnd = item.get('hwnd')
                elif item.get('event') == 'error':
                    self._error_reported = True
                    self.on_error(item.get('message', '浏览器出错'))
                elif item.get('event') == 'eval':
                    callback = self._callbacks.pop(item.get('id'), None)
                    if callback: callback(item.get('value'))
                elif item.get('event') == 'source':
                    pending = self._source_callbacks.pop(item.get('id'), None)
                    if pending:
                        callback, job = pending
                        try: self.parent.after_cancel(job)
                        except Exception: pass
                        callback({'html':item.get('html', ''), 'truncated':bool(item.get('truncated'))})
                elif item.get('event') == 'shortcut': self.on_shortcut(item.get('action'))
                elif item.get('event') == 'exit' and self.process and self.process.poll() not in (None, 0) and not self._error_reported:
                    code = self.process.poll()
                    self.on_error(f'交互浏览器异常退出（退出码 {code}），请切换源码或重试。')
        except queue.Empty: pass
        if not self._closed and self.parent.winfo_exists(): self._job = self.parent.after(50, self._poll)

    def hide(self): self._hidden = True; self._send({'op':'hide'})
    def resize(self): self._send({'op':'resize'})
    def set_zoom(self, percent):
        value = float(percent)
        if value <= 2.5: value *= 100
        self._zoom = max(50, min(200, int(value))); self._send({'op':'zoom','value':self._zoom})
    def back(self): self._send({'op':'back'})
    def forward(self): self._send({'op':'forward'})
    def refresh(self): self._send({'op':'refresh'})
    def focus(self): self._focus_requested = True; self._send({'op':'focus'})
    def set_shortcuts(self, mapping): self._shortcuts = dict(mapping); self._send({'op':'shortcuts','mapping':self._shortcuts})

    def evaluate_for_test(self, javascript, callback):
        if not self.testing: raise RuntimeError('测试探针未启用')
        self._serial += 1; self._callbacks[self._serial] = callback
        self._send({'op':'eval', 'id':self._serial, 'js':javascript})

    def request_source(self, callback, *, timeout_ms=5000):
        """Return the current page's serialized DOM asynchronously on Tk thread.

        This is a DOM serialization, not the original bytes fetched from disk.
        The callback receives ``{'html': str, 'truncated': bool}``, or an
        ``{'error': str}`` on shutdown, missing browser or timeout.
        """
        if self._closed or self.process is None or self.process.poll() is not None:
            callback({'error':'交互页面尚未就绪或已关闭'})
            return
        self._serial += 1
        key = self._serial
        def expired():
            pending = self._source_callbacks.pop(key, None)
            if pending: pending[0]({'error':'读取页面源码超时'})
        job = self.parent.after(max(1, int(timeout_ms)), expired)
        self._source_callbacks[key] = (callback, job)
        self._send({'op':'source','id':key})

    def close(self):
        if self._closed: return
        self._closed = True
        # Do not defer this to a daemon thread: GUI shutdown may terminate the
        # interpreter before that thread gets a chance to reap the browser.
        with self._worker_job_lock:
            if self._worker_job is not None:
                self._worker_job.close()
                self._worker_job = None
        pending_sources = tuple(self._source_callbacks.values())
        self._source_callbacks.clear()
        for callback, job in pending_sources:
            try: self.parent.after_cancel(job)
            except Exception: pass
            try: callback({'error':'交互页面已关闭'})
            except Exception: pass
        if self._job:
            try: self.parent.after_cancel(self._job)
            except Exception: pass
            self._job = None
        child = self.process
        if child is None: return
        self._send({'op':'quit'})
        self._reap(child)

    def _reap(self, child):
        if child.stdin:
            try: child.stdin.close()
            except OSError: pass
        def reap():
            try: child.wait(timeout=2)
            except subprocess.TimeoutExpired:
                if os.name == 'nt':
                    try: subprocess.run(['taskkill','/PID',str(child.pid),'/T','/F'], stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL, timeout=5, creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                    except (OSError, subprocess.TimeoutExpired): pass
                if child.poll() is None: child.kill()
                child.wait()
        threading.Thread(target=reap, name='interactive-html-close', daemon=True).start()


def _worker(parent_hwnd, document, allow_network, testing):
    import ctypes
    import http.server
    import mimetypes
    import secrets
    from urllib.parse import unquote, urlsplit
    from PySide6.QtCore import QObject, QTimer, QUrl, Signal, Qt
    from PySide6.QtGui import QWindow
    from PySide6.QtWidgets import QApplication
    from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineUrlRequestInterceptor, QWebEngineScript
    from PySide6.QtWebEngineWidgets import QWebEngineView

    if os.name != 'nt': raise RuntimeError('交互 HTML 预览需要 Windows')
    source = Path(document).absolute()
    if not source.is_file(): raise RuntimeError('HTML 文件不存在')
    # Reject symlink/junction directory chains, including root itself.
    for component in (source, *source.parents):
        if component.is_symlink() or (hasattr(component, 'isjunction') and component.isjunction()):
            raise RuntimeError('HTML 路径包含链接或重解析点')
    folder = source.parent.resolve(strict=True)
    root, allowed_parent_resources = _parent_resource_policy(source)
    token = secrets.token_urlsafe(24)
    event_token = secrets.token_urlsafe(32)
    active_keys = {}
    user32 = ctypes.windll.user32
    user32.IsWindow.argtypes = [ctypes.c_void_p]
    user32.SetParent.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    user32.SetParent.restype = ctypes.c_void_p
    user32.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
    user32.GetClientRect.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    if not user32.IsWindow(parent_hwnd): raise RuntimeError('预览容器已关闭')

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args): pass
        def do_GET(self):
            from pathlib import PurePosixPath
            parsed = urlsplit(self.path)
            parts = PurePosixPath(unquote(parsed.path)).parts
            if len(parts) < 3 or parts[1] != token or any(x in ('.', '..') for x in parts):
                self.send_error(404); return
            try:
                relative = parts[2:]
                if any('\\' in item or '\x00' in item or ':' in item for item in relative): raise ValueError()
                candidate = root.joinpath(*relative)
                for item in (candidate, *candidate.parents):
                    if item == root: break
                    if item.is_symlink() or (hasattr(item, 'isjunction') and item.isjunction()): raise ValueError()
                path = candidate.resolve(strict=True)
                if not path.is_relative_to(root) or not path.is_file(): raise ValueError()
                if not path.is_relative_to(folder) and path not in allowed_parent_resources: raise ValueError()
                with _open_verified_resource(path) as stream:
                    size = os.fstat(stream.fileno()).st_size
                    if size > MAX_LOCAL_RESOURCE_BYTES: raise ValueError()
                    mime = {'.js': 'text/javascript', '.mjs': 'text/javascript',
                            '.wasm': 'application/wasm', '.css': 'text/css',
                            '.json': 'application/json'}.get(path.suffix.lower())
                    if not mime: mime = mimetypes.guess_type(path.name)[0] or 'application/octet-stream'
                    if mime == 'text/html':
                        # Infer UTF only from a small sample, then rewind.
                        sample = stream.read(min(size, 4096)); stream.seek(0)
                        if sample.startswith((b'\xff\xfe', b'\xfe\xff')): mime += '; charset=utf-16'
                        else:
                            try: sample.decode('utf-8-sig', errors='strict'); mime += '; charset=utf-8'
                            except UnicodeDecodeError: pass
                    self.send_response(200)
                    if not allow_network:
                        self.send_header('Cross-Origin-Opener-Policy', 'same-origin')
                        self.send_header('Cross-Origin-Embedder-Policy', 'require-corp')
                    self.send_header('Content-Type', mime)
                    self.send_header('X-Content-Type-Options', 'nosniff')
                    self.send_header('Cache-Control', 'no-store')
                    self.send_header('Content-Length', str(size))
                    self.end_headers()
                    remaining = size
                    while remaining:
                        chunk = stream.read(min(remaining, 256 * 1024))
                        if not chunk: break
                        self.wfile.write(chunk); remaining -= len(chunk)
            except (OSError, ValueError): self.send_error(404)
    class Server(http.server.ThreadingHTTPServer):
        daemon_threads = True
    server = Server(('127.0.0.1', 0), Handler)
    threading.Thread(target=server.serve_forever, name='html-local-server', daemon=True).start()
    port = server.server_port
    class Interceptor(QWebEngineUrlRequestInterceptor):
        def interceptRequest(self, info):
            url = info.requestUrl(); scheme = url.scheme().lower()
            local = scheme == 'http' and url.host() == '127.0.0.1' and url.port() == port and url.path().startswith('/' + token + '/')
            permitted = local or scheme in ('data','blob','about') or (allow_network and scheme in ('http','https'))
            if not permitted: info.block(True)
    class Page(QWebEnginePage):
        def javaScriptConsoleMessage(self, level, message, line, source):
            if message.startswith(event_token):
                action = message[len(event_token):]
                if action in ('html','switch_pane','toggle_mode','settings','zoom_in','zoom_out','zoom_reset','return','return_backspace','area_switch','area_switch_reverse','close_tab','next_tab','browser_network','browser_back','browser_forward','browser_refresh'):
                    emit({'event':'shortcut','action':action})
        def acceptNavigationRequest(self, url, kind, is_main):
            scheme = url.scheme().lower()
            local = scheme == 'http' and url.host() == '127.0.0.1' and url.port() == port and url.path().startswith('/' + token + '/')
            return local or (allow_network and scheme in ('http','https')) or scheme == 'about'
        def createWindow(self, typ): return None
        def javaScriptAlert(self, securityOrigin, message): pass
        def javaScriptConfirm(self, securityOrigin, message): return False
        def javaScriptPrompt(self, securityOrigin, message, defaultValue): return False, ''
    app = QApplication([])
    app.setQuitOnLastWindowClosed(True)
    profile = QWebEngineProfile(app)  # off-the-record; no persistent Chromium profile
    interceptor = Interceptor(profile); profile.setUrlRequestInterceptor(interceptor)
    profile.downloadRequested.connect(lambda item: item.cancel())
    view = QWebEngineView(); view.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
    page = Page(profile, view); view.setPage(page)
    page.featurePermissionRequested.connect(lambda origin, feature: page.setFeaturePermission(origin, feature, QWebEnginePage.PermissionPolicy.PermissionDeniedByUser))
    from PySide6.QtWebEngineCore import QWebEngineFileSystemAccessRequest as Access
    from PySide6.QtWidgets import QMessageBox

    def request_access(request):
        origin = request.origin()
        if (origin.scheme() != 'http' or origin.host() != '127.0.0.1' or origin.port() != port
                or request.accessFlags() != Access.AccessFlag.Read):
            request.reject()
            return
        target = request.filePath().toLocalFile()
        if not target:
            request.reject()
            return
        prompt = QMessageBox(view)
        prompt.setWindowTitle('本地网页读取权限')
        prompt.setTextFormat(Qt.TextFormat.PlainText)
        network = '联网已开启，页面可能上传数据。' if allow_network else '当前为离线预览。'
        prompt.setText(f'允许 {source.name} 只读访问以下位置及其内容？\n{target}\n{network}仅允许可信页面。')
        prompt.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        prompt.setDefaultButton(QMessageBox.StandardButton.No)
        if prompt.exec() == QMessageBox.StandardButton.Yes:
            request.accept()
        else:
            request.reject()

    page.fileSystemAccessRequested.connect(request_access)
    hwnd = int(view.winId())
    foreign_parent = QWindow.fromWinId(parent_hwnd)
    if foreign_parent is None: raise RuntimeError('无法创建预览窗口容器')
    # Qt can restore its own top-level flags in QWidget.show(). Re-attach the
    # actual native window after every show, not only after construction.
    get_long = user32.GetWindowLongPtrW if hasattr(user32, 'GetWindowLongPtrW') else user32.GetWindowLongW
    set_long = user32.SetWindowLongPtrW if hasattr(user32, 'SetWindowLongPtrW') else user32.SetWindowLongW
    get_long.argtypes = [ctypes.c_void_p, ctypes.c_int]; get_long.restype = ctypes.c_ssize_t
    set_long.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]; set_long.restype = ctypes.c_ssize_t
    user32.GetParent.argtypes = [ctypes.c_void_p]; user32.GetParent.restype = ctypes.c_void_p
    def show_embedded():
        nonlocal hwnd, last_size
        last_size = None
        if not user32.IsWindow(parent_hwnd): raise RuntimeError('预览容器已关闭')
        # Qt may transiently recreate a top-level window during show(). Keep it
        # both off-screen and transparent, and use WA_ShowWithoutActivating,
        # until Win32 confirms it is a child of the preview frame.
        view.move(-32000, -32000)
        view.setWindowOpacity(0.0)
        view.show()
        hwnd = int(view.winId())
        view.windowHandle().setParent(foreign_parent)
        style = get_long(hwnd, -16)
        # Strip the top-level caption/frame/system buttons as well as WS_POPUP;
        # otherwise Windows keeps a minimum decorated-window width and a border.
        set_long(hwnd, -16, (style & ~0x80CF0000) | 0x40000000)
        user32.SetParent(hwnd, parent_hwnd)
        if user32.GetParent(hwnd) != parent_hwnd:
            view.hide()
            raise RuntimeError('无法将浏览器嵌入预览区域')
        user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x0037)  # frame-changed, no size/move/z/activate
        view.setWindowOpacity(1.0)
        resize()
        emit({'event':'embedded', 'hwnd': hwnd})
    class RECT(ctypes.Structure): _fields_ = [('left',ctypes.c_long),('top',ctypes.c_long),('right',ctypes.c_long),('bottom',ctypes.c_long)]
    last_size = None
    def resize():
        nonlocal last_size
        if not user32.IsWindow(parent_hwnd): app.quit(); return
        rect = RECT()
        if user32.GetClientRect(parent_hwnd, ctypes.byref(rect)):
            size = (hwnd, max(1, rect.right), max(1, rect.bottom))
            if size != last_size and user32.SetWindowPos(hwnd, None, 0, 0, size[1], size[2], 0x0014):
                last_size = size
    timer = QTimer(); timer.timeout.connect(resize); timer.start(100); resize()
    def emit(data):
        print(json.dumps(data, ensure_ascii=False), flush=True)
    def install_keys():
        # The key listener is installed before page scripts; only trusted user
        # events can enter this private console channel. Editable fields retain
        # Tab/Backspace/Escape for normal in-page editing.
        mapping = {str(k): str(v) for k,v in active_keys.items() if k in
                   ('html','switch_pane','toggle_mode','settings','zoom_in','zoom_out','zoom_reset','return','return_backspace','area_switch','area_switch_reverse','close_tab','next_tab','browser_network','browser_back','browser_forward','browser_refresh')}
        script = """(() => {
          if (window.__privateBrainKeys) document.removeEventListener('keydown', window.__privateBrainKeys, true);
          if (window.__privateBrainWheel) document.removeEventListener('wheel', window.__privateBrainWheel, true);
          const mappings = MAPPING, output = console.log.bind(console), secret = SECRET;
          window.__privateBrainKeys = function(e) {
            if (!e.isTrusted) return;
            const el = e.target, tag = (el && el.tagName || '').toLowerCase();
            const edit = tag === 'input' || tag === 'textarea' || tag === 'select' || !!(el && el.isContentEditable);
            if (edit && ['Backspace','Tab','Escape'].includes(e.key)) return;
            let key = e.key === 'Escape' ? 'Esc' : e.key === 'ArrowLeft' ? 'Left' : e.key === 'ArrowRight' ? 'Right' : e.key === '+' || e.key === '=' ? 'Plus' : e.key === '-' ? 'Minus' : e.key;
            if (key.length === 1) key = key.toUpperCase();
            let parts = []; if (e.ctrlKey) parts.push('Ctrl'); if (e.altKey) parts.push('Alt');
            if (e.shiftKey && key !== 'Plus') parts.push('Shift'); parts.push(key);
            const pressed = parts.join('+');
            for (const [action, binding] of Object.entries(mappings)) {
              if (binding === pressed) {
                e.preventDefault(); e.stopImmediatePropagation(); output(secret + action); break;
              }
            }
          }; document.addEventListener('keydown', window.__privateBrainKeys, true);
          window.__privateBrainWheel = function(e) {
            if (!e.isTrusted || !e.ctrlKey || !e.deltaY) return;
            e.preventDefault(); e.stopImmediatePropagation(); output(secret + (e.deltaY < 0 ? 'zoom_in' : 'zoom_out'));
          }; document.addEventListener('wheel', window.__privateBrainWheel, {capture:true, passive:false});
        })();""".replace('MAPPING',json.dumps(mapping, ensure_ascii=False)).replace('SECRET',json.dumps(event_token))
        page.scripts().clear()
        item = QWebEngineScript(); item.setName('private-brain-shortcuts'); item.setSourceCode(script)
        item.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
        item.setWorldId(QWebEngineScript.ScriptWorldId.ApplicationWorld); item.setRunsOnSubFrames(True)
        page.scripts().insert(item)
        page.runJavaScript(script, int(QWebEngineScript.ScriptWorldId.ApplicationWorld.value))
    page.loadFinished.connect(lambda ok: emit({'event':'ready','hwnd':hwnd} if ok else {'event':'error','message':'页面加载失败'}))
    class Bridge(QObject):
        command = Signal(object)
    bridge = Bridge()
    def command(obj):
        op = obj.get('op')
        if op == 'quit': app.quit()
        elif op == 'hide': view.hide()
        elif op == 'show':
            try: show_embedded()
            except Exception as exc:
                view.hide()
                emit({'event':'error', 'message':f'无法显示交互预览：{exc}'})
        elif op == 'resize': resize()
        elif op == 'focus': view.setFocus()
        elif op == 'zoom': view.setZoomFactor(max(.5, min(2., float(obj.get('value',100))/100)))
        elif op == 'back': page.triggerAction(QWebEnginePage.WebAction.Back)
        elif op == 'forward': page.triggerAction(QWebEnginePage.WebAction.Forward)
        elif op == 'refresh': page.triggerAction(QWebEnginePage.WebAction.Reload)
        elif op == 'shortcuts':
            active_keys.clear(); active_keys.update(obj.get('mapping') or {}); install_keys()
        elif op == 'source':
            key = obj.get('id')
            def source_ready(value):
                text = str(value or '')
                emit({'event':'source','id':key,'html':text[:MAX_SOURCE_CHARS],
                      'truncated':len(text) > MAX_SOURCE_CHARS})
            page.toHtml(source_ready)
        elif op == 'eval' and testing:
            key = obj.get('id'); page.runJavaScript(str(obj.get('js','')), lambda value: emit({'event':'eval','id':key,'value':value}))
    bridge.command.connect(command)
    def read_commands():
        for line in sys.stdin:
            try: bridge.command.emit(json.loads(line))
            except (ValueError, TypeError): pass
        bridge.command.emit({'op':'quit'})
    threading.Thread(target=read_commands, daemon=True).start()
    from urllib.parse import quote
    source_url = '/'.join(quote(part) for part in source.relative_to(root).parts)
    page.load(QUrl(f'http://127.0.0.1:{port}/{token}/{source_url}'))
    show_embedded()
    try: app.exec()
    finally:
        view.close(); server.shutdown(); server.server_close()

if __name__ == '__main__':
    try:
        if len(sys.argv) != 6 or sys.argv[1] != '--worker': raise ValueError('unsupported mode')
        if sys.stdin.readline() != 'START\n': raise ValueError('预览进程启动握手失败')
        _worker(int(sys.argv[2]), sys.argv[3], sys.argv[4] == '1', sys.argv[5] == '1')
    except Exception as exc:
        print(json.dumps({'event':'error','message':str(exc)}, ensure_ascii=False), flush=True)
        raise SystemExit(1)
