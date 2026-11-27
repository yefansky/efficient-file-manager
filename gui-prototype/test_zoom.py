"""Hidden Tk tests for bounded, persistent workspace scaling."""
import os
import tempfile
import tkinter as tk
import tkinter.font as tkfont
import unittest
from pathlib import Path
import time
from PIL import Image

from zoom import ZoomController, load_zoom
from markdown_preview import render_markdown
from themes import THEMES
from app import App
from core import list_directory


class _Service:
    def list_directory(self, path): return list_directory(path)
    def close(self): pass


class ZoomTests(unittest.TestCase):
    def test_widgets_and_tags_scale_and_reset(self):
        root = tk.Tk(); root.withdraw()
        label = tk.Label(root, text='hello', font=('Microsoft YaHei UI', 10)); label.pack()
        text = tk.Text(root, font=('Consolas', 10)); text.pack()
        text.tag_configure('h1', font=('Microsoft YaHei UI', 20, 'bold'))
        calls = []
        zoom = ZoomController(root, images_changed=calls.append)
        try:
            zoom.install_mouse(); zoom.set(150, persist=False)
            self.assertEqual(label.bindtags()[0], 'ZoomMouse')
            self.assertEqual(text.bindtags()[0], 'ZoomMouse')
            actual = tkfont.Font(root=root, font=label.cget('font')).actual()
            heading = tkfont.Font(root=root, font=text.tag_cget('h1', 'font')).actual()
            self.assertEqual(abs(actual['size']), 15)
            self.assertEqual(abs(heading['size']), 30)
            extra = tk.Label(root, text='new', font=('Microsoft YaHei UI', 10)); extra.pack()
            zoom.refresh()
            self.assertEqual(abs(tkfont.Font(root=root, font=extra.cget('font')).actual()['size']), 15)
            zoom.reset()
            self.assertEqual(abs(tkfont.Font(root=root, font=label.cget('font')).actual()['size']), 10)
            self.assertEqual(zoom.wheel(type('Event', (), {'delta': 120})()), 'break')
            self.assertEqual(zoom.value, 110)
        finally:
            zoom.close(); root.update_idletasks(); root.destroy()

    def test_persistence_and_corrupt_preference_protection(self):
        with tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT']) as tmp:
            path = Path(tmp) / 'zoom.json'
            root = tk.Tk(); root.withdraw()
            zoom = ZoomController(root, path)
            try:
                zoom.set(130); self.assertEqual(load_zoom(path), 130)
                zoom.close()
                restored = ZoomController(root, path)
                self.assertEqual(restored.value, 130)
                restored.close()
                path.write_bytes(b'{bad')
                damaged = ZoomController(root, path)
                self.assertIsNone(damaged.path)
                damaged.set(140)
                self.assertEqual(path.read_bytes(), b'{bad')
                damaged.close()
            finally:
                root.update_idletasks(); root.destroy()

    def test_late_markdown_widgets_and_embedded_images_follow_zoom(self):
        root = tk.Tk(); root.withdraw()
        zoom = ZoomController(root)
        try:
            zoom.install_mouse(); zoom.set(150, persist=False)
            widget = tk.Text(root, font=('Microsoft YaHei UI', 10)); widget.pack()
            image = Image.new('RGB', (20, 10), 'red')
            render_markdown(widget, [{'kind':'image', 'image':image, 'role':'graphic', 'block':False}], THEMES['石墨'])
            name = widget._zoom_sources[0][0]
            end = time.monotonic() + 3
            while time.monotonic() < end and widget._zoom_image_applied.get(name) != 150:
                root.update(); time.sleep(.01)
            self.assertEqual(widget._zoom_image_applied.get(name), 150)
            self.assertEqual(widget._zoom_photo_refs[name].width(), 30)
            self.assertEqual(abs(tkfont.Font(root=root, font=widget.cget('font')).actual()['size']), 15)
            self.assertEqual(widget.bindtags()[0], 'ZoomMouse')
            zoom.set(100, persist=False)
            end = time.monotonic() + 3
            while time.monotonic() < end and widget._zoom_image_applied.get(name) != 100:
                root.update(); time.sleep(.01)
            self.assertEqual(widget._zoom_photo_refs[name].width(), 20)
        finally:
            zoom.close(); root.update_idletasks(); root.destroy()

    def test_actual_shortcut_events_and_control_wheel_do_not_scroll(self):
        with tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT']) as tmp:
            base = Path(tmp); left, right = base / 'left', base / 'right'
            left.mkdir(); right.mkdir()
            root = tk.Tk(); root.withdraw(); app = App(root, left, right, _Service())
            try:
                root.update()
                root.event_generate('<Control-Shift-KeyPress-plus>'); root.update()
                self.assertEqual(app.zoom_controller.value, 110)
                self.assertTrue(root.bind('<Control-KP_Add>'))
                self.assertTrue(root.bind('<Control-KP_Subtract>'))
                self.assertTrue(root.bind('<Control-KP_0>'))
                # Tk's synthetic Windows keypad events report keysym '??';
                # verify bindings above and exercise the main keyboard here.
                root.event_generate('<Control-KeyPress-equal>'); root.update()
                self.assertEqual(app.zoom_controller.value, 120)
                root.event_generate('<Control-KeyPress-minus>'); root.update()
                self.assertEqual(app.zoom_controller.value, 110)
                root.event_generate('<Control-KeyPress-0>'); root.update()
                self.assertEqual(app.zoom_controller.value, 100)
                widget = app.preview
                widget.configure(state='normal'); widget.insert('end', '\n'.join('line' for _ in range(100)))
                widget.configure(state='disabled'); widget.yview_moveto(.5)
                before = widget.yview()[0]
                widget.event_generate('<Control-MouseWheel>', delta=120); root.update()
                self.assertEqual(app.zoom_controller.value, 110)
                self.assertAlmostEqual(widget.yview()[0], before, places=3)
            finally:
                app.close()


if __name__ == '__main__': unittest.main(verbosity=2)
