import http.client
import json
import socket
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from local_api import LocalAPI


class Root:
    def __init__(self): self.idle = []
    def after(self, _ms, _fn): return 'timer'
    def after_cancel(self, _id): pass
    def after_idle(self, fn): self.idle.append(fn)


class LocalAPITests(unittest.TestCase):
    def setUp(self):
        sock = socket.socket(); sock.bind(('127.0.0.1', 0)); self.port = sock.getsockname()[1]; sock.close()
        self.token = 'a' * 40
        self.item = SimpleNamespace(name='安全文件.txt', path=Path('C:/isolated/安全文件.txt'), is_dir=False)
        pane = SimpleNamespace(current_path=Path('C:/isolated'), nav_pending=False, path_error=None,
            tab_index=0, tab_states=[{'path': Path('C:/isolated'), 'name': None}],
            entries=[self.item], visible_indices=[0], search_pending=False,
            selected=lambda: self.item, activate=Mock(), navigate=Mock(), new_tab=Mock(),
            tab_bar=SimpleNamespace(select=Mock()), list=SimpleNamespace(selection_clear=Mock(), selection_set=Mock(), activate=Mock(), see=Mock()),
            selection_changed=Mock())
        self.app = SimpleNamespace(root=Root(), left=pane, right=pane, active=pane,
            reading=SimpleNamespace(winfo_manager=lambda: ''), focus_mode=False,
            status=SimpleNamespace(get=lambda: 'ready'), operation_running=False,
            start_operation=Mock(), toggle_focus_mode=Mock(), update_preview=Mock())
        self.api = LocalAPI(self.app, self.port, self.token)

    def tearDown(self): self.api.close()

    def request(self, payload, token=None, origin=None, poll=True):
        result = []
        def send():
            conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=6)
            headers = {'Content-Type': 'application/json', 'Authorization': 'Bearer ' + (token if token is not None else self.token)}
            if origin is not None: headers['Origin'] = origin
            conn.request('POST', '/v1/call', json.dumps(payload).encode('utf-8'), headers)
            response = conn.getresponse(); result.append((response.status, json.loads(response.read()))); conn.close()
        thread = threading.Thread(target=send); thread.start()
        deadline = time.monotonic() + 3
        while thread.is_alive() and time.monotonic() < deadline:
            if poll: self.api.poll()
            time.sleep(.01)
        thread.join(3)
        self.assertFalse(thread.is_alive())
        return result[0]

    def test_requires_token_and_rejects_browser_origin(self):
        self.assertEqual(self.request({'action': 'status'}, token='wrong', poll=False)[0], 401)
        self.assertEqual(self.request({'action': 'status'}, origin='https://example.test', poll=False)[0], 403)
        self.assertEqual(self.request({'action': 'status'})[1]['result']['left']['path'], 'C:\\isolated')

    def test_list_select_and_operation_uses_gui_confirmation(self):
        status, result = self.request({'action': 'list'})
        self.assertEqual(status, 200); self.assertEqual(result['result']['items'][0]['name'], '安全文件.txt')
        self.assertEqual(self.request({'action': 'select', 'name': '安全文件.txt'})[0], 200)
        status, result = self.request({'action': 'request_operation', 'kind': 'move'})
        self.assertEqual(status, 200); self.assertIn('confirmation', result['result']['note'])
        self.app.start_operation.assert_not_called()
        self.assertEqual(len(self.app.root.idle), 1)
        self.app.root.idle.pop()()
        self.app.start_operation.assert_called_once_with('move', self.app.left, self.item.path)

    def test_log_excludes_secrets_and_unknown_payload(self):
        self.request({'action': 'secret-user-text'})
        self.request({'action': 'navigate', 'path': 'C:\\secret-name'})
        status, result = self.request({'action': 'logs'})
        self.assertEqual(status, 200)
        rendered = json.dumps(result)
        self.assertNotIn(self.token, rendered); self.assertNotIn('secret-user-text', rendered); self.assertNotIn('secret-name', rendered)

    def test_html_dom_snapshot_is_read_only_bounded_and_invalidated(self):
        source = '<title>样例</title>' + 'x' * 70000
        host = SimpleNamespace(request_source=lambda callback: callback({'html': source, 'truncated': False}))
        self.app.focus_mode = True; self.app.preview_generation = 4
        self.app.preview = SimpleNamespace(_html_state={'mode': 'page'}, _html_host=host)
        self.assertEqual(self.request({'action': 'html_request'})[0], 200)
        first = self.request({'action': 'html_result', 'offset': 0, 'limit': 65536})[1]['result']
        second = self.request({'action': 'html_result', 'offset': 65536, 'limit': 65536})[1]['result']
        self.assertTrue(first['has_more']); self.assertEqual(first['html'] + second['html'], source)
        self.app.preview_generation = 5
        self.assertEqual(self.request({'action': 'html_result'})[1]['result']['error'], 'preview changed')


if __name__ == '__main__': unittest.main()
