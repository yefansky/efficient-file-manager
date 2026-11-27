"""Current-page source requests are asynchronous and generation-safe."""
import os
import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

from app import App
from core import list_directory

class Service:
    def list_directory(self, path): return list_directory(path)
    def close(self): pass

class Host:
    instances = []
    def __init__(self, parent, path, **kwargs):
        self.path = path; self.callbacks = []; self.closed = False
        Host.instances.append(self)
    def set_shortcuts(self, mapping): pass
    def set_zoom(self, value): pass
    def show(self): pass
    def hide(self): pass
    def resize(self): pass
    def focus(self): pass
    def close(self): self.closed = True
    def request_source(self, callback): self.callbacks.append(callback)

def pump(root, condition, timeout=6):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        root.update()
        if condition(): return
        time.sleep(.01)
    raise AssertionError('state did not converge')

class CurrentPageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT'])
        self.base = Path(self.temp.name); self.left = self.base / 'left'; self.right = self.base / 'right'
        self.left.mkdir(); self.right.mkdir()
        self.path = self.left / 'page.html'; self.path.write_text('<h1>ORIGINAL</h1>', encoding='utf-8')
        self.other = self.left / 'other.txt'; self.other.write_text('LATEST', encoding='utf-8')
        self.patcher = patch('app.InteractiveHtmlHost', Host); self.patcher.start()
        self.root = tk.Tk(); self.root.withdraw(); self.app = App(self.root, self.left, self.right, Service())
        pump(self.root, lambda: self.app.left.current_path == self.left and self.app.right.current_path == self.right)
        self.app.set_active(self.app.left); self.app.toggle_focus_mode()
        self.select(self.path)
        pump(self.root, lambda: bool(getattr(self.app.preview, '_html_host', None)))

    def tearDown(self):
        self.app.close(); self.patcher.stop(); self.temp.cleanup()

    def select(self, path):
        pane = self.app.left
        index = next(i for i, item in enumerate(pane.entries) if item.path == path)
        pane.list.selection_clear(0, 'end'); pane.list.selection_set(index + 1)
        self.app.update_preview(pane)

    def test_current_dom_replaces_original_source(self):
        host = self.app.preview._html_host
        self.app.toggle_html()
        self.assertIn('正在读取', self.app.preview.get('1.0', 'end'))
        host.callbacks.pop()({'html':'<html><body>NEW_CURRENT_PAGE</body></html>', 'truncated':False})
        pump(self.root, lambda: 'NEW_CURRENT_PAGE' in self.app.preview.get('1.0', 'end'))
        self.assertNotIn('ORIGINAL', self.app.preview.get('1.0', 'end'))

    def test_late_result_does_not_override_new_selection(self):
        host = self.app.preview._html_host
        self.app.toggle_html(); callback = host.callbacks.pop()
        self.select(self.other)
        pump(self.root, lambda: 'LATEST' in self.app.preview.get('1.0', 'end'))
        callback({'html':'<p>STALE_PAGE</p>', 'truncated':False})
        for _ in range(5): self.root.update(); time.sleep(.01)
        self.assertIn('LATEST', self.app.preview.get('1.0', 'end'))
        self.assertNotIn('STALE_PAGE', self.app.preview.get('1.0', 'end'))
        self.assertTrue(host.closed)

    def test_failure_preserves_original(self):
        host = self.app.preview._html_host
        self.app.toggle_html(); host.callbacks.pop()({'error':'closed'})
        pump(self.root, lambda: 'ORIGINAL' in self.app.preview.get('1.0', 'end'))
        self.assertIn('原文件源码', self.app.status.get())

    def test_large_reading_source_is_incremental_and_can_be_interrupted(self):
        self.app.open_file(self.path)
        frame = self.app.tabs[str(self.path)]
        widget = next(item for item in frame.winfo_children() if isinstance(item, tk.Text))
        pump(self.root, lambda: bool(getattr(widget, '_html_host', None)))
        host = widget._html_host
        self.app.toggle_html()
        source = '<p>large line</p>\n' * 115000
        self.assertGreater(len(source), 1900000)
        host.callbacks.pop()({'html':source, 'truncated':False})
        pump(self.root, lambda: bool(getattr(widget, '_html_source_job', None)), timeout=12)
        ticks = []
        self.root.after(20, lambda: ticks.append(time.monotonic()))
        start = time.monotonic()
        self.app.open_file(self.other)
        pump(self.root, lambda: bool(ticks), timeout=2)
        self.assertLess(ticks[0] - start, .8)
        self.assertIsNone(getattr(widget, '_html_source_job', None))
        self.assertTrue(widget._html_source_incomplete)
        self.assertLess(len(widget.get('1.0', 'end-1c')), len(source))

    def test_large_reading_source_completes_without_losing_data(self):
        self.app.open_file(self.path)
        frame = self.app.tabs[str(self.path)]
        widget = next(item for item in frame.winfo_children() if isinstance(item, tk.Text))
        pump(self.root, lambda: bool(getattr(widget, '_html_host', None)))
        self.app.toggle_html()
        source = '<p>large line</p>\n' * 115000
        widget._html_host.callbacks.pop()({'html':source, 'truncated':False})
        ticks = []
        running = [True]
        job = [None]
        def heartbeat():
            ticks.append(time.monotonic())
            if running[0]: job[0] = self.root.after(20, heartbeat)
        job[0] = self.root.after(20, heartbeat)
        try:
            pump(self.root, lambda: getattr(widget, '_html_source_incomplete', True) is False
                 and bool(getattr(widget, '_code_spans', None)), timeout=30)
            self.assertEqual(widget.get('1.0', 'end-1c'), source)
            self.assertGreater(len(ticks), 2)
            self.assertLess(max(b-a for a,b in zip(ticks, ticks[1:])), .8)
        finally:
            running[0] = False
            if job[0]: self.root.after_cancel(job[0])

if __name__ == '__main__': unittest.main(verbosity=2)
