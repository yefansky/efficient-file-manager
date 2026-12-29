"""Read-only Markdown preview: bounded local resources and visible fallbacks."""
from __future__ import annotations
import io
import json
import ntpath
import os
import re
import threading
import time
from pathlib import Path
from urllib.parse import unquote, urlsplit
from markdown_it import MarkdownIt
from PIL import Image, ImageTk, ImageOps, UnidentifiedImageError
from markdown_math_table import extract_table, insert_table, RichMarkdownError, _open_link
from readonly_text import bind_selectable_link
from code_highlight import prepare_highlight, apply_highlight, MAX_HIGHLIGHT_SPANS, MAX_HIGHLIGHT_CHARS

FENCE_EXTENSIONS = {'python':'.py', 'py':'.py', 'cpp':'.cpp', 'c++':'.cpp', 'c':'.c',
                    'lua':'.lua', 'js':'.js', 'javascript':'.js', 'jsx':'.jsx',
                    'ts':'.ts', 'typescript':'.ts', 'tsx':'.tsx', 'html':'.html',
                    'css':'.css', 'json':'.json', 'rust':'.rs', 'rs':'.rs',
                    'sh':'.sh', 'bash':'.sh', 'sql':'.sql', 'xml':'.xml',
                    'yaml':'.yaml', 'yml':'.yml', 'toml':'.toml'}

MAX_IMAGE_BYTES = 12 * 1024 * 1024
MAX_IMAGE_PIXELS = 16_000_000
MAX_RICH_ITEMS = 24
MAX_DIAGRAMS = 4
_DIAGRAM_LOCK = threading.Lock()
_DIAGRAM_CACHE = {}
INLINE_MATH = re.compile(r'(?<!\\)\$(?!\$)([^\n$]{1,512}?)(?<!\\)\$')


