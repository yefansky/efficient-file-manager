"""Headless MCP checks. Mock loopback API only; no GUI, desktop switch, or input."""
import ast
import asyncio
import base64
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.server.fastmcp import FastMCP, Image
from mcp.types import ImageContent, TextContent

import manager_mcp

HERE = Path(__file__).resolve().parent
TEMP_ROOT = os.environ.get('TEMP') or os.environ.get('TMP')
TOKEN = 'mcp-test-token-' + ('x' * 24)
EXPOSED = ('status', 'list', 'navigate', 'select', 'view', 'step', 'screenshot')
FORBIDDEN_TOOLS = (
    'launch', 'token', 'logs', 'preview', 'preview_text', 'html_request', 'html_result',
    'copy', 'move', 'new_tab', 'activate_tab', 'mode', 'shelf', 'open', 'delete',
    'write', 'exec', 'eval', 'run',
)
PNG_1X1 = base64.b64decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=='
)


def temp_dir():
    if not TEMP_ROOT:
        raise RuntimeError('TEMP is required for isolated tests')
    return tempfile.TemporaryDirectory(dir=TEMP_ROOT)


class MockAPI:
    def __init__(self, token=TOKEN, redirect=False):
        self.token = token
        self.redirect = redirect
        self.calls = []
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                length = int(self.headers.get('Content-Length', '0'))
                payload = json.loads(self.rfile.read(length) or b'{}')
                owner.calls.append({
                    'path': self.path,
                    'host': self.headers.get('Host'),
                    'auth': self.headers.get('Authorization'),
                    'payload': payload,
                })
                if owner.redirect:
                    self.send_response(302)
                    self.send_header('Location', 'http://example.test/steal')
                    self.end_headers()
                    return
                if self.headers.get('Authorization') != 'Bearer ' + owner.token:
                    return self._send(401, {'error': 'unauthorized'})
                action = payload.get('action')
                if action == 'status':
                    result = {'mode': 'dual', 'view': 'shelf', 'active': 'left',
                              'left': {'path': 'C:\\isolated', 'selected': '封面.md',
                                       'shelf': {'current': '封面.md', 'animating': False}},
                              'right': {'path': 'C:\\isolated-right'}}
                elif action == 'list':
                    result = {'total': 1, 'offset': payload.get('offset', 0),
                              'items': [{'name': '封面.md', 'directory': False}]}
                elif action == 'navigate':
                    result = {'accepted': True}
                elif action == 'select':
                    result = {'selected': payload.get('name')}
                elif action == 'view':
                    result = {'view': payload.get('value'), 'floating': payload.get('value') == 'shelf'}
                elif action == 'step':
                    result = {'view': 'shelf', 'direction': payload.get('value'),
                              'index': 2, 'selected': '下一.md'}
                elif action == 'screenshot':
                    result = {'format': 'png', 'width': 1, 'height': 1, 'bytes': len(PNG_1X1),
                              'png_base64': base64.b64encode(PNG_1X1).decode('ascii')}
                else:
                    return self._send(400, {'ok': False, 'error': 'unknown action'})
                return self._send(200, {'ok': True, 'result': result})

            def _send(self, code, body):
                raw = json.dumps(body, ensure_ascii=False).encode('utf-8')
                self.send_response(code)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.send_header('Content-Length', str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.server = HTTPServer(('127.0.0.1', 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)


class ManagerMCPTests(unittest.TestCase):
    def setUp(self):
        self.temp = temp_dir()
        self.root = Path(self.temp.name)
        self.api = MockAPI()
        self.env = patch.dict(os.environ, {
            'YAZI_GUI_API_PORT': str(self.api.port),
            'YAZI_GUI_API_TOKEN': TOKEN,
            'HTTP_PROXY': 'http://127.0.0.1:9',
            'HTTPS_PROXY': 'http://127.0.0.1:9',
            'http_proxy': 'http://127.0.0.1:9',
            'https_proxy': 'http://127.0.0.1:9',
        })
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.api.close()
        self.temp.cleanup()

    def test_sdk_init_and_tools_list(self):
        server = manager_mcp.mcp
        self.assertIsInstance(server, FastMCP)
        tools = asyncio.run(server.list_tools())
        names = [tool.name for tool in tools]
        self.assertEqual(tuple(names), EXPOSED)
        for name in FORBIDDEN_TOOLS:
            self.assertNotIn(name, names)
        schemas = {tool.name: tool.inputSchema for tool in tools}
        for schema in schemas.values():
            properties = schema.get('properties') or {}
            self.assertNotIn('url', properties)
            self.assertNotIn('token', properties)
            self.assertNotIn('path_out', properties)
        self.assertEqual(set(schemas['view'].get('properties', {})), {'value'})
        self.assertEqual(set(schemas['step'].get('properties', {})), {'direction', 'side'})

    def test_stdio_initialize_and_tools_list(self):
        async def run():
            env = os.environ.copy()
            env['YAZI_GUI_API_PORT'] = str(self.api.port)
            env['YAZI_GUI_API_TOKEN'] = TOKEN
            params = StdioServerParameters(
                command=sys.executable,
                args=[str(HERE / 'manager_mcp.py')],
                env=env,
                cwd=str(HERE),
            )
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as session:
                    initialized = await session.initialize()
                    listed = await session.list_tools()
                    return initialized, listed

        initialized, listed = asyncio.run(run())
        self.assertTrue(initialized.serverInfo.name)
        self.assertEqual(tuple(tool.name for tool in listed.tools), EXPOSED)
        self.assertEqual(self.api.calls, [])

    def test_wraps_existing_and_new_api_actions(self):
        status = manager_mcp.status()
        listing = manager_mcp.list_entries(side='left', offset=0, limit=10)
        moved = manager_mcp.navigate(path=str(self.root), side='left')
        chosen = manager_mcp.select(name='封面.md', side='left')
        viewed = manager_mcp.view('shelf')
        stepped = manager_mcp.step('right', side='left')
        self.assertEqual(status['view'], 'shelf')
        self.assertEqual(listing['items'][0]['name'], '封面.md')
        self.assertTrue(moved['accepted'])
        self.assertEqual(chosen['selected'], '封面.md')
        self.assertEqual(viewed['view'], 'shelf')
        self.assertEqual(stepped['direction'], 'right')
        actions = [call['payload']['action'] for call in self.api.calls]
        self.assertEqual(actions, ['status', 'list', 'navigate', 'select', 'view', 'step'])
        self.assertEqual(self.api.calls[1]['payload']['side'], 'left')
        self.assertEqual(self.api.calls[4]['payload']['value'], 'shelf')
        self.assertEqual(self.api.calls[5]['payload']['value'], 'right')
        for call in self.api.calls:
            self.assertEqual(call['path'], '/v1/call')
            self.assertEqual(call['host'], f'127.0.0.1:{self.api.port}')
            self.assertEqual(call['auth'], 'Bearer ' + TOKEN)

    def test_screenshot_returns_png_image_without_writing_files(self):
        before = set(self.root.rglob('*'))
        image = manager_mcp.screenshot()
        after = set(self.root.rglob('*'))
        self.assertIsInstance(image, Image)
        self.assertEqual(image.data, PNG_1X1)
        self.assertEqual(image._format, 'png')
        content = image.to_image_content()
        self.assertIsInstance(content, ImageContent)
        self.assertEqual(content.mimeType, 'image/png')
        self.assertEqual(base64.b64decode(content.data), PNG_1X1)
        self.assertEqual(before, after)
        converted = asyncio.run(manager_mcp.mcp.call_tool('screenshot', {}))
        self.assertTrue(any(isinstance(item, ImageContent) for item in converted))
        self.assertFalse(any(isinstance(item, TextContent) and TOKEN in item.text for item in converted))

    def test_refuses_redirect_proxy_and_hides_token(self):
        self.api.close()
        self.api = MockAPI(redirect=True)
        os.environ['YAZI_GUI_API_PORT'] = str(self.api.port)
        with self.assertRaises(RuntimeError) as raised:
            manager_mcp.status()
        message = str(raised.exception)
        self.assertIn('redirect refused', message)
        self.assertNotIn(TOKEN, message)
        self.assertEqual(len(self.api.calls), 1)

        self.api.close()
        self.api = MockAPI()
        os.environ['YAZI_GUI_API_PORT'] = str(self.api.port)
        os.environ['YAZI_GUI_API_TOKEN'] = 'wrong-token-' + ('y' * 24)
        with self.assertRaises(RuntimeError) as denied:
            manager_mcp.status()
        leaked = str(denied.exception)
        self.assertNotIn(TOKEN, leaked)
        self.assertNotIn(os.environ['YAZI_GUI_API_TOKEN'], leaked)

    def test_source_has_no_launch_write_or_arbitrary_url(self):
        source = (HERE / 'manager_mcp.py').read_text(encoding='utf-8')
        tree = ast.parse(source)
        self.assertNotIn('subprocess', source)
        self.assertNotIn('SwitchDesktop', source)
        self.assertNotIn('SendInput', source)
        self.assertIn('ProxyHandler({})', source)
        self.assertIn('127.0.0.1', source)
        writes = [node for node in ast.walk(tree)
                  if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'open']
        self.assertEqual(writes, [])
        self.assertNotIn('png_base64', ''.join(
            tool.description or '' for tool in asyncio.run(manager_mcp.mcp.list_tools())
        ))


if __name__ == '__main__':
    unittest.main()
