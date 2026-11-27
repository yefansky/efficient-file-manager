"""Behavioral regression for navigation while a preview read is slow."""
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
import tkinter as tk

from app import App
from core import list_directory, read_preview


class Service:
    def list_directory(self, path):
        return list_directory(path)

    def close(self):
        pass


def pump(root, condition, timeout=5):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        root.update()
        if condition():
            return
        time.sleep(.01)
    raise AssertionError('state did not converge')


class PreviewResponsivenessTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT'])
        self.base = Path(self.tmp.name)
        self.left, self.right = self.base / 'left', self.base / 'right'
        self.left.mkdir(); self.right.mkdir()
        (self.left / 'slow.md').write_text('# slow marker\n', encoding='utf-8')
        (self.left / 'latest.txt').write_text('LATEST_CONTENT', encoding='utf-8')
        (self.left / 'folder').mkdir()
        (self.left / 'folder' / 'child_name.txt').write_text('child', encoding='utf-8')
        (self.left / 'empty_folder').mkdir()
        self.root = tk.Tk(); self.root.withdraw()
        self.app = App(self.root, self.left, self.right, Service())
        pump(self.root, lambda: self.app.left.current_path == self.left and self.app.right.current_path == self.right)

    def tearDown(self):
        self.app.close(); self.tmp.cleanup()

    def select(self, name):
        pane = self.app.left
        i = next(i for i, item in enumerate(pane.entries) if item.name == name)
        pane.list.selection_clear(0, 'end')
        pane.list.selection_set(i + 1)
        self.app.update_preview(pane)

    def test_slow_old_read_never_overwrites_new_selection_or_blocks_ui(self):
        started, release = threading.Event(), threading.Event()
        def slow_read(path):
            if Path(path).name == 'slow.md':
                started.set()
                release.wait(3)
            return read_preview(path)

        try:
            with patch('app.read_preview', side_effect=slow_read):
                self.app.set_active(self.app.left)
                self.app.toggle_focus_mode()
                self.select('slow.md')
                pump(self.root, started.is_set)
                ticks = []
                self.root.after(20, lambda: ticks.append(time.monotonic()))
                self.select('latest.txt')
                pump(self.root, lambda: bool(ticks), timeout=1)
                release.set()
                pump(self.root, lambda: 'LATEST_CONTENT' in self.app.preview.get('1.0', 'end'))
                # Let a late stale result reach the UI queue, then verify the last choice remains.
                deadline = time.monotonic() + .35
                while time.monotonic() < deadline:
                    self.root.update(); time.sleep(.01)
                visible = self.app.preview.get('1.0', 'end')
                self.assertIn('LATEST_CONTENT', visible)
                self.assertNotIn('slow marker', visible)
        finally:
            release.set()

    def test_rapid_navigation_only_loads_the_final_file(self):
        reads = []
        def record(path):
            reads.append(Path(path).name)
            return read_preview(path)

        with patch('app.read_preview', side_effect=record):
            self.app.set_active(self.app.left)
            self.app.toggle_focus_mode()
            for i in range(30):
                self.select('slow.md' if i % 2 == 0 else 'latest.txt')
            pump(self.root, lambda: 'LATEST_CONTENT' in self.app.preview.get('1.0', 'end'))
            self.assertEqual(reads, ['latest.txt'])

    def test_many_markdown_segments_keep_event_loop_responsive(self):
        # Many tiny styled segments stress widget insertion, not just background I/O.
        (self.left / 'slow.md').write_text('# Stress\n\n' + '**bold** plain ' * 3000, encoding='utf-8')
        self.app.set_active(self.app.left)
        self.app.toggle_focus_mode()
        ticks = []
        running = [True]
        timer = [None]
        def heartbeat():
            ticks.append(time.monotonic())
            if running[0]:
                timer[0] = self.root.after(20, heartbeat)
        timer[0] = self.root.after(20, heartbeat)
        self.select('slow.md')
        switched = []
        requested = time.monotonic() + .18
        def switch():
            switched.append(time.monotonic())
            self.select('latest.txt')
        self.root.after(180, switch)
        try:
            pump(self.root, lambda: switched and 'LATEST_CONTENT' in self.app.preview.get('1.0', 'end'), timeout=8)
            self.assertLess(switched[0] - requested, .8, 'large Markdown delayed the next selection')
            self.assertGreaterEqual(len(ticks), 3)
            if len(ticks) > 1:
                self.assertLess(max(b - a for a, b in zip(ticks, ticks[1:])), .8,
                                'large Markdown stalled the Tk event loop')
        finally:
            running[0] = False
            if timer[0]: self.root.after_cancel(timer[0])

    def test_large_markdown_preview_renders_beyond_former_limit(self):
        source = '# Large document\n\n' + ('ordinary line\n' * 7000) + '\nEND_OF_LONG_DOCUMENT\n'
        self.assertGreater(len(source), 65536)
        (self.left / 'slow.md').write_text(source, encoding='utf-8')
        self.app.set_active(self.app.left)
        self.app.toggle_focus_mode()
        self.select('slow.md')
        pump(self.root, lambda: 'END_OF_LONG_DOCUMENT' in self.app.preview.get('1.0', 'end'), timeout=12)
        self.assertTrue(self.app.preview.tag_ranges('h1'))
        self.assertNotIn('原文显示', self.app.preview.get('1.0', '3.0'))

    def test_directory_preview_and_fast_file_switch(self):
        self.app.set_active(self.app.left)
        self.app.toggle_focus_mode()
        self.select('folder')
        pump(self.root, lambda: 'child_name.txt' in self.app.preview.get('1.0', 'end'))
        self.assertGreater(int(self.app.preview.cget('spacing1')), 0)
        self.assertGreater(int(self.app.preview.cget('spacing3')), 0)
        self.select('latest.txt')
        pump(self.root, lambda: 'LATEST_CONTENT' in self.app.preview.get('1.0', 'end'))
        self.assertEqual(int(self.app.preview.cget('spacing1')), 0)
        self.assertEqual(int(self.app.preview.cget('spacing3')), 0)
        self.select('empty_folder')
        pump(self.root, lambda: '空' in self.app.preview.get('1.0', 'end'))
        self.assertNotIn('LATEST_CONTENT', self.app.preview.get('1.0', 'end'))

    def test_slow_directory_result_is_discarded_and_errors_are_visible(self):
        self.app.set_active(self.app.left)
        self.app.toggle_focus_mode()
        started, release = threading.Event(), threading.Event()
        real_list = self.app.service.list_directory
        def delayed_list(path):
            if Path(path).name == 'folder':
                started.set()
                release.wait(3)
            if Path(path).name == 'empty_folder':
                raise PermissionError('PREVIEW_TEST_DENIED')
            return real_list(path)
        try:
            with patch.object(self.app.service, 'list_directory', side_effect=delayed_list):
                self.select('folder')
                pump(self.root, started.is_set)
                self.select('latest.txt')
                pump(self.root, lambda: 'LATEST_CONTENT' in self.app.preview.get('1.0', 'end'))
                release.set()
                deadline = time.monotonic() + .3
                while time.monotonic() < deadline:
                    self.root.update(); time.sleep(.01)
                self.assertIn('LATEST_CONTENT', self.app.preview.get('1.0', 'end'))
                self.assertNotIn('child_name.txt', self.app.preview.get('1.0', 'end'))
                self.select('empty_folder')
                pump(self.root, lambda: 'PREVIEW_TEST_DENIED' in self.app.preview.get('1.0', 'end'))
                self.assertIn('无法预览', self.app.preview.get('1.0', 'end'))
        finally:
            release.set()


if __name__ == '__main__':
    unittest.main(verbosity=2)