def markdown_segments(source, document_path=None, *, cancelled=None):
    parser = MarkdownIt('commonmark', {'html': False}).enable(['table', 'strikethrough'])
    if cancelled and len(source) > 4096:
        # A single parse can process thousands of paragraphs before returning.
        # Yield between rules without splitting the source (lists, fences and
        # reference links can span the entire document).
        class Superseded(Exception):
            pass
        calls, last_yield = 0, time.perf_counter()
        def checkpoint(*args):
            nonlocal calls, last_yield
            calls += 1
            if calls % 64 == 0:
                if cancelled():
                    raise Superseded
                if time.perf_counter()-last_yield >= .004:
                    time.sleep(.001)
                    last_yield = time.perf_counter()
            return False
        parser.block.ruler.before('table', 'check_request', checkpoint)
        parser.inline.ruler.before('text', 'check_request', checkpoint)
        try:
            tokens = parser.parse(source)
        except Superseded:
            return []
    else:
        tokens = parser.parse(source)
    output, stack, lists = [], [], []
    link_sequence = [0]
    def add(text, extra=()):
        if text:
            # Rich blocks carry positional metadata consumed by prepare_markdown;
            # wrapping them in a quote or heading must not hide their type.
            tags = tuple(extra) if extra and extra[0].startswith('__') else tuple(stack) + tuple(extra)
            output.append((text, tags))
    def add_text(text, marks):
        start = 0
        for match in INLINE_MATH.finditer(text):
            add(text[start:match.start()], marks)
            add(match.group(1), ('__formula_inline__',))
            start = match.end()
        add(text[start:], marks)
    def inline(children):
        marks = []
        for token in children or []:
            if token.type in ('strong_open', 'em_open', 'link_open', 's_open'):
                marks.append({'strong_open':'strong','em_open':'em','link_open':'link','s_open':'strike'}[token.type])
                if token.type == 'link_open':
                    link_sequence[0] += 1
                    marks.extend(('href@' + (token.attrGet('href') or ''), 'linkid@' + str(link_sequence[0])))
                    if document_path is not None: marks.append('linkdoc@' + str(document_path))
            elif token.type in ('strong_close', 'em_close', 'link_close', 's_close'):
                if token.type == 'link_close':
                    while marks and marks[-1] != 'link': marks.pop()
                if marks: marks.pop()
            elif token.type == 'code_inline': add(token.content, tuple(marks) + ('code',))
            elif token.type == 'image':
                alt = token.content or '未命名'
                link_tags = tuple(mark for mark in marks if mark.startswith(('href@', 'linkid@', 'linkdoc@')))
                add('[图片：' + alt + '，预览暂不显示]', ('__image__', token.attrGet('src') or '', alt) + link_tags)
            elif token.type in ('softbreak', 'hardbreak'): add('\n', tuple(marks))
            elif token.type in ('text', 'html_inline'): add_text(token.content, tuple(marks))
    i = 0
    while i < len(tokens):
        if cancelled and i % 256 == 0 and cancelled():
            return []
        token = tokens[i]; typ = token.type
        if typ == 'table_open':
            try:
                rows, i, formatting = extract_table(tokens, i, rich=True)
                add(json.dumps(rows, ensure_ascii=False), ('__table__', json.dumps(formatting, ensure_ascii=False)))
                continue
            except RichMarkdownError as exc:
                add(f'[表格无法渲染：{exc}]\n')
                # Preserve the original table rather than flattening each cell
                # into unrelated paragraphs when limits are exceeded.
                if token.map:
                    lines = source.splitlines(keepends=True)
                    add(''.join(lines[token.map[0]:token.map[1]]), ('codeblock',))
                while i < len(tokens) and tokens[i].type != 'table_close': i += 1
                i += 1
                continue
        elif typ == 'heading_open': stack.append(token.tag)
        elif typ == 'heading_close': stack.pop(); add('\n\n')
        elif typ == 'paragraph_close': add('\n\n')
        elif typ == 'inline':
            stripped = token.content.strip()
            if stripped.startswith('$$') and stripped.endswith('$$') and len(stripped) >= 4:
                add(stripped[2:-2].strip(), ('__formula_block__',))
            else: inline(token.children)
        elif typ in ('fence', 'code_block'):
            if typ == 'fence' and token.info.strip().split(' ', 1)[0].casefold() == 'mermaid':
                add(token.content, ('__mermaid__',))
            else:
                lang = token.info.strip().split(' ', 1)[0].casefold() if typ == 'fence' else ''
                add(token.content + '\n', ('codeblock', 'lang:' + lang) if lang in FENCE_EXTENSIONS else ('codeblock',))
        elif typ in ('bullet_list_open', 'ordered_list_open'): lists.append([typ, int(token.attrGet('start') or 1)])
        elif typ in ('bullet_list_close', 'ordered_list_close'):
            if lists: lists.pop()
        elif typ == 'list_item_open':
            if lists and lists[-1][0] == 'ordered_list_open':
                prefix = str(lists[-1][1]) + '. '; lists[-1][1] += 1
            else: prefix = '• '
            add('  ' * max(0, len(lists) - 1) + prefix)
        elif typ == 'blockquote_open': stack.append('quote')
        elif typ == 'blockquote_close': stack.pop()
        elif typ == 'hr': add('────────────────────\n')
        i += 1
    # CommonMark emits a separate text and softbreak token per line. Collapse
    # adjacent equivalent text runs without crossing rich-resource boundaries:
    # 10,000 ordinary lines should not turn into 20,000 Tk insertions/tags.
    merged, chunks, previous = [], [], None
    def flush():
        if chunks:
            merged.append((''.join(chunks), previous))
            chunks.clear()
    for text, tags in output:
        if tags and tags[0].startswith('__'):
            flush(); previous = None
            merged.append((text, tags))
        else:
            if previous != tags:
                flush(); previous = tags
            chunks.append(text)
    flush()
    return merged


