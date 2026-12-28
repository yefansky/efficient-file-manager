"""Bounded workspace font scaling without changing user documents."""
from __future__ import annotations

import json
import os
import tempfile
import tkinter as tk
from tkinter import font as tkfont, ttk
from pathlib import Path
from weakref import WeakKeyDictionary, WeakSet

MIN_ZOOM, MAX_ZOOM, STEP = 70, 200, 10


def load_zoom(path):
    try:
        raw = Path(path).read_bytes()
    except FileNotFoundError:
        return 100
    try:
        if len(raw) > 1024: raise ValueError('缩放记录过大')
        value = json.loads(raw.decode('utf-8'))
        if (not isinstance(value, dict) or set(value) != {'version', 'zoom'} or
                value['version'] != 1 or type(value['zoom']) is not int or
                not MIN_ZOOM <= value['zoom'] <= MAX_ZOOM):
            raise ValueError('缩放记录格式无效')
        return value['zoom']
    except (ValueError, UnicodeError) as exc:
        raise ValueError('缩放记录损坏，不会覆盖') from exc


def save_zoom(path, value):
    path = Path(path)
    if type(value) is not int or not MIN_ZOOM <= value <= MAX_ZOOM:
        raise ValueError('缩放值无效')
    temporary = None
    try:
        fd, temporary = tempfile.mkstemp(prefix='.zoom-', suffix='.tmp', dir=path.parent)
        with os.fdopen(fd, 'wb') as out:
            out.write(json.dumps({'version': 1, 'zoom': value}).encode('utf-8'))
            out.flush(); os.fsync(out.fileno())
        os.replace(temporary, path); temporary = None
    finally:
        if temporary:
            try: os.unlink(temporary)
            except FileNotFoundError: pass


