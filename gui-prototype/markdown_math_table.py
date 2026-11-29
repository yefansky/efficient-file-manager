"""Bounded, offline formula rendering and scrollable Markdown tables.

No TeX executable or shell is invoked.  Rendering functions return data; Tk
widgets must be created on the GUI thread and kept alive by their parent.
"""
from __future__ import annotations

import io
import os
import re
import threading
from pathlib import Path
import tkinter as tk
from tkinter import ttk, font as tkfont
from readonly_text import bind_selectable_link, install_readonly_selection

# The worker process and browser use only this task-specific G: temporary root.
_DEFAULT_CACHE = Path(r'G:\private_brain\私人文件夹\mission\2026-11-26-我的私有文件管理器\tasks\2026-11-27-图形原型实施与验证\测试临时\vfs\tmp')
MAX_FORMULA_CHARS = 512
MAX_TABLE_ROWS = 5000
MAX_TABLE_COLUMNS = 30
MAX_CELL_CHARS = 4000
MAX_TABLE_CELLS = 20000
FULL_TABLE_CELLS = 600
PAGE_TABLE_CELLS = 240
MAX_PAGE_ROWS = 40

class RichMarkdownError(ValueError):
    """A feature could not be rendered; the original text should remain visible."""


def _katex_dist():
    import hashlib
    path = Path.home() / '.vscode/extensions/goessner.mdmath-2.7.4/node_modules/katex/dist'
    expected = {'katex.min.js': 'f84581123e80f25c45bdc9240a18adbfcfd17072bf3dc5af415f83ecf0df942f',
                'katex.min.css': '84502642dd9d1a4e86f7d9eed9c116cfcff524646704ffc1b06a19c10ed678b1'}
    try:
        for name, digest in expected.items():
            asset = path / name
            if asset.is_symlink() or hashlib.sha256(asset.read_bytes()).hexdigest() != digest:
                raise RichMarkdownError(f'KaTeX 资源校验失败：{name}')
        fonts = path / 'fonts'
        manifest = hashlib.sha256()
        for font in sorted(fonts.iterdir(), key=lambda x: x.name):
            if font.is_symlink() or not font.is_file():
                raise RichMarkdownError('KaTeX 字体目录包含异常项')
            manifest.update(font.name.encode() + b'\0' + hashlib.sha256(font.read_bytes()).digest())
        if manifest.hexdigest() != '96cf434ce5fb3d3ecf672fdcc0c629baad0b56b10adcf4cca3165ddc23d0ba61':
            raise RichMarkdownError('KaTeX 字体资源校验失败')
    except OSError as exc:
        raise RichMarkdownError(f'未找到固定版本的本机离线 KaTeX 资源：{exc}') from exc
    return path


_FORMULA_LIMIT = 32
_FORMULA_PNG_MAX_BYTES = 4 * 1024 * 1024
_FORMULA_CACHE_MAX_BYTES = 16 * 1024 * 1024
_FORMULA_CACHE = {}
_FORMULA_CACHE_LOCK = threading.Lock()
_FORMULA_RENDER_LOCK = threading.Lock()


