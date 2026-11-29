"""Read-only built-in 3D and mind-map previews with strict resource bounds."""
from pathlib import Path
import io
import json
import os
import subprocess
import sys
import time
import zipfile
from urllib.parse import unquote, urlsplit

from preview_registry import PreviewResult
from preview_windows_job import start_limited

MAX_FILE = 32 * 1024 * 1024
MAX_RESOURCE = 64 * 1024 * 1024
MAX_MAP_DATA = 8 * 1024 * 1024
MAX_NODES = 80
_TEMP = Path(r'G:\private_brain\私人文件夹\mission\2026-11-26-我的私有文件管理器\tasks\2026-11-27-图形原型实施与验证\测试临时\vfs\tmp')


def _validate_gltf(path):
    """Do not let a GLTF loader fetch network or escape its local directory."""
    doc = json.loads(path.read_text(encoding='utf-8-sig'))
    if not isinstance(doc, dict): raise ValueError('GLTF 内容不是对象')
    # The geometry-only reader does not need textures.  Refuse them instead of
    # letting an unbounded image decoder allocate memory from hostile images.
    if doc.get('images'):
        raise ValueError('暂不支持包含纹理图片的 GLTF；请使用外部程序打开')
    root = path.parent.resolve(strict=True)
    total = 0
    for block in ('buffers', 'images'):
        for item in doc.get(block, []):
            if not isinstance(item, dict): raise ValueError('GLTF 资源格式无效')
            uri = item.get('uri')
            if uri is None: continue
            if not isinstance(uri, str): raise ValueError('GLTF 资源地址无效')
            if uri.startswith('data:'): continue
            parsed = urlsplit(uri)
            if parsed.scheme or parsed.netloc or parsed.query or parsed.fragment: raise ValueError('GLTF 不读取远程资源')
            raw = unquote(parsed.path)
            if '\\' in raw or ':' in raw or '\x00' in raw or raw.startswith('/'): raise ValueError('GLTF 资源路径无效')
            candidate = root.joinpath(*raw.split('/'))
            if any(p.is_symlink() or (hasattr(p, 'isjunction') and p.isjunction()) for p in (candidate, *candidate.parents)):
                raise ValueError('GLTF 资源含链接或重解析点')
            target = candidate.resolve(strict=True)
            if not target.is_relative_to(root) or not target.is_file(): raise ValueError('GLTF 资源超出文件目录')
            total += target.stat().st_size
            if total > MAX_RESOURCE: raise ValueError('GLTF 外部资源过大')


def _model(path, cancelled):
    if path.suffix.casefold() == '.fbx':
        return PreviewResult('text', 'FBX 暂无可用的本地解析器；请用右键“选择外部程序打开”。')
    if path.stat().st_size > MAX_FILE:
        return PreviewResult('text', '3D 文件超过 32 MiB 预览上限；请使用外部程序打开。')
    try:
        if path.suffix.casefold() == '.gltf': _validate_gltf(path)
        if cancelled(): return PreviewResult('text', '预览已取消')
        _TEMP.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        env.pop('YAZI_GUI_API_TOKEN', None); env.pop('YAZI_GUI_API_PORT', None)
        env.update(TEMP=str(_TEMP), TMP=str(_TEMP), TMPDIR=str(_TEMP),
                   XDG_CACHE_HOME=str(_TEMP), PYTHONDONTWRITEBYTECODE='1')
        child, job = start_limited([sys.executable, str(Path(__file__).with_name('preview_model_worker.py')), str(path)], env=env)
        try:
            deadline = time.monotonic() + 20
            while True:
                if cancelled() or time.monotonic() >= deadline:
                    child.kill(); child.communicate()
                    return PreviewResult('text', '3D 预览已取消或超时；请使用外部程序打开。')
                try:
                    output, _ = child.communicate(timeout=.1)
                    break
                except subprocess.TimeoutExpired: continue
        finally:
            job.close()
        if child.returncode or not output.startswith(b'\x89PNG\r\n\x1a\n') or len(output) > 8 * 1024 * 1024:
            return PreviewResult('text', '3D 模型无法渲染；请用外部程序打开。')
        return PreviewResult('image', '3D 静态预览 · 请用外部程序旋转查看', output)
    except (OSError, ValueError, json.JSONDecodeError, TypeError, RecursionError) as exc:
        return PreviewResult('text', f'3D 预览不可用：{exc}')


