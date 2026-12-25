"""Perspective cover captions for the floating shelf.

Glyphs are laid out on the folder's local plane, supersampled, then mapped with
the same affine used by the card front: x' = x, y' = rise*y + slope*x.
Vertical stems stay parallel to the cover's vertical edges; baselines follow
the cover's top and bottom edges. This is a shear, not a rotation.
"""
from collections import OrderedDict
from pathlib import Path
import math

from shelf_layout import CARD_H, SLOPE
from shelf_names import cover_lines, file_suffix, shorten

try:
    from PIL import Image, ImageDraw, ImageFont, ImageTk
except ImportError:
    Image = None
    ImageTk = None

CACHE_LIMIT = 256
_FONT_FILES = (
    Path(r'C:\Windows\Fonts\msyhbd.ttc'),
    Path(r'C:\Windows\Fonts\msyh.ttc'),
    Path(r'C:\Windows\Fonts\simhei.ttf'),
    Path(r'C:\Windows\Fonts\msyh.ttf'),
)
_fonts = {}
_raster_count = 0


def raster_count():
    return _raster_count


def reset_raster_count():
    global _raster_count
    _raster_count = 0


def _hex_rgba(color, alpha=255):
    color = color.lstrip('#')
    return tuple(int(color[i:i + 2], 16) for i in (0, 2, 4)) + (alpha,)


def cover_font(size, scale=1):
    size = max(8, int(round(size * scale)))
    cached = _fonts.get(size)
    if cached is not None:
        return cached
    font = None
    if Image is not None:
        for path in _FONT_FILES:
            if path.is_file():
                try:
                    font = ImageFont.truetype(str(path), size=size, index=0)
                    break
                except OSError:
                    continue
        if font is None:
            font = ImageFont.load_default()
    _fonts[size] = font
    return font


def measure_text(text, size):
    font = cover_font(size)
    if font is None:
        return max(0, len(text) * size * 0.6)
    if hasattr(font, 'getlength'):
        return float(font.getlength(text or ''))
    box = font.getbbox(text or '')
    return float(box[2] - box[0])


def cover_measure(size):
    size = max(8, int(size))
    return lambda text: measure_text(text, size)


def cover_width(a, name_w, focus=0.0):
    """Use the cover face, with a little extra room when the card comes forward."""
    face = 1.58 * a * (1 + 0.10 * focus)
    return max(16.0, min(1.72 * a, max(name_w, face)))


def _is_cjk(ch):
    return '\u3400' <= ch <= '\u9fff'


def _short_cjk_name(name):
    compact = ''.join(ch for ch in (name or '') if not ch.isspace())
    return 4 <= len(compact) <= 5 and all(_is_cjk(ch) for ch in compact)


def _wrap_words(name, measure, width):
    parts = (name or '').split()
    if len(parts) < 2:
        return None
    best = None
    for i in range(1, len(parts)):
        left, right = ' '.join(parts[:i]), ' '.join(parts[i:])
        if measure(left) <= width + 2 and measure(right) <= width + 2:
            score = (abs(measure(left) - measure(right)), i)
            if best is None or score < best[0]:
                best = (score, [left, right])
    return None if best is None else best[1]


def _wrap_short_cjk(name, measure, width):
    compact = ''.join(ch for ch in (name or '') if not ch.isspace())
    if not _short_cjk_name(compact):
        return None
    cuts = (2,) if len(compact) == 4 else (2, 3)
    best = None
    for cut in cuts:
        left, right = compact[:cut], compact[cut:]
        if measure(left) <= width + 2 and measure(right) <= width + 2:
            score = abs(len(left) - len(right))
            if best is None or score < best[0]:
                best = (score, [left, right])
    return None if best is None else best[1]


def cover_caption(name, measure, width, is_dir=False, two_line=False):
    """Keep short names intact; wrap onto two lines before head-tail ellipsis."""
    name = name or ''
    width = max(8, width)
    if measure(name) <= width:
        return [name]
    if two_line:
        words = _wrap_words(name, measure, width)
        if words:
            return words
        short = _wrap_short_cjk(name, measure, width)
        if short:
            return short
        lines = cover_lines(name, measure, width, is_dir)
        if len(lines) == 2 and all(measure(line) <= width + 0.5 for line in lines):
            return lines
        if len(lines) == 1 and '…' not in lines[0] and measure(lines[0]) <= width:
            return lines
        if _short_cjk_name(name) and len(lines) == 2:
            return lines
    return [shorten(name, measure, width, file_suffix(name, is_dir))]