def _formula_worker(items, dist):
    """Run fixed KaTeX in an isolated subprocess, batching formulas in one browser."""
    import base64, mimetypes, re
    from playwright.sync_api import sync_playwright
    if dist.resolve() != _katex_dist().resolve():
        raise RichMarkdownError('公式资源路径不匹配')
    css = (dist / 'katex.min.css').read_text(encoding='utf-8')
    def embed(match):
        raw = match.group(1).strip('\"\'')
        if not raw.startswith('fonts/') or '..' in Path(raw).parts:
            raise RichMarkdownError('KaTeX 字体路径不合法')
        path = (dist / raw).resolve(strict=True)
        if not path.is_relative_to((dist / 'fonts').resolve(strict=True)):
            raise RichMarkdownError('KaTeX 字体路径越界')
        mime = mimetypes.guess_type(path.name)[0] or 'application/octet-stream'
        return 'url(data:' + mime + ';base64,' + base64.b64encode(path.read_bytes()).decode('ascii') + ')'
    css = re.sub(r'url\(([^)]+)\)', embed, css)
    javascript = (dist / 'katex.min.js').read_text(encoding='utf-8')
    chrome = r'C:\Program Files\Google\Chrome\Application\chrome.exe'
    output = []
    total_png_bytes = 0
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chrome, headless=True,
            args=['--disable-gpu','--disable-extensions','--disable-background-networking',
                  '--no-first-run','--host-resolver-rules=MAP * ~NOTFOUND'])
        try:
            context = browser.new_context(viewport={'width': 1600, 'height': 900}, device_scale_factor=1)
            page = context.new_page(); page.route('**/*', lambda route: route.abort())
            page.set_content("""<!doctype html><meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; font-src data:"><body style="margin:0;background:#18273a;color:#e6edf7"><span id="formula" style="display:inline-block;width:max-content;padding:5px"></span></body>""")
            page.add_style_tag(content=css); page.add_script_tag(content=javascript)
            for expression, display in items:
                try:
                    page.evaluate("([source, display]) => katex.render(source, document.getElementById('formula'), {displayMode:display,throwOnError:true,trust:false,strict:'warn',maxSize:10,maxExpand:100})", [expression, bool(display)])
                    node = page.locator('#formula'); box = node.bounding_box()
                    if not box or box['width'] > 4096 or box['height'] > 2048 or box['width'] * box['height'] > 4_000_000:
                        raise RichMarkdownError('公式渲染尺寸超过限制')
                    png = node.screenshot(type='png', timeout=10000)
                    if len(png) > _FORMULA_PNG_MAX_BYTES or total_png_bytes + len(png) > _FORMULA_CACHE_MAX_BYTES:
                        raise RichMarkdownError('公式图片总大小超过限制')
                    total_png_bytes += len(png)
                    output.append({'png':base64.b64encode(png).decode('ascii'), 'error':None})
                except Exception as exc:
                    output.append({'png':None, 'error':str(exc)[:1000]})
            return output
        finally:
            browser.close()


