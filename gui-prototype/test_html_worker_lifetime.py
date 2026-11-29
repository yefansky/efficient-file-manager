"""Browser workers must not survive their owning GUI process on Windows."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import Mock
import queue
import unittest


@unittest.skipUnless(os.name == 'nt' and importlib.util.find_spec('psutil'), 'Windows and psutil required')
class HtmlWorkerLifetimeTests(unittest.TestCase):
    def _check_owner_exit(self, normal_close, owner_executable=None):
        import psutil
        with tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT']) as tmp:
            page = Path(tmp) / 'preview.html'
            page.write_text('<!doctype html><html><body>safe fixture</body></html>', encoding='utf-8')
            script = r'''
import json,os,sys,time,tkinter as tk,psutil
from interactive_html import InteractiveHtmlHost
root=tk.Tk();root.withdraw();frame=tk.Frame(root,width=400,height=300);frame.pack();root.update_idletasks()
ready=[];errors=[]
host=InteractiveHtmlHost(frame,sys.argv[1],on_ready=lambda:ready.append(True),on_error=errors.append,testing=True)
host.show()
end=time.monotonic()+25
while not (ready or errors) and time.monotonic()<end:
    root.update();time.sleep(.03)
if not ready:
    print(json.dumps({'error':errors or 'timeout'}),flush=True);os._exit(2)
p=psutil.Process(host.process.pid)
children=[c.pid for c in p.children(recursive=True)]
print(json.dumps({'worker':p.pid,'children':children}),flush=True)
if sys.argv[2]=='normal': host.close()
os._exit(0)
'''
            env = os.environ.copy(); env['PYTHONDONTWRITEBYTECODE'] = '1'
            completed = subprocess.run([owner_executable or sys.executable, '-c', script, str(page), 'normal' if normal_close else 'abrupt'],
                cwd=str(Path(__file__).parent), env=env, capture_output=True, text=True, timeout=35,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
            result = json.loads(completed.stdout.strip().splitlines()[-1])
            tracked = [result['worker'], *result['children']]
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline and any(psutil.pid_exists(pid) for pid in tracked):
                time.sleep(.1)
            self.assertEqual([pid for pid in tracked if psutil.pid_exists(pid)], [], 'browser processes survived owner exit')

    def test_normal_close_without_waiting_for_daemon_reaper(self):
        self._check_owner_exit(True)

    def test_abrupt_owner_exit_terminates_browser_tree(self):
        self._check_owner_exit(False)

    def test_pythonw_gui_owner_starts_and_reaps_browser(self):
        pythonw = Path(sys.executable).with_name('pythonw.exe')
        if not pythonw.exists(): self.skipTest('pythonw unavailable')
        self._check_owner_exit(True, str(pythonw))


class HtmlExitDiagnosticsTests(unittest.TestCase):
    def test_specific_worker_error_is_not_replaced_by_generic_exit(self):
        from interactive_html import InteractiveHtmlHost
        host = InteractiveHtmlHost.__new__(InteractiveHtmlHost)
        host._closed = False
        host._error_reported = False
        host._queue = queue.Queue()
        host._queue.put({'event': 'error', 'message': '具体启动错误'})
        host._queue.put({'event': 'exit'})
        host.process = SimpleNamespace(poll=lambda: 1)
        host.parent = SimpleNamespace(winfo_exists=lambda: False)
        host.on_error = Mock()
        host._poll()
        host.on_error.assert_called_once_with('具体启动错误')

    def test_unexplained_exit_includes_return_code(self):
        from interactive_html import InteractiveHtmlHost
        host = InteractiveHtmlHost.__new__(InteractiveHtmlHost)
        host._closed = False
        host._error_reported = False
        host._queue = queue.Queue()
        host._queue.put({'event': 'exit'})
        host.process = SimpleNamespace(poll=lambda: 42)
        host.parent = SimpleNamespace(winfo_exists=lambda: False)
        host.on_error = Mock()
        host._poll()
        self.assertIn('42', host.on_error.call_args.args[0])


@unittest.skipUnless(os.name == 'nt', 'Windows required')
class HtmlRapidSwitchTests(unittest.TestCase):
    def test_close_while_starting_then_open_another(self):
        import tkinter as tk
        from interactive_html import InteractiveHtmlHost
        with tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT']) as tmp:
            page = Path(tmp) / 'switch.html'
            page.write_text('<!doctype html><p>fixture</p>', encoding='utf-8')
            root = tk.Tk(); root.withdraw()
            frame = tk.Frame(root, width=400, height=300); frame.pack()
            root.update_idletasks()
            hosts = []
            try:
                for _ in range(12):
                    host = InteractiveHtmlHost(frame, page, testing=True)
                    hosts.append(host)
                    host.show(); host.close()
                    root.update()
                ready, errors = [], []
                last = InteractiveHtmlHost(frame, page, testing=True,
                    on_ready=lambda: ready.append(True), on_error=errors.append)
                hosts.append(last); last.show()
                deadline = time.monotonic() + 25
                while not (ready or errors) and time.monotonic() < deadline:
                    root.update(); time.sleep(.02)
                self.assertTrue(ready, f'latest preview did not start: {errors}')
            finally:
                for host in hosts: host.close()
                root.destroy()