def _load_local_image(source, document_path):
    value = unquote(source.strip())
    if not value or '\x00' in value or value.startswith(('\\\\', '//')):
        raise ValueError('图片路径无效或为网络路径')
    parsed = urlsplit(value)
    if parsed.scheme and not (len(parsed.scheme) == 1 and ntpath.splitdrive(value)[0]):
        raise ValueError('远程或特殊协议图片不会自动加载')
    path = Path(value)
    if not path.is_absolute():
        if document_path is None: raise ValueError('缺少文档位置')
        path = Path(document_path).parent / path
    if str(path).startswith(('\\\\', '//')):
        raise ValueError('网络路径图片不会自动加载')
    if os.name == 'nt':
        import ctypes
        anchor = path.absolute().anchor
        if not anchor or ctypes.windll.kernel32.GetDriveTypeW(str(anchor)) == 4:
            raise ValueError('网络盘图片不会自动加载')
    # Avoid following links or junctions into an unrequested network location.
    for component in (path, *path.parents):
        if component.is_symlink() or (hasattr(os.path, 'isjunction') and os.path.isjunction(component)):
            raise ValueError('图片路径包含链接或重解析点')
    if path.stat().st_size > MAX_IMAGE_BYTES:
        raise ValueError('图片文件超过大小限制')
    with path.open('rb') as stream:
        raw = stream.read(MAX_IMAGE_BYTES + 1)
    if len(raw) > MAX_IMAGE_BYTES: raise ValueError('图片文件超过大小限制')
    try:
        with Image.open(io.BytesIO(raw)) as image:
            if image.width * image.height > MAX_IMAGE_PIXELS: raise ValueError('图片尺寸超过限制')
            image.thumbnail((1100, 800))
            return image.convert('RGBA').copy()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise ValueError(f'图片无法解码：{exc}') from exc


def _render_diagram(source, cancelled=None):
    from mermaid_render import render_mermaid
    while not _DIAGRAM_LOCK.acquire(timeout=0.1):
        if cancelled and cancelled(): raise ValueError('预览已取消')
    try:
        if cancelled and cancelled(): raise ValueError('预览已取消')
        if source not in _DIAGRAM_CACHE:
            png = render_mermaid(source, cancelled=cancelled)
            if len(_DIAGRAM_CACHE) >= 8: _DIAGRAM_CACHE.pop(next(iter(_DIAGRAM_CACHE)))
            _DIAGRAM_CACHE[source] = png
        return _DIAGRAM_CACHE[source]
    finally:
        _DIAGRAM_LOCK.release()


