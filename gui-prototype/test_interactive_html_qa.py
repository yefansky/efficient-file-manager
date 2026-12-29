"""Real isolated QtWebEngine DOM and resource-boundary checks; no foreground input."""
import http.server
import json
import os
import tempfile
import subprocess
import threading
import time
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

from interactive_html import InteractiveHtmlHost


def pump(root, condition, timeout=15):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        root.update()
        if condition(): return
        time.sleep(.01)
    raise AssertionError('browser did not reach the expected state')


class InteractiveHtmlQA(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT'])
        self.base = Path(self.tmp.name)
        self.folder = self.base / '中文 页面'; self.folder.mkdir()
        self.data = self.base / 'data'; self.data.mkdir()
        self.large = self.data / '大数据.json'
        self.large.write_text('{"payload":"' + 'x' * (9 * 1024 * 1024) + '"}', encoding='utf-8')
        self.document = self.folder / '测试 页面.html'
        (self.folder / '样式.css').write_text('#result { color: rgb(12, 34, 56); }', encoding='utf-8')
        (self.base / 'private.txt').write_text('DO_NOT_EXPOSE', encoding='utf-8')
        self.document.write_text('''<!doctype html><meta charset="utf-8">
            <link rel="stylesheet" href="样式.css">
            <input id="name"><button id="go" onclick="document.getElementById('result').textContent=document.getElementById('name').value">go</button>
            <p id="result">before</p>
            <script>const declaredData = '../data/大数据.json'; const trap = '../private.txt';</script>''', encoding='utf-8')
        self.access = self.base / 'access.json'
        self.access.write_text(json.dumps({'version': 1, 'documents': [{'document': str(self.document), 'files': [str(self.large)]}]}), encoding='utf-8')
        self.env_patch = patch.dict(os.environ, {'PBR_GUI_HTML_ACCESS_CONFIG': str(self.access)})
        self.env_patch.start()
        self.root = tk.Tk(); self.root.withdraw()
        self.frame = tk.Frame(self.root, width=640, height=480); self.frame.pack()
        self.root.update_idletasks()
        self.ready, self.errors = [], []
        self.host = InteractiveHtmlHost(self.frame, self.document, on_ready=lambda: self.ready.append(True),
                                        on_error=self.errors.append, testing=True)
        self.host.show()
        pump(self.root, lambda: self.ready or self.errors)
        self.assertEqual(self.errors, [])

    def tearDown(self):
        process = self.host.process
        self.host.close()
        if process is not None:
            pump(self.root, lambda: process.poll() is not None, timeout=10)
        self.root.destroy()
        self.env_patch.stop()
        self.tmp.cleanup()

    def evaluate(self, script):
        values = []
        self.host.evaluate_for_test(script, values.append)
        pump(self.root, lambda: bool(values))
        return values[0]

    def test_offline_module_wasm_and_webgl(self):
        (self.folder / 'render.mjs').write_text('export const value = 42;', encoding='utf8')
        (self.folder / 'empty.wasm').write_bytes(bytes.fromhex('0061736d01000000'))
        self.evaluate("""void (async () => {
            try {
                const mod = await import(new URL('./render.mjs', location.href).href);
                await WebAssembly.instantiateStreaming(fetch('./empty.wasm'));
                const gl = document.createElement('canvas').getContext('webgl2');
                gl.clearColor(1, 0, 0, 1);
                gl.clear(gl.COLOR_BUFFER_BIT);
                const rgba = new Uint8Array(4);
                gl.readPixels(0, 0, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, rgba);
                window.renderResult = [mod.value, crossOriginIsolated, ...rgba].join(',');
            } catch (err) { window.renderResult = String(err); }
        })()""")
        pump(self.root, lambda: self.evaluate('typeof window.renderResult === "string"'))
        self.assertEqual(self.evaluate('window.renderResult'), '42,true,255,0,0,255')

    def test_real_document_script_button_input_and_relative_css(self):
        self.assertTrue(self.host.child_hwnd)
        self.assertEqual(self.evaluate("getComputedStyle(document.querySelector('#result')).color"), 'rgb(12, 34, 56)')
        result = self.evaluate("document.querySelector('#name').value='交互成功'; document.querySelector('#go').click(); document.querySelector('#result').textContent")
        self.assertEqual(result, '交互成功')

    def test_html_worker_does_not_inherit_local_api_credentials(self):
        ready, errors = [], []
        real_popen = subprocess.Popen
        with patch.dict(os.environ, {'YAZI_GUI_API_TOKEN': 's' * 40, 'YAZI_GUI_API_PORT': '43129'}), \
             patch('interactive_html.subprocess.Popen', wraps=real_popen) as launch:
            host = InteractiveHtmlHost(self.frame, self.document, on_ready=lambda: ready.append(True), on_error=errors.append)
            try:
                host.show()
                pump(self.root, lambda: ready or errors)
                self.assertEqual(errors, [])
                child_env = launch.call_args.kwargs['env']
                self.assertNotIn('YAZI_GUI_API_TOKEN', child_env)
                self.assertNotIn('YAZI_GUI_API_PORT', child_env)
            finally:
                process = host.process
                host.close()
                if process is not None:
                    pump(self.root, lambda: process.poll() is not None, timeout=10)

    def test_no_outbound_request_and_no_parent_directory_read(self):
        requests = []
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                requests.append(self.path); self.send_response(200); self.end_headers(); self.wfile.write(b'NETWORK')
            def log_message(self, *args): pass
        server = http.server.HTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        try:
            self.evaluate("window.__net='pending'; fetch('http://127.0.0.1:%d/x').then(r=>r.text()).then(v=>window.__net=v).catch(()=>window.__net='blocked'); true" % server.server_port)
            self.evaluate("window.__parent='pending'; fetch('../private.txt').then(r=>r.text()).then(v=>window.__parent=v).catch(()=>window.__parent='blocked'); true")
            pump(self.root, lambda: self.evaluate("window.__net") != 'pending' and self.evaluate("window.__parent") != 'pending')
            self.assertEqual(requests, [])
            self.assertNotIn('DO_NOT_EXPOSE', str(self.evaluate("window.__parent")))
        finally:
            server.shutdown(); server.server_close(); thread.join(timeout=2)

    def test_explicit_sibling_json_larger_than_eight_mib_streams(self):
        self.evaluate("window.__big='pending'; fetch(declaredData).then(r=>{if(!r.ok)throw Error(r.status);return r.json()}).then(x=>window.__big=x.payload.length).catch(e=>window.__big='error:'+e); true")
        pump(self.root, lambda: self.evaluate('window.__big') != 'pending', timeout=30)
        self.assertEqual(self.evaluate('window.__big'), 9 * 1024 * 1024)

    def test_probe_requires_explicit_testing_and_close_is_idempotent(self):
        self.host.testing = False
        with self.assertRaises(RuntimeError): self.host.evaluate_for_test('1', lambda value: None)
        self.host.testing = True
        self.host.close(); self.host.close()


if __name__ == '__main__': unittest.main(verbosity=2)
