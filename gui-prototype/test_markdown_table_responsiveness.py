"""Table-resource work must not block browsing or overwrite later selection."""
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
import tkinter as tk
from PIL import Image

from app import App
from core import list_directory


class Service:
    def list_directory(self, path):
        return list_directory(path)

    def close(self):
        pass


def pump(root, predicate, timeout=5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        root.update()
        if predicate(): return
        time.sleep(.01)
    raise AssertionError('界面未在时限内更新')


class TablePreviewResponsiveness(unittest.TestCase):
    def test_common_sized_table_renders_without_blocking_switch(self):
        with tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT']) as directory:
            base = Path(directory); left, right = base / 'left', base / 'right'
            left.mkdir(); right.mkdir()
            source = '| 一 | 二 | 三 | 四 |\n| --- | --- | --- | --- |\n' + '| 内容 | 内容 | 内容 | 内容 |\n' * 33
            (left / 'a.md').write_text(source, encoding='utf8')
            (left / 'b.txt').write_text('NEXT_SELECTED', encoding='utf8')
            root = tk.Tk(); root.withdraw(); app = App(root, left, right, Service())
            def select(name):
                pane = app.left
                i = next(i for i, entry in enumerate(pane.entries) if entry.name == name)
                pane.list.selection_clear(0, 'end'); pane.list.selection_set(i + 1)
                app.update_preview(pane)
            try:
                pump(root, lambda: app.left.current_path == left and app.right.current_path == right)
                app.set_active(app.left); app.toggle_focus_mode(); select('a.md')
                pump(root, lambda: bool(getattr(app.preview, '_rich_windows', [])), timeout=8)
                ticks = []; start = time.monotonic()
                root.after(20, lambda: ticks.append(time.monotonic()))
                select('b.txt')
                pump(root, lambda: ticks and 'NEXT_SELECTED' in app.preview.get('1.0', 'end'), timeout=3)
                self.assertLess(ticks[0] - start, .8)
            finally:
                app.close()

    def test_slow_table_image_does_not_block_or_override_new_file(self):
        with tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT']) as directory:
            base = Path(directory)
            left, right = base / 'left', base / 'right'
            left.mkdir(); right.mkdir()
            (left / 'a.md').write_text('| 图片 |\n| --- |\n| ![图](图.png) |\n', encoding='utf8')
            (left / 'b.txt').write_text('最新预览独立内容', encoding='utf8')
            root = tk.Tk(); root.withdraw()
            app = App(root, left, right, Service())
            started, release = threading.Event(), threading.Event()
            def slow_image(*args, **kwargs):
                started.set(); release.wait(3)
                return Image.new('RGB', (2, 2), 'red')
            def select(name):
                pane = app.left
                i = next(i for i, entry in enumerate(pane.entries) if entry.name == name)
                pane.list.selection_clear(0, 'end'); pane.list.selection_set(i + 1)
                app.update_preview(pane)
            try:
                pump(root, lambda: app.left.current_path == left and app.right.current_path == right)
                with patch('markdown_preview._load_local_image', side_effect=slow_image):
                    app.set_active(app.left); app.toggle_focus_mode(); select('a.md')
                    pump(root, started.is_set)
                    ticks = []
                    root.after(20, lambda: ticks.append(True))
                    select('b.txt')
                    pump(root, lambda: ticks and '最新预览独立内容' in app.preview.get('1.0', 'end'))
                    release.set()
                    deadline = time.monotonic() + .4
                    while time.monotonic() < deadline:
                        root.update(); time.sleep(.01)
                    self.assertIn('最新预览独立内容', app.preview.get('1.0', 'end'))
                    self.assertFalse(getattr(app.preview, '_rich_windows', []))
            finally:
                release.set()
                app.close()


if __name__ == '__main__': unittest.main(verbosity=2)
