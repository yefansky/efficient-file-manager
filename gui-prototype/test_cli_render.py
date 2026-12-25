"""Headless checks for CLI view/step/shelf/screenshot. No Tk windows or input."""
import ast
import base64
import http.client
import io
import json
import os
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from local_api import LocalAPI, PW_RENDERFULLCONTENT, capture_window_png, shelf_snapshot, step_pane
from manager_cli import write_screenshot

HERE = Path(__file__).resolve().parent
TEMP_ROOT = os.environ.get('TEMP') or os.environ.get('TMP')
FORBIDDEN = ('SendInput', 'keybd_event', 'mouse_event', 'ImageGrab', 'GetDesktopWindow',
             'SetForegroundWindow', 'BitBlt', 'keybd_event')


def temp_dir():
    if not TEMP_ROOT:
        raise RuntimeError('TEMP is required for isolated tests')
    return tempfile.TemporaryDirectory(dir=TEMP_ROOT)


def tiny_png(width=2, height=2, fill=(20, 40, 60)):
    from PIL import Image
    image = Image.new('RGB', (width, height), fill)
    buffer = io.BytesIO()
    image.save(buffer, format='PNG')
    return buffer.getvalue()


class Root:
    def __init__(self):
        self.idle = []
    def after(self, _ms, _fn):
        return 'timer'
    def after_cancel(self, _id):
        pass
    def after_idle(self, fn):
        self.idle.append(fn)
    def winfo_id(self):
        return 1001


class FakeShelf:
    def __init__(self):
        self.enabled = True
        self.rows = range(6)
        self.target = 1
        self.position = 1
        self.offset = 0.0
        self.layout = SimpleNamespace(width=800, height=600, count=6, density=1.0,
                                      groups=1, per=7, rows=1, visible=7)
        self.job = 'anim'
        self.choose = Mock(side_effect=self._choose)
        self.key = Mock()
    def _choose(self, index, state=0):
        self.target = index
        self.job = None
    def _vertical_target(self, direction):
        return max(0, min(len(self.rows) - 1, self.target + direction * 7))


