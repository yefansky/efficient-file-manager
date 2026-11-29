"""End-to-end API/CLI contract against a real isolated Tk application."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
import unittest
from unittest.mock import patch
from urllib.request import Request, urlopen

from app import App
from core import list_directory


class Service:
    def list_directory(self, path): return list_directory(path)
    def close(self): pass


class ApiGuiTest(unittest.TestCase):
    def test_gui_navigation_selection_and_mode(self):
        with tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT']) as tmp:
            base = Path(tmp); left = base / 'left'; right = base / 'right'; child = left / 'child'
            child.mkdir(parents=True); right.mkdir(); (child / 'hello.txt').write_text('hello', encoding='utf-8')
            (right / 'other.txt').write_text('right', encoding='utf-8')
            sock = socket.socket(); sock.bind(('127.0.0.1', 0)); port = sock.getsockname()[1]; sock.close()
            token = 'x' * 40
            with patch.dict(os.environ, {'YAZI_GUI_API_PORT': str(port), 'YAZI_GUI_API_TOKEN': token}, clear=False):
                root = tk.Tk(); root.withdraw()
                app = App(root, left, right, Service())
                def pump(predicate):
                    deadline = time.monotonic() + 8
                    while time.monotonic() < deadline:
                        root.update()
                        if predicate(): return
                        time.sleep(.01)
                    raise AssertionError('GUI did not settle')
                def call(data):
                    result = []
                    def send():
                        request = Request(f'http://127.0.0.1:{port}/v1/call',
                            data=json.dumps(data).encode(), headers={'Content-Type': 'application/json', 'Authorization': 'Bearer ' + token})
                        with urlopen(request, timeout=8) as response: result.append(json.load(response))
                    worker = threading.Thread(target=send); worker.start()
                    pump(lambda: not worker.is_alive()); worker.join()
                    self.assertTrue(result[0]['ok'], result[0])
                    return result[0]['result']
                try:
                    pump(lambda: app.left.current_path == left and app.right.current_path == right)
                    self.assertEqual(call({'action': 'status'})['mode'], 'dual')
                    cli_result = []
                    def run_cli():
                        cli_result.append(subprocess.run([sys.executable, str(Path(__file__).with_name('manager_cli.py')), 'status'],
                                                         capture_output=True, text=True, encoding='utf-8', timeout=8))
                    worker = threading.Thread(target=run_cli); worker.start()
                    pump(lambda: not worker.is_alive()); worker.join()
                    self.assertEqual(cli_result[0].returncode, 0, cli_result[0].stderr)
                    self.assertEqual(json.loads(cli_result[0].stdout)['result']['mode'], 'dual')
                    self.assertNotIn(token, cli_result[0].stdout + cli_result[0].stderr)
                    call({'action': 'navigate', 'side': 'left', 'path': str(child)})
                    pump(lambda: app.left.current_path == child and not app.left.nav_pending)
                    self.assertEqual(call({'action': 'list', 'side': 'left'})['items'][0]['name'], 'hello.txt')
                    call({'action': 'select', 'side': 'left', 'name': 'hello.txt'})
                    self.assertEqual(call({'action': 'status'})['left']['selected'], 'hello.txt')
                    call({'action': 'mode', 'value': 'single'})
                    self.assertEqual(call({'action': 'status'})['mode'], 'single')
                    call({'action': 'preview', 'side': 'left'})
                    pump(lambda: 'hello' in app.preview.get('1.0', 'end'))
                    self.assertIn('hello', call({'action': 'preview_text'})['text'])
                    call({'action': 'select', 'side': 'right', 'name': 'other.txt'})
                    self.assertIs(app.active, app.right)
                    self.assertEqual(app.right.winfo_manager(), 'pack')
                    self.assertFalse(app.left.winfo_manager())
                    call({'action': 'preview', 'side': 'left'})
                    self.assertIs(app.active, app.left)
                    self.assertEqual(app.left.winfo_manager(), 'pack')
                    self.assertFalse(app.right.winfo_manager())
                    with patch('app.messagebox.showerror'):
                        app.plugin_running = True
                        app.plugin_results.put((False, '插件失败：private-secret-file.txt'))
                        pump(lambda: not app.plugin_running)
                    events = call({'action': 'logs'})
                    self.assertTrue(any(x.get('event') == 'navigation' for x in events))
                    self.assertTrue(any(x.get('event') == 'preview' for x in events))
                    self.assertTrue(any(x.get('event') == 'plugin' and x.get('outcome') == 'error' for x in events))
                    self.assertNotIn('private-secret-file.txt', json.dumps(events))
                    call({'action': 'new_tab', 'side': 'left'})
                    pump(lambda: len(app.left.tab_states) == 2 and app.left.tab_index == 1)
                finally:
                    app.close()


if __name__ == '__main__': unittest.main()
