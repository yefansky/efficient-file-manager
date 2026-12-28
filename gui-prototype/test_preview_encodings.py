import codecs
import os
from pathlib import Path
import tempfile
import tkinter as tk
import unittest
from unittest.mock import Mock, patch

from app import App
from context_menu import ContextMenu, ExternalToolError, show_properties
from core import Entry, read_preview
from folder_search import decode_text
from tabular_preview import build_index, filter_rows, read_window, TabularError, VISIBLE_ROWS


class PreviewEncodingTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT'])
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)

    def test_text_formats(self):
        for ext in ('lua', 'md', 'markdown', 'csv', 'tsv', 'txt', 'py'):
            path = self.base / ('示例.' + ext)
            for encoding in ('utf-8', 'gbk'):
                for prefix in (b'', codecs.BOM_UTF8):
                    with self.subTest(ext=ext, encoding=encoding, prefix=prefix):
                        text = '# 春天\r\n甲\t乙，示例\n'
                        raw = prefix + text.encode(encoding)
                        path.write_bytes(raw)
                        self.assertEqual(read_preview(path)[0], text)
                        self.assertEqual(decode_text(raw)[0], text)
                        self.assertEqual(path.read_bytes(), raw)
        path.write_bytes('旧格式'.encode('utf-16'))
        self.assertEqual(read_preview(path)[0], '旧格式')

    def test_application_preview(self):
        app = App.__new__(App)
        app.markdown_theme = None
        for ext in ('lua', 'md', 'csv', 'tsv'):
            path = self.base / ('预览.' + ext)
            for encoding in ('utf-8', 'gbk'):
                for prefix in (b'', codecs.BOM_UTF8):
                    path.write_bytes(prefix + '# 测试正文'.encode(encoding))
                    result = app._prepare_preview(Entry(path.name, path, False), 1, lambda: False)
                    if result.refine:
                        result = result.refine(lambda: False)
                    body = ''.join(part[0] for part in result.segments) if result.segments else result.value
                    self.assertIn('测试正文', body)
                    self.assertNotIn('\ufeff', body)

    def test_table_file_wide_encoding(self):
        path = self.base / '示例.tab'
        for encoding in ('utf-8', 'gbk'):
            for prefix in (b'', codecs.BOM_UTF8):
                with self.subTest(encoding=encoding, prefix=prefix):
                    # C2 A9 is valid under both encodings. Later rows decide.
                    raw = prefix + b'ID\tname\r\n1\t\xc2\xa9\n' + b'2\tx\n' * VISIBLE_ROWS
                    raw += '3\t中文示例\t\n'.encode(encoding)
                    path.write_bytes(raw)
                    columns, offsets, sig = build_index(path)
                    self.assertEqual(columns[:2], ['ID', 'name'])
                    rows, _ = read_window(path, offsets, None, 0, 1, sig)
                    self.assertEqual(rows[0][1], b'\xc2\xa9'.decode(encoding))
                    hits = filter_rows(path, offsets, '示例', sig)
                    self.assertEqual(read_window(path, offsets, hits, 0, 1, sig)[0], [['3', '中文示例', '']])
                    self.assertEqual(path.read_bytes(), raw)

    def test_table_header_and_bad_input(self):
        path = self.base / '表.tab'
        for enc in ('utf-8', 'gbk'):
            path.write_bytes(codecs.BOM_UTF8 + '编号\t名称\n'.encode(enc))
            self.assertEqual(build_index(path)[0], ['编号', '名称'])
        for data in (b'ID\n\x00', b'ID\n\xff'):
            path.write_bytes(data)
            with self.assertRaises(TabularError):
                build_index(path)

    @unittest.skipUnless(os.name == 'nt', 'Windows shell')
    def test_properties_uses_shell_sheet(self):
        path = self.base / '新 文件.noassociation28'
        path.touch()
        with patch('ctypes.WinDLL') as lib, patch('os.startfile') as launch:
            show_properties(path)
            show = lib.return_value.SHObjectProperties
            show.assert_called_once_with(None, 2, str(path.absolute()), None)
            launch.assert_not_called()
            show.return_value = False
            with self.assertRaises(ExternalToolError):
                show_properties(path)

    def test_path_menu(self):
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        self.addCleanup(root.update_idletasks)
        app = Mock(root=root)
        file = self.base / '中文 名称.lua'
        file.touch()
        menu = ContextMenu(root, {'copy_paths': lambda paths: App.copy_entry_paths(app, paths)})
        for target, paths, background in ((file, (file,), False), (self.base, (self.base,), True),
                                          (self.base, (self.base,), False), (file, (file, self.base), False)):
            popup = menu.create(target, target.is_dir(), multi=len(paths) > 1,
                                names=paths, background=background)
            with patch.object(root, 'clipboard_clear'), patch.object(root, 'clipboard_append') as copy:
                popup.invoke('复制绝对路径')
                copy.assert_called_once_with('\n'.join(map(str, paths)))
            popup.destroy()
