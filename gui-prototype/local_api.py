"""Opt-in, authenticated loopback control for one GUI instance."""
import base64
import ctypes
import hmac
import io
import json
import os
import queue
import threading
import time
from collections import deque
from ctypes import wintypes
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

PW_RENDERFULLCONTENT = 2
_GA_ROOT = 2
_SCREENSHOT_WAIT = 20
_DEFAULT_WAIT = 5
_STEP_DIRECTIONS = ('up', 'down', 'left', 'right')
_VIEW_VALUES = ('list', 'shelf')


def wait_seconds(action):
    return _SCREENSHOT_WAIT if action == 'screenshot' else _DEFAULT_WAIT


def _ctype(fn, argtypes, restype):
    try:
        fn.argtypes = argtypes
        fn.restype = restype
    except (AttributeError, TypeError):
        pass
    return fn


def shelf_snapshot(pane):
    """Read floating-shelf state without sending keys or changing focus."""
    shelf = getattr(pane, 'shelf', None)
    if shelf is None:
        return None
    item = pane.selected() if hasattr(pane, 'selected') else None
    layout = getattr(shelf, 'layout', None)
    layout_info = None
    visible = None
    if layout is not None:
        layout_info = {name: getattr(layout, name) for name in
                       ('width', 'height', 'count', 'density', 'groups', 'per', 'rows', 'visible')
                       if hasattr(layout, name)}
        index = int(getattr(shelf, 'target', 0) or 0)
        offset = int(float(getattr(shelf, 'offset', 0) or 0) + 1e-9)
        per = int(getattr(layout, 'per', 0) or 0) or 1
        rel = index - offset
        visible = {'row': 0 if rel < 0 else rel // per, 'col': rel if rel < 0 else rel % per,
                   'offset': getattr(shelf, 'offset', None)}
        try:
            from shelf_layout import pose_int
            pose = pose_int(index, offset, layout)
            visible.update({'row': pose.row, 'col': pose.col, 'group': pose.group, 'x': pose.x, 'y': pose.y})
        except Exception:
            pass
    return {
        'enabled': bool(getattr(shelf, 'enabled', False)),
        'current': item.name if item is not None else None,
        'index': getattr(shelf, 'target', None),
        'count': len(getattr(shelf, 'rows', ()) or ()),
        'layout': layout_info,
        'offset': getattr(shelf, 'offset', None),
        'position': getattr(shelf, 'position', None),
        'visible': visible,
        'animating': getattr(shelf, 'job', None) is not None,
    }


def app_window_hwnd(root):
    """Return this process's own top-level HWND. Never searches other windows."""
    if os.name != 'nt':
        raise ValueError('screenshot requires Windows')
    try:
        hwnd = int(root.winfo_id())
    except Exception as exc:
        raise ValueError('application window handle unavailable') from exc
    if not hwnd:
        raise ValueError('application window handle unavailable')
    user32 = ctypes.windll.user32
    _ctype(user32.GetParent, [wintypes.HWND], wintypes.HWND)
    _ctype(user32.GetAncestor, [wintypes.HWND, wintypes.UINT], wintypes.HWND)
    _ctype(user32.IsWindow, [wintypes.HWND], wintypes.BOOL)
    _ctype(user32.GetWindowThreadProcessId, [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)], wintypes.DWORD)
    parent = user32.GetParent(hwnd)
    top = user32.GetAncestor(hwnd, _GA_ROOT) or parent or hwnd
    if not top or not user32.IsWindow(top):
        raise ValueError('application window is not available')
    process_id = wintypes.DWORD()
    user32.GetWindowThreadProcessId(top, ctypes.byref(process_id))
    if process_id.value != os.getpid():
        raise ValueError('window does not belong to this application instance')
    return int(top)


