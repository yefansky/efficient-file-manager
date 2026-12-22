"""A bounded, non-modal folder browser over the pane's visible rows."""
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
        self.offset = 0
        self.weights = {0: 1.0}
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
        self.offset = 0
        self.weights = {0: 1.0}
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
        # The rack stays put until the cursor crosses a visible end.
        origin = self.offset
        end = max(index-6, min(index, round(origin)))
        previous = self.weights.copy()
        previous.setdefault(index, 0.0)
        start = time.monotonic()

        def step():
            self.job = None
            t = min(1, (time.monotonic()-start)/.22) if self.winfo_ismapped() else 1
            progress = t*t*(3-2*t)
            self.offset = origin + (end-origin)*progress
            self.weights = {i: v*(1-progress) for i,v in previous.items()
                            if i != index and v*(1-progress) > .001}
            self.weights[index] = previous[index]+(1-previous[index])*progress
            self.position = max(self.weights, key=self.weights.get)
            self.draw()
            if t < 1:
                self.job = self.after(15, step)
        step()

    def wheel(self, event):
        if event.state & 4:
            return
        self.move_to(self.target + (-1 if event.delta > 0 else 1))
        return 'break'

    def hit(self, event):
        for i, x, y, a, h in reversed(self.cards):
            if abs(event.x-x) <= a+2 and abs(event.y-y-.50*(event.x-x)) <= h+2:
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
        count = len(self.rows)
        name = self.pane.entries[self.pane.visible_indices[self.rows[self.target]-1]].name
        side = min(200, int(w*.32))
        tint = (p['link'], p['accent'], p['code'], p['accent'], p['link'], p['code'])
        color = tint[self.target % len(tint)]
        self.create_text(16, 30, anchor='w', text=f'目录    {self.target+1:02}  /  {count:02}',
                         fill=color, font=self.faces[0])
        title = name
        if self.faces[1].measure(title) > side-24:
            title = name[:20]
            while title and self.faces[1].measure(title+'…') > side-24:
                title = title[:-1]
            title += '…'
        self.create_text(16, 65, anchor='w', text=title, fill=p['text'], font=self.faces[1])
        self.create_rectangle(16, 85, 44, 87, fill=color, outline='')
        self.create_text(16, 117, anchor='w', text='滚轮翻看  ·  双击进入' if side>=144 else '双击进入',
                         fill=p['muted'], font=self.faces[0])
        pitch = max(1, min(48, (w-side-16)/7.7))
        span = min(count-1, 6)
        center = (w+side)/2
        first = int(self.offset)
        visible = range(first, min(count, first+7+int(self.offset>first)))
        # Draw the far end first. Each sheet has the same fixed projection.
        for i in sorted(visible, key=lambda j: (self.weights.get(j, 0), -j)):
            f = self.weights.get(i, 0)
            slot = i-self.offset-span/2
            x = center + slot*pitch + f*5
            y = 75 - slot*(8-4*f) + f*3
            a = pitch*(.52+.29*f)
            h = a*1.03
            self.cards.append((i,x,y,a,h))
            edge = tint[i % len(tint)]
            self.sheet(x, y, a, h, edge, f, p)
            if f>.55 or pitch>=40:
                self.create_text(x+.17*a, y+.05*a, text=f'{i+1:02}', fill=p['text'],
                                 font=('Consolas', -max(10,round(a*.40)), 'bold'))
            if f>.55:
                self.create_rectangle(x+a, y+h+.5*a-2, x+a+min(24,w-x-a-4), y+h+.5*a,
                                      fill=edge, outline='')

    def sheet(self, x, y, a, h, tint, focus, p):
        # Rasterize at 3x for clean, translucent edges. Only scale and translate.
        bg, ink = p['field'], p['text']
        key = (round(a), tint, round(focus*10))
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

        face = blend(bg,ink,.13+.04*focus)
        rim = blend(bg,tint,.46+.50*focus)
        plane([(-1,-.93),(-.92,-1),(.75,-1),(1,-.81),(1,1),(-1,1)],
              face, 190, rim)
        plane([(-.99,-.92),(-.91,-.98),(.73,-.98),(.98,-.79),(.98,-.30),(-.99,.18)],
              blend(bg,ink,.21), 160)
        plane([(-.99,.15),(.98,-.33),(.98,-.26),(-.99,.22)], blend(bg,ink,.24), 180)
        plane([(.65,.49),(.91,.49),(.91,.92),(.65,.92)], tint)
        plane([(-.74,-.63),(.36,-.63),(.36,-.58),(-.74,-.58)], rim)
        plane([(-.74,-.48),(-.11,-.48),(-.11,-.44),(-.74,-.44)], rim)
        if Image:
            sprite = ImageTk.PhotoImage(tile.resize((size,size),Image.LANCZOS), master=self)
            if len(self.sprites)>=96:
                self.sprites.pop(next(iter(self.sprites)))
            self.sprites[key] = sprite
            self.create_image(x, y, image=sprite)
