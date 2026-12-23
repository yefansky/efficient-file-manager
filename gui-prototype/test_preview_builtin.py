"""Previews of real generated files, using only task-local temporary data."""
import os
from pathlib import Path
import tempfile
import unittest

from preview_registry import PreviewRegistry, PreviewResult, builtin_registry


class BuiltinPreviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT'])
        self.base = Path(self.temp.name)
        self.registry = builtin_registry()

    def tearDown(self): self.temp.cleanup()

    def test_image_and_pdf_are_rendered_to_png(self):
        from PIL import Image
        import fitz
        image = self.base/'中文图片.png'; Image.new('RGB', (160, 80), 'red').save(image)
        result = self.registry.prepare(image)
        self.assertEqual(result.kind, 'image'); self.assertTrue(result.image_png.startswith(b'\x89PNG'))
        self.assertIn('160 × 80', result.text)
        pdf = self.base/'文档.pdf'; doc = fitz.open(); doc.new_page(); doc.save(str(pdf)); doc.close()
        result = self.registry.prepare(pdf)
        self.assertIn('第 1 / 1 页', result.text); self.assertTrue(result.image_png.startswith(b'\x89PNG'))

    def test_word_and_excel_return_bounded_text(self):
        from docx import Document
        from openpyxl import Workbook
        word = self.base/'说明.docx'; doc = Document(); doc.add_paragraph('中文段落'); doc.save(word)
        result = self.registry.prepare(word); self.assertIn('中文段落', result.text)
        excel = self.base/'表格.xlsx'; book = Workbook(); sheet = book.active; sheet.append(['编号','中文']); sheet.append([1,'示例']); book.save(excel)
        result = self.registry.prepare(excel); self.assertIn('编号\t中文', result.text); self.assertIn('1\t示例', result.text)

    def test_reduced_photo_preserves_orientation_and_png_alpha(self):
        from io import BytesIO
        from PIL import Image
        photo = self.base/'portrait.jpg'
        exif = Image.Exif()
        exif[274] = 6
        Image.new('RGB', (4000, 2000), 'red').save(photo, exif=exif)
        result = self.registry.prepare(photo)
        self.assertIn('4000 × 2000', result.text)
        with Image.open(BytesIO(result.image_png)) as preview:
            self.assertEqual(preview.size, (500, 1000))
        transparent = self.base/'translucent.png'
        Image.new('RGBA', (40, 60), (10, 20, 30, 99)).save(transparent)
        with Image.open(BytesIO(self.registry.prepare(transparent).image_png)) as preview:
            self.assertEqual(preview.getpixel((10, 10)), (10, 20, 30, 99))

    def test_excel_keeps_inner_blank_cells_and_trims_only_unused_columns(self):
        from openpyxl import Workbook
        book = Workbook()
        book.active.append(['编号', None, '备注'])
        book.active.append([0, '示例', None])
        book.active.append([1, None, False])
        file = self.base/'含空单元格.xlsx'
        book.save(file)
        result = self.registry.prepare(file)
        lines = result.text.split('\n\n', 1)[1].split('\n')
        self.assertEqual(lines[:3], ['编号\t\t备注', '0\t示例\t', '1\t\tFalse'])

    def test_registry_rejects_duplicate_and_cancellation(self):
        registry = PreviewRegistry(); registry.register(('.test',), lambda p,c: PreviewResult('text', 'ok'))
        with self.assertRaises(ValueError): registry.register(('.TEST',), lambda p,c: None)
        from PIL import Image
        image = self.base/'sample.png'; Image.new('RGB', (1, 1)).save(image)
        with self.assertRaises(InterruptedError): self.registry.prepare(image, lambda: True)

    def test_mindmap_and_model_plugins_are_registered(self):
        mind = self.base/'规划.mm'; mind.write_text('<map><node TEXT="主题"/></map>', encoding='utf-8')
        result = self.registry.prepare(mind)
        self.assertEqual(result.kind, 'image'); self.assertTrue(result.image_png.startswith(b'\x89PNG'))
        fbx = self.base/'model.fbx'; fbx.write_bytes(b'test')
        self.assertIn('暂无可用', self.registry.prepare(fbx).text)


if __name__ == '__main__': unittest.main(verbosity=2)