class ZoomController:
    """Scale widget and rich text fonts, preserving their original sizes.

    New widgets and tags created by asynchronous previews are picked up during
    a low-frequency refresh only while a non-default zoom is active.
    """
    def __init__(self, root, path=None, notify=None, images_changed=None):
        self.root, self.path = root, Path(path) if path else None
        self.notify = notify or (lambda message: None)
        self.images_changed = images_changed or (lambda factor: None)
        self.value, self.error = 100, None
        self._widgets = WeakKeyDictionary()
        self._fonts = {}
        self._font_metrics = {}
        self._job = None
        self._image_job = None
        self._embedded_job = None
        self._embedded_queue = []
        self._queued_images = set()
        self._closed = False
        if self.path:
            try: self.value = load_zoom(self.path)
            except (ValueError, OSError) as exc:
                self.error = str(exc); self.path = None
        self._code_views = WeakSet()
        self._code_save_job = None
        self.code_value = 100
        self.code_path = self.path.with_name('code-zoom.json') if self.path else None
        if self.code_path:
            try:
                self.code_value = load_zoom(self.code_path)
            except (OSError, ValueError) as exc:
                self.error = str(exc)
                self.code_path = None
        self._style_original = None

    def _font(self, spec, percent):
        # Do not mutate a named Tk global font: other windows may share it.
        identity = str(spec)
        if identity not in self._font_metrics:
            self._font_metrics[identity] = tkfont.Font(root=self.root, font=spec).actual()
        original = dict(self._font_metrics[identity])
        key = (original['family'], original['size'], original['weight'],
               original['slant'], original['underline'], original['overstrike'], percent)
        if key not in self._fonts:
            size = original['size']
            original['size'] = (1 if size >= 0 else -1) * max(1, round(abs(size) * percent / 100))
            self._fonts[key] = tkfont.Font(root=self.root, **original)
        return self._fonts[key]

    def _refresh_widget(self, widget):
        try:
            if 'ZoomMouse' not in widget.bindtags():
                tags = widget.bindtags(); widget.bindtags(('ZoomMouse', *tags))
            item = self._widgets.setdefault(widget, {'font': None, 'applied': None, 'tags': {}})
            if 'font' in widget.keys():
                spec = widget.cget('font')
                if item['font'] is None: item['font'] = spec
                elif item['applied'] is not None and str(spec) != item['applied']:
                    item['font'] = spec  # caller reconfigured the original style
                percent = self.value
                if widget in self._code_views:
                    percent = round(percent * self.code_value / 100)
                scaled = self._font(item['font'], percent)
                if str(spec) != str(scaled): widget.configure(font=scaled)
                item['applied'] = str(scaled)
            if isinstance(widget, tk.Text):
                # Dynamic link tags may number in the thousands; only the
                # renderer's semantic tags define fonts and need scaling.
                font_tags = {f'h{i}' for i in range(1, 7)} | {'markdown_body', 'strong', 'em', 'code', 'codeblock'}
                for tag in font_tags.intersection(widget.tag_names()):
                    spec = widget.tag_cget(tag, 'font')
                    if not spec: continue
                    entry = item['tags'].get(tag)
                    if not entry: entry = [spec, None]; item['tags'][tag] = entry
                    elif entry[1] is not None and str(spec) != entry[1]: entry[0] = spec
                    scaled = self._font(entry[0], self.value)
                    if str(spec) != str(scaled): widget.tag_configure(tag, font=scaled)
                    entry[1] = str(scaled)
                for name, source in getattr(widget, '_zoom_sources', ()):
                    applied = getattr(widget, '_zoom_image_applied', {})
                    if name not in applied and self.value == 100:
                        applied[name] = 100
                    key = (str(widget), name, self.value)
                    if applied.get(name) != self.value and key not in self._queued_images:
                        self._queued_images.add(key)
                        self._embedded_queue.append((widget, name, source, self.value, key))
                if self._embedded_queue and self._embedded_job is None:
                    self._embedded_job = self.root.after(1, self._process_embedded)
            for child in widget.winfo_children(): self._refresh_widget(child)
        except tk.TclError:
            # Widgets may be destroyed while incremental content is replaced.
            return

    def refresh(self):
        if self._closed: return
        self._refresh_widget(self.root)
        style = ttk.Style(self.root)
        if self._style_original is None:
            self._style_original = style.lookup('File.TNotebook.Tab', 'font') or ('Microsoft YaHei UI', 10)
        scaled = self._font(self._style_original, self.value)
        style.configure('File.TNotebook.Tab', font=scaled)
        selected = self._font(('Microsoft YaHei UI', 10, 'bold'), self.value)
        style.map('File.TNotebook.Tab', font=[('selected', selected)])
        # Directory tabs measure the shared notebook font to reflow their rows.
        def reflow(widget):
            callback = getattr(widget, '_workspace_font_changed', None)
            if callback: callback()
            for child in widget.winfo_children(): reflow(child)
        reflow(self.root)

    def _tick(self):
        self._job = None
        if self._closed: return
        self.refresh()
        if self.value != 100: self._job = self.root.after(500, self._tick)

    def set(self, value, *, persist=True):
        value = max(MIN_ZOOM, min(MAX_ZOOM, int(value)))
        self.value = value
        self.refresh()
        if self._job: self.root.after_cancel(self._job); self._job = None
        if value != 100: self._job = self.root.after(500, self._tick)
        if self._image_job: self.root.after_cancel(self._image_job)
        self._image_job = self.root.after(120, self._update_images)
        if persist:
            if self.path:
                try:
                    save_zoom(self.path, value)
                    self.notify(f'缩放 {value}%')
                except OSError as exc: self.notify(f'缩放未保存：{exc}')
            else: self.notify(f'缩放 {value}%（运行数据锁不可用或记录损坏，本次不保存）')
        return value

    def _update_images(self):
        self._image_job = None
        if not self._closed: self.images_changed(self.value / 100)

    def _process_embedded(self):
        """Scale one embedded image per event-loop turn, with a pixel cap."""
        self._embedded_job = None
        if self._closed or not self._embedded_queue: return
        widget, name, source, percent, key = self._embedded_queue.pop(0)
        self._queued_images.discard(key)
        try:
            if (widget.winfo_exists() and percent == self.value and
                    any(entry[0] == name and entry[1] is source for entry in getattr(widget, '_zoom_sources', ()))):
                import math
                from PIL import Image, ImageTk
                factor = min(percent / 100, math.sqrt(4_000_000 / max(1, source.width * source.height)))
                size = (max(1, round(source.width * factor)), max(1, round(source.height * factor)))
                scaled = source if size == source.size else source.resize(size, Image.Resampling.BILINEAR)
                photo = ImageTk.PhotoImage(scaled, master=widget)
                widget.image_configure(name, image=photo)
                widget._zoom_photo_refs[name] = photo
                widget._zoom_image_applied[name] = percent
                if hasattr(widget, '_zoom_original_lines'):
                    widget.configure(height=max(widget._zoom_original_lines, (scaled.height + 18) // 19))
                    widget._zoom_geometry()
        except (tk.TclError, OSError, ValueError):
            pass
        if self._embedded_queue:
            self._embedded_job = self.root.after(10, self._process_embedded)

    def change(self, delta):
        return self.set(self.value + (STEP if delta > 0 else -STEP))

    def reset(self):
        return self.set(100)

    def code_view(self, widget, enabled):
        # The preview Text is reused for Markdown, folders, images and source.
        if enabled == (widget in self._code_views):
            return
        if enabled:
            self._code_views.add(widget)
        else:
            self._code_views.discard(widget)
        self._refresh_widget(widget)

    def _save_code(self):
        self._code_save_job = None
        try:
            save_zoom(self.code_path, self.code_value)
        except OSError as exc:
            self.notify(f'代码字号未保存：{exc}')

    def set_code(self, value):
        value = max(MIN_ZOOM, min(MAX_ZOOM, int(value)))
        if value == self.code_value:
            return
        self.code_value = value
        for widget in list(self._code_views):
            if not widget.winfo_exists():
                self._code_views.discard(widget)
                continue
            top = widget.index('@0,0')
            self._refresh_widget(widget)
            widget.yview(top)
        self.notify(f'代码缩放 {value}%')
        if self.code_path:
            if self._code_save_job:
                self.root.after_cancel(self._code_save_job)
            self._code_save_job = self.root.after(300, self._save_code)

    def wheel(self, event):
        delta = getattr(event, 'delta', 0)
        if not delta:
            return 'break'
        target = getattr(event, 'widget', None)
        # Windows can deliver the wheel to the focused list under a different pointer.
        if self._code_views and target is not None and hasattr(event, 'x_root'):
            try:
                hovered = self.root.winfo_containing(event.x_root, event.y_root)
                if hovered is not None:
                    target = hovered
            except (tk.TclError, KeyError):
                pass
        if target in self._code_views:
            self.set_code(self.code_value + (STEP if delta > 0 else -STEP))
        else:
            self.change(1 if delta > 0 else -1)
        return 'break'

    def install_mouse(self):
        self.root.bind_class('ZoomMouse', '<Control-MouseWheel>', self.wheel)
        # Widgets created by asynchronous previews have not yet been walked;
        # their class-specific binding must still intercept the wheel *before*
        # Tk's ordinary scrolling binding can run.
        for name in ('Text', 'Listbox', 'Entry', 'TEntry', 'TCombobox', 'Canvas',
                     'Frame', 'Label', 'Button', 'TNotebook', 'TButton', 'TScrollbar'):
            self.root.bind_class(name, '<Control-MouseWheel>', self.wheel, add='+')

    def close(self):
        if self._code_save_job:
            self.root.after_cancel(self._code_save_job)
            self._save_code()
        self._closed = True
        for job in (self._job, self._image_job, self._embedded_job):
            if job:
                try: self.root.after_cancel(job)
                except tk.TclError: pass
