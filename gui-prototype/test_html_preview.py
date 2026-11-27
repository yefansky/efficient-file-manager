import os
import threading
import http.server
import subprocess
from pathlib import Path
import tempfile
import time
import tkinter as tk
import unittest
from unittest.mock import patch

from app import App
from core import list_directory
from html_preview import render_html_preview, HtmlPreviewError

class Service:
    def list_directory(self, path): return list_directory(path)
    def close(self): pass

class FakeHost:
    instances = []
    def __init__(self, parent, path, **options):
        self.path, self.options = Path(path), options
        self.hidden = self.closed = False
        self.__class__.instances.append(self)
    def show(self): self.hidden = False
    def hide(self): self.hidden = True
    def close(self): self.closed = True
    def resize(self): pass
    def set_zoom(self, value): pass
    def set_shortcuts(self, mapping): pass
    def focus(self): pass

def pump(root, pred, timeout=8):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        root.update()
        if pred(): return
        time.sleep(.01)
    raise AssertionError('状态未完成')

class HtmlTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT'])
        self.rootdir = Path(self.tmp.name); self.file = self.rootdir / '测试.html'
        self.file.write_text('<html><body>HTML_MARKER</body></html>', encoding='utf-8')
    def tearDown(self): self.tmp.cleanup()

    def test_real_offline_render_css_and_scripts_disabled(self):
        (self.rootdir / '样式.css').write_text('body{background:rgb(12,34,56);height:6500px}', encoding='utf-8')
        source = '<link rel="stylesheet" href="样式.css"><body><script>document.body.style.background="red"</script>文本</body>'
        image, truncated = render_html_preview(source, self.file)
        self.assertEqual(image.getpixel((400,100))[:3], (12,34,56))
        self.assertTrue(truncated); self.assertEqual(image.height, 6000)
        with self.assertRaises(HtmlPreviewError): render_html_preview(source, self.file, cancelled=lambda: True)

    def test_remote_requests_are_blocked(self):
        requests = []
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self): requests.append(self.path); self.send_response(200); self.end_headers()
            def log_message(self, *args): pass
        server = http.server.HTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        try:
            source = f'<img src="http://127.0.0.1:{server.server_port}/image"><script src="http://127.0.0.1:{server.server_port}/script"></script>'
            render_html_preview(source, self.file)
            self.assertEqual(requests, [])
        finally: server.shutdown(); server.server_close(); thread.join(timeout=2)

    def test_cancellation_kills_running_renderer(self):
        class Child:
            pid = 1234567
            returncode = None
            killed = False
            def poll(self): return 1 if self.killed else None
            def kill(self): self.killed = True
            def communicate(self, *args, **kwargs):
                if self.killed: return b'', b''
                raise subprocess.TimeoutExpired('renderer', .01)
        child = Child(); calls = [False, False, True]
        def cancelled(): return calls.pop(0) if calls else True
        with patch('html_preview.subprocess.Popen', return_value=child), patch('html_preview.subprocess.run'):
            with self.assertRaises(HtmlPreviewError): render_html_preview('<p>x</p>', self.file, cancelled=cancelled)
        self.assertTrue(child.killed)

    def test_preview_and_reading_toggle_and_stale(self):
        right = self.rootdir / 'right'; right.mkdir()
        FakeHost.instances = []
        host_patch = patch('app.InteractiveHtmlHost', FakeHost); host_patch.start()
        root = tk.Tk(); root.withdraw(); app = App(root, self.rootdir, right, Service())
        try:
            pump(root, lambda: app.left.current_path == self.rootdir and app.right.current_path == right)
            app.set_active(app.left); app.toggle_focus_mode()
            item_index = next(i for i,e in enumerate(app.left.entries) if e.path == self.file)
            app.left.list.selection_clear(0,'end'); app.left.list.selection_set(item_index+1)
            app.update_preview(app.left)
            pump(root, lambda: getattr(app.preview, '_html_host', None) is not None)
            preview_host = app.preview._html_host
            self.assertTrue(app.html_preview_button.winfo_manager())
            self.assertTrue(app.preview.bind('<Control-Shift-KeyPress-H>'))
            app.html_preview_button.invoke()
            self.assertTrue(preview_host.hidden)
            self.assertIn('HTML_MARKER', app.preview.get('1.0','end'))
            app.toggle_html(); self.assertEqual(app.preview._html_state['mode'],'page')
            self.assertIs(app.preview._html_host, preview_host)
            app.open_file(self.file)
            frame = app.tabs[str(self.file)]
            widget = next(w for w in frame.winfo_children() if isinstance(w,tk.Text))
            pump(root, lambda: getattr(widget,'_html_host',None) is not None)
            self.assertTrue(widget.bind('<Control-Shift-KeyPress-H>'))
            widget._html_button.invoke(); self.assertIn('HTML_MARKER',widget.get('1.0','end'))
            self.assertEqual(widget._html_state['mode'],'source')
        finally: app.close(); host_patch.stop()

    def test_late_page_never_overwrites_new_file_and_cancelled(self):
        right = self.rootdir / 'right'; right.mkdir()
        other = self.rootdir / 'later.txt'; other.write_text('LATEST_TEXT',encoding='utf-8')
        FakeHost.instances = []
        host_patch = patch('app.InteractiveHtmlHost', FakeHost); host_patch.start()
        root = tk.Tk(); root.withdraw(); app = App(root, self.rootdir, right, Service())
        started, release, cancelled_observed = threading.Event(), threading.Event(), threading.Event()
        original = app.prepare_html
        def slow(target, token, path, source, cancelled):
            started.set(); release.wait(3)
            if cancelled(): cancelled_observed.set()
            return original(target, token, path, source, cancelled)
        try:
            pump(root, lambda: app.left.current_path == self.rootdir and app.right.current_path == right)
            app.set_active(app.left); app.toggle_focus_mode()
            def choose(path):
                i = next(i for i,e in enumerate(app.left.entries) if e.path == path)
                app.left.list.selection_clear(0,'end'); app.left.list.selection_set(i+1); app.update_preview(app.left)
            with patch.object(app, 'prepare_html', side_effect=slow):
                choose(self.file); pump(root, started.is_set)
                choose(other); pump(root, lambda: 'LATEST_TEXT' in app.preview.get('1.0','end'))
                release.set(); pump(root, cancelled_observed.is_set)
                self.assertIn('LATEST_TEXT', app.preview.get('1.0','end'))
                self.assertFalse(app.html_preview_button.winfo_manager())
                self.assertFalse(FakeHost.instances)
        finally:
            release.set(); app.close(); host_patch.stop()

if __name__ == '__main__': unittest.main(verbosity=2)
