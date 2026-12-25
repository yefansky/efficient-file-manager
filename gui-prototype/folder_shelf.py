"""Mutually exclusive views sharing the pane selection and file operations."""
try:
    from PIL import Image, ImageDraw, ImageTk
except ImportError:
    Image = None
from shelf_cover import (CoverInk, cover_caption, cover_measure, cover_text_height,
                         cover_width, place_cover)
from shelf_focus import place_visible
from shelf_layout import (DENSITY_MAX, DENSITY_MIN, SPAN, clamp, on_canvas, plan,
                          pose_at, pose_int, rack_end, smoothstep, visible_span)
from shelf_names import caption_lines
from soft_edges import corners, rounded_image
from workspace_icons import paint_control, scale_for, type_name
import time
import tkinter as tk
from tkinter import font


class WorkspaceList(tk.Listbox):
    """Route focus requests from tabs, preview and navigation to the visible view."""
    on_selection = None
    row_text = None

    def replace_rows(self, count, row_text, *, custom_paint):
        """Use native row geometry but skip measuring offscreen names on Windows.

        The canvas already draws names from the pane model. Empty slots preserve
        native hit testing, paging, multi-selection and drag indices. Keep the
        normal text renderer for small lists and whenever the canvas is absent.
        """
        self.delete(0, 'end')
        self.row_text = row_text if custom_paint and count >= 256 else None
        self.insert('end', '上一级    ..')
        if count:
            labels = [''] * count if self.row_text else [row_text(i) for i in range(count)]
            self.insert('end', *labels)

    def get(self, first, last=None):
        if self.row_text is None or not self.size():
            return super().get(first, last)
        def index(value):
            return self.size() - 1 if str(value) == 'end' else self.index(value)
        def label(row):
            return self.row_text(row - 1) if row else super(WorkspaceList, self).get(0)
        start = index(first)
        if last is None:
            return label(start) if 0 <= start < self.size() else ''
        return tuple(label(i) for i in range(max(0, start), min(index(last) + 1, self.size())))

    def destroy(self):
        self.row_text = None
        super().destroy()

    def selection_set(self, first, last=None):
        super().selection_set(first, last)
        if self.on_selection:
            self.on_selection()

    def selection_clear(self, first, last=None):
        super().selection_clear(first, last)
        if self.on_selection:
            self.on_selection()

    def focus_set(self):
        shelf = getattr(self.master.master, 'shelf', None)
        if shelf is not None and shelf.enabled:
            return shelf.focus_set()
        return super().focus_set()


class ViewSwitch(tk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, bd=0)
        self.app = app
        self.floating = False
        self.buttons = []
        for mode, label in enumerate(('清单', '浮览')):
            button = tk.Button(self, text=label, command=lambda value=bool(mode): self.select(value),
                               relief='flat', bd=0, padx=15, pady=6, cursor='hand2',
                               font=('Microsoft YaHei UI', 9))
            button.pack(side='left', padx=(0, 4) if not mode else 0, pady=3)
            self.buttons.append(button)
        self.restyle()

    def restyle(self, scale=None):
        p = self.app.palette
        self.configure(bg=p['surface'])
        scale = scale or getattr(self, '_paint_scale', None) or scale_for(self)
        self._paint_scale = scale
        for mode, button in enumerate(self.buttons):
            selected = mode == self.floating
            fill = p['accent' if selected else 'control']
            ink = p['surface' if selected else 'muted']
            button.configure(bg=fill, fg=ink, activebackground=fill,
                             activeforeground=ink, highlightthickness=0)
            paint_control(button, ('list', 'shelf')[mode], ink, button.cget('text'), scale=scale)
            corners(button, p['surface'], min(15, round(12*scale)))

    def select(self, floating):
        if self.app.reading.winfo_manager() == 'pack':
            self.app.show_panels()
        self.floating = floating
        self.restyle()
        for pane in (self.app.left, self.app.right):
            pane.shelf.show(floating)
        self.app.active.list.focus_set()


