"""Run on isolated_desktop.py. Only synthetic files and Tk events are used."""
import os
from pathlib import Path
import tempfile
import tkinter as tk
import unittest
from unittest.mock import patch

from app import App
from interactive_html import InteractiveHtmlHost
from test_interactive_html_app_qa import Service, pump


class SplitLayout(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT'])
        self.addCleanup(tmp.cleanup)
        left, right = Path(tmp.name)/'left', Path(tmp.name)/'right'
        left.mkdir()
        right.mkdir()
        (left/'example.html').write_text('<p>local page</p>', encoding='utf8')
        self.root = tk.Tk()
        self.app = App(self.root, left, right, Service())
        self.addCleanup(self.app.close)
        self.root.geometry('1200x760')
        pump(self.root, lambda: self.app.left.current_path == left and self.app.right.current_path == right)
        self.root.update()

    def drag(self, delta):
        bar = self.app.divider
        self.stamp = getattr(self, 'stamp', 0) + 1000
        bar.event_generate('<ButtonPress-1>', x=6, y=100, time=self.stamp)
        bar.event_generate('<B1-Motion>', x=6+delta, y=100)
        self.root.update()
        bar.event_generate('<ButtonRelease-1>', x=6, y=100, time=self.stamp + 100)
        self.root.update()

    def test_modes_and_right_active(self):
        a = self.app
        start = a.left.winfo_width()
        self.drag(140)
        self.assertEqual(a.left.winfo_width(), start + 140)
        a.set_active(a.right)
        a.toggle_focus_mode()
        self.root.update()
        self.assertEqual(a.right.winfo_x(), 0)
        self.assertEqual(a.right.winfo_width(), start)
        self.drag(-180)
        self.assertEqual(a.right.winfo_width(), start - 180)
        a.switch_active_button()
        self.root.update()
        self.assertEqual(a.left.winfo_width(), start - 180)
        a.toggle_focus_mode()
        self.root.update()
        self.assertEqual(a.left.winfo_width(), start + 140)
        self.assertGreater(a.right.winfo_x(), a.divider.winfo_x())
        self.root.geometry('1050x720')
        self.root.update()
        self.assertAlmostEqual(a.left.winfo_width()/(a.panels.winfo_width()-12),
                               (start+140)/(start*2), delta=.003)
        self.drag(-2000)
        self.assertEqual(a.left.winfo_width(), 180)
        a._reset_split(None)
        self.root.update()
        self.assertLessEqual(abs(a.left.winfo_width()-a.right.winfo_width()), 1)

    def test_live_html_resize_without_reload(self):
        a = self.app
        pane = a.left
        pane.list.selection_clear(0, 'end')
        pane.list.selection_set(1)
        with patch('app.InteractiveHtmlHost', lambda *args, **kw: InteractiveHtmlHost(*args, testing=True, **kw)):
            a.toggle_focus_mode()
            pump(self.root, lambda: getattr(a.preview, '_html_host', None) and
                 not a.preview._html_holder._html_loading.winfo_manager(), timeout=20)
            host = a.preview._html_host

            def evaluate(script):
                result = []
                host.evaluate_for_test(script, result.append)
                pump(self.root, lambda: bool(result))
                return result[0]

            width = evaluate('window.keepState = 99; window.innerWidth')
            self.drag(-200)
            pump(self.root, lambda: evaluate('window.innerWidth') > width + 80)
            self.assertIs(host, a.preview._html_host)
            self.assertEqual(evaluate('window.keepState'), 99)
            print('HTML width', width, '->', evaluate('window.innerWidth'))