class CliRenderTests(unittest.TestCase):
    def setUp(self):
        sock = socket.socket(); sock.bind(('127.0.0.1', 0)); self.port = sock.getsockname()[1]; sock.close()
        self.token = 'b' * 40
        self.item = SimpleNamespace(name='封面.md', path=Path('C:/isolated/封面.md'), is_dir=False)
        self.folder = SimpleNamespace(name='资料', path=Path('C:/isolated/资料'), is_dir=True)
        self.shelf = FakeShelf()
        listing = SimpleNamespace(selection_clear=Mock(), selection_set=Mock(), activate=Mock(),
                                  see=Mock(), selection_anchor=Mock(),
                                  size=Mock(return_value=3), curselection=Mock(return_value=(1,)),
                                  index=Mock(return_value=1))
        self.pane = SimpleNamespace(current_path=Path('C:/isolated'), nav_pending=False, path_error=None,
            tab_index=0, tab_states=[{'path': Path('C:/isolated'), 'name': None}],
            entries=[self.item, self.folder], visible_indices=[0, 1], search_pending=False,
            selected=lambda: self.item, activate=Mock(), navigate=Mock(), new_tab=Mock(), up=Mock(),
            tab_bar=SimpleNamespace(select=Mock()), list=listing, selection_changed=Mock(),
            shelf=self.shelf)
        self.views = SimpleNamespace(floating=False, select=Mock(side_effect=self._select_view))
        self.app = SimpleNamespace(root=Root(), left=self.pane, right=self.pane, active=self.pane,
            reading=SimpleNamespace(winfo_manager=lambda: ''), focus_mode=False, views=self.views,
            status=SimpleNamespace(get=lambda: 'ready'), operation_running=False,
            start_operation=Mock(), toggle_focus_mode=Mock(), update_preview=Mock(),
            show_panels=Mock())
        self.api = LocalAPI(self.app, self.port, self.token)

    def tearDown(self):
        self.api.close()

    def _select_view(self, floating):
        self.views.floating = floating
        self.shelf.enabled = floating

    def request(self, payload, token=None, origin=None, poll=True, timeout=8):
        result = []
        def send():
            conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=timeout)
            headers = {'Content-Type': 'application/json',
                       'Authorization': 'Bearer ' + (token if token is not None else self.token)}
            if origin is not None:
                headers['Origin'] = origin
            conn.request('POST', '/v1/call', json.dumps(payload).encode('utf-8'), headers)
            response = conn.getresponse()
            result.append((response.status, json.loads(response.read())))
            conn.close()
        thread = threading.Thread(target=send); thread.start()
        deadline = time.monotonic() + timeout
        while thread.is_alive() and time.monotonic() < deadline:
            if poll:
                self.api.poll()
            time.sleep(.01)
        thread.join(3)
        self.assertFalse(thread.is_alive())
        return result[0]

    def test_sources_avoid_desktop_capture_and_synthesized_input(self):
        for name in ('local_api.py', 'manager_cli.py'):
            text = (HERE / name).read_text(encoding='utf-8')
            tree = ast.parse(text)
            called = {node.func.attr for node in ast.walk(tree)
                      if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)}
            for banned in FORBIDDEN:
                self.assertNotIn(banned, text)
                self.assertNotIn(banned, called)
        api = (HERE / 'local_api.py').read_text(encoding='utf-8')
        self.assertIn('PrintWindow', api)
        self.assertIn('PW_RENDERFULLCONTENT', api)
        self.assertEqual(PW_RENDERFULLCONTENT, 2)
        self.assertNotIn("open(", api.split('def capture_window_png', 1)[1].split('def step_pane', 1)[0])

    def test_cli_help_lists_new_commands_without_gui(self):
        import subprocess, sys
        result = subprocess.run([sys.executable, str(HERE / 'manager_cli.py'), '-h'],
                                capture_output=True, text=True, encoding='utf-8', timeout=8)
        self.assertEqual(result.returncode, 0, result.stderr)
        for word in ('view', 'step', 'shelf', 'screenshot'):
            self.assertIn(word, result.stdout)

    def test_token_and_loopback_still_required(self):
        self.assertEqual(self.request({'action': 'shelf'}, token='wrong', poll=False)[0], 401)
        self.assertEqual(self.request({'action': 'screenshot'}, origin='https://example.test', poll=False)[0], 403)
        self.assertEqual(self.api.server.server_address[0], '127.0.0.1')

    def test_view_step_and_shelf_status_use_object_methods(self):
        status, body = self.request({'action': 'view', 'value': 'shelf'})
        self.assertEqual(status, 200)
        self.views.select.assert_called_with(True)
        self.assertEqual(body['result']['view'], 'shelf')
        self.shelf.enabled = True
        status, body = self.request({'action': 'step', 'value': 'right'})
        self.assertEqual(status, 200)
        self.shelf.choose.assert_called()
        self.shelf.key.assert_not_called()
        self.assertEqual(self.shelf.target, 2)
        snap = self.request({'action': 'shelf'})[1]['result']
        for key in ('current', 'layout', 'visible', 'animating', 'index', 'offset'):
            self.assertIn(key, snap)
        self.assertEqual(snap['current'], '封面.md')
        self.assertEqual(snap['layout']['per'], 7)
        self.assertIn('row', snap['visible'])
        self.request({'action': 'view', 'value': 'list'})
        self.views.select.assert_called_with(False)

    def test_list_step_moves_selection_without_shelf_keys(self):
        self.shelf.enabled = False
        self.views.floating = False
        result = step_pane(self.pane, 'down')
        self.assertEqual(result['view'], 'list')
        self.pane.list.selection_set.assert_called()
        self.pane.selection_changed.assert_called()
        step_pane(self.pane, 'left')
        self.pane.up.assert_called()

    def test_shelf_snapshot_reports_animation_and_layout(self):
        snap = shelf_snapshot(self.pane)
        self.assertTrue(snap['animating'])
        self.assertEqual(snap['layout']['visible'], 7)
        self.shelf.job = None
        self.assertFalse(shelf_snapshot(self.pane)['animating'])

    def test_screenshot_returns_base64_and_server_does_not_write_files(self):
        png = tiny_png()
        with temp_dir() as tmp:
            before = set(Path(tmp).iterdir())
            with patch('local_api.capture_window_png', return_value=(png, 2, 2)) as capture:
                status, body = self.request({'action': 'screenshot'}, timeout=12)
            self.assertEqual(status, 200, body)
            capture.assert_called_once_with(self.app.root)
            encoded = body['result']['png_base64']
            self.assertEqual(base64.b64decode(encoded), png)
            self.assertEqual(body['result']['format'], 'png')
            self.assertEqual(set(Path(tmp).iterdir()), before)
            out = Path(tmp) / 'cli-shot.png'
            raw = json.dumps(body).encode('utf-8')
            self.assertEqual(write_screenshot(out, raw), 0)
            self.assertEqual(out.read_bytes(), png)
            self.assertEqual(write_screenshot(out, raw), 1)

    def test_screenshot_failure_is_explicit(self):
        with patch('local_api.capture_window_png', side_effect=ValueError('PrintWindow PW_RENDERFULLCONTENT failed')):
            status, body = self.request({'action': 'screenshot'})
        self.assertEqual(status, 400)
        self.assertIn('PrintWindow PW_RENDERFULLCONTENT failed', body['error'])

    def test_cli_accepts_large_screenshot_payload(self):
        png = b'\x89PNG\r\n\x1a\n' + b'x' * (2 * 1024 * 1024)
        body = {'ok': True, 'result': {'png_base64': base64.b64encode(png).decode('ascii'),
                                       'width': 8, 'height': 8}}
        with temp_dir() as tmp:
            out = Path(tmp) / 'large.png'
            self.assertEqual(write_screenshot(out, json.dumps(body).encode('utf-8')), 0)
            self.assertEqual(out.stat().st_size, len(png))
            self.assertGreater(len(json.dumps(body)), 2 * 1024 * 1024)

    def test_capture_requires_own_hwnd_and_printwindow_flag(self):
        if os.name != 'nt':
            self.skipTest('Windows only')
        printed = {}
        class User32:
            def GetParent(self, hwnd):
                return 2002
            def GetAncestor(self, hwnd, _flag):
                return 2002
            def IsWindow(self, hwnd):
                return True
            def GetWindowThreadProcessId(self, hwnd, pid_ref):
                target = getattr(pid_ref, '_obj', pid_ref)
                target.value = os.getpid()
                return 1
            def GetWindowRect(self, hwnd, rect_ref):
                rect = getattr(rect_ref, '_obj', rect_ref)
                rect.left, rect.top, rect.right, rect.bottom = 0, 0, 2, 2
                return True
            def GetWindowDC(self, hwnd):
                printed['hwnd'] = int(hwnd)
                return 11
            def PrintWindow(self, hwnd, _dc, flags):
                printed['flags'] = int(flags)
                printed['print_hwnd'] = int(hwnd)
                return True
            def ReleaseDC(self, *_):
                return 1
        class Gdi32:
            def CreateCompatibleDC(self, _dc):
                return 12
            def CreateCompatibleBitmap(self, _dc, w, h):
                return 13
            def SelectObject(self, _dc, obj):
                return 14
            def GetDIBits(self, _dc, _bmp, _start, height, buf, _info, _usage):
                return height
            def DeleteObject(self, *_):
                return True
            def DeleteDC(self, *_):
                return True
        fake = SimpleNamespace(user32=User32(), gdi32=Gdi32())
        with patch('local_api.ctypes.windll', fake):
            png, width, height = capture_window_png(self.app.root)
        self.assertEqual((width, height), (2, 2))
        self.assertEqual(printed['flags'], PW_RENDERFULLCONTENT)
        self.assertEqual(printed['print_hwnd'], 2002)
        self.assertTrue(png.startswith(b'\x89PNG\r\n\x1a\n'))

    def test_capture_rejects_foreign_window(self):
        if os.name != 'nt':
            self.skipTest('Windows only')
        class User32:
            def GetParent(self, hwnd):
                return 2002
            def GetAncestor(self, hwnd, _flag):
                return 2002
            def IsWindow(self, hwnd):
                return True
            def GetWindowThreadProcessId(self, hwnd, pid_ref):
                target = getattr(pid_ref, '_obj', pid_ref)
                target.value = os.getpid() + 1
                return 1
        fake = SimpleNamespace(user32=User32(), gdi32=SimpleNamespace())
        with patch('local_api.ctypes.windll', fake):
            with self.assertRaises(ValueError) as raised:
                capture_window_png(self.app.root)
        self.assertIn('does not belong', str(raised.exception))


if __name__ == '__main__':
    unittest.main()
