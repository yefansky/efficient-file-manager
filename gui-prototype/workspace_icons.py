"""Original workspace pictograms on a shared 24-unit grid. No shell or file lookups."""
import math
import os
from functools import lru_cache
from pathlib import Path

try:
    from PIL import Image, ImageDraw, ImageFont, ImageTk
except ImportError:
    Image = None


# Names, unlike glyph numbers, describe the actual command in each location.
EXTENSIONS = {
    'text': 'txt log rtf ini cfg conf info nfo',
    'markdown': 'md markdown mdown mdx rst',
    'word': 'doc docx docm odt wps',
    'sheet': 'csv tsv xls xlsx xlsm ods et tab',
    'slides': 'ppt pptx pptm odp dps key',
    'pdf': 'pdf',
    'image': 'png jpg jpeg gif bmp webp tiff tif ico heic avif dng raw',
    'design': 'svg fig psd ai eps sketch xd afdesign',
    'audio': 'mp3 wav flac ogg opus wma aac m4a aif midi mid',
    'video': 'mp4 mkv mov webm avi wmv mpeg mpg m4v flv',
    'archive': 'zip 7z rar tar tgz gz bz2 xz zst cab iso',
    'code': 'py pyw js jsx ts tsx mjs c cc cpp h hpp cs rs go rb java php swift lua sh vue html htm css scss sql',
    'data': 'json jsonl yml yaml xml toml ipynb',
    'terminal': 'ps1 bat cmd vbs',
    'app': 'exe msi msix apk appx dmg',
    'font': 'otf ttf ttc woff woff2',
    'link': 'lnk url webloc',
    'model': 'obj gltf glb stl fbx blend dae',
}
_KINDS = {'.' + ext: kind for kind, group in EXTENSIONS.items() for ext in group.split()}
TYPE_NAMES = {
    'folder': '文件夹', 'text': '文本', 'markdown': 'Markdown', 'word': '文档',
    'sheet': '表格', 'slides': '演示文稿', 'pdf': 'PDF', 'image': '图片', 'design': '设计稿',
    'audio': '音频', 'video': '视频', 'archive': '压缩包', 'code': '代码', 'data': '数据',
    'terminal': '脚本', 'app': '应用程序', 'font': '字体', 'link': '快捷方式', 'model': '模型',
}


def file_kind(entry):
    return 'folder' if entry.is_dir else _KINDS.get(entry.path.suffix.casefold(), 'file')


def type_name(entry):
    kind = file_kind(entry)
    return TYPE_NAMES.get(kind) or entry.path.suffix[1:9].upper() or '文件'


class Pen:
    """Draw with round line caps and a consistent optical footprint at small sizes."""
    def __init__(self, color):
        self.color = color
        self.tile = Image.new('RGBA', (192, 192))
        self.draw = ImageDraw.Draw(self.tile)

    def line(self, *points, color=None, width=2):
        points = [(round(x*8), round(y*8)) for x, y in points]
        ink = color or self.color
        self.draw.line(points, fill=ink, width=round(width*8), joint='curve')
        r = round(width*4)
        for x, y in (points[0], points[-1]):
            self.draw.ellipse((x-r, y-r, x+r, y+r), fill=ink)

    def rect(self, x, y, right, bottom, radius=2, fill=None, width=2):
        self.draw.rounded_rectangle(tuple(round(t*8) for t in (x, y, right, bottom)),
                                    round(radius*8), fill=fill, outline=None if fill else self.color,
                                    width=round(width*8))

    def circle(self, x, y, radius, fill=None, width=2):
        self.draw.ellipse(tuple(round(t*8) for t in (x-radius, y-radius, x+radius, y+radius)),
                          fill=fill, outline=None if fill else self.color, width=round(width*8))

    def shape(self, color, *points):
        self.draw.polygon([(round(x*8), round(y*8)) for x, y in points], fill=color)

    def finish(self, size):
        return self.tile.resize((size, size), Image.LANCZOS)