def render_formulas_png(items, *, timeout: int = 45, cancelled=None):
    """Return one (png_bytes, error_text) pair per formula, in input order.

    A document may request at most 32 formulas per batch. Unsupported formulae
    return individual errors, preserving other formulae. Cache and a render
    lock prevent repeated browser starts and concurrent browser storms.
    """
    import base64, json, subprocess, sys, time
    if not isinstance(items, (tuple, list)) or len(items) > _FORMULA_LIMIT:
        raise RichMarkdownError('单篇最多渲染 32 个公式')
    results = [None] * len(items); missing = []; locations = {}
    if cancelled and cancelled():
        return [(None, '公式渲染已取消') for _ in items]
    for i, item in enumerate(items):
        if not isinstance(item, (tuple, list)) or len(item) != 2 or not isinstance(item[0], str):
            results[i] = (None, '公式格式不合法'); continue
        expr, display = item[0].strip(), bool(item[1])
        if not expr or len(expr) > MAX_FORMULA_CHARS or expr.count('{') > 64 or '\x00' in expr:
            results[i] = (None, '公式为空、过长或格式无效'); continue
        key = (expr, display)
        with _FORMULA_CACHE_LOCK: cached = _FORMULA_CACHE.get(key)
        if cached is not None: results[i] = cached
        else:
            if key not in locations: missing.append(key); locations[key] = []
            locations[key].append(i)
    if not missing: return results
    deadline = time.monotonic() + timeout
    try:
        dist = _katex_dist(); _DEFAULT_CACHE.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy(); env.pop('YAZI_GUI_API_TOKEN', None); env.pop('YAZI_GUI_API_PORT', None)
        env.update(TEMP=str(_DEFAULT_CACHE), TMP=str(_DEFAULT_CACHE), PYTHONDONTWRITEBYTECODE='1')
        while not _FORMULA_RENDER_LOCK.acquire(timeout=.1):
            if cancelled and cancelled(): raise RichMarkdownError('公式渲染已取消')
            if time.monotonic() >= deadline: raise RichMarkdownError('公式渲染等待超时')
        try:
            if cancelled and cancelled(): raise RichMarkdownError('公式渲染已取消')
            if time.monotonic() >= deadline: raise RichMarkdownError('公式渲染等待超时')
            child = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), '--formula-worker'],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            payload = json.dumps({'items':missing, 'dist':str(dist)}, ensure_ascii=False).encode('utf-8')
            first = True
            try:
                while True:
                    if cancelled and cancelled(): raise RichMarkdownError('公式渲染已取消')
                    if time.monotonic() >= deadline: raise RichMarkdownError('公式渲染超时')
                    try:
                        stdout, stderr = child.communicate(payload if first else None, timeout=.15)
                        break
                    except subprocess.TimeoutExpired:
                        first = False
            except BaseException:
                if child.poll() is None:
                    if os.name == 'nt':
                        try:
                            subprocess.run(['taskkill','/PID',str(child.pid),'/T','/F'], stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, timeout=5, creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                        except (OSError, subprocess.TimeoutExpired):
                            pass
                    if child.poll() is None:
                        child.kill()
                child.communicate()
                raise
        finally:
            _FORMULA_RENDER_LOCK.release()
        if child.returncode: raise RichMarkdownError('公式渲染器失败：' + stderr.decode('utf-8',errors='replace')[-1200:])
        data = json.loads(stdout.decode('utf-8'))
        if not isinstance(data, list) or len(data) != len(missing): raise RichMarkdownError('公式渲染器响应无效')
        for key, record in zip(missing, data):
            png = base64.b64decode(record['png'], validate=True) if record.get('png') else None
            if png is not None and (len(png) > _FORMULA_PNG_MAX_BYTES or not png.startswith(b'\x89PNG\r\n\x1a\n')):
                raise RichMarkdownError('公式渲染器返回无效或过大图片')
            value = (png, record.get('error'))
            with _FORMULA_CACHE_LOCK:
                def byte_size(item):
                    return len(item[0] or b'') + len((item[1] or '').encode('utf-8'))
                size = sum(byte_size(item) for item in _FORMULA_CACHE.values())
                while _FORMULA_CACHE and (len(_FORMULA_CACHE) >= 256 or size + byte_size(value) > _FORMULA_CACHE_MAX_BYTES):
                    oldest = _FORMULA_CACHE.pop(next(iter(_FORMULA_CACHE)))
                    size -= byte_size(oldest)
                _FORMULA_CACHE[key] = value
            for index in locations[key]: results[index] = value
    except Exception as exc:
        for key in missing:
            for index in locations[key]: results[index] = (None, str(exc))
    return results


def render_formula_png(expression: str, display: bool = False, *, timeout: int = 45, cancelled=None) -> bytes:
    png, error = render_formulas_png([(expression, display)], timeout=timeout, cancelled=cancelled)[0]
    if error: raise RichMarkdownError(error)
    return png


def _inline_text(token):
    parts = []
    for child in token.children or []:
        if child.type in ('text', 'code_inline', 'html_inline'):
            parts.append(child.content)
        elif child.type in ('softbreak', 'hardbreak'):
            parts.append('\n')
        elif child.type == 'image':
            parts.append('[图片：' + (child.content or '未命名') + ']')
    return ''.join(parts)


def extract_table(tokens, start: int, *, rich=False):
    """Return (rows, next_index) for one markdown-it table token range.

    rows[0] is the header. Unsupported huge tables raise rather than silently
    truncating. Cell content is plain text, preserving Chinese and line breaks.
    """
    if not (0 <= start < len(tokens)) or tokens[start].type != 'table_open':
        raise RichMarkdownError('不是表格起点')
    rows, row, cell = [], None, None
    formatting, format_row, cell_format, alignments = [], None, None, []
    total_cells = 0
    for index in range(start + 1, len(tokens)):
        token = tokens[index]
        if token.type == 'tr_open': row, format_row = [], []
        elif token.type in ('th_open', 'td_open'):
            cell, cell_format = [], []
            if not rows:
                style = token.attrGet('style') or ''
                alignments.append(next((a for a in ('left','center','right') if f'text-align:{a}' in style), 'left'))
        elif token.type == 'inline' and cell is not None:
            cell.append(_inline_text(token))
            marks = []
            for child in token.children or []:
                if child.type in ('strong_open', 'em_open', 'link_open', 's_open'):
                    marks.append({'strong_open':'strong','em_open':'em','link_open':'link','s_open':'strike'}[child.type])
                    if child.type == 'link_open': marks.append('href@' + (child.attrGet('href') or ''))
                elif child.type in ('strong_close', 'em_close', 'link_close', 's_close'):
                    if child.type == 'link_close' and marks and marks[-1].startswith('href@'): marks.pop()
                    if marks: marks.pop()
                elif child.type in ('text', 'code_inline', 'html_inline'):
                    if child.type == 'text':
                        start = 0
                        for match in re.finditer(r'(?<!\\)\$(?!\$)([^\n$]{1,512}?)(?<!\\)\$', child.content):
                            if match.start() > start: cell_format.append((child.content[start:match.start()], tuple(marks)))
                            cell_format.append((match.group(0), tuple(marks) + ('formula@' + match.group(1),)))
                            start = match.end()
                        if start < len(child.content): cell_format.append((child.content[start:], tuple(marks)))
                    else: cell_format.append((child.content, tuple(marks) + (('code',) if child.type == 'code_inline' else ())))
                elif child.type in ('softbreak', 'hardbreak'): cell_format.append(('\n', tuple(marks)))
                elif child.type == 'image': cell_format.append(('[图片：' + (child.content or '未命名') + ']', tuple(marks) + ('image@' + (child.attrGet('src') or ''),)))
        elif token.type in ('th_close', 'td_close'):
            value = ''.join(cell or [])
            if len(value) > MAX_CELL_CHARS: raise RichMarkdownError('表格单元格过长')
            row.append(value); format_row.append(cell_format); cell = None
            if len(row) > MAX_TABLE_COLUMNS: raise RichMarkdownError('表格列数超过限制')
        elif token.type == 'tr_close':
            rows.append(row or []); formatting.append(format_row or []); row = None
            if len(rows) > MAX_TABLE_ROWS: raise RichMarkdownError('表格行数超过限制')
            total_cells += len(rows[-1])
            if total_cells > MAX_TABLE_CELLS: raise RichMarkdownError(f'表格单元格超过 {MAX_TABLE_CELLS}，保留原文')
        elif token.type == 'table_close':
            if not rows: raise RichMarkdownError('表格为空')
            if rich: return rows, index + 1, {'cells':formatting, 'alignments':alignments}
            return rows, index + 1
    raise RichMarkdownError('表格未结束')


def _open_link(target, document_path, parent, document_widget=None):
    """Open only explicit user-activated web links or safe local document types."""
    from urllib.parse import urlsplit, unquote
    from tkinter import messagebox
    import webbrowser
    try:
        parsed = urlsplit(target)
        if parsed.scheme.lower() in ('http', 'https') and parsed.netloc:
            webbrowser.open(target); return
        if parsed.scheme or parsed.netloc or target.startswith(('//', '\\\\')):
            raise ValueError('不支持此链接协议或网络路径')
        if not parsed.path and parsed.fragment and document_widget is not None:
            import unicodedata
            def slug(value):
                value = value.strip().casefold()
                value = ''.join(ch for ch in value if not unicodedata.category(ch).startswith('P') or ch in '-_')
                return re.sub(r'\s+', '-', value)
            wanted = slug(unquote(parsed.fragment))
            for level in range(1, 7):
                ranges = document_widget.tag_ranges(f'h{level}')
                for i in range(0, len(ranges), 2):
                    if slug(document_widget.get(ranges[i], ranges[i+1])) == wanted:
                        document_widget.see(ranges[i]); return
            raise ValueError('未找到对应的标题锚点')
        if not parsed.path or document_path is None:
            raise ValueError('链接缺少本地文档路径')
        path = Path(os.path.abspath(Path(document_path).parent / unquote(parsed.path)))
        if str(path).startswith(('\\\\', '//')) or path.suffix.lower() not in ('.md', '.markdown', '.txt', '.html', '.htm', '.pdf', '.png', '.jpg', '.jpeg', '.gif', '.webp'):
            raise ValueError('仅允许打开本机文档或图片')
        if os.name == 'nt':
            import ctypes
            if ctypes.windll.kernel32.GetDriveTypeW(path.anchor) == 4: raise ValueError('不打开网络盘链接')
        for component in (path, *path.parents):
            if component.is_symlink() or (hasattr(os.path, 'isjunction') and os.path.isjunction(component)):
                raise ValueError('链接路径包含链接或重解析点')
        path = path.resolve(strict=True)
        if os.name == 'nt':
            os.startfile(str(path))
        else: webbrowser.open(path.as_uri())
    except (OSError, ValueError) as exc:
        messagebox.showwarning('无法打开链接', str(exc), parent=parent)


def insert_table(text_widget: tk.Text, rows, max_width: int = 640, palette=None, formatting=None, alignments=None, document_path=None, incremental=False, cancelled=None):
    """Embed readable cells in Text; a horizontal scrollbar handles wide tables.

    The returned outer frame is parented to text_widget and must not be destroyed
    while the document is displayed. Large cell contents wrap at a sensible width.
    """
    if not isinstance(rows, (list, tuple)) or not rows or len(rows) > MAX_TABLE_ROWS:
        raise RichMarkdownError('表格行数不合法')
    if not 120 <= max_width <= 4096: raise RichMarkdownError('表格宽度不合法')
    columns = max(len(row) for row in rows)
    if not 1 <= columns <= MAX_TABLE_COLUMNS: raise RichMarkdownError('表格列数不合法')
    if sum(len(row) for row in rows) > MAX_TABLE_CELLS: raise RichMarkdownError(f'表格单元格超过 {MAX_TABLE_CELLS}，保留原文')
    if any(not isinstance(cell, str) or len(cell) > MAX_CELL_CHARS for row in rows for cell in row):
        raise RichMarkdownError('表格单元格不合法')
    from themes import THEMES, DEFAULT_THEME
    p = palette or THEMES[DEFAULT_THEME]
    outer = tk.Frame(text_widget, bg=p['surface'])
    canvas = tk.Canvas(outer, bg=p['surface'], highlightthickness=0, width=max_width, height=40)
    scroll = ttk.Scrollbar(outer, orient='horizontal', command=canvas.xview, style='File.Horizontal.TScrollbar')
    canvas.configure(xscrollcommand=scroll.set)
    canvas.pack(side='top', fill='x', expand=True)
    scroll.pack(side='bottom', fill='x')
    grid = tk.Frame(canvas, bg=p['border'])
    canvas.create_window(0, 0, anchor='nw', window=grid)
    font = tkfont.Font(root=text_widget, family='Microsoft YaHei UI', size=10)
    widths = []
    # A sample bounds measuring work on Tk's thread even for huge tables.
    width_sample = max(10, min(100, 300 // columns))
    width_rows = rows[:width_sample]
    width_formatting = formatting[:width_sample] if formatting else None
    for col in range(columns):
        # Width is capped below at 320px, so measuring multi-kilobyte cells
        # is unnecessary and can stall the Tk thread on long documents.
        width = max((font.measure(line[:160]) for row in width_rows if col < len(row) for line in row[col].split('\n')[:20]), default=0)
        if width_formatting:
            for parts in (row[col] for row in width_formatting if col < len(row)):
                for part in parts:
                    if isinstance(part, dict) and part.get('kind') == 'image':
                        width = max(width, min(280, part['image'].width))
        widths.append(max(70, min(320, width + 20)))
    def add_cell(r, c):
        row = rows[r]
        value = row[c] if c < len(row) else ''
        align = (alignments[c] if alignments and c < len(alignments) else 'left')
        align = align if align in ('left', 'center', 'right') else 'left'
        anchor = {'left':'nw','center':'n','right':'ne'}[align]
        fragments = formatting[r][c] if formatting and r < len(formatting) and c < len(formatting[r]) else []
        if fragments and any(isinstance(part, dict) or part[1] for part in fragments):
            import math
            lines = sum(max(1, math.ceil(font.measure(line) / max(1, widths[c]-16))) for line in value.split('\n'))
            label = tk.Text(grid, font=('Microsoft YaHei UI', 10, 'bold' if r == 0 else 'normal'),
                            bg=p['control'] if r == 0 else p['surface'], fg=p['text'],
                            width=1, height=max(1, lines), padx=8, pady=5,
                            borderwidth=0, highlightthickness=0, wrap='word', cursor='arrow')
            label.tag_configure('strong', font=('Microsoft YaHei UI', 10, 'bold'))
            label.tag_configure('em', font=('Microsoft YaHei UI', 10, 'italic'))
            label.tag_configure('strike', overstrike=True)
            label.tag_configure('code', font=('Consolas', 10), foreground=p['code'])
            label.tag_configure('link', foreground=p['link'], underline=True)
            label.tag_configure('alignment', justify=align)
            label._rich_images = []
            label._zoom_sources = []
            label._zoom_image_applied = {}
            label._zoom_photo_refs = {}
            targets = []
            for part in fragments:
                if isinstance(part, dict):
                    from PIL import ImageTk, ImageOps
                    image = part['image']
                    if part.get('role') == 'formula':
                        mask = image.convert('L').point(lambda value: max(0, min(255, (value - 33) * 255 // 192)))
                        image = ImageOps.colorize(mask, black=p['control'] if r == 0 else p['surface'], white=p['text'])
                    image = image.copy(); image.thumbnail((max(40, widths[c]-20), 180))
                    photo = ImageTk.PhotoImage(image, master=label); label._rich_images.append(photo)
                    image_name = label.image_create('end', image=photo, padx=2, pady=2)
                    label._zoom_sources.append((image_name, image))
                    # Tk text heights are lines, not pixels.
                    label.configure(height=max(int(label.cget('height')), (image.height + 18) // 19))
                    continue
                fragment, tags = part
                href = next((t[5:] for t in tags if t.startswith('href@')), None)
                tags = tuple(t for t in tags if not t.startswith('href@'))
                if href:
                    unique = f'link_target_{len(targets)}'; targets.append(href)
                    bind_selectable_link(label, unique, lambda url=href: _open_link(url, document_path, label, text_widget))
                    tags += (unique,)
                label.insert('end', fragment, tags + ('alignment',))
            if targets:
                label.configure(takefocus=True)
                selected = [0]
                def select_link(event=None, delta=0):
                    selected[0] = (selected[0] + delta) % len(targets)
                    for idx in range(len(targets)):
                        label.tag_configure(f'link_target_{idx}', background=p['selected'] if idx == selected[0] else '')
                    return 'break'
                label.bind('<FocusIn>', select_link)
                label.bind('<Left>', lambda event: select_link(event, -1))
                label.bind('<Right>', lambda event: select_link(event, 1))
                label.bind('<Return>', lambda event: _open_link(targets[selected[0]], document_path, label, text_widget))
            else:
                label.configure(takefocus=False)
            def traverse_cell(event, reverse=False):
                switch = getattr(text_widget, '_workspace_switch', None)
                if switch is not None and switch(event) == 'break':
                    return 'break'
                target = label.tk_focusPrev() if reverse else label.tk_focusNext()
                if target is not None: target.focus_set()
                return 'break'
            label.bind('<Tab>', traverse_cell)
            label.bind('<Shift-Tab>', lambda event: traverse_cell(event, True))
            back = getattr(text_widget, '_reading_back', None)
            if back is not None:
                label.bind('<BackSpace>', back, add='+')
                label.bind('<Escape>', back, add='+')
            # Override Text's Ctrl+PageUp/Down horizontal scrolling before its
            # class binding; app dispatches to the focused or visible table.
            def table_key(event, delta):
                callback = getattr(text_widget, '_table_page_shortcut', None)
                return callback(event, delta) if callback is not None else None
            label.bind('<Control-Prior>', lambda event: table_key(event, -1))
            label.bind('<Control-Next>', lambda event: table_key(event, 1))
            label._zoom_original_lines = int(label.cget('height'))
            label._zoom_geometry = lambda: update_geometry()
            label.configure(state='disabled')
            install_readonly_selection(label, p)
        else:
            label = tk.Label(grid, text=value, font=('Microsoft YaHei UI', 10, 'bold' if r == 0 else 'normal'),
                             bg=p['control'] if r == 0 else p['surface'], fg=p['text'],
                             anchor=anchor, justify=align, padx=8, pady=5, wraplength=widths[c]-16)
            # Keep ordinary cells lightweight. Only the cell the user touches
            # gains a Text overlay, so large tables do not allocate hundreds
            # of full Text widgets merely to make their contents selectable.
            def activate_cell(event, cell=label, content=value, justification=align):
                editor = getattr(cell, '_selection_text', None)
                if editor is None:
                    editor = tk.Text(cell, font=cell.cget('font'), bg=cell.cget('bg'), fg=cell.cget('fg'),
                                     padx=8, pady=5, borderwidth=0, highlightthickness=0, wrap='word')
                    editor.insert('1.0', content)
                    editor.tag_configure('alignment', justify=justification)
                    editor.tag_add('alignment', '1.0', 'end')
                    editor.configure(state='disabled')
                    install_readonly_selection(editor, p)
                    editor.place(x=0, y=0, relwidth=1, relheight=1)
                    cell._selection_text = editor
                editor.focus_set()
                editor.event_generate('<ButtonPress-1>', x=event.x, y=event.y, when='now')
                return 'break'
            def forward_selection(event, sequence, cell=label):
                editor = getattr(cell, '_selection_text', None)
                if editor is not None:
                    editor.event_generate(sequence, x=event.x, y=event.y, when='now')
                return 'break'
            label.bind('<ButtonPress-1>', activate_cell)
            label.bind('<B1-Motion>', lambda event: forward_selection(event, '<B1-Motion>'))
            label.bind('<ButtonRelease-1>', lambda event: forward_selection(event, '<ButtonRelease-1>'))
        label.grid(row=r, column=c, sticky='nsew', padx=1, pady=1)
        grid.columnconfigure(c, minsize=widths[c])
    def update_geometry():
        grid.update_idletasks()
        width, height = grid.winfo_reqwidth(), grid.winfo_reqheight()
        canvas.configure(scrollregion=(0, 0, width, height), width=min(max_width, width), height=height)

    text_widget.window_create('end', window=outer)
    text_widget.insert('end', '\n')
    paged = len(rows) * columns > FULL_TABLE_CELLS or len(rows) > 200
    rows_per_page = max(1, min(MAX_PAGE_ROWS, PAGE_TABLE_CELLS // columns - 1))
    page_count = max(1, (max(0, len(rows) - 1) + rows_per_page - 1) // rows_per_page) if paged else 1
    pending = [None]
    page_epoch = [0]
    outer._table_page = 0
    outer._table_page_count = page_count
    if paged:
        controls = tk.Frame(outer, bg=p['surface'])
        controls.pack(side='top', fill='x', before=canvas)
        status = tk.Label(controls, bg=p['surface'], fg=p['text'], anchor='w')
        previous = tk.Button(controls, text='上一页 (Ctrl+PgUp)', takefocus=True)
        following = tk.Button(controls, text='下一页 (Ctrl+PgDn)', takefocus=True)
        previous.pack(side='left'); following.pack(side='left'); status.pack(side='left', padx=8)
    def cancel_pending(event):
        if event.widget is outer and pending[0] is not None:
            try: outer.after_cancel(pending[0])
            except tk.TclError: pass
            pending[0] = None
    outer.bind('<Destroy>', cancel_pending, add='+')
    def batch(positions, epoch, start=0):
        pending[0] = None
        if not outer.winfo_exists() or epoch != page_epoch[0] or (cancelled and cancelled()): return
        end = min(start + 8, len(positions))
        for r, c in positions[start:end]: add_cell(r, c)
        update_geometry()
        if end < len(positions): pending[0] = outer.after(1, lambda: batch(positions, epoch, end))
    def show_page(index):
        if cancelled and cancelled(): return
        index = max(0, min(page_count - 1, index))
        if pending[0] is not None:
            outer.after_cancel(pending[0]); pending[0] = None
        page_epoch[0] += 1
        for child in grid.winfo_children(): child.destroy()
        outer._table_page = index
        selected = ([0] + list(range(1 + index * rows_per_page,
                                     min(len(rows), 1 + (index + 1) * rows_per_page)))) if paged else list(range(len(rows)))
        # Grid coordinates are page-relative; original row identity is retained
        # for formatting, colours and resource/link callbacks.
        positions = [(r, c) for r in selected for c in range(columns)]
        if paged:
            status.config(text=f'表格第 {index + 1} / {page_count} 页 · 共 {len(rows)-1} 行（每页重复表头）')
            previous.config(state='normal' if index else 'disabled')
            following.config(state='normal' if index + 1 < page_count else 'disabled')
        if incremental:
            batch(positions, page_epoch[0])
        else:
            for r, c in positions: add_cell(r, c)
            update_geometry()
    outer._show_table_page = show_page
    if paged:
        previous.config(command=lambda: show_page(outer._table_page - 1))
        following.config(command=lambda: show_page(outer._table_page + 1))
    show_page(0)
    return outer


if __name__ == '__main__':
    import json, sys
    if len(sys.argv) != 2 or sys.argv[1] != '--formula-worker':
        raise SystemExit('unsupported mode')
    try:
        request = json.loads(sys.stdin.buffer.read(65536).decode('utf-8'))
        output = _formula_worker(request['items'], Path(request['dist']))
        sys.stdout.buffer.write(json.dumps(output).encode('utf-8'))
    except Exception as exc:
        sys.stderr.write(str(exc))
        raise SystemExit(1)