class FolderShelf(tk.Canvas):
    def __init__(self, pane, area, bar):
        super().__init__(area, width=1, height=1, highlightthickness=0, bd=0, takefocus=True)
        self.pane, self.area = pane, area
        self.faces = [font.Font(self, family='Microsoft YaHei UI', size=-size, weight=weight)
                      for size, weight in [(12, 'normal'), (14, 'bold')]]
        self.cover_faces = {}
        self.ink = CoverInk(self)
        self.sprites = {}
        self._fitted = {}
        self._frame_key = None
        self._caption_chip = None
        self.enabled = False
        self.bar = bar
        self.rows = range(0)
        self.target = self.position = 0
        self.offset = 0
        self.weights = {0: 1.0}
        self.density = 1.0
        self.layout = None
        self.job = self.hover_row = self.last_click = None
        self.cards = []
        self.labels = []
        self.density_hits = []
        self.title_face = font.Font(self, family='Microsoft YaHei UI', size=-21, weight='bold')
        self.bind('<FocusIn>', pane.activate)
        self.bind('<KeyPress>', self.key)
        self.bind('<Return>', self.enter)
        self.bind('<BackSpace>', pane.on_list_backspace)
        self.bind('<Button-3>', self.context)
        for sequence, action in (('<Control-c>', 'copy'), ('<Control-x>', 'cut'),
                                 ('<Control-v>', 'paste'), ('<Delete>', 'recycle'), ('<Shift-Delete>', 'delete')):
            self.bind(sequence, lambda event, a=action: pane.app.daily_file_action(pane, a))
        self.bind('<Configure>', self.draw)
        self.bind('<Map>', self.draw)
        self.bind('<MouseWheel>', self.wheel)
        self.bind('<Button-1>', self.click)
        self.bind('<Double-Button-1>', self.open_card)
        self.bind('<Motion>', self.pointer)
        self.bind('<Leave>', lambda e: self.config(cursor=''))
        pane.list.bind('<Motion>', self.highlight, add='+')
        pane.list.bind('<Leave>', self.clear_hover, add='+')
        self.restyle()

    def restyle(self):
        self.clear_hover()
        self._frame_key = None
        self._fitted.clear()
        self.sprites.clear()
        self.ink.clear()
        self._caption_chip = None
        self.config(bg=self.pane.app.palette['field'])
        self.draw()

    def clear_hover(self, event=None):
        if self.hover_row is not None and self.hover_row < self.pane.list.size():
            self.pane.list.itemconfigure(self.hover_row, background='')
        self.hover_row = None
        if hasattr(self.pane, "margins"):
            self.pane.margins.refresh()

    def highlight(self, event):
        box = self.pane.list
        row = box.nearest(event.y)
        bounds = box.bbox(row) if box.size() else None
        if not bounds or not bounds[1] <= event.y < bounds[1]+bounds[3]:
            row = None
        if row != self.hover_row:
            self.clear_hover()
            if row is not None:
                box.itemconfigure(row, background=self.pane.app.palette['hover'])
                self.hover_row = row

    def show(self, enabled):
        if enabled == self.enabled:
            return
        self.enabled = enabled
        box = self.pane.list
        if enabled:
            self.clear_hover()
            self.pane.margins.show(False)
            self.pane.columns.pack_forget()
            box.pack_forget()
            self.bar.pack_forget()
            self.pack(fill='both', expand=True)
            self.sync()
        else:
            self.stop()
            self.weights = {self.target: 1.0}
            self.offset = rack_end(self.target, self.offset, len(self.rows), self._visible())
            self.pack_forget()
            self.bar.pack(side='right', fill='y')
            box.pack(fill='both', expand=True)
            self.pane.margins.show(True)
            self.pane.show_columns(before=self.area)
            if box.curselection():
                box.see(box.curselection()[0])

    def reset(self):
        self.stop()
        self._frame_key = None
        self._fitted.clear()
        self.last_click = self.hover_row = None
        self.rows = range(1, len(self.pane.visible_indices)+1)
        self.target = self.position = 0
        self.offset = 0
        self.weights = {0: 1.0}
        self.sync()

    def sync(self):
        self.pane.margins.refresh()
        box = self.pane.list
        rows = box.curselection()
        row = box.index('active')
        if rows and row not in rows:
            row = rows[0]
        if rows and row in self.rows:
            if self.target != row-1:
                self.move_to(row-1)
                return
        if self.enabled:
            self.draw()

    def destroy(self):
        # Release Tcl resources on the GUI thread, before interpreter teardown.
        self.stop()
        self.delete('all')
        self.sprites.clear()
        self.ink.clear()
        self._caption_chip = None
        self.faces.clear()
        self.cover_faces.clear()
        self.title_face = None
        super().destroy()

    def stop(self):
        if self.job is not None:
            self.after_cancel(self.job)
            self.job = None

    def _visible(self):
        if self.layout is not None:
            return self.layout.visible
        w, h = self.winfo_width(), self.winfo_height()
        if min(w, h) >= 10:
            return plan(w, h, len(self.rows), self.density).visible
        return SPAN

    def _layout_now(self):
        w, h = self.winfo_width(), self.winfo_height()
        if min(w, h) >= 10:
            return plan(w, h, len(self.rows), self.density)
        return self.layout

    def _reveal_offset(self, index, origin, count):
        layout = self._layout_now()
        visible = layout.visible if layout is not None else self._visible()
        per = layout.per if layout is not None else SPAN
        per = max(1, int(per))
        if count <= 0 or count <= visible:
            return 0.0
        index = max(0, min(count - 1, int(index)))
        rows = layout.rows if layout is not None else max(1, int(visible) // per)
        rows = max(1, int(rows))
        last_row = (count - 1) // per
        max_row = max(0, last_row - rows + 1)
        start_row = max(0, int(round(origin))) // per
        start_row = min(start_row, max_row)
        target_row = index // per
        if target_row < start_row:
            start_row = target_row
        elif target_row >= start_row + rows:
            start_row = target_row - rows + 1
        start_row = max(0, min(max_row, start_row))
        return float(start_row * per)

    def _vertical_target(self, direction):
        last = len(self.rows) - 1
        layout = self._layout_now()
        per = layout.per if layout is not None else SPAN
        dest = self.target + direction * per
        if direction < 0:
            return self.target if dest < 0 else dest
        if dest <= last:
            return dest
        offset = (max(0, int(round(self.offset))) // per) * per
        if layout is None:
            current_row, last_row = self.target // per, last // per
        else:
            current_row = pose_int(self.target, offset, layout).row
            last_row = pose_int(last, offset, layout).row
        if current_row >= last_row:
            return self.target
        return last

    def move_to(self, index):
        index = max(0, min(len(self.rows)-1, index))
        if index == self.target:
            return
        self.stop()
        self.target = index
        visible = self._visible()
        if not self.enabled:
            self.position = index
            self.offset = rack_end(index, self.offset, len(self.rows), visible)
            self.weights = {index: 1.0}
            return
        # Keep the cursor on its layout row; slide only when it leaves the pane.
        origin = self.offset
        end = self._reveal_offset(index, origin, len(self.rows))
        previous = self.weights.copy()
        previous.setdefault(index, 0.0)
        start = time.monotonic()

        def step():
            self.job = None
            t = min(1, (time.monotonic()-start)/.22) if self.winfo_ismapped() else 1
            progress = smoothstep(t)
            self.offset = origin + (end-origin)*progress
            self.weights = {i: v*(1-progress) for i,v in previous.items()
                            if i != index and v*(1-progress) > .001}
            self.weights[index] = previous[index]+(1-previous[index])*progress
            self.position = max(self.weights, key=self.weights.get)
            frame_start = time.monotonic()
            self.draw()
            if t < 1:
                elapsed = round((time.monotonic()-frame_start)*1000)
                self.job = self.after(max(1, 16-elapsed), step)
        # A repeated key may retarget the shelf before the next frame.
        self.job = self.after_idle(step)

    def set_density(self, value):
        value = clamp(round(float(value), 2), DENSITY_MIN, DENSITY_MAX)
        app = self.pane.app
        for pane in (app.left, app.right):
            shelf = pane.shelf
            if abs(shelf.density - value) < 1e-6:
                continue
            shelf.density = value
            shelf._frame_key = None
            shelf.layout = None
            if shelf.enabled:
                shelf.offset = shelf._reveal_offset(shelf.target, shelf.offset, len(shelf.rows))
                shelf.draw()

    def nudge_density(self, delta):
        self.set_density(self.density + delta)

    def wheel(self, event):
        if event.state & 4:
            return
        if event.state & 1:
            self.nudge_density(0.05 if event.delta > 0 else -0.05)
            return 'break'
        if not self.rows or self.pane.nav_pending or self.pane.search_pending:
            return 'break'
        self.pane.activate()
        self.focus_set()
        target = max(0,min(len(self.rows)-1,self.target + (-1 if event.delta > 0 else 1)))
        if len(self.pane.list.curselection()) <= 1:
            self.choose(target)
        else:
            self.move_to(target)
        return 'break'

    def hit(self, event):
        for item in reversed(self.labels):
            i, x, y, right = item[:4]
            bottom = item[4] if len(item) > 4 else y+17
            if x <= event.x <= right and y <= event.y <= bottom:
                return i
        for i, x, y, a, h in reversed(self.cards):
            if abs(event.x-x) <= a+2 and abs(event.y-y-.50*(event.x-x)) <= h+2:
                return i
        return None

    def _density_hit(self, event):
        for action, x0, y0, x1, y1 in self.density_hits:
            if x0 <= event.x <= x1 and y0 <= event.y <= y1:
                return action
        return None

    def pointer(self, event):
        if self._density_hit(event):
            self.config(cursor='hand2')
            return
        self.config(cursor='hand2' if self.hit(event) is not None else '')

    def click(self, event):
        action = self._density_hit(event)
        if action:
            self.nudge_density(action)
            return
        i = self.hit(event)
        pane = self.pane
        self.last_click = None
        if i is None or pane.nav_pending or pane.search_pending:
            return
        self.last_click = i
        self.choose(i, getattr(event, 'state', 0))

    def choose(self, index, state=0):
        pane = self.pane
        pane.activate()
        box = pane.list
        row = self.rows[index]
        box.focus_set()
        if state & 1:
            anchor = max(1, box.index('anchor'))
            box.selection_clear(0, 'end')
            box.selection_set(min(anchor,row), max(anchor,row))
        elif state & 4 and box.selection_includes(row):
            box.selection_clear(row)
        else:
            if not state & 4:
                box.selection_clear(0, 'end')
            box.selection_set(row)
            box.selection_anchor(row)
        box.activate(row)
        pane.selection_changed()

    def key(self, event):
        self.pane.tab_bar.flush_selection()
        if event.keysym == 'Up' and event.state & 0x20000:
            return  # Alt+Up belongs to the workspace, including in shelf view.
        if event.keysym in ('bracketleft', 'bracketright') and not event.state & 0x4:
            self.nudge_density(-0.1 if event.keysym == 'bracketleft' else 0.1)
            return 'break'
        if event.keysym in ('Left', 'Right', 'Up', 'Down', 'Home', 'End', 'Prior', 'Next'):
            if self.pane.nav_pending and not event.state & 1 and event.keysym in ('Left', 'Right', 'Up', 'Down'):
                if event.keysym in ('Up', 'Down'):
                    layout = self._layout_now()
                    per = layout.per if layout is not None else SPAN
                    self.pane._nav_moves.append(per if event.keysym == 'Down' else -per)
                else:
                    self.pane._nav_moves.append(1 if event.keysym == 'Right' else -1)
                return 'break'
            if self.rows and not self.pane.nav_pending and not self.pane.search_pending:
                last = len(self.rows)-1
                if event.keysym == 'Up':
                    target = self._vertical_target(-1)
                elif event.keysym == 'Down':
                    target = self._vertical_target(1)
                else:
                    delta = {'Left':-1, 'Right':1, 'Home':-self.target,
                             'End':last-self.target, 'Prior':-7, 'Next':7}[event.keysym]
                    target = max(0, min(last, self.target+delta))
                self.choose(target, event.state & 1)
            return 'break'
        return self.pane.on_list_key(event)

    def enter(self, event):
        self.pane.tab_bar.flush_selection()
        if self.rows and not self.pane.nav_pending and not self.pane.search_pending:
            self.choose(self.target)
            return self.pane.open_selected(event)
        return 'break'

    def context(self, event):
        if self.pane.nav_pending or self.pane.search_pending:
            return 'break'
        i = self.hit(event)
        self.pane.activate()
        self.focus_set()
        if i is not None and not self.pane.list.selection_includes(self.rows[i]):
            self.choose(i)
        self.pane.app.show_context_menu(self.pane, self.entry(i) if i is not None else None, event)
        return 'break'

    def entry(self, index):
        return self.pane.entries[self.pane.visible_indices[index]]

    def open_card(self, event):
        # The card can travel between the two presses.
        pane = self.pane
        if (self.last_click is not None and not pane.nav_pending and not pane.search_pending
                and pane.list.curselection() == (self.rows[self.last_click],)):
            pane.open_selected()
        else:
            self.click(event)
        self.last_click = None

    def fit(self, name, face, width):
        key = (name, str(face), int(width))
        if key in self._fitted:
            return self._fitted[key]
        text = name
        if face.measure(name) > width:
            lo, hi = 0, min(60, len(name)//2)
            while lo < hi:
                mid = (lo+hi+1)//2
                if face.measure(name[:mid]+'…'+name[-mid:]) <= width:
                    lo = mid
                else:
                    hi = mid-1
            text = name[:lo]+'…'+name[-lo:] if lo else '…'
        if len(self._fitted) >= 96:
            self._fitted.clear()
        self._fitted[key] = text
        return text

    def cover_face(self, size):
        size = max(9, int(size))
        face = self.cover_faces.get(size)
        if face is None:
            face = font.Font(self, family='Microsoft YaHei UI', size=-size, weight='bold')
            self.cover_faces[size] = face
        return face

    def draw(self, event=None):
        w, h = self.winfo_width(), self.winfo_height()
        if not self.enabled or min(w,h) < 10:
            return
        selected = self.pane.list.curselection()
        frame = (w, h, self.target, self.offset, tuple(self.weights.items()), selected,
                 self.pane.nav_pending, self.pane.path_error, self.pane.filter_active,
                 self.density, len(self.rows))
        if self._frame_key == frame:
            return
        self._frame_key = frame
        self.cards.clear()
        self.labels.clear()
        self.density_hits.clear()
        self.delete('all')
        p = self.pane.app.palette
        ink, muted = p['text'], p['muted']
        count = len(self.rows)
        if not count:
            label = '没有匹配项' if self.pane.filter_active else '此目录为空'
            if self.pane.nav_pending or self.pane.path_error:
                label = '正在读取…' if self.pane.nav_pending else '无法读取目录'
            self.create_text(w/2,h/2,text=label,fill=muted,font=self.faces[1])
            return
        layout = self.layout = plan(w, h, count, self.density)
        if count <= layout.visible and abs(self.offset) > 1e-6 and self.job is None:
            self.offset = 0
        item = self.entry(self.target)
        def marker(i):
            return '#f3bb63' if self.entry(i).is_dir else '#91d2d2'
        kind = type_name(item)
        small = layout.small
        if not small:
            detail = f'已选 {len(selected)} 项' if len(selected)>1 else kind
            if self.pane.nav_pending:
                detail = '正在读取…'
            self.create_text(18, 16, anchor='w', text=detail, fill=muted, font=self.faces[0])
            self.create_text(w-18, 16, anchor='e', text=f'{self.target+1}  /  {count}',
                             fill=muted, font=('Consolas', -13))
            self._draw_density(w, muted, p)
        self.ink.begin_frame()
        visible = []
        for i in visible_span(self.offset, layout, count):
            pose = pose_at(i, self.offset, layout)
            if on_canvas(pose, layout):
                visible.append((i, pose))
        occupied = []
        placed = place_visible(visible, layout, self.weights)
        for card in sorted(placed, key=lambda item: (item.f, -item.pose.row,
                                                     item.pose.group, -item.pose.col)):
            i, pose = card.i, card.pose
            f, a, half, x, y = card.f, card.a, card.half, card.x, card.y
            self.cards.append((i, x, y, a, half))
            entry = self.entry(i)
            color = marker(i)
            self.sheet(x, y, a, half, color, f, entry.is_dir)
            scale = a / max(layout.a, 1.0)
            font_size = max(8, int(round(layout.font_size * scale)))
            measure = cover_measure(font_size)
            name_w = cover_width(a, layout.name_w * scale, f)
            lines = cover_caption(entry.name, measure, name_w, entry.is_dir, two_line=True)
            fill = '#ffffff' if pose.op > .55 else '#d7e4e6'
            sprite = self.ink.sprite(lines, font_size, fill) if Image else None
            text_h = cover_text_height(lines, font_size)
            if sprite is not None:
                cx, cy = place_cover(x, y, a, half, entry.is_dir, text_h)
                self.create_image(cx, cy, image=sprite)
                box = (cx - sprite.width() / 2, cy - sprite.height() / 2,
                       cx + sprite.width() / 2, cy + sprite.height() / 2)
                occupied.append(box)
                self.labels.append((i, box[0], box[1], box[2], box[3]))
            else:
                face = self.cover_face(font_size)
                line_h = font_size + 2
                block_h = line_h * len(lines)
                _, mid = place_cover(x, y, a, half, entry.is_dir, text_h)
                top = mid - block_h / 2
                drawn = []
                for n, line in enumerate(lines):
                    tw = face.measure(line)
                    cy = top + n * line_h + line_h / 2
                    box = (x - tw / 2, cy - line_h / 2, x + tw / 2, cy + line_h / 2)
                    drawn.append(box)
                    self.create_text(x, cy, text=line, fill=fill, font=face)
                if drawn:
                    box = (min(b[0] for b in drawn), min(b[1] for b in drawn),
                           max(b[2] for b in drawn), max(b[3] for b in drawn))
                    occupied.append(box)
                    self.labels.append((i, box[0], box[1], box[2], box[3]))
            if len(selected) > 1 and self.rows[i] in selected:
                self.create_text(x - .53 * a, y + .32 * a, text='✓', fill='white', font=self.faces[1])
            if f > .55 and (layout.a < 28 or small):
                length = min(w - 5 - x - a, max(8, .62 * a))
                self.create_rectangle(x + a, y + half + .5 * a - 3, x + a + length, y + half + .5 * a,
                                      fill=color, outline='')

        if not small:
            full = caption_lines(item.name, self.title_face.measure, w - 36, 2)
            if len(full) == 2 and any(self.title_face.measure(line) > w - 36 for line in full):
                full = caption_lines(item.name, self.faces[1].measure, w - 36, 2)
                cap_face = self.faces[1]
            else:
                cap_face = self.title_face
            base = h - 28 - 16 * (len(full) - 1)
            for n, line in enumerate(full):
                self.create_text(w / 2, base + n * 18, text=line, fill=ink, font=cap_face)
            self.create_text(w / 2, h - 12,
                             text='←→  逐项   ·   ↑↓  换行   ·   Pg±7   ·   [ ] 密度   ·   Enter 打开',
                             fill=muted, font=self.faces[0])

    def _draw_density(self, w, muted, palette):
        label = f'密度 {self.density:.2f}'
        self.create_text(w / 2, 16, text=label, fill=muted, font=self.faces[0])
        for action, text, x in ((-0.1, '−', w / 2 - 52), (0.1, '+', w / 2 + 52)):
            self.create_text(x, 16, text=text, fill=palette['accent'], font=self.faces[1])
            self.density_hits.append((action, x - 10, 4, x + 10, 28))

    def sheet(self, x, y, a, h, tint, focus, folder):
        # Rasterize at 3x for clean, translucent edges. Only scale and translate.
        key = (round(a), tint, round(focus*10), folder)
        if key in self.sprites:
            self.create_image(x, y, image=self.sprites[key])
            return
        radius = int(a*1.6)+3
        size = radius*2
        if Image:
            tile = Image.new('RGBA', (size*3, size*3))
            brush = ImageDraw.Draw(tile)

        def plane(points, color, alpha=255, stroke=None):
            uv = [(u*a, v*h+.5*u*a) for u,v in points]
            if Image:
                coords = [(round((radius+u)*3), round((radius+v)*3)) for u,v in uv]
                brush.polygon(coords, fill=color+f'{alpha:02x}', outline=stroke, width=2)
            else:
                self.create_polygon([(x+u,y+v) for u,v in uv], fill=color, outline=stroke or '')

        def soft(points, amount=.12):
            # Blend each corner on the original screen plane. Motion never changes its angle.
            result = []
            for i, (u, v) in enumerate(points):
                x0, y0 = points[i-1]
                x1, y1 = points[(i+1) % len(points)]
                for step in range(6):
                    t = step/5
                    a0, a1 = amount*(1-t)**2, amount*t**2
                    result.append((u+(x0-u)*a0+(x1-u)*a1, v+(y0-v)*a0+(y1-v)*a1))
            return result

        dark = self.pane.app.theme_name == '石墨'
        idle = '#627f91' if dark else '#4f6a73'
        active = '#278c83' if dark else '#176b65'
        face = '#' + ''.join(f'{round(int(idle[k:k+2], 16)*(1-focus)+int(active[k:k+2], 16)*focus):02x}'
                             for k in (1, 3, 5))
        alpha = int(174 + 65*focus)
        if folder:
            # A tab, a sheet of paper and a translucent front cover.
            plane(soft([(-1,-1),(-.18,-1),(.08,-.8),(1,-.8),(1,1),(-1,1)]), face, alpha)
            plane(soft([(-.88,-.66),(.88,-.66),(.88,.48),(-.88,.48)]), '#f2f5ef', 222)
            contour = [(-1,-.51),(1,-.51),(1,1),(-1,1)]
        else:
            contour = [(-1,-1),(.46,-1),(1,-.52),(1,1),(-1,1)]
        plane(soft(contour), face, alpha, '#87abae' if dark else '#4d686e')
        if not folder:
            plane(soft([(.45,-1),(.45,-.5),(1,-.5)]), '#deeaea', 210)
        plane(soft([(.34,.65),(.8,.65),(.8,.8),(.34,.8)], .35), tint)
        if Image:
            sprite = ImageTk.PhotoImage(tile.resize((size,size),Image.LANCZOS), master=self)
            if len(self.sprites) >= 192:
                self.sprites.pop(next(iter(self.sprites)))
            self.sprites[key] = sprite
            self.create_image(x, y, image=sprite)
