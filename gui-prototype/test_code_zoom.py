import os
from pathlib import Path
import tempfile
import tkinter as tk
from tkinter import font
import unittest
from unittest.mock import patch

from app import App
from test_themes import Service, pump
from zoom import ZoomController, load_zoom


def size(widget):
    return abs(font.Font(root=widget, font=widget.cget('font')).actual()['size'])


class CodeZoomTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT'])
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.root = tk.Tk()
        self.root.geometry('1200x760')

    def test_code_wheel_and_reused_preview(self):
        path = self.base / '样例.lua'
        path.write_bytes(('-- 例子\nlocal a = 10\n' * 150).encode('gbk'))
        root = self.root
        with patch.dict(os.environ, YAZI_GUI_SESSION=str(self.base / 'state' / 'tabs.json')):
            app = App(root, self.base, self.base, Service())
        self.addCleanup(app.close)
        pane, view, zoom = app.left, app.preview, app.zoom_controller
        pump(root, lambda: pane.current_path and app.right.current_path, 15)
        app.set_active(pane)
        if not app.focus_mode:
            app.toggle_focus_mode()
        row = next(i for i, item in enumerate(pane.entries, 1) if item.path == path)
        pane.list.selection_clear(0, 'end')
        pane.list.selection_set(row)
        pane.list.activate(row)
        app.update_preview(pane)
        pump(root, lambda: view.tag_ranges('syntax_keyword'), 15)
        pane.list.focus_set()
        view.yview_moveto(.4)
        view.tag_add('sel', '5.0', '5.2')
        root.update()
        before = (size(pane.list), pane.list.winfo_width(), view.tag_ranges('sel'),
                  view.index('@0,0').split('.')[0], view.tag_ranges('syntax_keyword'))
        original = size(view)
        # Wheel delivered to the focused list, with the pointer over source.
        pane.list.event_generate('<Control-MouseWheel>', delta=120,
                                 rootx=view.winfo_rootx()+20, rooty=view.winfo_rooty()+25)
        root.update()
        self.assertEqual((zoom.value, zoom.code_value), (100, 110))
        self.assertGreater(size(view), original)
        self.assertEqual(before, (size(pane.list), pane.list.winfo_width(), view.tag_ranges('sel'),
                                  view.index('@0,0').split('.')[0], view.tag_ranges('syntax_keyword')))
        self.assertFalse(zoom.path.exists())
        view.event_generate('<Control-MouseWheel>', x=25, y=25, delta=120)
        root.update()
        self.assertEqual(zoom.code_value, 120)
        app.apply_code_theme('Dracula')
        zoom.refresh()
        self.assertGreater(size(view), original)
        old = view.yview()
        view.event_generate('<MouseWheel>', x=25, y=25, delta=-120)
        root.update()
        self.assertNotEqual(view.yview(), old)
        self.assertEqual(zoom.code_value, 120)
        app.open_file(path)
        reader = next(w for w in app.tabs[str(path)].winfo_children() if isinstance(w, tk.Text))
        pump(root, lambda: reader.tag_ranges('syntax_keyword'), 15)
        initial = size(reader)
        reader.event_generate('<Control-MouseWheel>', delta=-120, x=32, y=32)
        root.update()
        self.assertEqual((zoom.value, zoom.code_value), (100, 110))
        self.assertLess(size(reader), initial)
        menu = app.code_picker.nametowidget(app.code_picker.cget('menu'))
        root.tk.call(menu.cget('postcommand'))
        menu.invoke('end')
        self.assertEqual(zoom.code_value, 100)
        zoom.set_code(150)
        app.set_preview('普通文字')
        self.assertEqual(size(view), original)
        app.show_panels()
        root.update()
        pane.list.event_generate('<Control-MouseWheel>', delta=120, x=20, y=20)
        root.update()
        self.assertEqual((zoom.value, zoom.code_value), (110, 150))

    def test_bounds_restore_and_corruption(self):
        self.addCleanup(self.root.destroy)
        path = self.base / 'zoom.json'
        zoom = ZoomController(self.root, path)
        zoom.set(120)
        zoom.set_code(500)
        self.assertEqual(zoom.code_value, 200)
        zoom.set_code(0)
        zoom.close()
        self.assertEqual(load_zoom(path), 120)
        self.assertEqual(load_zoom(zoom.code_path), 70)
        restored = ZoomController(self.root, path)
        self.assertEqual((restored.value, restored.code_value), (120, 70))
        restored.close()
        zoom.code_path.write_bytes(b'{broken')
        damaged = ZoomController(self.root, path)
        self.assertEqual((damaged.value, damaged.code_value), (120, 100))
        damaged.set_code(130)
        damaged.close()
        self.assertEqual(zoom.code_path.read_bytes(), b'{broken')
