"""Workspace lifecycle checks using a non-GUI stand-in for the native browser."""
import os
import tempfile
import threading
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


def pump(root, predicate, timeout=8):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        root.update()
        if predicate(): return
        time.sleep(.01)
    raise AssertionError('GUI state did not converge')


class FakeHost:
    instances = []
    def __init__(self, parent, path, **kwargs):
        self.parent, self.path, self.options = parent, Path(path), kwargs
        self.closed, self.hidden, self.shown = False, False, False
        self.__class__.instances.append(self)
    def show(self): self.hidden = False; self.shown = True
    def hide(self): self.hidden = True
    def close(self): self.closed = True
    def resize(self): pass
    def set_zoom(self, value): self.zoom = value
    def set_shortcuts(self, value): self.shortcuts = dict(value)
    def focus(self): pass
    def back(self): pass
    def forward(self): pass
    def refresh(self): pass


class InteractiveHtmlAppQA(unittest.TestCase):
    def setUp(self):
        FakeHost.instances = []
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT'])
        self.base = Path(self.tmp.name); self.left = self.base / '左'; self.right = self.base / '右'
        self.left.mkdir(); self.right.mkdir()
        self.page = self.left / '示例.html'; self.page.write_text('<button>真实源码</button>', encoding='utf-8')
        self.text = self.left / 'later.txt'; self.text.write_text('LATEST_MARKER', encoding='utf-8')
        self.root = tk.Tk(); self.root.withdraw()
        self.host_patch = patch('app.InteractiveHtmlHost', FakeHost); self.host_patch.start()
        self.app = App(self.root, self.left, self.right, Service())
        pump(self.root, lambda: self.app.left.current_path == self.left and self.app.right.current_path == self.right)

    def tearDown(self):
        self.app.close(); self.host_patch.stop(); self.tmp.cleanup()

    def select(self, path):
        pane = self.app.left
        i = next(i for i, item in enumerate(pane.entries) if item.path == path)
        pane.list.selection_clear(0, 'end'); pane.list.selection_set(i + 1)
        self.app.update_preview(pane)

    def test_large_html_streams_to_end_in_preview_and_reading(self):
        from interactive_html import InteractiveHtmlHost
        from core import read_preview
        self.page.write_bytes(b'<!doctype html><!--' + b'x' * (5 * 1024 * 1024)
                              + b'--><script>document.title="END_OK"</script>')
        with self.assertRaises(ValueError):
            read_preview(self.page)
        ready = []
        def browser(parent, path, **kwargs):
            callback = kwargs.pop('on_ready')
            host = InteractiveHtmlHost(parent, path, testing=True, **kwargs,
                                       on_ready=lambda: (callback(), ready.append(host)))
            return host
        def check_page(index):
            pump(self.root, lambda: len(ready) > index, timeout=25)
            values = []
            ready[index].evaluate_for_test('document.title', values.append)
            pump(self.root, lambda: bool(values))
            self.assertEqual(values, ['END_OK'])
        with patch('app.InteractiveHtmlHost', browser):
            self.app.set_active(self.app.left); self.app.toggle_focus_mode()
            self.select(self.page)
            check_page(0)
            self.assertLess(len(self.app.preview._html_state['source']), 65536)
            self.select(self.text)
            pump(self.root, lambda: 'LATEST_MARKER' in self.app.preview.get('1.0', 'end'))
            self.app.open_file(self.page)
            check_page(1)

    def test_large_htm_source_is_bounded_at_multibyte_boundary(self):
        from app import large_html_prefix, html_initial_source
        path = self.left / '大文件.HTM'
        path.write_bytes(b'a' * (48 * 1024 - 1) + '测试'.encode() + b'x' * (3 * 1024 * 1024))
        self.assertIsNone(html_initial_source(path))
        source = large_html_prefix(path)
        self.assertTrue(source.startswith('a' * (48 * 1024 - 1) + '\n[大文件'))
        self.assertLess(len(source), 65536)

    def test_source_roundtrip_and_navigation_disposes_old_host(self):
        self.app.set_active(self.app.left); self.app.toggle_focus_mode()
        self.select(self.page)
        pump(self.root, lambda: getattr(self.app.preview, '_html_host', None) is not None)
        host = self.app.preview._html_host
        self.assertFalse(host.options['allow_network'])
        self.app.toggle_html(); self.assertTrue(host.hidden)
        self.assertIn('真实源码', self.app.preview.get('1.0', 'end'))
        self.app.toggle_html(); self.assertIs(self.app.preview._html_host, host)
        self.assertFalse(host.hidden)
        self.select(self.text)
        pump(self.root, lambda: 'LATEST_MARKER' in self.app.preview.get('1.0', 'end'))
        self.assertTrue(host.closed)
        self.assertIsNone(getattr(self.app.preview, '_html_host', None))

    def test_late_source_result_never_opens_old_page(self):
        self.page.write_bytes(b'<!--' + b'x' * (3 * 1024 * 1024) + b'-->')
        self.app.set_active(self.app.left); self.app.toggle_focus_mode()
        started, release = threading.Event(), threading.Event()
        original = self.app.prepare_html
        def slow(*args):
            started.set(); release.wait(3); return original(*args)
        try:
            with patch.object(self.app, 'prepare_html', side_effect=slow):
                self.select(self.page); pump(self.root, started.is_set)
                self.select(self.text); pump(self.root, lambda: 'LATEST_MARKER' in self.app.preview.get('1.0', 'end'))
                release.set()
                deadline = time.monotonic() + .4
                while time.monotonic() < deadline: self.root.update(); time.sleep(.01)
                self.assertIn('LATEST_MARKER', self.app.preview.get('1.0', 'end'))
                self.assertFalse(FakeHost.instances)
        finally:
            release.set()

    def test_full_screen_host_closed_with_last_tab_and_prior_mode_restored(self):
        self.app.set_active(self.app.left); self.app.toggle_focus_mode()
        self.app.open_file(self.page)
        frame = self.app.tabs[str(self.page)]
        widget = next(child for child in frame.winfo_children() if isinstance(child, tk.Text))
        pump(self.root, lambda: getattr(widget, '_html_host', None) is not None)
        host = widget._html_host
        self.app.toggle_html(); self.assertTrue(host.hidden)
        self.app.toggle_html(); self.assertFalse(host.hidden)
        self.app.close_current_tab()
        self.assertTrue(host.closed)
        self.assertNotIn(str(self.page), self.app.tabs)
        self.assertTrue(self.app.focus_mode)
        self.assertEqual(self.app.panels.winfo_manager(), 'pack')


if __name__ == '__main__': unittest.main(verbosity=2)