def prepare_markdown(source, document_path=None, cancelled=None):
    """Prepare on a worker thread; network images never fetched."""
    prepared, rich_count, diagram_count, syntax_count, syntax_chars = [], 0, 0, 0, 0
    segments = markdown_segments(source, document_path, cancelled=cancelled)
    formula_items, budget_used = [], 0
    for text, tags in segments:
        if tags and tags[0] in ('__formula_inline__', '__formula_block__', '__image__', '__mermaid__'):
            budget_used += 1
            if budget_used <= MAX_RICH_ITEMS and tags[0] in ('__formula_inline__', '__formula_block__'):
                formula_items.append((text, tags[0] == '__formula_block__'))
        elif tags and tags[0] == '__table__' and len(tags) > 1:
            for row in json.loads(tags[1]).get('cells', []):
                for cell in row:
                    for _, marks in cell:
                        special = next((mark for mark in marks if mark.startswith(('formula@', 'image@'))), None)
                        if special:
                            budget_used += 1
                            if budget_used <= MAX_RICH_ITEMS and special.startswith('formula@'):
                                formula_items.append((special[8:], False))
    formula_items = list(dict.fromkeys(formula_items))[:MAX_RICH_ITEMS]
    formulas = {}
    if formula_items and not (cancelled and cancelled()):
        from markdown_math_table import render_formulas_png
        formulas = dict(zip(formula_items, render_formulas_png(formula_items, cancelled=cancelled)))
    for text, tags in segments:
        if cancelled and cancelled():
            return prepared
        kind = tags[0] if tags and tags[0].startswith('__') else None
        if (len(tags) > 1 and tags[0] == 'codeblock' and tags[1].startswith('lang:')
                and syntax_count < MAX_HIGHLIGHT_SPANS and syntax_chars < MAX_HIGHLIGHT_CHARS):
            syntax_source = text[:MAX_HIGHLIGHT_CHARS - syntax_chars]; syntax_chars += len(syntax_source)
            spans = prepare_highlight('code' + FENCE_EXTENSIONS[tags[1][5:]], syntax_source, cancelled or (lambda: False))
            spans = spans[:MAX_HIGHLIGHT_SPANS - syntax_count]; syntax_count += len(spans)
            prepared.append({'kind':'code', 'text':text, 'spans':spans}); continue
        if not kind:
            prepared.append((text, tags)); continue
        if kind == '__table__':
            metadata = json.loads(tags[1]) if len(tags) > 1 else {}
            for row in metadata.get('cells', []):
                for cell in row:
                    for index, (content, marks) in enumerate(cell):
                        if cancelled and cancelled(): return prepared
                        special = next((mark for mark in marks if mark.startswith(('image@', 'formula@'))), None)
                        if not special: continue
                        rich_count += 1
                        if rich_count > MAX_RICH_ITEMS:
                            cell[index] = (f'{content} [富内容超过 {MAX_RICH_ITEMS} 项]', ('code',)); continue
                        try:
                            if special.startswith('image@'):
                                image = _load_local_image(special[6:], document_path)
                                role = 'graphic'
                            else:
                                png, error = formulas.get((special[8:], False), (None, '公式数量超过限制'))
                                if error or not png: raise ValueError(error or '公式结果为空')
                                with Image.open(io.BytesIO(png)) as obj: image = obj.convert('RGBA').copy()
                                role = 'formula'
                            image.thumbnail((280, 180))
                            cell[index] = {'kind':'image', 'role':role, 'image':image, 'alt':content}
                        except Exception as exc:
                            cell[index] = (f'{content} [无法渲染：{exc}]', ('code',))
            prepared.append({'kind':'table', 'rows':json.loads(text), 'document_path':document_path, **metadata}); continue
        rich_count += 1
        if rich_count > MAX_RICH_ITEMS:
            original = tags[2] + '：' + tags[1] if kind == '__image__' else text
            prepared.append((f'[富内容超过 {MAX_RICH_ITEMS} 项，未渲染：{original}]\n', ())); continue
        try:
            if kind == '__image__':
                image = _load_local_image(tags[1], document_path)
            elif kind == '__mermaid__':
                diagram_count += 1
                if diagram_count > MAX_DIAGRAMS:
                    raise ValueError(f'单篇最多渲染 {MAX_DIAGRAMS} 张 Mermaid 图')
                with Image.open(io.BytesIO(_render_diagram(text, cancelled=cancelled))) as obj:
                    obj.thumbnail((1100, 1600)); image = obj.convert('RGBA').copy()
            else:
                png, error = formulas.get((text, kind == '__formula_block__'), (None, '公式数量超过限制'))
                if error or not png: raise ValueError(error or '公式结果为空')
                with Image.open(io.BytesIO(png)) as obj:
                    obj.thumbnail((1100, 800)); image = obj.convert('RGBA').copy()
            prepared.append({'kind':'image', 'image':image, 'block':kind in ('__mermaid__','__formula_block__'),
                             'role':'formula' if kind in ('__formula_inline__','__formula_block__') else 'graphic',
                             'link_tags': tags[3:] if kind == '__image__' else ()})
        except Exception as exc:
            label = {'__image__':'图片', '__mermaid__':'Mermaid', '__formula_inline__':'公式', '__formula_block__':'公式'}[kind]
            original = f'{tags[2]}（{tags[1]}）' if kind == '__image__' else text
            prepared.append((f'[{label}无法渲染：{original}；{exc}]', ('code',)))
    return prepared


def text_while_loading(source):
    """Show text promptly while slower images and diagrams render."""
    output = []
    for text, tags in markdown_segments(source):
        kind = tags[0] if tags and tags[0].startswith('__') else None
        if kind == '__table__':
            for row in json.loads(text): output.append((' | '.join(row) + '\n', ()))
        elif kind == '__image__': output.append((f'[图片：{tags[2]}，加载中…]', ()))
        elif kind == '__mermaid__': output.append(('[Mermaid 渲染中…]\n', ()))
        elif kind in ('__formula_inline__', '__formula_block__'): output.append((f'${text}$', ('code',)))
        else: output.append((text, tags))
    return output