@lru_cache(maxsize=256)
def symbol(name, color, size):
    pen = Pen(color)
    line, rect, dot = pen.line, pen.rect, pen.circle
    if name == 'list':
        for y in (5, 12, 19):
            dot(4, y, 1.55, color)
            line((9, y), (21, y))
    elif name == 'shelf':
        line((2, 8), (12, 3), (22, 8), (12, 13), (2, 8))
        for y in (12, 16):
            line((2.5, y), (12, y+5), (21.5, y))
    elif name in ('single', 'dual'):
        rect(1.5, 3, 22.5, 21, 3.5)
        if name == 'dual':
            line((12, 4), (12, 20))
        for y in (9, 14):
            line((5.5, y), (8.5 if name == 'dual' else 18.5, y), width=1.6)
            if name == 'dual':
                line((15.5, y), (18.5, y), width=1.6)
    elif name == 'preview':
        rect(1, 3, 23, 21, 4)
        line((10, 5), (10, 19))
        for y in (8, 12, 16):
            line((5.5, y), (6.5, y), width=1.6)
        rect(13, 7, 20, 17, 1, color+'40')
    elif name == 'return':
        line((9, 5), (3, 11), (9, 17))
        line((4, 11), (16, 11))
        pen.draw.arc((11*8, 11*8, 22*8, 22*8), 270, 360, fill=color, width=16)
        line((21, 16), (21, 20))
    elif name == 'switch':
        line((3, 7), (21, 7), (17, 3))
        line((21, 17), (3, 17), (7, 21))
    elif name == 'copy':
        rect(8, 8, 22, 22, 3.8)
        line((5, 16), (4, 16), (3, 15), (3, 5), (5, 3), (15, 3), (16, 4), (16, 5))
    elif name == 'move':
        line((2, 10), (2, 5), (3.5, 3.5), (9, 3.5), (12, 6.5), (20, 6.5),
             (22, 8), (22, 19), (20, 21), (4, 21), (2, 19))
        line((1.5, 14), (15, 14))
        line((11, 10), (15, 14), (11, 18))
    elif name == 'compare':
        line((8, 4), (5, 4), (3, 6), (3, 18), (5, 20), (8, 20))
        line((16, 4), (19, 4), (21, 6), (21, 18), (19, 20), (16, 20))
        line((12, 2), (12, 22))
        line((6.5, 12), (8, 12))
        line((16, 12), (17.5, 12))
        line((16.75, 11), (16.75, 13))
    elif name == 'keyboard':
        rect(.5, 4, 23.5, 20, 3.5)
        for y in (8.5, 12):
            for x in (5, 8.5, 12, 15.5, 19):
                dot(x, y, 1.1, color)
        line((8, 16), (16, 16))
    elif name == 'console':
        rect(1, 3, 23, 21, 4)
        line((6, 8), (10, 12), (6, 16))
        line((13, 16), (17, 16))
    elif name == 'plugins':
        for x, y in ((2, 2), (2, 14), (14, 14)):
            rect(x, y, x+8, y+8, 2.3)
        line((18, 2.5), (18, 9.5))
        line((14.5, 6), (21.5, 6))
    elif name == 'settings':
        dot(12, 12, 8.8)
        dot(12, 12, 3.8, width=1.9)
        for i in range(8):
            x, y = math.cos(i*math.pi/4), math.sin(i*math.pi/4)
            line((12+x*8, 12+y*8), (12+x*10, 12+y*10), width=2.8)
    elif name == 'tabs':
        rect(6, 2, 22, 18, 4)
        line((2.5, 8), (2.5, 19), (5, 21.5), (16, 21.5))
    elif name == 'search':
        dot(10, 10, 8)
        line((16, 16), (21.5, 21.5), width=2.3)
    elif name == 'filter':
        for y, x in ((6, 8), (18, 16)):
            line((2, y), (x-3, y))
            line((x+3, y), (22, y))
            dot(x, y, 3.6)
    elif name == 'open':
        line((3, 17), (3, 5), (9, 5), (12, 8), (20, 8))
        line((3, 20), (6, 11.5), (22, 11.5), (19, 20), (3, 20))
    elif name == 'external':
        line((12, 4), (5, 4), (3, 6), (3, 19), (5, 21), (18, 21), (20, 19), (20, 12))
        line((10, 14), (21, 3), (14, 3))
        line((21, 3), (21, 10))
    elif name == 'paste':
        rect(3, 4, 21, 23, 3)
        rect(8, 1, 16, 7, 2.5, color)
        for y in (11, 16):
            line((8, y), (16, y))
    elif name == 'cut':
        dot(6, 6, 4)
        dot(6, 18, 4)
        line((9, 8), (21, 19))
        line((9, 16), (21, 5))
    elif name in ('trash', 'delete'):
        line((3, 6), (21, 6))
        line((9, 3), (15, 3))
        line((5, 6), (6.5, 20), (8, 21), (16, 21), (17.5, 20), (19, 6))
        if name == 'delete':
            line((10, 11), (14, 16))
            line((14, 11), (10, 16))
        else:
            for x in (10, 14):
                line((x, 11), (x, 16))
    elif name == 'pin':
        line((8, 3), (16, 3), (16, 9), (20, 14), (4, 14), (8, 9), (8, 3))
        line((12, 14), (12, 22))
    elif name == 'clear':
        line((5, 5), (19, 19))
        line((5, 19), (19, 5))
    elif name == 'refresh':
        pen.draw.arc((2*8, 2*8, 22*8, 22*8), 34, 320, fill=color, width=16)
        line((20, 2), (20, 8), (14, 8))
    elif name == 'info':
        dot(12, 12, 10.5)
        dot(12, 7.5, 1.3, color)
        line((12, 11.5), (12, 17))
    elif name == 'more':
        for x in (4, 12, 20):
            dot(x, 12, 1.8, color)
    elif name == 'up':
        line((4.5, 11.5), (12, 4), (19.5, 11.5))
        line((12, 5), (12, 21))
    elif name == 'parent':
        line((9, 4), (3, 10), (9, 16))
        line((4, 10), (17, 10), (20, 13), (20, 19))
    elif name == 'right':
        line((9, 5), (16, 12), (9, 19), width=2.6)
    elif name in ('expand', 'collapse'):
        a, b = (9, 16) if name == 'expand' else (16, 9)
        line((5, a), (12, b), (19, a), width=2.8)
    else:
        raise ValueError(f'Unknown workspace command {name!r}')
    return pen.finish(size)