def capture_window_png(root):
    """Capture only this app HWND with PrintWindow PW_RENDERFULLCONTENT.

    Does not activate the window, change focus, or read the desktop.
    """
    if os.name != 'nt':
        raise ValueError('screenshot requires Windows')
    try:
        from PIL import Image
    except ImportError as exc:
        raise ValueError('Pillow is required for screenshot') from exc

    hwnd = app_window_hwnd(root)
    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32
    _ctype(user32.GetWindowRect, [wintypes.HWND, ctypes.POINTER(wintypes.RECT)], wintypes.BOOL)
    _ctype(user32.GetWindowDC, [wintypes.HWND], wintypes.HDC)
    _ctype(user32.ReleaseDC, [wintypes.HWND, wintypes.HDC], ctypes.c_int)
    _ctype(user32.PrintWindow, [wintypes.HWND, wintypes.HDC, wintypes.UINT], wintypes.BOOL)
    _ctype(gdi32.CreateCompatibleDC, [wintypes.HDC], wintypes.HDC)
    _ctype(gdi32.CreateCompatibleBitmap, [wintypes.HDC, ctypes.c_int, ctypes.c_int], wintypes.HBITMAP)
    _ctype(gdi32.SelectObject, [wintypes.HDC, wintypes.HGDIOBJ], wintypes.HGDIOBJ)
    _ctype(gdi32.GetDIBits, [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT,
                             ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT], ctypes.c_int)
    _ctype(gdi32.DeleteObject, [wintypes.HGDIOBJ], wintypes.BOOL)
    _ctype(gdi32.DeleteDC, [wintypes.HDC], wintypes.BOOL)

    rect = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        raise ValueError('GetWindowRect failed')
    width = int(rect.right - rect.left)
    height = int(rect.bottom - rect.top)
    if width < 1 or height < 1:
        raise ValueError('application window has empty bounds')

    hwnd_dc = user32.GetWindowDC(hwnd)
    if not hwnd_dc:
        raise ValueError('GetWindowDC failed')
    mem_dc = bitmap = previous = None
    try:
        mem_dc = gdi32.CreateCompatibleDC(hwnd_dc)
        bitmap = gdi32.CreateCompatibleBitmap(hwnd_dc, width, height)
        if not mem_dc or not bitmap:
            raise ValueError('failed to allocate capture buffers')
        previous = gdi32.SelectObject(mem_dc, bitmap)
        if not user32.PrintWindow(hwnd, mem_dc, PW_RENDERFULLCONTENT):
            raise ValueError('PrintWindow PW_RENDERFULLCONTENT failed')

        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [
                ('biSize', wintypes.DWORD),
                ('biWidth', wintypes.LONG),
                ('biHeight', wintypes.LONG),
                ('biPlanes', wintypes.WORD),
                ('biBitCount', wintypes.WORD),
                ('biCompression', wintypes.DWORD),
                ('biSizeImage', wintypes.DWORD),
                ('biXPelsPerMeter', wintypes.LONG),
                ('biYPelsPerMeter', wintypes.LONG),
                ('biClrUsed', wintypes.DWORD),
                ('biClrImportant', wintypes.DWORD),
            ]

        header = BITMAPINFOHEADER()
        header.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        header.biWidth = width
        header.biHeight = -height
        header.biPlanes = 1
        header.biBitCount = 32
        header.biCompression = 0
        pixels = ctypes.create_string_buffer(width * height * 4)
        copied = gdi32.GetDIBits(mem_dc, bitmap, 0, height, pixels, ctypes.byref(header), 0)
        if copied != height:
            raise ValueError('GetDIBits failed')
        image = Image.frombuffer('RGB', (width, height), pixels, 'raw', 'BGRX', 0, 1)
        output = io.BytesIO()
        image.save(output, format='PNG')
        png = output.getvalue()
        if not png.startswith(b'\x89PNG\r\n\x1a\n'):
            raise ValueError('PNG encoding failed')
        return png, width, height
    finally:
        if previous and mem_dc:
            gdi32.SelectObject(mem_dc, previous)
        if bitmap:
            gdi32.DeleteObject(bitmap)
        if mem_dc:
            gdi32.DeleteDC(mem_dc)
        user32.ReleaseDC(hwnd, hwnd_dc)