def _line_height(size, scale):
    return max(scale, int(round(size * scale * 1.20)))


def _draw_mask(lines, size, scale):
    font = cover_font(size, scale)
    pad = max(2, int(round(2.2 * scale)))
    line_h = _line_height(size, scale)
    widths = [measure_text(line, size * scale) for line in lines]
    text_w = max(widths) if widths else 0
    text_h = line_h * max(1, len(lines))
    width = max(1, int(math.ceil(text_w + pad * 2 + scale)))
    height = max(1, int(math.ceil(text_h + pad * 2 + scale)))
    fill = Image.new('L', (width, height), 0)
    fill_draw = ImageDraw.Draw(fill)
    for index, line in enumerate(lines):
        left = (width - widths[index]) / 2
        top = pad + index * line_h
        fill_draw.text((left, top), line, font=font, fill=255)
    return fill


def map_plane(mask, slope=SLOPE, rise=CARD_H):
    """Affine-map a local mask onto the cover plane without rotating stems."""
    width, height = mask.size
    rise = float(rise) if rise else 1.0
    out_h = max(1, int(math.ceil(height * rise + abs(slope) * width + 1)))
    inv = 1.0 / rise
    return mask.transform(
        (width, out_h),
        Image.Transform.AFFINE,
        (1.0, 0.0, 0.0, -slope * inv, inv, 0.0),
        resample=Image.Resampling.BICUBIC,
        fillcolor=0,
    )


def raster_cover(lines, size, fill='#ffffff', shadow='#163033',
                 slope=SLOPE, rise=CARD_H, scale=None):
    """Return an RGBA sprite of sheared cover text, plus its pixel size."""
    global _raster_count
    if Image is None:
        return None
    lines = [line for line in (lines or ()) if line]
    if not lines:
        return None
    size = max(8, int(size))
    scale = 4 if scale is None and size <= 12 else (scale or 3)
    fill_mask = map_plane(_draw_mask(lines, size, scale), slope, rise)
    sprite = Image.new('RGBA', fill_mask.size, (0, 0, 0, 0))
    sprite.paste(_hex_rgba(fill, 255), mask=fill_mask)
    out_w = max(1, int(round(sprite.width / scale)))
    out_h = max(1, int(round(sprite.height / scale)))
    sprite = sprite.resize((out_w, out_h), Image.Resampling.LANCZOS)
    _raster_count += 1
    return sprite


def cover_text_height(lines, size):
    """Unsheared caption block height on the local cover plane."""
    lines = [line for line in (lines or ()) if line]
    if not lines:
        return 0.0
    return float(_line_height(max(8, int(size)), 1) * len(lines))


def place_cover(x, y, a, half, folder, text_h=0):
    """Center the caption on the local plane using unsheared text height."""
    cy = y + (0.09 * half if folder else -0.02 * half)
    if text_h:
        glyph_h = float(text_h) * CARD_H
        top = y - (0.42 * half if folder else 0.82 * half)
        bottom = y + (0.58 * half if folder else 0.62 * half)
        if glyph_h < bottom - top:
            if cy - glyph_h / 2 < top:
                cy = top + glyph_h / 2
            elif cy + glyph_h / 2 > bottom:
                cy = bottom - glyph_h / 2
    return x, cy


class CoverInk:
    """Bounded PhotoImage cache. Scroll frames reuse sprites and only move them."""

    def __init__(self, master, limit=CACHE_LIMIT):
        self.master = master
        self.limit = max(4, int(limit))
        self._photos = OrderedDict()
        self._live = set()

    def begin_frame(self):
        self._live = set()

    def clear(self):
        self._photos.clear()
        self._live = set()

    def __len__(self):
        return len(self._photos)

    def sprite(self, lines, size, fill, slope=SLOPE, rise=CARD_H):
        key = (tuple(lines), int(size), fill, round(float(slope), 3), round(float(rise), 3))
        self._live.add(key)
        photo = self._photos.get(key)
        if photo is not None:
            self._photos.move_to_end(key)
            return photo
        image = raster_cover(lines, size, fill=fill, slope=slope, rise=rise)
        if image is None or ImageTk is None:
            return None
        photo = ImageTk.PhotoImage(image, master=self.master)
        self._photos[key] = photo
        self._trim()
        return photo

    def _trim(self):
        if len(self._photos) <= self.limit:
            return
        for key in list(self._photos):
            if len(self._photos) <= self.limit:
                break
            if key not in self._live:
                self._photos.pop(key, None)
        while len(self._photos) > self.limit:
            self._photos.popitem(last=False)