def folder(pen, tint):
    back, mid, front = {
        'amber': ('#cf8331', '#e8a03b', '#f3b653'),
        'jade': ('#126359', '#228479', '#389e8b'),
    }[tint]
    pen.rect(1, 3, 10, 11, 2.4, back)
    pen.shape(back, (8, 3), (9, 3), (13, 6), (8, 7))
    pen.rect(1, 5.6, 23, 21, 2.7, mid)
    pen.rect(3, 7, 21, 13, 1, '#fff9ec')
    pen.rect(1, 9, 23, 21.3, 3, front)
    pen.line((3.3, 9.5), (20.7, 9.5), color='#ffffff50', width=.65)
    pen.line((4, 20.9), (20, 20.9), color=mid, width=.55)


@lru_cache(maxsize=128)
def artwork(kind, size):
    """Each type has a distinct silhouette or inner mark, independent of hue."""
    pen = Pen('#ffffff')
    white = '#ffffff'
    rect, shape, line, dot = pen.rect, pen.shape, pen.line, pen.circle
    if kind in ('folder', 'brand'):
        folder(pen, 'jade' if kind == 'brand' else 'amber')
        if kind == 'brand':
            line((6, 14), (13, 14), width=1.7)
            line((6, 17), (10.5, 17), width=1.7)
            rect(16, 3, 21.5, 8, 1.8, '#efb557')
    elif kind == 'image':
        rect(1, 3, 23, 21, 4, '#7973c6')
        dot(16.5, 8.5, 2, '#ffe29e')
        shape('#d9ceff', (4, 18), (10.5, 18), (16, 12.5), (20.5, 18))
        shape(white, (3.5, 18), (9, 10), (15.5, 18))
    elif kind == 'video':
        rect(1, 3, 23, 21, 4, '#9a66b4')
        shape(white, (9, 7), (17, 12), (9, 17))
    elif kind == 'audio':
        rect(2, 2, 22, 22, 6, '#d65b80')
        line((10.5, 16), (10.5, 8), (17, 6.5), (17, 14))
        dot(8.5, 16, 2.7, white)
        dot(15, 14, 2.7, white)
    elif kind == 'archive':
        rect(2, 6, 22, 21, 3, '#b47a48')
        rect(1, 3, 23, 8, 2, '#d79d59')
        for i in range(5):
            x = 10 if i % 2 else 12
            rect(x, 3+i*2, x+2, 5+i*2, .25, '#fff1c8')
        rect(9.4, 13.5, 14.6, 18.8, 1.5, width=1.6)
    elif kind in ('app', 'terminal', 'code', 'data', 'link'):
        color = {'code': '#327e93', 'terminal': '#465367', 'app': '#4c87cc',
                 'data': '#5376a5', 'link': '#528ec2'}[kind]
        rect(1, 2.5, 23, 21.5, 4, color)
        if kind == 'code':
            line((8, 9), (5, 12), (8, 15))
            line((16, 9), (19, 12), (16, 15))
            line((13, 7.5), (11, 16.5), width=1.6)
        elif kind == 'data':
            for x, delta in ((10, -2.5), (14, 2.5)):
                line((x, 6), (x+delta, 7), (x+delta, 10), (x+2*delta, 12),
                     (x+delta, 14), (x+delta, 17), (x, 18))
        elif kind == 'terminal':
            line((6, 8), (10, 12), (6, 16))
            line((12, 16), (17, 16))
        elif kind == 'link':
            line((6.5, 17.5), (17, 7), width=2.5)
            line((8, 7), (17, 7), (17, 16), width=2.5)
        else:
            for x in (6, 13):
                for y in (6, 13):
                    rect(x, y, x+5, y+5, 1, white)
    elif kind == 'model':
        shape('#6187c5', (2, 6.5), (12, 1), (22, 6.5), (12, 12))
        shape('#3c5f94', (2, 7.5), (11.5, 13), (11.5, 23), (2, 17.5))
        shape('#4d77a9', (22, 7.5), (12.5, 13), (12.5, 23), (22, 17.5))
    else:
        color = {'word': '#457cc5', 'sheet': '#2d9873', 'slides': '#e37845',
                 'markdown': '#527dcc', 'text': '#75889c', 'pdf': '#d35150',
                 'font': '#6a688d', 'design': '#9b6aa9'}.get(kind, '#95a0af')
        rect(3, 1, 21, 23, 3, color)
        shape((0, 0, 0, 0), (14, .8), (21.3, .8), (21.3, 8.1))
        shape('#ffffffa0', (14, 1), (14, 8), (21, 8))
        if kind == 'text':
            for y, end in ((10, 17), (14, 17), (18, 13)):
                line((7, y), (end, y), width=1.6)
        elif kind == 'markdown':
            line((6.5, 18), (6.5, 10.5), (9.5, 14.5), (12.5, 10.5), (12.5, 18))
            line((16.5, 10.5), (16.5, 16.5), width=1.6)
            shape(white, (14, 15), (19, 15), (16.5, 19))
        elif kind == 'word':
            line((6, 10.5), (9, 18.5), (12, 12), (15, 18.5), (18, 10.5))
        elif kind == 'sheet':
            rect(6, 9, 18, 19, 1, width=1.5)
            line((11, 10), (11, 18), width=1.4)
            line((7, 14), (17, 14), width=1.4)
        elif kind == 'slides':
            dot(11.5, 14.5, 5, white)
            shape(color, (11.5, 14.5), (11.5, 8), (18, 8), (18, 14.5))
            shape(white, (13, 13), (13, 9.5), (15.4, 10.3), (17, 13))
        elif kind == 'pdf':
            line((6, 18), (8.5, 18), (11, 14), (12.5, 9), (11, 9), (11.2, 12),
                 (15, 17), (18, 17), (17, 15.5), (12, 15.5), (6, 18), width=1.5)
        elif kind == 'font':
            line((7, 18), (12, 8), (17, 18))
            line((9, 15), (15, 15))
        elif kind == 'design':
            shape(white, (12, 8), (18, 15), (14, 18), (10, 18), (6, 15))
            line((12, 8), (12, 13), color=color, width=1.5)
            dot(12, 14, 1.5, color)
        else:
            line((7, 17), (16, 17), width=1.8)
    return pen.finish(size)


