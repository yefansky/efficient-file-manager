"""Small, bounded previews backed by optional local Python libraries."""
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile, BadZipFile

from preview_registry import PreviewResult

MAX_FILE = 128 * 1024 * 1024
MAX_UNPACKED = 64 * 1024 * 1024
MAX_IMAGE_PIXELS = 36_000_000


def _check(path, cancelled):
    if cancelled():
        raise InterruptedError('预览已取消')
    if path.stat().st_size > MAX_FILE:
        raise ValueError('文件超过预览大小限制，请使用外部程序打开')


def _check_office_zip(path):
    try:
        with ZipFile(path) as archive:
            entries = archive.infolist()
            if len(entries) > 5000 or sum(entry.file_size for entry in entries) > MAX_UNPACKED:
                raise ValueError('文档解压后过大，预览已跳过')
    except BadZipFile as exc:
        raise ValueError('文档格式损坏或不支持') from exc


def _png(image):
    output = BytesIO()
    # This bounded image is passed straight to Tk in memory. Compressing it
    # for storage can cost more than decoding the source photo.
    image.save(output, format='PNG', compress_level=0)
    return output.getvalue()


def image_preview(path, cancelled):
    _check(path, cancelled)
    try:
        from PIL import Image, ImageOps
    except ImportError as exc:
        raise ValueError('图片预览需要本机 Pillow，请使用外部程序打开') from exc
    with Image.open(path) as source:
        width, height = source.size
        if width * height > MAX_IMAGE_PIXELS:
            raise ValueError('图片像素过多，预览已跳过；可用外部程序打开')
        source.seek(0)
        if source.format == 'JPEG' and max(width, height) > 1000:
            # Ask the decoder for a reduced raster before allocating a copy.
            factor = 1000 / max(width, height)
            source.draft('RGB', (max(1, round(width*factor)), max(1, round(height*factor))))
        if cancelled(): raise InterruptedError('预览已取消')
        image = source
        if image.mode not in ('RGB', 'RGBA') or 'transparency' in image.info:
            image = image.convert('RGBA')
        image.thumbnail((1000, 1000))
        image = ImageOps.exif_transpose(image)
        if cancelled(): raise InterruptedError('预览已取消')
        return PreviewResult('image', f'{path.name}  ·  {width} × {height}（预览首帧）\n', _png(image))


def pdf_preview(path, cancelled):
    _check(path, cancelled)
    try:
        import fitz
    except ImportError as exc:
        raise ValueError('PDF 预览需要本机 PyMuPDF，请使用外部程序打开') from exc
    with fitz.open(str(path)) as document:
        if document.needs_pass: raise ValueError('PDF 已加密，请用外部程序打开')
        if not document.page_count: raise ValueError('PDF 没有可预览页面')
        page = document.load_page(0)
        rect = page.rect
        scale = min(1.5, 1000 / max(rect.width, rect.height, 1))
        pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
        if cancelled(): raise InterruptedError('预览已取消')
        return PreviewResult('image', f'{path.name}  ·  第 1 / {document.page_count} 页（完整阅读请用外部程序）\n', pix.tobytes('png'))


def word_preview(path, cancelled):
    _check(path, cancelled); _check_office_zip(path)
    try:
        from docx import Document
    except ImportError as exc:
        raise ValueError('Word 预览需要本机 python-docx，请使用外部程序打开') from exc
    doc = Document(str(path)); lines = []
    characters = 0
    for paragraph in doc.paragraphs:
        if cancelled(): raise InterruptedError('预览已取消')
        text = paragraph.text[:4000]
        if text:
            lines.append(text)
            characters += len(text)
        if characters >= 60000 or len(lines) >= 1000: break
    for table in doc.tables[:10]:
        if characters >= 60000: break
        for row in table.rows[:60]:
            if cancelled(): raise InterruptedError('预览已取消')
            lines.append(' | '.join(cell.text.replace('\n', ' ')[:200] for cell in row.cells[:12]))
            characters += len(lines[-1])
            if characters >= 60000: break
    return PreviewResult('text', f'{path.name}  ·  Word 文本摘要（格式、图片及部分内容可能省略）\n\n' + '\n'.join(lines)[:65536])


def excel_preview(path, cancelled):
    _check(path, cancelled); _check_office_zip(path)
    try:
        from openpyxl import load_workbook
    except ImportError as exc:
        raise ValueError('Excel 预览需要本机 openpyxl，请使用外部程序打开') from exc
    book = load_workbook(str(path), read_only=True, data_only=True, keep_links=False)
    try:
        if not book.sheetnames: return PreviewResult('text', f'{path.name}\n（无工作表）')
        sheet = book[book.sheetnames[0]]; rows = []
        width = 1
        for row in sheet.iter_rows(min_row=1, max_row=60, max_col=12, values_only=True):
            if cancelled(): raise InterruptedError('预览已取消')
            cells = [str(value)[:300] if value is not None else '' for value in row]
            rows.append(cells)
            for i in range(len(cells), width, -1):
                if cells[i-1]:
                    width = i
                    break
        # Preserve interior empty cells, but omit columns that are empty for
        # the entire preview. Tk lays out every tab individually.
        text = '\n'.join('\t'.join(row[:width]) for row in rows)
        return PreviewResult('text', f'{path.name}  ·  工作表：{sheet.title}（最多 60 行、12 列；显示缓存值）\n\n' + text[:65536])
    finally:
        book.close()


def legacy_office_preview(path, cancelled):
    _check(path, cancelled)
    return PreviewResult('text', f'{path.name}\n\n旧版 Office 二进制格式暂不支持内嵌预览，请右键使用外部程序打开。')


def register(registry):
    registry.register(('.png', '.jpg', '.jpeg', '.gif', '.webp', '.bmp', '.tif', '.tiff'), image_preview)
    registry.register(('.pdf',), pdf_preview)
    registry.register(('.docx',), word_preview)
    registry.register(('.xlsx', '.xlsm'), excel_preview)
    registry.register(('.doc', '.xls'), legacy_office_preview)
