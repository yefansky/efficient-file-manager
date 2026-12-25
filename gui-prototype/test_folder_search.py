"""Real-file engine checks and GUI integration for folder search."""
import ctypes
from ctypes import wintypes
import gc
import os
import queue
import subprocess
import tempfile
import threading
import time
import traceback
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch
import tkinter as tk

from PIL import Image

from app import App
from core import list_directory, locate
from folder_search import MAX_HITS, MAX_NOTICES, MAX_SCAN_BYTES, SearchOptions, search_tree


class Service:
    def list_directory(self, path):
        return list_directory(path)

    def close(self):
        pass


def pump(root, predicate, timeout=8):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        root.update()
        if predicate():
            return
        time.sleep(.01)
    raise AssertionError('GUI state did not converge')


def temp_root():
    return os.environ.get('TEMP') or os.environ.get('TMP') or tempfile.gettempdir()


def window_hwnd(widget):
    user32 = ctypes.windll.user32
    hwnd = widget.winfo_id()
    parent = user32.GetParent(hwnd)
    return parent or hwnd


def capture_window_png(widget, path):
    """Capture only the given Tk window with PrintWindow, falling back to BitBlt."""
    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32
    hwnd = window_hwnd(widget)
    rect = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        raise OSError('GetWindowRect failed')
    width = max(1, rect.right - rect.left)
    height = max(1, rect.bottom - rect.top)
    hwnd_dc = user32.GetWindowDC(hwnd)
    mem_dc = gdi32.CreateCompatibleDC(hwnd_dc)
    bitmap = gdi32.CreateCompatibleBitmap(hwnd_dc, width, height)
    previous = gdi32.SelectObject(mem_dc, bitmap)
    printed = user32.PrintWindow(hwnd, mem_dc, 2)
    if not printed:
        gdi32.BitBlt(mem_dc, 0, 0, width, height, hwnd_dc, 0, 0, 0x00CC0020)

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [
            ('biSize', wintypes.DWORD),
            ('biWidth', wintypes.LONG),
            ('biHeight', wintypes.LONG),
            ('biPlanes', wintypes.WORD),
            ('biBitCount', wintypes.WORD),
            ('biCompression', wintypes.DWORD),
            ('biSizeImage', wintypes.DWORD),
            ('biXPelsPerMeter', wintypes.LONG),
            ('biYPelsPerMeter', wintypes.LONG),
            ('biClrUsed', wintypes.DWORD),
            ('biClrImportant', wintypes.DWORD),
        ]

    header = BITMAPINFOHEADER()
    header.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    header.biWidth = width
    header.biHeight = -height
    header.biPlanes = 1
    header.biBitCount = 32
    header.biCompression = 0
    buffer = ctypes.create_string_buffer(width * height * 4)
    gdi32.GetDIBits(mem_dc, bitmap, 0, height, buffer, ctypes.byref(header), 0)
    gdi32.SelectObject(mem_dc, previous)
    gdi32.DeleteObject(bitmap)
    gdi32.DeleteDC(mem_dc)
    user32.ReleaseDC(hwnd, hwnd_dc)
    image = Image.frombuffer('RGB', (width, height), buffer, 'raw', 'BGRX', 0, 1)
    path = Path(path)
    image.save(path)
    return path


class FolderSearchEngineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=temp_root())
        self.root = Path(self.tmp.name)
        nested = self.root / '账号服务'
        nested.mkdir()
        (self.root / 'README.md').write_text('根目录说明\n账号服务入口\n', encoding='utf-8')
        (nested / '说明.md').write_text('账号服务负责登录\n第二行令牌\n', encoding='utf-8')
        (nested / 'gbk.txt').write_bytes('账号服务国标文本\n'.encode('gb18030'))
        (nested / 'skip.bin').write_bytes(b'MZ\x00\x00binary-account')
        (self.root / 'other.txt').write_text('无关内容\n', encoding='utf-8')

    def tearDown(self):
        self.tmp.cleanup()

    def test_name_search_finds_nested_relative_paths(self):
        report = search_tree(SearchOptions(self.root, '说明', mode='name', include_sub=True))
        self.assertEqual([hit.rel for hit in report.hits], ['账号服务/说明.md'])
        report = search_tree(SearchOptions(self.root, '说明', mode='name', include_sub=False))
        self.assertEqual(report.hits, [])

    def test_content_search_utf8_and_gb18030_skip_binary(self):
        report = search_tree(SearchOptions(self.root, '账号服务', mode='content', include_sub=True))
        rels = {(hit.rel, hit.line, hit.encoding) for hit in report.hits}
        self.assertIn(('README.md', 2, 'utf-8'), rels)
        self.assertIn(('账号服务/说明.md', 1, 'utf-8'), rels)
        self.assertTrue(any(hit.rel == '账号服务/gbk.txt' and hit.encoding == 'gb18030' for hit in report.hits))
        self.assertFalse(any(hit.rel.endswith('skip.bin') for hit in report.hits))
        self.assertTrue(any(notice.kind == 'binary' and notice.rel.endswith('skip.bin') for notice in report.notices))

    def test_name_filter_case_regex_and_extension(self):
        report = search_tree(SearchOptions(self.root, '账号', mode='content', name_filter='说明', extension='md'))
        self.assertEqual({hit.rel for hit in report.hits}, {'账号服务/说明.md'})
        report = search_tree(SearchOptions(self.root, 'readme', mode='name', case_sensitive=True))
        self.assertEqual(report.hits, [])
        report = search_tree(SearchOptions(self.root, r'说.?\.md', mode='name', regex=True))
        self.assertEqual([hit.rel for hit in report.hits], ['账号服务/说明.md'])
        report = search_tree(SearchOptions(self.root, '(', mode='name', regex=True))
        self.assertTrue(report.error)

    def test_large_file_and_cancel_and_permission(self):
        large = self.root / 'large.log'
        large.write_bytes(b'head-token\n' + b'x' * (MAX_SCAN_BYTES + 64) + b'\ntail-token\n')
        report = search_tree(SearchOptions(self.root, 'head-token', mode='content'))
        self.assertTrue(any(hit.rel == 'large.log' for hit in report.hits))
        self.assertTrue(any(notice.kind == 'large' and notice.rel == 'large.log' for notice in report.notices))
        report = search_tree(SearchOptions(self.root, 'tail-token', mode='content'))
        self.assertFalse(any(hit.rel == 'large.log' for hit in report.hits))

        cancelled = {'n': 0}

        def stop():
            cancelled['n'] += 1
            return cancelled['n'] > 1

        report = search_tree(SearchOptions(self.root, '账号', mode='name'), cancelled=stop)
        self.assertTrue(report.cancelled)

        locked = self.root / 'locked'
        locked.mkdir()
        (locked / 'secret.txt').write_text('账号服务', encoding='utf-8')
        real = os.scandir

        def guarded(path):
            if Path(path) == locked:
                raise PermissionError('denied')
            return real(path)

        with patch('folder_search.os.scandir', guarded):
            report = search_tree(SearchOptions(self.root, 'secret', mode='name'))
        self.assertTrue(any(notice.kind == 'permission' for notice in report.notices))

    def test_skips_directory_loops(self):
        loop = self.root / 'loop'
        loop.mkdir()
        (loop / 'inside.txt').write_text('loop-hit', encoding='utf-8')
        junction = self.root / 'junction'
        created = subprocess.run(['cmd', '/c', 'mklink', '/J', str(junction), str(self.root)],
                                 capture_output=True, text=True)
        if created.returncode != 0:
            self.skipTest('directory junction is unavailable')
        report = search_tree(SearchOptions(self.root, 'loop-hit', mode='content', include_sub=True))
        self.assertEqual([hit.rel for hit in report.hits], ['loop/inside.txt'])
        self.assertTrue(any(notice.kind == 'loop' for notice in report.notices))

    def test_hit_and_notice_caps_are_bounded(self):
        many = self.root / 'many'
        many.mkdir()
        for index in range(MAX_HITS + 25):
            (many / f'hit-{index:04d}.txt').write_text('cap-token\n', encoding='utf-8')
        report = search_tree(SearchOptions(self.root, 'hit-', mode='name', include_sub=True))
        self.assertEqual(len(report.hits), MAX_HITS)
        self.assertTrue(report.truncated)

        binaries = self.root / 'bins'
        binaries.mkdir()
        for index in range(MAX_NOTICES + 12):
            (binaries / f'skip-{index:04d}.bin').write_bytes(b'\x00\x01binary')
        report = search_tree(SearchOptions(binaries, 'missing-token', mode='content', include_sub=False))
        self.assertEqual(report.hits, [])
        self.assertLessEqual(len(report.notices), MAX_NOTICES)
        self.assertGreaterEqual(report.notice_counts.get('binary', 0), MAX_NOTICES + 12)
        self.assertTrue(report.notices_truncated)