def step_pane(pane, direction):
    """Move one item by calling pane/shelf methods. Never synthesizes OS keys."""
    if direction not in _STEP_DIRECTIONS:
        raise ValueError('value must be up, down, left or right')
    if getattr(pane, 'nav_pending', False) or getattr(pane, 'search_pending', False):
        raise ValueError('directory must be ready')
    shelf = getattr(pane, 'shelf', None)
    if shelf is not None and getattr(shelf, 'enabled', False):
        rows = getattr(shelf, 'rows', ())
        if not rows:
            raise ValueError('no items')
        last = len(rows) - 1
        if direction == 'up':
            target = shelf._vertical_target(-1)
        elif direction == 'down':
            target = shelf._vertical_target(1)
        else:
            delta = -1 if direction == 'left' else 1
            target = max(0, min(last, int(shelf.target) + delta))
        shelf.choose(target)
        item = pane.selected() if hasattr(pane, 'selected') else None
        return {'view': 'shelf', 'direction': direction, 'index': shelf.target,
                'selected': item.name if item is not None else None}
    box = pane.list
    if direction in ('up', 'down'):
        size = box.size()
        if not size:
            raise ValueError('no items')
        rows = box.curselection()
        active = box.index('active')
        current = active if active in rows else (rows[0] if rows else None)
        if current is not None:
            row = max(0, min(size - 1, current + (1 if direction == 'down' else -1)))
        else:
            row = 1 if size > 1 else 0
        box.selection_clear(0, 'end')
        box.selection_set(row)
        box.activate(row)
        box.selection_anchor(row)
        box.see(row)
        pane.selection_changed()
        item = pane.selected() if hasattr(pane, 'selected') else None
        return {'view': 'list', 'direction': direction, 'row': row,
                'selected': item.name if item is not None else None}
    if direction == 'left':
        pane.up()
        return {'view': 'list', 'direction': direction, 'accepted': True}
    if box.curselection() == (0,):
        pane.up()
        return {'view': 'list', 'direction': direction, 'accepted': True}
    item = pane.selected() if hasattr(pane, 'selected') else None
    if item is not None and getattr(item, 'is_dir', False):
        pane.navigate(item.path)
        return {'view': 'list', 'direction': direction, 'accepted': True, 'entered': item.name}
    return {'view': 'list', 'direction': direction, 'accepted': True, 'entered': None}


