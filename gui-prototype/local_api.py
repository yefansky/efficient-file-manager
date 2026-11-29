"""Opt-in, authenticated loopback control for one GUI instance."""
import hmac
import json
import os
import queue
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path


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
                    deadline = time.monotonic() + 5
                    owner.pending.put_nowait((data, reply, deadline))
                    status, result = reply.get(timeout=5)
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
                conn.settimeout(5)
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
            known = {'status', 'list', 'navigate', 'activate_tab', 'new_tab', 'mode', 'select', 'preview', 'preview_text', 'html_request', 'html_result', 'request_operation', 'logs'}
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
                return {'path': str(p.current_path) if p.current_path else None,
                        'loading': p.nav_pending, 'error': p.path_error,
                        'active_tab': p.tab_index,
                        'tabs': [{'path': str(s['path']), 'name': s.get('name')} for s in p.tab_states],
                        'selected': item.name if item else None, 'entries': len(p.entries)}
            preview = getattr(app, 'preview', None)
            html = getattr(preview, '_html_state', None)
            holder = getattr(preview, '_html_holder', None)
            loading = getattr(holder, '_html_loading', None) if holder else None
            html_status = None if not html else {'mode': html.get('mode'), 'error': html.get('error'),
                'ready': bool(loading and not loading.winfo_manager() and getattr(preview, '_html_host', None)),
                'network_enabled': bool(html.get('allow_network', False))}
            return {'mode': 'reading' if app.reading.winfo_manager() == 'pack' else ('single' if app.focus_mode else 'dual'),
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
