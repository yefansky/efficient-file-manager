"""Visual components for the two-pane desktop workspace."""
import os
import time
import tkinter as tk
from pathlib import Path
from tkinter import font as tkfont, ttk

from wrapped_tabs import WrappedTabs
from soft_edges import corners, row_end, rounded_image
from workspace_icons import (artwork, badge, control_width, file_kind, paint_control, paint_text, scale_for,
                             surface_photo, symbol, text_tile, type_name)

try:
    from PIL import Image, ImageTk
except ImportError:
    Image = None


# All offsets are relative to a pane's shared content edge.
INSET = 16
NAME_X = 48
GAP = 8


def signature(parent):
    mark = tk.Label(parent, bd=0, highlightthickness=0, bg='#18273a', padx=0, pady=0)
    if Image:
        mark._image = ImageTk.PhotoImage(artwork('brand', 34), master=mark)
        mark.configure(image=mark._image)
    else:
        mark.configure(text='文件', font=('Microsoft YaHei UI', 11, 'bold'))
    return mark


def elide(text, available, measure):
    """Preserve both the recognizable prefix and the version/extension at the end."""
    if measure(text) <= available:
        return text
    lo, hi = 0, len(text)-1
    def short(n):
        tail = (n+1)//2
        return text[:n-tail] + '…' + (text[-tail:] if tail else '')
    while lo < hi:
        mid = (lo+hi+1)//2
        if measure(short(mid)) <= available:
            lo = mid
        else:
            hi = mid-1
    return short(lo)


def hint(button):
    # Shortcut names can change in Settings, so read the current label on hover.
    def cancel(event=None):
        if getattr(button, '_hint_job', None):
            button.after_cancel(button._hint_job)
            button._hint_job = None
        if getattr(button, '_tip', None):
            button._tip.destroy()
            button._tip = None

    def show():
        button._hint_job = None
        tip = button._tip = tk.Toplevel(button)
        tip.overrideredirect(True)
        tip.attributes('-topmost', True)
        tip.withdraw()
        label = tk.Label(tip, text=getattr(button, '_hint', None) or button.cget('text'),
                         font=('Microsoft YaHei UI', 10), justify='left', wraplength=420,
                         bg='#273133', fg='white', padx=12, pady=8)
        label.pack()
        window = button.winfo_toplevel()
        right = window.winfo_rootx() + window.winfo_width()
        x = min(button.winfo_rootx(), right-label.winfo_reqwidth()-8)
        y = button.winfo_rooty() + button.winfo_height() + 4
        if y+label.winfo_reqheight() > window.winfo_rooty()+window.winfo_height():
            y = button.winfo_rooty() - label.winfo_reqheight() - 4
        tip.geometry(f'+{x}+{y}')
        tip.deiconify()

    def enter(event):
        cancel()
        button._hint_job = button.after(520, show)
    button.bind('<Enter>', enter, add='+')
    for event in ('<Leave>', '<ButtonPress>', '<Destroy>', '<Unmap>'):
        button.bind(event, cancel, add='+')


def command(button, icon, compact=False):
    button._tool_icon = icon
    button._round_hover = icon != 'filter'
    button._compact = compact
    hint(button)
    return button


class Heading(tk.Frame):
    """The current directory stays visible when its tab shelf is closed."""
    def __init__(self, pane, parent):
        super().__init__(parent, bg='#18273a')
        self.pane = pane
        self.expanded = False
        self.button = tk.Button(self, relief='flat', bd=0, padx=8, pady=5, cursor='hand2',
                                font=('Microsoft YaHei UI',9),command=self.toggle)
        self.button.pack(side='right', padx=(4, 0))
        self.button._round_hover = True
        hint(self.button)
        self.label = tk.Label(self, anchor='w', bg='#18273a', fg='#e6edf7',
                              font=('Microsoft YaHei UI', 14, 'bold'), padx=0, bd=0, cursor='hand2')
        self.label.pack(side='left', fill='x', expand=True, padx=(0, GAP))
        self.label.bind('<Configure>', self._fit_title)
        self.bind('<Configure>', self._resize)
        hint(self.label)
        self.label.bind('<Button-1>',lambda e:self.toggle())
        self.label.bind('<Double-Button-1>',lambda e:'break')

    def _fit_title(self, event=None):
        title = getattr(self.label, '_hint', '')
        available = self.label.winfo_width()-2
        if available > 4:
            font = self.label.cget('font')
            title = elide(title, available, lambda s: int(self.tk.call('font', 'measure', font, s)))
        p = self.pane.app.palette
        paint_text(self.label, title, p['text'], round(19*scale_for(self)), bold=True)

    def _resize(self, event=None):
        self.update_caption()

    def toggle(self):
        self.pane.activate()
        self.set_expanded(not self.expanded)
        self.pane.list.focus_set()

    def set_expanded(self, expanded):
        """Restore visibility without activating a pane or moving keyboard focus."""
        if self.expanded == expanded:
            return
        pane = self.pane
        self.expanded = expanded
        if expanded:
            pane.tab_bar.pack(before=pane.path_row, fill='x', padx=INSET, pady=(0, GAP))
            pane.tab_bar._ensure_selected = True
            pane.tab_bar.refresh()
        else:
            pane.tab_bar.pack_forget()
        self.update_caption()

    def update_caption(self):
        bar = getattr(self.pane,'tab_bar',None)
        if bar is None:
            return
        selected = bar.select()
        title = bar.tab(selected,'text') if selected else ''
        self.label._hint = title
        self._fit_title()
        count = len(bar.tabs())
        if self.button.cget('text') != f'{count} 个标签':
            self.button.configure(text=f'{count} 个标签')
        self.button._hint = ('收起' if self.expanded else '展开') + f' {count} 个标签'
        if 'Alt+T' in getattr(self.pane.app, 'navigation_keys', {}):
            self.button._hint += '  (Alt+T)'
        p = self.pane.app.palette
        scale = min(scale_for(self), max(1, round(self.winfo_width()/230, 2)))
        caption = str(count) if self.winfo_width() < 340*scale else f'{count} 个标签'
        paint_control(self.button, 'tabs', p['accent' if self.expanded else 'muted'],
                      caption, scale=scale, arrow='collapse' if self.expanded else 'expand')