def render_markdown(widget, segments, palette=None, *, incremental=False, cancelled=None):
    """Apply prepared blocks to Tk on its owning thread."""
    old_job = getattr(widget, '_body_render_job', None)
    if old_job:
        try: widget.after_cancel(old_job)
        except Exception: pass
        widget._body_render_job = None
    if not getattr(widget, '_body_render_destroy_bound', False):
        def cancel_on_destroy(event):
            if event.widget is widget and getattr(widget, '_body_render_job', None):
                try: widget.after_cancel(widget._body_render_job)
                except Exception: pass
                widget._body_render_job = None
        widget.bind('<Destroy>', cancel_on_destroy, add='+')
        widget._body_render_destroy_bound = True
    for window in getattr(widget, '_rich_windows', []):
        if window.winfo_exists(): window.destroy()
    widget._rich_windows = []
    widget._rich_images = []
    widget._zoom_sources = []
    widget._zoom_image_applied = {}
    widget._zoom_photo_refs = {}
    from themes import THEMES, DEFAULT_THEME
    p = palette or THEMES[DEFAULT_THEME]
    apply_highlight(widget, [], p)
    # Both readers use this base tag instead of inheriting their Text widget's
    # font (the preview defaults to TkFixedFont). Tag only rendered content so
    # reusing the preview for plain text or folders keeps its original style.
    widget.tag_configure('markdown_body', font=('Microsoft YaHei UI', 10),
                         spacing1=2, spacing2=4, spacing3=2)
    widget.tag_lower('markdown_body')
    for level, size in enumerate((21, 18, 16, 14, 13, 12), 1):
        widget.tag_configure(f'h{level}', font=('Microsoft YaHei UI', size, 'bold'), foreground=p['text'], spacing1=8)
    widget.tag_configure('strong', font=('Microsoft YaHei UI', 10, 'bold'))
    widget.tag_configure('em', font=('Microsoft YaHei UI', 10, 'italic'))
    widget.tag_configure('strike', overstrike=True)
    widget.tag_configure('code', font=('Consolas', 10), foreground=p['code'])
    widget.tag_configure('codeblock', font=('Consolas', 10), background=p['codeblock'], lmargin1=12, lmargin2=12)
    widget.tag_configure('quote', foreground=p['muted'], lmargin1=16, lmargin2=16)
    widget.tag_configure('link', foreground=p['link'], underline=True)
    # Discard tags and handlers from the previous document, including URLs.
    for tag in getattr(widget, '_body_link_tags', ()): widget.tag_delete(tag)
    widget._body_link_tags = []
    link_targets = []
    link_by_id = {}
    def link_tag(tags):
        href = next((tag[5:] for tag in tags if tag.startswith('href@')), None)
        identity = next((tag[7:] for tag in tags if tag.startswith('linkid@')), None)
        document = next((tag[8:] for tag in tags if tag.startswith('linkdoc@')), None)
        if not href or not identity: return None
        if identity not in link_by_id:
            tag = 'body_link_' + str(len(link_targets))
            link_by_id[identity] = tag
            link_targets.append((tag, href, document))
            widget._body_link_tags.append(tag)
            bind_selectable_link(widget, tag, lambda url=href, path=document: _open_link(url, path, widget, widget))
        return link_by_id[identity]
    width = widget.winfo_width()
    content_width = max(240, min(1100, width - 32)) if width > 1 else 640
    def insert_block(block):
        if isinstance(block, dict) and block['kind'] == 'code':
            start = widget.index('end-1c')
            widget.insert('end', block['text'], ('codeblock',))
            apply_highlight(widget, block['spans'], p, origin=start, reset=False)
        elif isinstance(block, dict) and block['kind'] == 'image':
            if block.get('block'): widget.insert('end', '\n')
            image = block['image']
            if block.get('role') == 'formula':
                mask = image.convert('L').point(lambda value: max(0, min(255, (value - 33) * 255 // 192)))
                image = ImageOps.colorize(mask, black=p['field'], white=p['text'])
            if image.width > content_width:
                image = image.copy()
                image.thumbnail((content_width, 1600))
            photo = ImageTk.PhotoImage(image, master=widget)
            widget._rich_images.append(photo)
            start = widget.index('end-1c')
            image_name = widget.image_create('end', image=photo, padx=3, pady=3)
            widget._zoom_sources.append((image_name, image))
            tag = link_tag(block.get('link_tags', ()))
            if tag: widget.tag_add(tag, start, 'end-1c')
            if block.get('block'): widget.insert('end', '\n')
        elif isinstance(block, dict) and block['kind'] == 'fast_table':
            from large_markdown import insert_fast_table
            widget._rich_windows.append(insert_fast_table(widget, block, content_width, incremental=incremental))
        elif isinstance(block, dict) and block['kind'] == 'table':
            try: widget._rich_windows.append(insert_table(widget, block['rows'], max_width=content_width, palette=p,
                                                          formatting=block.get('cells'), alignments=block.get('alignments'),
                                                          document_path=block.get('document_path'), incremental=incremental,
                                                          cancelled=cancelled))
            except (ValueError, RichMarkdownError) as exc:
                widget.insert('end', f'[表格无法渲染：{exc}]\n', ('code',))
                for row in block['rows']: widget.insert('end', ' | '.join(row) + '\n')
        else:
            text, tags = block
            tag = link_tag(tags)
            visible_tags = tuple(item for item in tags if not item.startswith(('href@', 'linkid@', 'linkdoc@')))
            widget.insert('end', text, visible_tags + ((tag,) if tag else ()))
    widget._body_link_targets = link_targets
    selected = [-1]
    def select_link(event=None, delta=1):
        if not link_targets: return
        next_index = (selected[0] + delta) % len(link_targets) if selected[0] >= 0 else (0 if delta > 0 else len(link_targets) - 1)
        if selected[0] >= 0: widget.tag_configure(link_targets[selected[0]][0], background='')
        selected[0] = next_index
        tag = link_targets[next_index][0]
        widget.tag_configure(tag, background=p['selected'])
        ranges = widget.tag_ranges(tag)
        if ranges: widget.see(ranges[0])
        return 'break'
    def open_selected(event=None):
        if selected[0] < 0: return
        _, href, document = link_targets[selected[0]]
        _open_link(href, document, widget, widget)
        return 'break'
    def focus_out(event=None):
        if selected[0] >= 0: widget.tag_configure(link_targets[selected[0]][0], background='')
        selected[0] = -1
    # Tab belongs to workspace focus navigation; links have dedicated keys.
    if not hasattr(widget, '_workspace_switch'):
        def focus_previous(event):
            previous = widget.tk_focusPrev()
            if previous is not None: previous.focus_set()
            return 'break'
        widget.bind('<Shift-Tab>', focus_previous)
    widget.bind('<Alt-Right>', lambda event: select_link(event, 1))
    widget.bind('<Alt-Left>', lambda event: select_link(event, -1))
    widget.bind('<Return>', open_selected)
    widget.bind('<FocusOut>', focus_out)

    # Yield between batches so dense documents never monopolize the event loop.
    widget._body_render_epoch = getattr(widget, '_body_render_epoch', 0) + 1
    render_epoch = widget._body_render_epoch
    def render_batch(start):
        widget._body_render_job = None
        if not widget.winfo_exists() or widget._body_render_epoch != render_epoch or (cancelled and cancelled()):
            return
        old_state = str(widget.cget('state'))
        if old_state == 'disabled': widget.configure(state='normal')
        try:
            end = min(start + (40 if incremental else len(segments)), len(segments))
            body_start = widget.index('end-1c')
            deadline = time.perf_counter() + .006
            for i in range(start, end):
                insert_block(segments[i])
                if incremental and time.perf_counter() >= deadline:
                    end = i + 1
                    break
            widget.tag_add('markdown_body', body_start, 'end-1c')
        finally:
            if old_state == 'disabled' and widget.winfo_exists(): widget.configure(state='disabled')
        if end < len(segments): widget._body_render_job = widget.after(1, lambda: render_batch(end))
    if segments: render_batch(0)