class LocalAPI:
    def __init__(self, app, port, token):
        if not 1024 <= int(port) <= 65535 or len(token) < 32 or not token.isascii() or any(c.isspace() or not c.isprintable() for c in token):
            raise ValueError('本机 API 需要 1024–65535 端口和至少 32 字符的随机令牌')
        self.app, self.token = app, token
        self.pending = queue.Queue(maxsize=32)
        self.events = deque(maxlen=200)
        self.html_snapshot = None
        self.html_snapshot_generation = None
        self.stopped = False
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass  # Never log paths, document content, or credentials.

            def do_POST(self):
                if self.path != '/v1/call' or self.headers.get('Origin') is not None:
                    return self.respond(403, {'error': 'forbidden'})
                expected_host = f'127.0.0.1:{port}'
                if self.headers.get('Host') != expected_host:
                    return self.respond(403, {'error': 'forbidden'})
                auth = self.headers.get('Authorization', '')
                if not auth.isascii() or not hmac.compare_digest(auth, 'Bearer ' + owner.token):
                    return self.respond(401, {'error': 'unauthorized'})
                if self.headers.get_content_type() != 'application/json':
                    return self.respond(415, {'error': 'application/json required'})
                try:
                    length = int(self.headers.get('Content-Length', '0'))
                    if not 0 < length <= 8192:
                        raise ValueError('invalid size')
                    data = json.loads(self.rfile.read(length))
                    if not isinstance(data, dict):
                        raise ValueError('object required')
                    reply = queue.Queue(maxsize=1)
                    wait = wait_seconds(data.get('action'))
                    deadline = time.monotonic() + wait
                    owner.pending.put_nowait((data, reply, deadline))
                    status, result = reply.get(timeout=wait)
                    return self.respond(status, result)
                except queue.Full:
                    return self.respond(503, {'error': 'busy'})
                except queue.Empty:
                    return self.respond(504, {'error': 'GUI busy; command was not started if still queued'})
                except (ValueError, UnicodeError, json.JSONDecodeError):
                    return self.respond(400, {'error': 'invalid request'})

            def respond(self, code, value):
                payload = json.dumps(value, ensure_ascii=False).encode('utf-8')
                self.send_response(code)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.send_header('Content-Length', str(len(payload)))
                self.send_header('Cache-Control', 'no-store')
                self.end_headers()
                try:
                    self.wfile.write(payload)
                except (BrokenPipeError, ConnectionResetError):
                    pass

        class Server(HTTPServer):
            def get_request(self):
                conn, address = super().get_request()
                conn.settimeout(30)
                return conn, address

        self.server = Server(('127.0.0.1', int(port)), Handler)
        self.worker = threading.Thread(target=self.server.serve_forever, daemon=True, name='local-api')
        self.worker.start()
        self.job = app.root.after(40, self.poll)

    def poll(self):
        if self.stopped:
            return
        for _ in range(8):
            try:
                data, reply, deadline = self.pending.get_nowait()
            except queue.Empty:
                break
            if time.monotonic() >= deadline:
                continue
            action = data.get('action')
            try:
                result = self.dispatch(data)
                status, body = 200, {'ok': True, 'result': result}
            except (ValueError, IndexError, KeyError) as exc:
                status, body = 400, {'ok': False, 'error': str(exc)}
            except Exception:
                status, body = 500, {'ok': False, 'error': 'GUI operation failed'}
            known = {'status', 'list', 'navigate', 'activate_tab', 'new_tab', 'mode', 'select', 'preview', 'preview_text', 'html_request', 'html_result', 'request_operation', 'logs', 'view', 'step', 'shelf', 'screenshot'}
            self.events.append({'time': int(time.time()), 'action': action if isinstance(action, str) and action in known else 'unknown', 'status': status})
            reply.put_nowait((status, body))
        self.job = self.app.root.after(40, self.poll)

    def record_gui(self, category, outcome, diagnostic=None):
        """Record only fixed diagnostic codes, never paths or content."""
        if category in ('navigation', 'preview', 'plugin', 'file_operation') and outcome in ('ok', 'error', 'backup'):
            event = {'time': int(time.time()), 'source': 'gui', 'event': category, 'outcome': outcome}
            if outcome == 'error':
                text = str(diagnostic or '').casefold()
                patterns = (('permission', ('权限', 'permission', 'access denied', '拒绝访问')),
                            ('not_found', ('不存在', 'not found', 'no such file', '找不到')),
                            ('timeout', ('超时', 'timeout', 'timed out')),
                            ('unsupported', ('不支持', 'unsupported')),
                            ('decode', ('解码', 'decode', 'encoding')))
                event['reason'] = next((name for name, words in patterns if any(word in text for word in words)), 'other')
            self.events.append(event)

    def dispatch(self, data):
        app = self.app
        action = data.get('action')
        if action == 'logs':
            return list(self.events)
        if action == 'status':
            def pane_state(p):
                item = p.selected()
                state = {'path': str(p.current_path) if p.current_path else None,
                        'loading': p.nav_pending, 'error': p.path_error,
                        'active_tab': p.tab_index,
                        'tabs': [{'path': str(s['path']), 'name': s.get('name')} for s in p.tab_states],
                        'selected': item.name if item else None, 'entries': len(p.entries)}
                snapshot = shelf_snapshot(p)
                if snapshot is not None:
                    state['shelf'] = snapshot
                return state
            preview = getattr(app, 'preview', None)
            html = getattr(preview, '_html_state', None)
            holder = getattr(preview, '_html_holder', None)
            loading = getattr(holder, '_html_loading', None) if holder else None
            html_status = None if not html else {'mode': html.get('mode'), 'error': html.get('error'),
                'ready': bool(loading and not loading.winfo_manager() and getattr(preview, '_html_host', None)),
                'network_enabled': bool(html.get('allow_network', False))}
            views = getattr(app, 'views', None)
            return {'mode': 'reading' if app.reading.winfo_manager() == 'pack' else ('single' if app.focus_mode else 'dual'),
                    'view': 'shelf' if getattr(views, 'floating', False) else 'list',
                    'active': 'left' if app.active is app.left else 'right',
                    'left': pane_state(app.left), 'right': pane_state(app.right),
                    'status': app.status.get(), 'operation_running': app.operation_running, 'html_preview': html_status}
        side = data.get('side', 'active')
        if side not in ('active', 'left', 'right'):
            raise ValueError('side must be active, left or right')
        pane = app.active if side == 'active' else getattr(app, side)
        def activate_pane():
            # In single mode set_active alone leaves the old pane packed.
            if app.focus_mode and app.active is not pane:
                app.switch_active_button()
            else:
                pane.activate()
        if action == 'list':
            if pane.nav_pending:
                raise ValueError('directory is loading')
            offset, limit = data.get('offset', 0), data.get('limit', 100)
            if type(offset) is not int or type(limit) is not int or offset < 0 or not 1 <= limit <= 200:
                raise ValueError('invalid pagination')
            indices = pane.visible_indices[offset:offset + limit]
            return {'total': len(pane.visible_indices), 'offset': offset,
                    'items': [{'name': pane.entries[i].name, 'directory': pane.entries[i].is_dir} for i in indices]}
        if action == 'navigate':
            value = data.get('path')
            if not isinstance(value, str) or not Path(value).is_absolute() or '\x00' in value:
                raise ValueError('absolute path required')
            activate_pane(); pane.navigate(value)
            return {'accepted': True}
        if action == 'activate_tab':
            index = data.get('index')
            if type(index) is not int or not 0 <= index < len(pane.tab_states):
                raise ValueError('invalid tab index')
            activate_pane(); pane.tab_bar.select(index)
            return {'accepted': True}
        if action == 'new_tab':
            activate_pane()
            pane.new_tab()
            return {'accepted': True}
        if action == 'mode':
            mode = data.get('value')
            if mode not in ('single', 'dual'):
                raise ValueError('mode must be single or dual')
            if app.reading.winfo_manager() == 'pack':
                app.show_panels()
            activate_pane()
            if app.focus_mode != (mode == 'single'):
                app.toggle_focus_mode()
            return {'mode': mode}
        if action == 'select':
            name = data.get('name')
            if not isinstance(name, str) or pane.nav_pending or pane.search_pending:
                raise ValueError('name required and directory must be ready')
            matches = [row for row, i in enumerate(pane.visible_indices, 1) if pane.entries[i].name == name]
            if len(matches) != 1:
                raise ValueError('entry not found or ambiguous')
            row = matches[0]
            activate_pane(); pane.list.selection_clear(0, 'end'); pane.list.selection_set(row)
            pane.list.activate(row); pane.list.see(row); pane.selection_changed()
            return {'selected': name}
        if action == 'preview':
            activate_pane()
            if not app.focus_mode:
                app.toggle_focus_mode()
            app.update_preview(pane)
            return {'accepted': True, 'note': 'preview loads asynchronously'}
        if action == 'preview_text':
            if not app.focus_mode:
                raise ValueError('preview is available in single mode')
            if getattr(app, '_tabular_view', None) is not None or getattr(app.preview, '_html_state', None):
                return {'text': None, 'note': 'interactive HTML/table preview is not a text surface'}
            text = app.preview.get('1.0', '1.0+8193c')
            return {'text': text[:8192], 'truncated': len(text) > 8192,
                    'note': 'current rendered text snapshot, possibly still loading'}
        if action == 'html_request':
            html = getattr(app.preview, '_html_state', None)
            host = getattr(app.preview, '_html_host', None)
            if not app.focus_mode or not html or html.get('mode') != 'page' or host is None:
                raise ValueError('interactive HTML preview is not ready')
            generation = app.preview_generation
            self.html_snapshot_generation = generation
            self.html_snapshot = {'ready': False}
            def source_received(record):
                if generation != app.preview_generation or getattr(app.preview, '_html_state', None) is not html:
                    self.html_snapshot = {'ready': True, 'error': 'preview changed'}
                elif 'error' in record:
                    self.html_snapshot = {'ready': True, 'error': record['error']}
                else:
                    content = record.get('html', '')
                    self.html_snapshot = {'ready': True, 'html': content[:2097152],
                                          'truncated': bool(record.get('truncated')) or len(content) > 2097152}
            host.request_source(source_received)
            return {'accepted': True, 'note': 'use html-result to read the asynchronous DOM snapshot'}
        if action == 'html_result':
            if self.html_snapshot_generation is not None and self.html_snapshot_generation != app.preview_generation:
                self.html_snapshot = None
                self.html_snapshot_generation = None
                return {'ready': True, 'error': 'preview changed'}
            snapshot = self.html_snapshot or {'ready': False, 'note': 'no DOM snapshot requested'}
            if 'html' not in snapshot:
                return snapshot
            offset, limit = data.get('offset', 0), data.get('limit', 65536)
            if type(offset) is not int or type(limit) is not int or offset < 0 or not 1 <= limit <= 65536:
                raise ValueError('invalid DOM pagination')
            content = snapshot['html']
            return {'ready': True, 'html': content[offset:offset + limit], 'offset': offset,
                    'total': len(content), 'truncated': snapshot['truncated'],
                    'has_more': offset + limit < len(content)}
        if action == 'request_operation':
            kind, item = data.get('kind'), pane.selected()
            if kind not in ('copy', 'move') or item is None:
                raise ValueError('select an entry and choose copy or move')
            # Execute later: the normal UI confirmation must stay responsive.
            path = item.path
            app.root.after_idle(lambda: app.start_operation(kind, pane, path))
            return {'accepted': True, 'note': 'confirmation required in GUI'}
        if action == 'view':
            value = data.get('value')
            if value not in _VIEW_VALUES:
                raise ValueError('value must be list or shelf')
            views = getattr(app, 'views', None)
            if views is None or not hasattr(views, 'select'):
                raise ValueError('view switch is unavailable')
            if app.reading.winfo_manager() == 'pack':
                app.show_panels()
            activate_pane()
            views.select(value == 'shelf')
            return {'view': value, 'floating': value == 'shelf'}
        if action == 'step':
            activate_pane()
            return step_pane(pane, data.get('value'))
        if action == 'shelf':
            snapshot = shelf_snapshot(pane)
            if snapshot is None:
                raise ValueError('floating shelf is unavailable')
            snapshot['side'] = 'left' if pane is app.left else 'right'
            snapshot['view'] = 'shelf' if getattr(getattr(app, 'views', None), 'floating', False) else 'list'
            return snapshot
        if action == 'screenshot':
            try:
                png, width, height = capture_window_png(app.root)
            except ValueError:
                raise
            except Exception as exc:
                raise ValueError(f'screenshot failed: {exc}') from exc
            return {'format': 'png', 'width': width, 'height': height, 'bytes': len(png),
                    'png_base64': base64.b64encode(png).decode('ascii')}
        raise ValueError('unknown action')

    def close(self):
        self.stopped = True
        try:
            self.app.root.after_cancel(self.job)
        except Exception:
            pass
        self.server.shutdown()
        self.server.server_close()


def start_from_environment(app):
    port, token = os.environ.get('YAZI_GUI_API_PORT'), os.environ.get('YAZI_GUI_API_TOKEN')
    if not port and not token:
        return None
    if not port or not token:
        raise ValueError('启用本机 API 需要同时设置 YAZI_GUI_API_PORT 和 YAZI_GUI_API_TOKEN')
    return LocalAPI(app, int(port), token)