def _xmind_node(node):
    if not isinstance(node, dict): return ('未命名', [])
    children = node.get('children', {})
    if isinstance(children, dict): children = children.get('attached', [])
    if not isinstance(children, list): children = []
    return (str(node.get('title') or '未命名'), children)


def _mindmap(path, cancelled):
    try:
        if path.stat().st_size > MAX_FILE: raise ValueError('文件超过 32 MiB 预览上限')
        if path.suffix.casefold() == '.mm':
            from defusedxml import ElementTree as ET
            raw = path.read_bytes()
            if len(raw) > MAX_MAP_DATA: raise ValueError('脑图内容超过 8 MiB')
            doc = ET.fromstring(raw)
            node = doc if doc.tag == 'node' else doc.find('node')
            if node is None: raise ValueError('找不到脑图根节点')
            def unpack(n): return (n.attrib.get('TEXT') or '未命名', list(n.findall('node')))
        else:
            with zipfile.ZipFile(path) as archive:
                names = archive.namelist()
                if len(names) > 10_000: raise ValueError('脑图包含过多压缩项')
                entry = 'content.json' if 'content.json' in names else 'content.xml' if 'content.xml' in names else None
                if entry is None: raise ValueError('没有可读取的 XMind 内容')
                info = archive.getinfo(entry)
                if info.file_size > MAX_MAP_DATA or (info.compress_size and info.file_size > info.compress_size * 300):
                    raise ValueError('脑图内容过大')
                raw = archive.read(info)
            if entry == 'content.json':
                sheets = json.loads(raw.decode('utf-8-sig'))
                if not isinstance(sheets, list) or not sheets or not isinstance(sheets[0], dict): raise ValueError('XMind 文件格式无效')
                node = sheets[0].get('rootTopic')
                if not isinstance(node, dict): raise ValueError('找不到脑图根节点')
                unpack = _xmind_node
            else:
                from defusedxml import ElementTree as ET
                document = ET.fromstring(raw)
                node = next((n for n in document.iter() if n.tag.rsplit('}', 1)[-1] == 'topic'), None)
                if node is None: raise ValueError('找不到脑图根节点')
                def unpack(n):
                    title = next((c.text for c in n if c.tag.rsplit('}', 1)[-1] == 'title'), None) or '未命名'
                    children = []
                    for c in n:
                        if c.tag.rsplit('}', 1)[-1] == 'children':
                            for group in c:
                                if group.tag.rsplit('}', 1)[-1] == 'topics':
                                    children.extend(t for t in group if t.tag.rsplit('}', 1)[-1] == 'topic')
                    return title, children
        rows = []
        def visit(item, depth, parent):
            if cancelled() or len(rows) >= MAX_NODES: return
            title, children = unpack(item)
            index = len(rows); rows.append((depth, title.replace('\n', ' ')[:80], parent))
            if depth < 8:
                for child in children:
                    if cancelled() or len(rows) >= MAX_NODES: break
                    visit(child, depth + 1, index)
        visit(node, 0, None)
        if cancelled(): return PreviewResult('text', '预览已取消')
        from PIL import Image, ImageDraw, ImageFont
        font_path = Path(r'C:\Windows\Fonts\msyh.ttc')
        font = ImageFont.truetype(str(font_path), 15) if font_path.exists() else ImageFont.load_default()
        image = Image.new('RGB', (1100, max(140, 35 * len(rows) + 30)), '#f4f7f5')
        draw = ImageDraw.Draw(image); positions = []
        for index, (depth, title, parent) in enumerate(rows):
            x, y = 20 + depth * 120, 20 + index * 35
            x = min(x, 970); positions.append((x, y))
            if parent is not None:
                px, py = positions[parent]; draw.line((px+8, py+15, x+8, y+15), fill='#9aaca4', width=2)
            draw.rounded_rectangle((x, y, min(1090, x+260), y+29), radius=5, fill='#e0eee7', outline='#a6bcb0')
            # Clip text to the available node width instead of drawing over other nodes.
            shown = title
            while shown and draw.textlength(shown, font=font) > min(245, 1080-x): shown = shown[:-1]
            draw.text((x+7, y+5), shown, fill='#173b31', font=font)
        output = io.BytesIO(); image.save(output, 'PNG')
        note = '脑图预览 · 最多显示 80 个节点及首个工作表'
        return PreviewResult('image', note, output.getvalue())
    except Exception as exc:
        return PreviewResult('text', f'脑图预览不可用：{exc}')


def register(registry):
    registry.register(('.obj', '.gltf', '.fbx'), _model)
    registry.register(('.xmind', '.mm'), _mindmap)
