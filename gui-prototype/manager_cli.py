"""Command-line client for the opt-in, per-instance local GUI API."""
import argparse
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import urllib.error
import urllib.request


def main():
    # Stable JSON encoding for tools capturing output on Windows code pages.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description='高效文件管理器本机 API 客户端；令牌仅从环境变量读取')
    parser.add_argument('--port', type=int, default=int(os.environ.get('YAZI_GUI_API_PORT', '43129')))
    parser.add_argument('--side', choices=('left', 'right', 'active'), default='active')
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('token', help='生成随机令牌；请手动保存到环境变量')
    launch = sub.add_parser('launch', help='启动与原会话隔离的源码实例')
    launch.add_argument('--left', required=True); launch.add_argument('--right', required=True)
    launch.add_argument('--session', required=True, help='该实例专用标签记录绝对路径')
    launch.add_argument('--bridge', help='yazi_bridge.exe 绝对路径；也可使用 YAZI_GUI_BRIDGE')
    for name in ('status', 'logs', 'new-tab', 'preview', 'preview-text', 'html-request', 'copy', 'move'):
        sub.add_parser(name)
    sub.add_parser('navigate').add_argument('path')
    sub.add_parser('select').add_argument('name')
    sub.add_parser('tab').add_argument('index', type=int)
    sub.add_parser('mode').add_argument('value', choices=('single', 'dual'))
    listing = sub.add_parser('list'); listing.add_argument('--offset', type=int, default=0); listing.add_argument('--limit', type=int, default=100)
    dom = sub.add_parser('html-result'); dom.add_argument('--offset', type=int, default=0); dom.add_argument('--limit', type=int, default=65536)
    args = parser.parse_args()
    if args.command == 'token':
        print(secrets.token_urlsafe(32))
        return 0
    token = os.environ.get('YAZI_GUI_API_TOKEN', '')
    if len(token) < 32 or not token.isascii() or any(c.isspace() or not c.isprintable() for c in token):
        parser.error('请在 YAZI_GUI_API_TOKEN 中设置至少 32 位 ASCII 随机令牌')
    if not 1024 <= args.port <= 65535:
        parser.error('端口必须在 1024–65535')
    if args.command == 'launch':
        left, right, session = (Path(x) for x in (args.left, args.right, args.session))
        if not all(p.is_absolute() for p in (left, right, session)):
            parser.error('left、right 和 session 必须是绝对路径')
        bridge = args.bridge or os.environ.get('YAZI_GUI_BRIDGE')
        if not bridge:
            # The source workspace's standard build location, matching the GUI launcher.
            brain = Path(__file__).resolve().parents[4]
            base = os.environ.get('YAZI_GUI_BASE') or str(brain / '私人文件夹' / 'mission' /
                '2026-11-26-我的私有文件管理器' / 'tasks' / '2026-11-27-图形原型实施与验证' / '测试临时' / 'vfs')
            bridge = str(Path(base) / 'target' / 'debug' / 'yazi_bridge.exe')
        if not bridge or not Path(bridge).is_file():
            parser.error('请指定可用的 --bridge 或 YAZI_GUI_BRIDGE')
        env = os.environ.copy()
        env.update(YAZI_GUI_API_PORT=str(args.port), YAZI_GUI_API_TOKEN=token,
                   YAZI_GUI_SESSION=str(session), YAZI_GUI_BRIDGE=str(bridge), PYTHONDONTWRITEBYTECODE='1')
        pythonw = Path(sys.executable).with_name('pythonw.exe')
        if not pythonw.is_file():
            parser.error('未找到 pythonw.exe')
        process = subprocess.Popen([str(pythonw), str(Path(__file__).with_name('gui_start.pyw')), str(left), str(right)],
                                   cwd=str(Path(__file__).resolve().parent.parent), env=env, close_fds=True)
        print(json.dumps({'started': True, 'pid': process.pid, 'note': 'API 异步就绪后可调用 status'}, ensure_ascii=False))
        return 0
    actions = {'new-tab': 'new_tab', 'preview-text': 'preview_text', 'html-request': 'html_request', 'html-result': 'html_result', 'tab': 'activate_tab', 'copy': 'request_operation', 'move': 'request_operation'}
    payload = {'action': actions.get(args.command, args.command), 'side': args.side}
    for field in ('path', 'name', 'index', 'value', 'offset', 'limit'):
        if hasattr(args, field): payload[field] = getattr(args, field)
    if args.command in ('copy', 'move'): payload['kind'] = args.command
    req = urllib.request.Request(f'http://127.0.0.1:{args.port}/v1/call',
        data=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
        headers={'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'}, method='POST')
    try:
        # Never send the bearer token through a configured HTTP proxy.
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=8) as response:
            print(response.read().decode('utf-8'))
        return 0
    except (urllib.error.URLError, TimeoutError) as exc:
        if isinstance(exc, urllib.error.HTTPError):
            print(exc.read().decode('utf-8', errors='replace'), file=sys.stderr)
        else:
            print(f'无法连接本机实例：{exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