@lru_cache(maxsize=12)
def _face(pixels, bold=False):
    # Use the installed face only, falling back to native widgets if unavailable.
    font = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts' / ('msyhbd.ttc' if bold else 'msyh.ttc')
    return ImageFont.truetype(str(font), pixels, index=0)


@lru_cache(maxsize=96)
def _keycap(key, ink, fill, scale):
    """Keep shortcut legends on the same bitmap and hit target as the action."""
    text = text_tile(key, ink, max(11, round(12*scale)))
    if text is None:
        raise OSError('shortcut font unavailable')
    w, h = text.width + round(10*scale), max(text.height, round(21*scale))
    cap = Image.new('RGBA', (w*3, h*3))
    ImageDraw.Draw(cap).rounded_rectangle((0, 0, w*3-1, h*3-1), round(16*scale), fill=fill)
    cap = cap.resize((w, h), Image.LANCZOS)
    cap.alpha_composite(text, ((w-text.width)//2, (h-text.height)//2))
    return cap


@lru_cache(maxsize=256)
def _control(icon, caption, color, scale, arrow, shortcut=()):
    def px(value):
        return round(value * scale)

    side = px(36)
    size = px(20)
    padding = px(8 if shortcut else 12)
    cap = _keycap(*shortcut, scale) if shortcut else None
    if icon == 'keycap':
        return cap
    glyph = symbol(icon, color, size)
    if not caption:
        width = size + px(15) + cap.width if cap else side
        tile = Image.new('RGBA', (width, side))
        tile.alpha_composite(glyph, (px(5) if cap else (side-size)//2, (side-size)//2))
        if cap:
            tile.alpha_composite(cap, (width-px(5)-cap.width, (side-cap.height)//2))
        return tile
    face = _face(px(14)*4)
    left, top, right, bottom = face.getbbox(caption)
    label_w = max(1, round((right-left)/4))
    label_h = max(1, round((bottom-top)/4))
    text = Image.new('RGBA', (label_w*4+4, label_h*4+4))
    ImageDraw.Draw(text).text((2-left, 2-top), caption, font=face, fill=color)
    text = text.resize((label_w+1, label_h+1), Image.LANCZOS)
    width = padding*2 + size + px(8) + text.width + (px(18) if arrow else 0)
    if cap:
        width += cap.width + px(6)
    tile = Image.new('RGBA', (width, side))
    tile.alpha_composite(glyph, (padding, (side-size)//2))
    tile.alpha_composite(text, (padding+size+px(8), (side-text.height+1)//2))
    if cap:
        tile.alpha_composite(cap, (width-padding-cap.width, (side-cap.height)//2))
    if arrow:
        tick = symbol(arrow, color, px(14))
        tile.alpha_composite(tick, (width-padding-tick.width, (side-tick.height)//2))
    return tile


def _control_key(widget, icon, color, caption, scale, arrow, shortcut):
    palette = getattr(widget.winfo_toplevel(), '_workspace_palette', None)
    legend = (shortcut, palette['muted'], palette['control']) if shortcut and palette else ()
    return (icon, caption, color, scale, arrow, legend)


def control_width(widget, icon, color, caption='', *, scale=1, arrow='', shortcut=''):
    """Measure cached artwork without resizing live buttons while fitting a row."""
    if Image:
        try:
            return _control(*_control_key(widget, icon, color, caption, scale, arrow, shortcut)).width
        except OSError:
            pass
    return widget.winfo_reqwidth()


def surface_photo(widget, tile, background):
    """Composite once on known solid surfaces. Tk's Windows alpha path is slow."""
    if tile.mode == 'RGBA' and str(background).startswith('#'):
        flat = Image.new('RGB', tile.size, str(background))
        flat.paste(tile, mask=tile.getchannel('A'))
        tile = flat
    return ImageTk.PhotoImage(tile, master=widget)


def paint_control(widget, icon, color, caption='', *, scale=1, arrow='', shortcut=''):
    """Keep native text, shortcut hints, bindings and a text-only fallback."""
    if not Image:
        return
    key = _control_key(widget, icon, color, caption, scale, arrow, shortcut)
    background = str(widget.cget('bg'))
    if getattr(widget, '_art_key', None) == key and widget._art_bg == background:
        return
    try:
        tile = _control(*key)
    except OSError:  # System font missing
        widget._art_key = None
        widget.configure(image='', compound='none', padx=8, pady=6)
        return
    widget._art_key = key
    widget._art_bg = background
    widget._icon = surface_photo(widget, tile, background)
    widget.configure(image=widget._icon, compound='none', padx=0, pady=0)
    if getattr(widget, '_round_hover', False):
        palette = getattr(widget.winfo_toplevel(), '_workspace_palette', None)
        if not palette:
            widget._art_key = None
            return
        hover = Image.new('RGBA', (tile.width*3, tile.height*3))
        ImageDraw.Draw(hover).rounded_rectangle((0, 0, hover.width-1, hover.height-1),
                                               round(36*scale), fill=palette['hover'])
        hover = hover.resize(tile.size, Image.LANCZOS)
        hover.alpha_composite(tile)
        widget.configure(activebackground=widget.cget('bg'))
        if not hasattr(widget, '_hot_icon'):
            widget.bind('<Enter>', lambda e: widget.configure(image=widget._hot_icon), add='+')
            widget.bind('<Leave>', lambda e: widget.configure(image=widget._icon), add='+')
        widget._hot_icon = surface_photo(widget, hover, background)


def scale_for(widget):
    """Follow per-workspace zoom and the Tk display density without double scaling."""
    zoom = getattr(widget.winfo_toplevel(), '_art_zoom', 1)
    return max(.8, round(zoom * widget.winfo_fpixels('1i') / 96, 2))


@lru_cache(maxsize=24)
def _baseline(pixels, bold):
    _, asc, _, desc = _face(pixels*2, bold).getbbox('中文')
    return (asc+desc)//2


def text_tile(text, ink, pixels, bold=False):
    """Smooth small CJK labels on Windows. Defer other writing systems to native fallback."""
    if not Image or not text or len(text) > 256 or not all(
            ' ' <= c <= '~' or '\u4e00' <= c <= '\u9fa5' or '\u3000' <= c <= '\u303f'
            or '\uff01' <= c <= '\uff5e' or c in '·…—“”‘’★' for c in text):
        return None
    try:
        face = _face(pixels*2, bold)
    except OSError:
        return None
    left, _, right, _ = face.getbbox(text)
    width, height = math.ceil((right-left)/2), round(pixels*1.5)
    if width < 1 or width > 2400:
        return None
    # All lines of the same size share a baseline, including mixed Latin/Chinese text.
    # Only coverage varies across a monochrome label. Downsample this one
    # channel, then tint it, keeping the same antialiased glyph edges.
    mask = Image.new('L', (width*2, height*2))
    ImageDraw.Draw(mask).text((-left, height-_baseline(pixels, bold)), text, fill=255, font=face)
    tile = Image.new('RGBA', (width, height), ink)
    tile.putalpha(mask.resize(tile.size, Image.LANCZOS))
    return tile


def paint_text(widget, text, ink, pixels, bold=False, frame=None):
    background = str(widget.cget('bg'))
    key = text, ink, pixels, bold, frame, background
    if getattr(widget, '_text_key', None) == key:
        return
    widget._text_key = key
    tile = text_tile(*key[:4])
    if tile and frame:
        padded = Image.new('RGBA', frame)
        padded.alpha_composite(tile, ((frame[0]-tile.width)//2, (frame[1]-tile.height)//2))
        tile = padded
    widget._label_image = surface_photo(widget, tile, background) if tile else None
    widget.configure(text=text, image=widget._label_image or '', compound='none')


@lru_cache(maxsize=48)
def badge(state, size):
    """Small shape-coded Git/SVN indicators, independent of the name column."""
    ink = {'clean': '#298461', 'added': '#3285be', 'modified': '#c97820',
           'conflict': '#c44d4a', 'deleted': '#c44d4a'}.get(state, '#75869a')
    pen = Pen('#ffffff')
    pen.circle(12, 12, 11, '#ffffff')
    pen.circle(12, 12, 9.5, ink)
    if state == 'clean':
        pen.line((6.5, 12), (10.5, 16), (17.5, 8), width=3)
    elif state in ('added', 'deleted'):
        pen.line((7, 12), (17, 12), width=3)
        if state == 'added':
            pen.line((12, 7), (12, 17), width=3)
    elif state == 'conflict':
        pen.line((12, 6), (12, 12), width=3)
        pen.circle(12, 17, 1.8, '#ffffff')
    elif state == 'untracked':
        pen.line((8, 9), (10, 6), (15, 6), (16, 10), (12, 13), width=2.5)
        pen.circle(12, 17, 1.5, '#ffffff')
    elif state == 'ignored':
        pen.line((8, 16), (16, 8), width=3)
    else:
        pen.circle(12, 12, 4 if state == 'modified' else 2, '#ffffff')
    return pen.finish(size)


def menu_art(menu, icon, enabled=True):
    """Keep per-menu images alive until Tk dismisses their native owner."""
    if not Image or not icon:
        return {}
    p = getattr(menu.winfo_toplevel(), '_workspace_palette', {})
    color = p.get('text' if enabled else 'muted', '#36424a')
    if enabled and icon == 'delete':
        color = p.get('error', '#b03632')
    tile = symbol(icon, color, 17)
    if not hasattr(menu, '_action_art'):
        menu._action_art = {}
    key = (icon, color)
    if key not in menu._action_art:
        # A transparent gutter separates the pictogram from the native label.
        photo = Image.new('RGBA', (25, 22))
        photo.alpha_composite(tile, (0, 2))
        menu._action_art[key] = ImageTk.PhotoImage(photo, master=menu)
    return {'image': menu._action_art[key], 'compound': 'left'}