@unittest.skipUnless(os.name == 'nt', 'requires a private Windows desktop')
class FolderSearchGuiTests(unittest.TestCase):
    def run_isolated(self, check):
        user32 = ctypes.WinDLL('user32', use_last_error=True)
        user32.CreateDesktopW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p,
                                          wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
        user32.CreateDesktopW.restype = wintypes.HANDLE
        user32.SetThreadDesktop.argtypes = [wintypes.HANDLE]
        user32.SetThreadDesktop.restype = wintypes.BOOL
        user32.CloseDesktop.argtypes = [wintypes.HANDLE]
        desktop = user32.CreateDesktopW('FolderSearchQA_' + uuid.uuid4().hex, None, None, 0, 0x01ff, None)
        self.assertTrue(desktop, f'CreateDesktopW failed: {ctypes.get_last_error()}')
        results = queue.Queue()

        def work():
            root = None
            try:
                if not user32.SetThreadDesktop(desktop):
                    raise OSError(ctypes.get_last_error(), 'SetThreadDesktop failed')
                with tempfile.TemporaryDirectory(dir=temp_root()) as tmp:
                    base = Path(tmp)
                    left = base / '左栏'
                    right = base / '右栏'
                    left.mkdir()
                    right.mkdir()
                    nested = left / '资料'
                    nested.mkdir()
                    (left / '中文报告.txt').write_text('首页\n', encoding='utf-8')
                    (nested / '账号说明.md').write_text('前言\n账号服务令牌\n结束\n', encoding='utf-8')
                    (nested / 'gbk.txt').write_bytes('国标账号服务\n'.encode('gb18030'))
                    (right / '右栏独有.txt').write_text('右栏内容\n', encoding='utf-8')
                    root = tk.Tk()
                    root.withdraw()
                    with patch.dict(os.environ, {'YAZI_GUI_SESSION': ''}):
                        app = App(root, left, right, Service())
                    try:
                        pump(root, lambda: app.left.current_path == left and app.right.current_path == right)
                        check(app, root, left, right)
                        results.put(None)
                    finally:
                        app.close()
                        root = None
            except BaseException:
                results.put(traceback.format_exc())
                if root is not None:
                    try:
                        root.destroy()
                    except Exception:
                        pass
            finally:
                gc.collect()

        gc.collect()
        thread = threading.Thread(target=work, daemon=True)
        thread.start()
        thread.join(90)
        try:
            self.assertFalse(thread.is_alive(), 'private-desktop test timed out')
            outcome = results.get_nowait()
            self.assertIsNone(outcome, outcome)
        finally:
            if not thread.is_alive():
                user32.CloseDesktop(desktop)

    def test_button_shortcut_and_original_pinyin_filter_remain(self):
        def check(app, root, left, right):
            pane = app.left
            self.assertTrue(pane.folder_search_button.winfo_ismapped() or pane.folder_search_button.winfo_manager())
            self.assertIn('搜索', pane.folder_search_button.cget('text') + pane.folder_search_button._hint)
            self.assertTrue(root.bind('<Alt-F7>') or root.bind('<Alt-KeyPress-F7>'))
            self.assertEqual([pane.entries[i].name for i in locate(pane.entries, 'zwbg')], ['中文报告.txt'])
            self.assertEqual(app.focus_search(), 'break')
            pane.query.set('zwbg')
            pump(root, lambda: pane.selected() is not None and pane.selected().name == '中文报告.txt')
            pane.toggle_filter()
            self.assertTrue(pane.filter_active)

        self.run_isolated(check)

    def test_name_debounce_content_enter_preview_locate_return_escape(self):
        def check(app, root, left, right):
            search = app.folder_search
            search.open_for(app.left)
            win = search.window
            self.assertIsNotNone(win)
            self.assertTrue(search.include_sub.get())
            self.assertFalse(search.advanced_open)
            self.assertEqual(Path(search.search_root), left)

            search.query.set('账号')
            pump(root, lambda: not search.running and any(hit.rel.endswith('账号说明.md') for hit in search.hits), timeout=6)
            self.assertTrue(any('资料/账号说明.md' in search.results.get(i) for i in range(search.results.size())))

            search._set_mode('content')
            search.hits = []
            search.results.delete(0, 'end')
            search.query.set('令牌')
            root.update()
            time.sleep(0.25)
            root.update()
            self.assertEqual(search.hits, [])
            self.assertEqual(search._on_return(), 'break')
            pump(root, lambda: not search.running and search.hits, timeout=6)
            hit = search.hits[0]
            self.assertEqual(hit.rel, '资料/账号说明.md')
            self.assertEqual(hit.line, 2)
            self.assertIn('令牌', hit.snippet)
            pump(root, lambda: '令牌' in search.preview.get('1.0', 'end'))
            self.assertTrue(search.preview.tag_ranges('hit'))

            search.results.selection_clear(0, 'end')
            search.results.selection_set(0)
            search._move_selection(0)
            root.deiconify()
            search.window.deiconify()
            root.update()
            search.locate_current()
            pump(root, lambda: app.left.current_path == left / '资料'
                 and app.left.selected() is not None
                 and app.left.selected().name == '账号说明.md')
            self.assertTrue(search.located)
            self.assertEqual(search.window.state(), 'withdrawn')
            self.assertTrue(search.return_bar.winfo_manager())
            self.assertIn('返回搜索', search.return_entry.cget('text'))
            self.assertIn('返回搜索', app.left.folder_search_button.cget('text'))
            self.assertEqual(Path(search.search_root), left)
            search.open_active()
            root.update()
            self.assertFalse(search.located)
            self.assertTrue(search.window.winfo_exists())
            self.assertNotEqual(search.window.state(), 'withdrawn')
            self.assertFalse(search.return_bar.winfo_manager())
            self.assertTrue(search.hits)
            self.assertEqual(Path(search.search_root), left)

            search.locate_current()
            pump(root, lambda: search.located and app.left.selected() is not None
                 and app.left.selected().name == '账号说明.md')
            search.return_entry.invoke()
            self.assertFalse(search.located)
            self.assertTrue(search.hits)

            search._on_escape()
            self.assertIsNone(search.window)

            app.folder_search.open_active()
            self.assertIsNotNone(app.folder_search.window)
            app.folder_search._on_escape()
            self.assertIsNone(app.folder_search.window)

        self.run_isolated(check)

    def test_folder_hit_locates_parent_and_selects_folder(self):
        def check(app, root, left, right):
            search = app.folder_search
            search.open_for(app.left)
            search.query.set('资料')
            pump(root, lambda: not search.running and any(hit.is_dir and hit.rel == '资料' for hit in search.hits), timeout=6)
            index = next(i for i, hit in enumerate(search.hits) if hit.is_dir and hit.rel == '资料')
            search.results.selection_clear(0, 'end')
            search.results.selection_set(index)
            search.locate_current()
            pump(root, lambda: app.left.current_path == left
                 and app.left.selected() is not None
                 and app.left.selected().name == '资料')
            self.assertEqual(Path(search.search_root), left)
            self.assertTrue(search.located)
            self.assertEqual(search.window.state(), 'withdrawn')

        self.run_isolated(check)

    def test_switch_pane_does_not_reuse_old_directory_results(self):
        def check(app, root, left, right):
            search = app.folder_search
            search.open_for(app.left)
            search.query.set('账号')
            pump(root, lambda: not search.running and any(hit.rel.endswith('账号说明.md') for hit in search.hits), timeout=6)
            search.open_for(app.right)
            self.assertIs(search.pane, app.right)
            self.assertEqual(Path(search.search_root), right)
            self.assertFalse(any(hit.rel.endswith('账号说明.md') for hit in search.hits))
            pump(root, lambda: search._debounce_job is None and not search.running, timeout=6)
            self.assertFalse(any('账号说明.md' in hit.rel for hit in search.hits))
            search.query.set('右栏独有')
            pump(root, lambda: not search.running and any(hit.rel.endswith('右栏独有.txt') for hit in search.hits), timeout=6)
            self.assertTrue(all(str(hit.path).startswith(str(right)) for hit in search.hits))

        self.run_isolated(check)

    def test_reopen_window_has_no_stale_results(self):
        def check(app, root, left, right):
            search = app.folder_search
            search.open_for(app.left)
            search.query.set('账号')
            pump(root, lambda: not search.running and search.hits, timeout=6)
            search.close_window()
            self.assertIsNone(search.window)
            search.open_for(app.left)
            self.assertEqual(search.hits, [])
            self.assertEqual(search.results.size(), 0)
            search.query.set('账号')
            search.close_window()
            search.open_active()
            pump(root, lambda: search.window is not None, timeout=4)
            root.update()
            time.sleep(0.3)
            root.update()
            self.assertEqual(search.hits, [])
            self.assertEqual(search.results.size(), 0)
            search.query.set('中文')
            pump(root, lambda: not search.running and any(hit.rel.endswith('中文报告.txt') for hit in search.hits), timeout=6)
            self.assertFalse(any(hit.rel.endswith('账号说明.md') for hit in search.hits))

        self.run_isolated(check)

    def test_search_does_not_block_ui_and_stale_results_are_dropped(self):
        def check(app, root, left, right):
            search = app.folder_search
            search.open_for(app.left)
            search._set_mode('name')
            search.query.set('账号')
            first = search.generation
            search.query.set('中文')
            pump(root, lambda: search._debounce_job is None and not search.running
                 and any(hit.rel.endswith('中文报告.txt') for hit in search.hits), timeout=6)
            self.assertGreater(search.generation, first)
            self.assertFalse(any(hit.rel.endswith('账号说明.md') for hit in search.hits))
            root.update()
            self.assertTrue(app.left.list.winfo_exists())

        self.run_isolated(check)

    def test_truncation_status_and_search_window_png(self):
        def check(app, root, left, right):
            many = left / '批量'
            many.mkdir()
            for index in range(MAX_HITS + 8):
                (many / f'截断-{index:04d}.txt').write_text('x\n', encoding='utf-8')
            pump(root, lambda: True, timeout=0.05)
            search = app.folder_search
            search.open_for(app.left)
            search.query.set('截断-')
            pump(root, lambda: not search.running and search.hits, timeout=20)
            self.assertEqual(len(search.hits), MAX_HITS)
            self.assertIn(f'仅显示前 {MAX_HITS} 处', search.status.cget('text'))

            root.deiconify()
            search.window.deiconify()
            search.window.lift()
            root.update()
            root.update_idletasks()
            png = Path(temp_root()) / 'folder-search-window.png'
            capture_window_png(search.window, png)
            self.assertTrue(png.is_file())
            with Image.open(png) as image:
                self.assertGreaterEqual(image.size[0], 200)
                self.assertGreaterEqual(image.size[1], 150)
                extrema = image.convert('L').getextrema()
                self.assertNotEqual(extrema[0], extrema[1])

        self.run_isolated(check)


if __name__ == '__main__':
    unittest.main(verbosity=2)