class DirectoryTabs(WrappedTabs):
    """Reuse WrappedTabs geometry and scrolling, including the original hit boxes."""
    def refresh(self, event=None):
        if hasattr(self.master, 'heading'):
            self.master.heading.update_caption()
        if self.winfo_manager():
            super().refresh(event)

    def _workspace_font_changed(self):
        # ZoomController visits every widget periodically. Avoid repainting a
        # shelf of hundreds of labels when neither its font nor its area changed.
        spec = str(ttk.Style(self).lookup('File.TNotebook.Tab', 'font'))
        if spec != getattr(self, '_tab_font', None):
            self._tab_font = spec
            self.refresh()

    def _draw(self, available, normal, bold, palette):
        self.configure(bg=palette['surface'])
        # The outlines and almost all labels survive a selection change.
        # Keep only artwork used in this pass, local to this pane/interpreter.
        self._previous_art, self._tab_art = getattr(self, '_tab_art', {}), {}
        self._previous_shapes, self._tab_shapes = getattr(self, '_tab_shapes', {}), {}
        self._tab_pixels = round(13*scale_for(self))
        try:
            super()._draw(available, normal, bold, palette)
        finally:
            del self._previous_art, self._previous_shapes

    def _draw_tab(self, x, y, width, height, selected, lines, face, palette):
        if not Image or width < 8:
            return super()._draw_tab(x, y, width, height, selected, lines, face, palette)
        # Inset the stroke inside the existing hit box so adjacent tabs never
        # share a border and selection cannot cause a different line break.
        fill = palette['primary' if selected else 'surface']
        edge = palette['tab_active_edge' if selected else 'tab_edge']
        key = (width, height, fill, palette['surface'], edge, selected)
        if key not in self._tab_shapes:
            self._tab_shapes[key] = self._previous_shapes.get(key) or rounded_image(
                self, width-4, height-4, min(11, (height-4)//3),
                fill, palette['surface'], outline=edge)
        self.create_image(x+2, y+2, anchor='nw', image=self._tab_shapes[key])
        ink = palette['accent' if selected else 'tab_text']
        text = '\n'.join(lines)
        label = text, ink, self._tab_pixels, selected, fill
        if label not in self._tab_art:
            if label in self._previous_art:
                self._tab_art[label] = self._previous_art[label]
            else:
                tile = text_tile(text, ink, self._tab_pixels, selected)
                self._tab_art[label] = surface_photo(self, tile, fill) if tile else None
        photo = self._tab_art[label]
        if photo and photo.width() <= width-6:
            self.create_image(x+width/2, y+height/2, image=photo)
        else:
            self.create_text(x+width/2, y+height/2, text=text, fill=ink, font=face, justify='center')


class RowMargins:
    """Paint visible rows only. The native Listbox owns input, selection and scroll."""
    def __init__(self, pane, area, bar):
        self.pane, self.box, self.bar = pane, pane.list, bar
        self.left = tk.Canvas(area, width=NAME_X, bd=0, highlightthickness=0)
        self.right = tk.Canvas(area, width=96, bd=0, highlightthickness=0)
        self.icons = {}
        self.lines = {}
        self._painted = {}
        self._viewport = None
        self._pending_labels = {}
        self._label_job = None
        self.job = None
        self.last_press = None
        self.double_ms = 500
        self.body = self._text_layer()
        self.show(True)
        self.box.configure(yscrollcommand=self.scroll)
        self.box.on_selection = self.refresh
        area.bind('<Configure>', self.refresh, add='+')
        self.box.bind('<Configure>', self.refresh, add='+')
        self.box.bind('<<ListboxSelect>>', self.refresh, add='+')
        self.box.bind('<Destroy>', self.dispose, add='+')
        for strip in (self.left, self.right):
            for event in ('<ButtonPress-1>', '<ButtonRelease-1>', '<Button-3>',
                          '<Motion>', '<MouseWheel>'):
                strip.bind(event, lambda e, seq=event: self.forward(e, seq))
            strip.bind('<Leave>', pane.shelf.clear_hover, add='+')

    def _text_layer(self):
        """Use extra leading without changing Tk's hit regions or drawing a raised selection.

        On Windows a disabled child HWND passes mouse input to its parent, including
        native drag initiation. Other platforms keep the original Listbox renderer.
        """
        if os.name != 'nt':
            return None
        import ctypes
        layer = tk.Canvas(self.box, bd=0, highlightthickness=0, takefocus=False)
        user32 = ctypes.windll.user32
        self.double_ms = user32.GetDoubleClickTime()
        handle = ctypes.c_void_p(layer.winfo_id())
        user32.EnableWindow(handle, False)
        if user32.IsWindowEnabled(handle):
            layer.destroy()
            return None
        layer.place(x=0, y=0, relwidth=1, relheight=1)
        # Tk uses the list font to compute row geometry, including keyboard paging.
        self.box.configure(font=('Microsoft YaHei UI', 16))
        return layer

    def double_press(self, event):
        # Synthetic Listbox events interleave with the original Canvas events,
        # so Tk cannot match its usual two consecutive presses on one widget.
        previous, self.last_press = self.last_press, None
        box, pane = self.box, self.pane
        if event.state & 5 or pane.nav_pending or pane.search_pending or not box.size():
            return False
        row = box.nearest(event.y)
        bounds = box.bbox(row)
        if not bounds or not bounds[1] <= event.y < bounds[1]+bounds[3]:
            return False
        stamp = event.time or int(time.monotonic()*1000)
        target = (event.widget, pane.row_epoch, row)
        if previous:
            old_target, x, y, old_stamp = previous
            if (target == old_target and 0 <= stamp-old_stamp <= self.double_ms
                    and max(abs(x-event.x), abs(y-event.y)) <= 4
                    and box.curselection() == (row,)):
                return True
        self.last_press = (target, event.x, event.y, stamp)
        return False

    def forward(self, event, seq):
        if seq == '<ButtonPress-1>' and self.double_press(event):
            return self.pane.open_selected(event)
        if seq in ('<MouseWheel>', '<Button-3>'):
            self.last_press = None
        elif seq == '<Motion>' and self.last_press:
            _, x, y, _ = self.last_press
            if max(abs(x-event.x), abs(y-event.y)) > 4:
                self.last_press = None
        opts = dict(x=3, y=event.y, state=event.state, time=event.time,
                    rootx=event.x_root, rooty=event.y_root)
        if seq == '<MouseWheel>':
            opts['delta'] = event.delta
        self.box.event_generate(seq, **opts)
        return 'break'

    def show(self, visible):
        self.last_press = None
        if visible:
            self._extra = None
            self.left.pack(side='left', fill='y', before=self.box)
            self.right.pack(side='right', fill='y', before=self.box)
            self.refresh()
        else:
            self.left.pack_forget()
            self.right.pack_forget()

    def dispose(self, event):
        if self.job:
            self.box.after_cancel(self.job)
        self._cancel_labels()
        self.box.on_selection = None
        self.icons.clear()
        self.lines.clear()

    def scroll(self, first, last):
        self.bar.set(first, last)
        self.refresh()

    def refresh(self, event=None):
        if self.job is None and self.left.winfo_manager():
            self.job = self.box.after_idle(self.paint)

    def _image(self, canvas, x, y, kind, size, fill, tag, color=None):
        key = kind, size, color, fill
        if key not in self.icons:
            tile = symbol(kind, color, size) if color else artwork(kind, size)
            self.icons[key] = surface_photo(canvas, tile, fill)
        canvas.create_image(x, y, image=self.icons[key], tags=tag)

    def _cancel_labels(self):
        if self._label_job is not None:
            self.box.after_cancel(self._label_job)
            self._label_job = None
        self._pending_labels.clear()

    def _finish_labels(self):
        self._label_job = None
        if not self.left.winfo_manager():
            self._pending_labels.clear()
            self._viewport = None
            return
        until = time.perf_counter()+.004
        while self._pending_labels:
            tag = next(iter(self._pending_labels))
            native, y, text, color, pixels, fill = self._pending_labels.pop(tag)
            self.body.delete(native)
            self._text(self.body, 0, y, text, color, pixels, fill, tag)
            if time.perf_counter() >= until:
                break
        if self._pending_labels:
            self._label_job = self.box.after(8, self._finish_labels)

    def _text(self, canvas, x, y, text, color, pixels, fill, tag, anchor='w', *, defer=False):
        # Local, bounded photo cache. Never put private names into a global cache.
        key = text, (color, fill), pixels
        if key not in self.lines:
            if defer:
                # Show the real name immediately. When paging quickly, only
                # polish the rows that remain visible after scrolling settles.
                native = canvas.create_text(x, y, anchor=anchor, text=text, fill=color,
                                            font=self._name_font, tags=tag)
                self._pending_labels[tag] = native, y, text, color, pixels, fill
                if self._label_job is None:
                    self._label_job = self.box.after(45, self._finish_labels)
                return
            tile = text_tile(text, color, pixels)
            self.lines[key] = surface_photo(canvas, tile, fill) if tile else None
        photo = self.lines[key]
        if photo:
            canvas.create_image(x, y, anchor=anchor, image=photo, tags=tag)
        else:
            canvas.create_text(x, y, anchor=anchor, text=text, fill=color, font=('Microsoft YaHei UI', -pixels), tags=tag)

    def _metrics(self):
        """Keep the same text and summary axes whether a scrollbar is visible or not."""
        scale = scale_for(self.left)
        width = self.left.master.winfo_width()
        name_x = round(NAME_X * min(1.45, scale))
        compact = width < 420 * scale
        bar_w = self.bar.winfo_reqwidth() if self.bar.winfo_manager() else 0
        end = round((40 if compact else 112) * scale)
        right_width = max(24, end - bar_w)
        if int(self.left.cget('width')) != name_x:
            self.left.configure(width=name_x)
        if int(self.right.cget('width')) != right_width:
            self.right.configure(width=right_width)
        summary = getattr(self.pane.column_count, 'summary', '')
        if self.pane.nav_pending:
            summary = '正在读取…'
        elif summary and width < 320*scale:
            summary = f'{len(self.pane.visible_indices)} 项'
        ink = self.pane.app.palette['muted']
        paint_text(self.pane.column_name, '名称', ink, round(13*scale))
        paint_text(self.pane.column_count, summary, ink, round(13*scale))
        if getattr(self, '_column_scale', None) != scale:
            self._column_scale = scale
            self.pane.column_name.pack_configure(padx=(name_x, 0))
            self.pane.column_count.pack_configure(padx=(0, round(20*scale)))
        return scale, name_x, end - round(20*scale), compact

    def paint(self):
        self.job = None
        box, pane = self.box, self.pane
        p = pane.app.palette
        if not self.left.winfo_manager():
            return
        start, end = box.yview()
        if start <= 0 and end >= 1:
            if self.bar.winfo_manager():
                self.bar.pack_forget()
        elif not self.bar.winfo_manager():
            self.bar.pack(side='right', fill='y', before=self.right)
        scale, name_x, meta_x, compact = self._metrics()
        first, last = box.nearest(0), box.nearest(box.winfo_height())
        width, height = box.winfo_width(), box.winfo_height()
        strips = (self.left, self.right, self.body) if self.body is not None else (self.left, self.right)
        # Cursor/hover changes normally touch only two rows. Keep the native
        # scroll position, hit areas and the other canvas items intact.
        viewport = (first, last, width, height, scale, meta_x, compact, pane.row_epoch, id(p), box.size())
        reset = self._viewport != viewport
        if len(self.lines) > 256:
            self.lines.clear()
            reset = True
        if reset:
            self._cancel_labels()
            self._viewport = viewport
            self._painted.clear()
            for strip in strips:
                strip.delete('all')
                if strip.cget('bg') != p['field']:
                    strip.configure(bg=p['field'])
        if not box.size():
            return
        # Stop the hit area at the last fully visible row. Otherwise a sliver
        # of a clipped row could open a file whose name is not visible.
        bounds = box.bbox(first)
        if bounds and self.body is not None:
            row_height = bounds[3]+1
            available = box.master.winfo_height()
            extra = available % row_height if available >= row_height else 0
            if getattr(self, '_extra', None) != extra:
                self._extra = extra
                for strip in (self.left, box, self.right):
                    strip.pack_configure(pady=(0, extra))
        pixels = round(15*scale)
        if getattr(self, '_name_pixels', None) != pixels:
            self._name_pixels = pixels
            self._name_font = tkfont.Font(root=box, family='Microsoft YaHei UI', size=-pixels)
        icon_x = round(name_x*.46)
        label_deadline = time.perf_counter()+.005

        for row in range(first, last+1):
            if row > len(pane.visible_indices):
                continue
            selected = box.selection_includes(row)
            item = pane.entries[pane.visible_indices[row-1]] if row else None
            status = pane.vcs_status.get(item.name, pane.vcs_status.get('\0')) if item else None
            state = selected, row == pane.shelf.hover_row, status
            if self._painted.get(row) == state:
                continue
            bounds = box.bbox(row)
            if not bounds:
                continue
            _, top, _, height = bounds
            if top+height > box.winfo_height()+1 and top > 0 and self.body is not None:
                break
            cy = top + height/2
            tag = f'row{row}'
            if row in self._painted:
                self._pending_labels.pop(tag, None)
                for strip in strips:
                    strip.delete(tag)
            self._painted[row] = state
            fill = p['field']
            if selected or row == pane.shelf.hover_row:
                fill = p['selected' if selected else 'hover']
                for strip in (self.left, self.right):
                    row_end(strip, strip is self.right, top, height+1, fill, p['field'], tags=tag)
                if self.body is not None:
                    self.body.create_rectangle(0, top, width, top+height+1, fill=fill, outline='', tags=tag)
            muted = p['on_selected' if selected else 'muted']
            kind = file_kind(item) if item else 'parent'
            if Image:
                self._image(self.left, icon_x, cy, kind, min(height, round(22*scale)), fill, tag,
                            muted if not row else None)
            else:
                mark = '↰' if not row else ('▰' if item.is_dir else '▤')
                self.left.create_text(icon_x, cy, text=mark, fill=p['accent'], tags=tag)
            if self.body is not None:
                label = item.name if item else '上一级'
                if status and Image:
                    size = round(14*scale)
                    key = ('badge', status, size)
                    if key not in self.icons:
                        self.icons[key] = ImageTk.PhotoImage(badge(status, size), master=self.left)
                    self.left.create_image(icon_x+round(8*scale), cy+round(6*scale), image=self.icons[key], tags=tag)
                elif status:
                    label = box.get(row)
                label = elide(label, width-GAP, self._name_font.measure)
                ink = p['on_selected' if selected else 'text'] if row else muted
                self._text(self.body, 0, cy, label, ink, pixels, fill, tag,
                           defer=reset and not selected and time.perf_counter() > label_deadline)
            if item and item.is_dir and Image:
                self._image(self.right, meta_x-round(5*scale), cy, 'right', round(14*scale), fill, tag,
                            p['accent' if selected else 'border'])
            elif item and not compact:
                self._text(self.right, meta_x, cy, type_name(item), muted, round(13*scale), fill, tag, 'e')


def style_role(pane, active):
    p = pane.app.palette
    ink = p['accent' if active else 'muted']
    scale = min(1.45, scale_for(pane))
    label = pane.title
    label.configure(bg=p['primary' if active else 'control'], fg=ink)
    frame = (round(NAME_X*scale)-GAP, round(26*scale))
    paint_text(label, '来源' if active else '目标', ink, round(12*scale), bold=True, frame=frame)
    corners(label, p['surface'], max(5, (frame[0]-round(24*scale))//2))


def style_filter(pane):
    p = pane.app.palette
    active = pane.filter_active
    button = pane.filter_button
    fill = p['primary' if active else 'control']
    button.configure(bg=fill, activebackground=fill)
    paint_control(button, 'filter', p['accent' if active else 'muted'], scale=min(1.5, scale_for(button)))
    if Image:
        corners(button, p['control'], 10)


_CAPTIONS = {'single': '单栏', 'dual': '双栏', 'return': '文件列表',
             'switch': '换栏', 'copy': '复制', 'move': '移动',
             'compare': '比较', 'console': '终端', 'plugins': '插件', 'settings': '设置'}


def fit_toolbar(row, available, gap=4):
    """Prefer the mode name and shortcut legends over secondary captions."""
    p = row.winfo_toplevel()._workspace_palette
    app = row.views.app
    keys = app.shortcuts
    scale = min(scale_for(row), max(1, round((available-144)/560, 2)))
    if row.views._paint_scale != scale:
        row.views.restyle(scale)
    reading = app.reading.winfo_manager() == 'pack'
    destination = 'return' if reading else ('dual' if app.focus_mode else 'single')
    legends = {'mode': keys['toggle_mode'], 'switch': ' / '.join(app.switch_keys), 'copy': keys['copy'],
               'move': keys['move'], 'settings': 'F1', 'plugins': keys['plugin']}
    theme = dict(icon='keycap', color=p['muted'], scale=scale, shortcut=keys['theme'])
    buttons = {w._tool_icon: w for w in row.items if hasattr(w, '_tool_icon')}
    brand = row.items[0]
    fixed = sum(w.winfo_reqwidth() for w in row.items[1:]
                if not hasattr(w, '_tool_icon') and w is not app.theme_selector.master)
    fixed += app.theme_selector.winfo_reqwidth() + gap*(len(row.items)-2)
    # Use the actual widths of the current bindings (e.g. Ctrl+Shift+K).
    # Keep the four file actions readable even in the most compact format.
    collapse_order = {'console': 1, 'compare': 3, 'plugins': 4, 'settings': 4,
                      'switch': 5, 'copy': 7, 'move': 7}
    for level in range(10):
        width = fixed
        if level < 9:
            width += brand.winfo_reqwidth()+16
        if level < 6:
            width += control_width(app.theme_key, **theme)+5
        if level == 2:
            legends['switch'] = keys['switch_pane']
        if level == 8:
            legends.pop('plugins')
            legends.pop('settings')
        layout = {}
        for name, button in buttons.items():
            icon = destination if name == 'mode' else name
            compact = level >= collapse_order.get(name, 10)
            spec = dict(icon=icon, color=p['muted' if compact else 'text'],
                        caption='' if compact else _CAPTIONS[icon], scale=scale,
                        arrow='expand' if icon == 'compare' else '', shortcut=legends.get(name, ''))
            layout[button] = spec
            width += control_width(button, **spec)
        if width <= available:
            break
    if level < 6:
        app.theme_key.configure(bg=p['surface'], fg=p['muted'], text=keys['theme'])
        paint_control(app.theme_key, **theme)
        if not app.theme_key.winfo_manager():
            app.theme_key.pack(side='left', padx=(0, 5))
    else:
        app.theme_key.pack_forget()
    for button, spec in layout.items():
        paint_control(button, **spec)
    if level == 9:
        brand.place_forget()
        return row.items[1:]
    return row.items


def refresh_art(app):
    """Called on theme or zoom changes, never on a timer or per directory entry."""
    p = app.palette
    scale = max(.75, min(1.15, round(.75*scale_for(app.toolbar), 2)))
    app.key_help.configure(bg=p['status'], fg=p['muted'], activebackground=p['status'])
    paint_control(app.key_help, 'keyboard', p['muted'], '快捷键', scale=scale)
    app.views.restyle()
    app.toolbar._schedule_layout()
    app.preview_heading.draw()
    directory = getattr(app.preview, '_directory_view', None)
    if directory and app.focus_mode:
        position = app.preview.yview()[0]
        app.set_preview(directory, directory=True)
        app.preview.yview_moveto(position)
    for pane in (app.left, app.right):
        pane.tab_bar.refresh()
        style_role(pane, getattr(app, 'active', None) is pane)
        pane.margins.icons.clear()
        pane.margins.lines.clear()
        pane.margins._viewport = None
        pane.margins.refresh()
        pane.trail.paint()
        scale = min(1.5, scale_for(pane))
        paint_control(pane.tab_actions, 'more', p['muted'], scale=1)
        paint_control(pane.up_button, 'up', p['muted'], scale=scale)
        paint_control(pane.find_icon, 'search', p['muted'], '查找', scale=scale)
        style_filter(pane)


def style_scrollbar(app, style):
    # Retain ttk thumb drag, trough paging, and keyboard behavior.
    if not Image:
        return
    p = app.palette
    name = 'Workspace.Vertical.Scrollbar.thumb'
    if not hasattr(app, '_scroll_images'):
        app._scroll_images = [tk.PhotoImage(master=app.root, width=14, height=18) for _ in range(3)]
    for target, color in zip(app._scroll_images, (p['border'], p['muted'], p['accent'])):
        source = rounded_image(app.root, 6, 18, 3, color, p['field'])
        target.tk.call(target, 'copy', source, '-to', 4, 0)
    if name not in style.element_names():
        normal, hot, pressed = app._scroll_images
        style.element_create(name, 'image', normal, ('pressed', pressed), ('active', hot),
                             border=(0, 4, 0, 4), sticky='ns')
    key = 'Workspace.Vertical.TScrollbar'
    style.layout(key, [('Vertical.Scrollbar.trough', {'sticky': 'ns', 'children': [
        (name, {'expand': '1', 'sticky': 'ns'})]})])
    style.configure(key, troughcolor=p['field'], bordercolor=p['field'], borderwidth=0)
    app.preview._html_scrollbars[0].configure(style=key)
    for pane in (app.left, app.right):
        pane.margins.bar.configure(style=key)
        pane.tab_bar._scrollbar.configure(style=key)


def style_tools(app):
    p = app.palette
    app.toolbar.master.configure(bg=p['surface'])
    app.toolbar.configure(bg=p['surface'])
    corners(app.toolbar.master, p['page'], 22, behind=True)
    for button in app.toolbar.items:
        if isinstance(button, (tk.Button, tk.Menubutton)):
            button.configure(bd=0, highlightthickness=0, cursor='hand2', font=('Microsoft YaHei UI', 10),
                             bg=p['surface'], fg=p['text'], activebackground=p['surface'],
                             activeforeground=p['accent'], padx=8, pady=6)
        elif button is app.theme_selector.master:
            button.configure(bg=p['surface'])
        elif button is not app.views and isinstance(button, tk.Frame):
            button.configure(bg=p['control'])
    for pane in (app.left, app.right):
        corners(pane, p['page'], 20, p['surface'], behind=True)
        pane.shelf.restyle()
        pane.list.configure(highlightthickness=0, selectborderwidth=0)
        pane.heading.button.configure(bg=p['surface'], fg=p['muted'], activebackground=p['hover'],
                                      activeforeground=p['accent'], highlightthickness=0)
        pane.heading.label.configure(bg=p['surface'], fg=p['text'])
        pane.heading.configure(bg=p['surface'])
        for button in (pane.up_button, pane.tab_actions, pane.filter_button):
            button.configure(bg=p['surface' if button is pane.tab_actions else 'control'],
                             fg=p['muted'], bd=0, highlightthickness=0, cursor='hand2',
                             activebackground=p['hover'], activeforeground=p['text'])
        for widget in (pane.search, pane.find_icon, pane.path_entry, pane.path_row, pane.search_row, pane.count):
            widget.configure(bg=p['control'])
        pane.columns.configure(bg=p['surface'])
        corners(pane.search_row, p['surface'], 14)
        corners(pane.path_row, p['surface'], 14)
    refresh_art(app)
    corners(app.preview_frame, p['page'], 20, p['surface'], behind=True)
    corners(app.reading,p['page'],10,p['surface'])
    style = ttk.Style(app.root)
    style_scrollbar(app, style)
    style.configure('Rail.TCombobox',background=p['surface'],fieldbackground=p['surface'],
                    bordercolor=p['surface'],lightcolor=p['surface'],darkcolor=p['surface'],
                    arrowcolor=p['muted'],arrowsize=12,padding=4)
    style.map('Rail.TCombobox',fieldbackground=[('readonly',p['surface'])],
              selectbackground=[('readonly',p['surface'])],foreground=[('readonly',p['muted'])],
              selectforeground=[('readonly',p['text'])])
    style.configure('File.TCombobox',background=p['control'],fieldbackground=p['control'],
                    bordercolor=p['control'],lightcolor=p['control'],darkcolor=p['control'],
                    arrowcolor=p['muted'],arrowsize=12,padding=4)
    style.map('File.TCombobox',fieldbackground=[('readonly',p['control'])],
              selectbackground=[('readonly',p['control'])],
              selectforeground=[('readonly',p['text'])])
    style.configure('File.Vertical.TScrollbar',troughcolor=p['field'],bordercolor=p['field'],
                    lightcolor=p['page'],darkcolor=p['page'],arrowcolor=p['muted'],arrowsize=10)

class AddressTrail(tk.Canvas):
    """Keep the editable Entry intact and show a path trail while it is idle."""
    def __init__(self, pane):
        super().__init__(pane, width=1, height=1, bd=0, highlightthickness=0, takefocus=False)
        self.pane = pane
        self.entry = pane.path_entry
        self.segments = []
        self.bind('<Configure>', self.paint)
        self.bind('<Button-1>', self.click)
        self.bind('<Motion>', self.hover)
        self.bind('<Leave>', lambda e:self.hover(None))
        self.entry.bind('<FocusIn>', lambda e:self.place_forget(), add='+')
        self.entry.bind('<FocusOut>', self.show, add='+')
        self.entry.bind('<Escape>', self.cancel, add='+')
        self._path_trace = pane.path.trace_add('write', self.paint)
        self.show()

    def destroy(self):
        self.pane.path.trace_remove('write', self._path_trace)
        super().destroy()

    def show(self, event=None):
        self.place(in_=self.entry, x=0, y=0, relwidth=1, relheight=1)
        self.paint()

    def cancel(self, event):
        if self.pane.current_path is not None:
            self.pane.path.set(str(self.pane.current_path))
        self.pane.list.focus_set()
        return 'break'

    def paint(self, *args):
        p = self.pane.app.palette
        scale = scale_for(self)
        key = (self.pane.path.get(), self.pane.drive.get(), self.winfo_width(),
               self.winfo_height(), self.entry.cget('font'), scale, id(p))
        if getattr(self, '_trail_key', None) == key:
            return
        self._trail_key = key
        self.configure(bg=p['control'])
        self.delete('all')
        self.segments.clear()
        self._labels = []
        path = Path(key[0])
        if not path.parts:
            return
        segments = list(reversed((path,*path.parents)))
        if path.anchor and path.anchor == self.pane.drive.get() and len(segments)>1:
            segments.pop(0)
        size = self.entry.cget('font')
        def measure(text):
            return round(int(self.tk.call('font', 'measure', size, text))*1.08)
        width = self.winfo_width()-12
        keep = []
        for segment in reversed(segments):
            label = segment.name or str(segment)
            span = measure(label)+24
            if keep and span > width:
                break
            if not keep and span>width:
                while len(label)>3 and measure('…'+label)>width:
                    label = label[1:]
                label = '…'+label
            keep.append((segment,label))
            width -= span
        x, y = 2, self.winfo_height()/2
        if len(keep)<len(segments) and width>10:
            self.create_text(x,y,text='…',anchor='w',font=size,fill=p['muted'])
            x += 20
        for segment,label in reversed(keep):
            last = segment==path
            ink = p['text' if last else 'muted']
            pixels = round(14*scale)
            tile = text_tile(label, ink, pixels)
            if tile:
                photo = surface_photo(self, tile, p['control'])
                self._labels.append(photo)
                if not last:
                    hot = surface_photo(self, text_tile(label, p['accent'], pixels), p['control'])
                    self._labels.append(hot)
                item = self.create_image(x, y, anchor='w', image=photo,
                                         activeimage=hot if not last else '')
            else:
                item = self.create_text(x, y, anchor='w', text=label, font=size, fill=ink)
            end = x + measure(label)
            if not last:
                self.segments.append((x,end,segment,item))
                if Image:
                    key = p['muted'], round(13*min(1.5, scale_for(self)))
                    if getattr(self, '_arrow_key', None) != key:
                        self._arrow = ImageTk.PhotoImage(symbol('right', *key), master=self)
                        self._arrow_key = key
                    self.create_image(end+12, y, image=self._arrow)
                else:
                    self.create_text(end+12, y, text='›', fill=p['muted'])
            x = end+24

    def hover(self,event):
        p = self.pane.app.palette
        pointer = False
        for left,right,path,item in self.segments:
            hot = event is not None and left<=event.x<=right
            if self.type(item) == 'text':
                self.itemconfigure(item, fill=p['accent' if hot else 'muted'])
            pointer |= hot
        self.config(cursor='hand2' if pointer else 'xterm')

    def click(self,event):
        self.pane.activate()
        for left,right,path,item in self.segments:
            if left<=event.x<=right:
                self.pane.list.focus_set()
                self.pane.navigate(path)
                return
        self.edit()

    def edit(self):
        self.place_forget()
        self.entry.focus_set()
        self.entry.selection_range(0,'end')
        self.entry.icursor('end')


class PreviewHeading(tk.Frame):
    """A title aligned with the file pane and a short path for folder previews."""
    def __init__(self, parent, app):
        super().__init__(parent, bg='#18273a')
        self.app = app
        self.focused = False
        self.item = None
        self.count = None
        head = tk.Frame(self, bg='#18273a')
        head.pack(fill='x')
        self.badge = tk.Label(head, text='预览', bd=0, padx=8, pady=4)
        self.badge.pack(side='left', padx=(0, GAP))
        self.help = tk.Label(head, text='预览 · ←/Esc 返回 · Alt+←/→ 选链接 · 图片滚轮缩放、拖动平移',
                             cursor='question_arrow', bd=0)
        self.help.pack(side='right')
        hint(self.help)
        self.title = tk.Label(head, anchor='w', bd=0, padx=0, font=('Microsoft YaHei UI', 14, 'bold'))
        self.title.pack(side='left', fill='x', expand=True, padx=(0, GAP))
        self.title.bind('<Configure>', self.draw)
        hint(self.title)
        self.summary = tk.Frame(self, bg='#263b50')
        self.total = tk.Label(self.summary, bd=0)
        self.total.pack(side='right', padx=(GAP, INSET))
        self.location = tk.Label(self.summary, bd=0, anchor='w', font=('Microsoft YaHei UI', 10))
        self.location.pack(side='left', fill='x', expand=True, padx=(INSET, 0), pady=7)
        self.location.bind('<Configure>', self.draw)
        hint(self.location)

    def set_focused(self, focused):
        if self.focused != focused:
            self.focused = focused
            self.draw()

    def select(self, item):
        self.item = item
        self.count = None
        if bool(item and item.is_dir) != bool(self.summary.winfo_manager()):
            if item and item.is_dir:
                self.summary.pack(fill='x', pady=(GAP, 0))
            else:
                self.summary.pack_forget()
        self.draw()

    def draw(self, event=None):
        p = self.app.palette
        scale = scale_for(self)
        small = min(1.45, scale)
        ink = p['surface' if self.focused else 'muted']
        self.badge.configure(bg=p['accent' if self.focused else 'control'], fg=ink)
        frame = (round(NAME_X*small)-GAP, round(26*small))
        paint_text(self.badge, '预览', ink, round(12*small), bold=True, frame=frame)
        corners(self.badge, p['surface'], max(5, (frame[0]-round(24*small))//2))
        self.help.configure(bg=p['surface'], fg=p['muted'])
        paint_control(self.help, 'info', p['muted'], scale=min(1.5, scale))
        self.title.configure(bg=p['surface'], fg=p['text'])
        self.title._hint = self.item.name if self.item else '选择文件查看预览'
        def fit(widget):
            font = widget.cget('font')
            return elide(widget._hint, widget.winfo_width()-GAP,
                         lambda s: int(self.tk.call('font', 'measure', font, s)))
        paint_text(self.title, fit(self.title), p['text'], round(19*scale), bold=True)
        if not self.item or not self.item.is_dir:
            return
        self.summary.configure(bg=p['control'])
        corners(self.summary, p['surface'], 14)
        self.total.configure(bg=p['control'], fg=p['accent'])
        self.location.configure(bg=p['control'], fg=p['muted'])
        self.location._hint = str(self.item.path)
        paint_text(self.location, fit(self.location), p['muted'], round(13*scale))
        paint_text(self.total, '' if self.count is None else f'{self.count} 项', p['accent'], round(13*scale))


class DirectoryPreview:
    """Bound the worker result. Create and retain native images only on the GUI thread."""
    LIMIT = 200

    def __init__(self, path, entries, count=None):
        self.count = len(entries) if count is None else count
        self.items = entries[:self.LIMIT]
        lines = [f'目录：{path}  ·  {self.count} 项', '按 Enter 进入。', '']
        lines.extend(entry.name for entry in self.items)
        self.note = ''
        if not self.count:
            self.note = '空目录'
        elif self.count > len(self.items):
            self.note = f'仅显示前 {len(self.items)} 项，请进入目录查看更多'
        if self.note:
            lines.append(self.note)
        self.text = '\n'.join(lines)

    def render(self, app):
        widget = app.preview
        p = app.palette
        scale = scale_for(widget)
        app.preview_heading.count = self.count
        app.preview_heading.draw()
        widget.tag_configure('directory_hint', foreground=p['muted'],
                             font=('Microsoft YaHei UI', -round(13*scale)), lmargin1=12,
                             spacing1=6, spacing3=8)
        widget.tag_configure('directory_name', foreground=p['text'],
                             font=('Microsoft YaHei UI', -round(15*scale)),
                             lmargin2=round(NAME_X*scale))
        widget.insert('end', '按 Enter 进入目录\n', 'directory_hint')
        icons = widget._directory_icons = {}
        size = round(22*scale)
        for item in self.items:
            kind = file_kind(item)
            if Image:
                if kind not in icons:
                    icons[kind] = surface_photo(widget, artwork(kind, size), widget.cget('bg'))
                widget.image_create('end', image=icons[kind], padx=round(12*scale), align='center')
            widget.insert('end', item.name+'\n', 'directory_name')
        if self.note:
            widget.insert('end', self.note, 'directory_hint')
