"""Stdio MCP server wrapping the authenticated loopback GUI API.

The process talks only to http://127.0.0.1:<YAZI_GUI_API_PORT>/v1/call.
Port and token come from the environment. Redirects and proxies are refused.
Tools never accept a URL, never write files, and never echo the token.
"""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import urllib.error
import urllib.request

from mcp.server.fastmcp import FastMCP, Image

ALLOWED_ACTIONS = ('status', 'list', 'navigate', 'select', 'view', 'step', 'screenshot')
SIDES = ('active', 'left', 'right')
VIEWS = ('list', 'shelf')
DIRECTIONS = ('up', 'down', 'left', 'right')
PNG_MAGIC = b'\x89PNG\r\n\x1a\n'
MAX_RESPONSE = 32 * 1024 * 1024
DEFAULT_TIMEOUT = 8
SCREENSHOT_TIMEOUT = 25

mcp = FastMCP(
    'yazi-gui-manager',
    instructions=(
        '后台操控已启用本机 API 的高效文件管理器实例。'
        '只提供状态、列表、定位目录、选择、清单/浮览、上下左右和窗口截图。'
        '不启动桌面应用，不发送系统键鼠，不写文件。'
    ),
)


class _RefuseRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise RuntimeError('redirect refused')


def _redact(text, token=''):
    rendered = str(text)
    if token:
        rendered = rendered.replace(token, '[redacted]')
    return rendered


def _credentials():
    port_text = os.environ.get('YAZI_GUI_API_PORT', '')
    token = os.environ.get('YAZI_GUI_API_TOKEN', '')
    try:
        port = int(port_text)
    except (TypeError, ValueError):
        raise RuntimeError('YAZI_GUI_API_PORT must be an integer from 1024 to 65535') from None
    if not 1024 <= port <= 65535:
        raise RuntimeError('YAZI_GUI_API_PORT must be an integer from 1024 to 65535')
    if len(token) < 32 or not token.isascii() or any(c.isspace() or not c.isprintable() for c in token):
        raise RuntimeError('YAZI_GUI_API_TOKEN must be at least 32 printable ASCII characters')
    return port, token


def _endpoint(port):
    return f'http://127.0.0.1:{port}/v1/call'


def call_api(action, payload=None):
    if action not in ALLOWED_ACTIONS:
        raise RuntimeError('action is not exposed')
    body = {'action': action}
    if payload:
        body.update(payload)
    port, token = _credentials()
    url = _endpoint(port)
    request = urllib.request.Request(
        url,
        data=json.dumps(body, ensure_ascii=False).encode('utf-8'),
        headers={'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'},
        method='POST',
    )
    timeout = SCREENSHOT_TIMEOUT if action == 'screenshot' else DEFAULT_TIMEOUT
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _RefuseRedirect)
    try:
        with opener.open(request, timeout=timeout) as response:
            final = response.geturl()
            if final != url:
                raise RuntimeError('redirect refused')
            raw = response.read(MAX_RESPONSE + 1)
    except RuntimeError:
        raise
    except urllib.error.HTTPError as exc:
        detail = ''
        try:
            detail = exc.read().decode('utf-8', errors='replace')
        except Exception:
            detail = ''
        raise RuntimeError(_redact(f'API HTTP {exc.code}: {detail}'.strip(), token)) from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise RuntimeError(_redact(f'cannot reach loopback API: {exc}', token)) from None
    if len(raw) > MAX_RESPONSE:
        raise RuntimeError('API response is too large')
    try:
        parsed = json.loads(raw.decode('utf-8'))
    except (UnicodeError, json.JSONDecodeError):
        raise RuntimeError('API response is not JSON') from None
    if not isinstance(parsed, dict):
        raise RuntimeError('API response is not an object')
    if not parsed.get('ok'):
        raise RuntimeError(_redact(parsed.get('error') or 'API request failed', token))
    result = parsed.get('result')
    if not isinstance(result, dict):
        raise RuntimeError('API result is not an object')
    return result


def _side(side):
    if side not in SIDES:
        raise RuntimeError('side must be active, left or right')
    return side


@mcp.tool(name='status', description='读取当前实例的布局、清单/浮览、左右栏路径、选中项和浮览状态。')
def status() -> dict:
    return call_api('status')


@mcp.tool(name='list', description='列出指定栏当前目录的可见项。目录仍在加载时会失败。')
def list_entries(side: str = 'active', offset: int = 0, limit: int = 100) -> dict:
    if type(offset) is not int or type(limit) is not int or offset < 0 or not 1 <= limit <= 200:
        raise RuntimeError('invalid pagination')
    return call_api('list', {'side': _side(side), 'offset': offset, 'limit': limit})


@mcp.tool(name='navigate', description='把指定栏定位到绝对路径目录。')
def navigate(path: str, side: str = 'active') -> dict:
    if not isinstance(path, str) or not Path(path).is_absolute() or '\x00' in path:
        raise RuntimeError('absolute path required')
    return call_api('navigate', {'side': _side(side), 'path': path})


@mcp.tool(name='select', description='按名称选中指定栏当前目录中的一项。')
def select(name: str, side: str = 'active') -> dict:
    if not isinstance(name, str) or not name or '\x00' in name:
        raise RuntimeError('name required')
    return call_api('select', {'side': _side(side), 'name': name})


@mcp.tool(name='view', description='切换清单或浮览。value 为 list 或 shelf。')
def view(value: str) -> dict:
    if value not in VIEWS:
        raise RuntimeError('value must be list or shelf')
    return call_api('view', {'value': value})


@mcp.tool(name='step', description='按当前视图向上下左右移动一项。direction 为 up、down、left 或 right。')
def step(direction: str, side: str = 'active') -> dict:
    if direction not in DIRECTIONS:
        raise RuntimeError('direction must be up, down, left or right')
    return call_api('step', {'side': _side(side), 'value': direction})


@mcp.tool(name='screenshot', description='获取该实例自身窗口的 PNG 截图。返回图片内容，不写服务端文件。')
def screenshot() -> Image:
    result = call_api('screenshot')
    encoded = result.get('png_base64')
    if result.get('format') != 'png' or not isinstance(encoded, str) or not encoded:
        raise RuntimeError('screenshot response is missing PNG data')
    try:
        png = base64.b64decode(encoded, validate=True)
    except (ValueError, TypeError):
        raise RuntimeError('screenshot PNG data is invalid') from None
    if not png.startswith(PNG_MAGIC):
        raise RuntimeError('screenshot content is not PNG')
    return Image(data=png, format='png')


def main():
    mcp.run(transport='stdio')


if __name__ == '__main__':
    main()
