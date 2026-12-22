"""A bounded, non-modal folder browser over the pane's visible rows."""
import math
try:
    from PIL import Image, ImageDraw, ImageTk
except ImportError:
    Image = None
import time
import tkinter as tk
from tkinter import font


def blend(a, b, amount):
    return '#' + ''.join(f'{round(int(a[i:i+2],16)*(1-amount)+int(b[i:i+2],16)*amount):02x}'
                         for i in (1, 3, 5))


class FolderShelf(tk.Canvas):
    def __init__(self, pane, header, area):
        super().__init__(pane, height=152, highlightthickness=0, bd=0)
        self.pane, self.area = pane, area
        self.faces = [font.Font(self, family='Microsoft YaHei UI', size=-size, weight=weight)
                      for size, weight in [(12, 'normal'), (14, 'bold')]]
        self.sprites = {}
        self.enabled = pane.side == '左'
        self.rows, self.positions = [], {}
        self.target = self.position = 0
        self.job = self.hover_row = self.last_click = None
        self.cards = []
        self.toggle_button = header.add(tk.Button(header, text='浮览', relief='flat',
                                                  command=self.toggle, padx=9))
        self.bind('<Configure>', self.draw)
        self.bind('<Map>', self.draw)
        self.bind('<MouseWheel>', self.wheel)
        self.bind('<Button-1>', self.click)
        self.bind('<Double-Button-1>', self.open_card)
        self.bind('<Motion>', self.pointer)
        self.bind('<Leave>', lambda e: self.config(cursor=''))
        pane.list.bind('<Motion>', self.highlight, add='+')
        pane.list.bind('<Leave>', self.clear_hover, add='+')
        area.bind('<Configure>', self.layout, add='+')
        self.restyle()

    def restyle(self):
        self.clear_hover()
        p = self.pane.app.palette
        self.sprites.clear()
        self.config(bg=p['field'])
        self.toggle_button.config(disabledforeground=p['muted'],
                                  fg=p['accent'] if self.enabled else p['text'],
                                  bg=p['primary'] if self.enabled else p['control'],
                                  activebackground=p['hover'], activeforeground=p['text'])
        self.layout()
        self.draw()

    def clear_hover(self, event=None):
        if self.hover_row is not None and self.hover_row < self.pane.list.size():
            self.pane.list.itemconfigure(self.hover_row, background='')
        self.hover_row = None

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

    def toggle(self):
        self.enabled = not self.enabled
        self.restyle()
        self.pane.activate()
        self.pane.list.focus_set()

    def layout(self, event=None):
        # Keep the list usable even after tabs wrap or text is enlarged.
        space = self.area.winfo_height() + (self.winfo_height()+4 if self.winfo_manager() else 0)
        visible = self.enabled and self.rows and space >= 280
        label = ('收起浮览' if visible else '浮览 · 暂收') if self.enabled else '展开浮览'
        if not self.rows:
            label = '无子目录'
        if self.toggle_button['text'] != label:
            self.toggle_button.config(text=label, state='normal' if self.rows else 'disabled')
        if visible:
            if not self.winfo_manager():
                self.pack(before=self.area, fill='x', padx=8, pady=(0, 4))
        elif self.winfo_manager():
            self.stop()
            self.position = self.target
            self.pack_forget()

    def reset(self):
        self.stop()
        self.last_click = self.hover_row = None
        self.rows = [row for row, idx in enumerate(self.pane.visible_indices, 1)
                     if self.pane.entries[idx].is_dir]
        self.positions = {row: i for i, row in enumerate(self.rows)}
        self.target = self.position = 0
        self.sync()
        self.layout()
        self.draw()

    def sync(self):
        box = self.pane.list
        rows = box.curselection()
        row = box.index('active')
        if rows and row not in rows:
            row = rows[0]
        if rows and row in self.positions:
            self.move_to(self.positions[row])

    def destroy(self):
        # Release Tcl resources on the GUI thread, before interpreter teardown.
        self.stop()
        self.delete('all')
        self.sprites.clear()
        self.faces.clear()
        super().destroy()

    def stop(self):
        if self.job is not None:
            self.after_cancel(self.job)
            self.job = None

    def move_to(self, index):
        index = max(0, min(len(self.rows)-1, index))
        if index == self.target:
            return
        self.stop()
        self.target = index
        if not self.winfo_ismapped():
            self.position = index
            self.draw()
            return
        start = time.monotonic()
        origin = max(index-3, min(index+3, self.position))

        def step():
            self.job = None
            t = min(1, (time.monotonic()-start)/.265)
            self.position = index + (origin-index)*(1-t)**3
            self.draw()
            if t < 1:
                self.job = self.after(16, step)
        step()

    def wheel(self, event):
        if event.state & 4:
            return
        self.move_to(self.target + (-1 if event.delta > 0 else 1))
        return 'break'

    def hit(self, event):
        for i, x, y, a, h in reversed(self.cards):
            if abs(event.x-x) <= a+3 and abs(event.y-y) <= h+8:
                return i
            if abs(event.x-x) <= a+4 and abs(event.y-131) <= 10:
                return i
        return None

    def pointer(self, event):
        self.config(cursor='hand2' if self.hit(event) is not None else '')

    def click(self, event):
        i = self.hit(event)
        pane = self.pane
        self.last_click = None
        if i is None or pane.nav_pending or pane.search_pending:
            return
        self.last_click = i
        pane.activate()
        box = pane.list
        row = self.rows[i]
        box.focus_set()
        box.selection_clear(0, 'end')
        box.selection_set(row)
        box.selection_anchor(row)
        box.activate(row)
        box.see(row)
        pane.selection_changed()

    def open_card(self, event):
        # The card can travel between the two presses.
        pane = self.pane
        if (self.last_click is not None and not pane.nav_pending and not pane.search_pending
                and pane.list.curselection() == (self.rows[self.last_click],)):
            pane.open_selected()
        else:
            self.click(event)
        self.last_click = None

    def draw(self, event=None):
        self.cards.clear()
        self.delete('all')
        w = self.winfo_width()
        if not self.rows or w < 10:
            return
        p = self.pane.app.palette
        ink, bg, accent = p['text'], p['field'], p['accent']
        pitch = min(104, w*.18)
        mid = w/2
        # Let the first and last folders occupy the outer slots.
        if len(self.rows) >= 5:
            mid += pitch * (max(0, 2-(len(self.rows)-1-self.position)) - max(0, 2-self.position)) * .78
        self.create_text(13, 15, anchor='w', text=f'目录    {self.target+1:02} / {len(self.rows):02}',
                         fill=p['muted'], font=('Microsoft YaHei UI', -12))
        self.create_text(w-13, 15, anchor='e', text='滚轮翻看   ·   双击进入', fill=p['muted'],
                         font=('Microsoft YaHei UI', -12))
        near = round(self.position)
        indices = range(max(0, near-5), min(len(self.rows), near+6))
        for i in sorted(indices, key=lambda k: -abs(k-self.position)):
            d = i-self.position
            depth = abs(d)
            lift = max(0, 1-depth)
            x = mid + pitch*d + (1-lift)*math.copysign(26, d)
            y = 78 - lift*9 - min(depth, 4)*3
            a = 34 + lift*23
            h = 25 + lift*9
            skew = -d/(1+depth)*21
            tag = f'card{i}'
            tint = (accent, p['link'], p['code'], accent, p['muted'])[i%5]
            edge = blend(bg, tint, max(.24, .77-depth*.13)+lift*.21)
            if x < -65 or x > w+65:
                continue
            self.cards.append((i,x,y,a,h))
            key = (i%5, round(d*12), d % 1 == 0)
            cached = self.sprites.get(key)
            if not cached:
                cached = self.folder_sprite(x, y, a, h, skew, bg, edge, ink, tag)
                if cached:
                    if len(self.sprites) >= 144:
                        self.sprites.pop(next(iter(self.sprites)))
                    self.sprites[key] = cached
            if cached:
                self.create_image(x, y, image=cached, tags=tag)
            self.create_text(x, y+6, text=f'{i+1:02}', font=('Consolas', -15, 'bold'),
                             fill=ink if lift>.5 else edge, tags=tag)
            row = self.rows[i]
            name = self.pane.entries[self.pane.visible_indices[row-1]].name
            face = self.faces[int(lift>.5)]
            limit = pitch-10+lift*35
            if face.measure(name)>limit:
                short = name[:18]
                while short and face.measure(short+'…')>limit:
                    short = short[:-1]
                name = short+'…'
            self.create_text(x, 131, text=name, fill=ink if lift>.5 else p['muted'],
                             font=face, tags=tag)

    def folder_sprite(self, x, y, a, h, skew, bg, edge, ink, tag):
        if Image:
            tile = Image.new('RGBA', (390, 312))
            brush = ImageDraw.Draw(tile)
            brush.ellipse(((65-a)*3, (58+h)*3, (65+a)*3, (63+h)*3), fill=blend(bg,edge,.12))
        else:
            self.create_oval(x-a, y+h+6, x+a, y+h+11, fill=blend(bg,edge,.12), outline='', tags=tag)

        def shape(points, fill, line=''):
            if Image:
                coords = [(round((65+u*a)*3), round((52+v*h+u*skew)*3)) for u,v in points]
                brush.polygon(coords, fill=fill, outline=line or None, width=3)
            else:
                coords = [(x+u*a, y+v*h+u*skew) for u,v in points]
                self.create_polygon(coords, fill=fill, outline=line, tags=tag)
        shape([(-1,.88),(-1,-1),(-.34,-1),(-.15,-.77),(1,-.77),(1,.88)],
              blend(bg, edge,.42), edge)
        for n in range(2):
            top = -.64+n*.13
            shape([(-.9,0),(-.9,top),(.9,top),(.9,0)], blend(bg,edge,.66), blend(bg,ink,.5))
        shape([(-.98,.91),(-1.06,-.36),(1.06,-.36),(.98,.91)], blend(bg,edge,.32), edge)
        shape([(-.96,.88),(-1.02,-.32),(.88,-.32),(-.12,.88)], blend(bg,edge,.41))
        shape([(-.98,.78),(.98,.78),(.98,.91),(-.98,.91)], edge)
        if Image:
            return ImageTk.PhotoImage(tile.resize((130,104), Image.LANCZOS), master=self)
