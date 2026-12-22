"""Mutually exclusive views sharing the pane selection and file operations."""
try:
    from PIL import Image, ImageDraw, ImageTk
except ImportError:
    Image = None
from soft_edges import corners
import time
import tkinter as tk
from tkinter import font


class WorkspaceList(tk.Listbox):
    """Route focus requests from tabs, preview and navigation to the visible view."""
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
            button.pack(side='left',padx=2,pady=2)
            self.buttons.append(button)
        self.restyle()

    def restyle(self):
        p = self.app.palette
        self.configure(bg=p['surface'])
        for mode, button in enumerate(self.buttons):
            selected = mode == self.floating
            fill = p['primary' if selected else 'surface']
            button.configure(bg=fill, fg=p['accent' if selected else 'muted'],
                             activebackground=fill, activeforeground=p['accent'])
            corners(button, p['surface'], 16)

    def select(self, floating):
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
        self.sprites = {}
        self.enabled = False
        self.bar = bar
        self.rows = range(0)
        self.target = self.position = 0
        self.offset = 0
        self.weights = {0: 1.0}
        self.job = self.hover_row = self.last_click = None
        self.cards = []
        self.labels = []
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
        self.sprites.clear()
        self.config(bg=self.pane.app.palette['field'] if self.pane.app.theme_name != '石墨' else '#f3f3ef')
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
            self.offset = max(self.target-6, min(self.target, round(self.offset)))
            self.pack_forget()
            self.bar.pack(side='right', fill='y')
            box.pack(fill='both', expand=True)
            self.pane.margins.show(True)
            self.pane.columns.pack(before=self.area,fill='x',padx=14,pady=(4,3))
            if box.curselection():
                box.see(box.curselection()[0])

    def reset(self):
        self.stop()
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
        self.faces.clear()
        self.title_face = None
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
        for i, x, y, right in reversed(self.labels):
            if x <= event.x <= right and y <= event.y <= y+17:
                return i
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
        if event.keysym in ('Left', 'Right', 'Up', 'Down', 'Home', 'End', 'Prior', 'Next'):
            if self.rows and not self.pane.nav_pending and not self.pane.search_pending:
                last = len(self.rows)-1
                delta = {'Left':-1, 'Right':1, 'Up':-1, 'Down':1, 'Home':-self.target,
                         'End':last-self.target, 'Prior':-7, 'Next':7}[event.keysym]
                self.choose(max(0, min(last, self.target+delta)), event.state & 1)
            return 'break'
        return self.pane.on_list_key(event)

    def enter(self, event):
        if self.rows and not self.pane.nav_pending and not self.pane.search_pending:
            self.choose(self.target)
            return self.pane.open_selected(event)
        return 'break'

    def context(self, event):
        if self.pane.nav_pending or self.pane.search_pending:
            return 'break'
        i = self.hit(event)
        self.pane.activate()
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

    @staticmethod
    def fit(name, face, width):
        if face.measure(name) <= width:
            return name
        limit = min(60, len(name)//2)
        while limit and face.measure(name[:limit]+'…'+name[-limit:]) > width:
            limit -= 1
        return name[:limit]+'…'+name[-limit:] if limit else '…'

    def draw(self, event=None):
        self.cards.clear()
        self.labels.clear()
        self.delete('all')
        w, h = self.winfo_width(), self.winfo_height()
        if not self.enabled or min(w,h) < 10:
            return
        ink, muted = '#252b32', '#555e64'
        count = len(self.rows)
        if not count:
            label = '没有匹配项' if self.pane.filter_active else '此目录为空'
            if self.pane.nav_pending or self.pane.path_error:
                label = '正在读取…' if self.pane.nav_pending else '无法读取目录'
            self.create_text(w/2,h/2,text=label,fill=muted,font=self.faces[1])
            return
        item = self.entry(self.target)
        selected = self.pane.list.curselection()
        colors = ('#254186','#3357ac','#da9118','#dfb22a','#ab3444','#387d89','#139995')
        def marker(i):
            return colors[i % len(colors)] if self.entry(i).is_dir else '#456a78'
        kind = '文件夹' if item.is_dir else (item.path.suffix[1:10].upper() or '文件')
        small = h < 260
        if not small:
            detail = f'已选 {len(selected)} 项' if len(selected)>1 else kind
            self.create_text(22, 24, anchor='w', text=detail, fill=muted, font=self.faces[0])
            self.create_text(w-22,24,anchor='e', text=f'{self.target+1:02}  /  {count:02}',
                             fill=muted, font=('Consolas', -13))
        face = self.faces[1] if small else self.title_face
        self.create_text(w/2,h-(18 if small else 62), text=self.fit(item.name,face,w-28),
                         fill=ink, font=face)
        if not small:
            self.create_text(w/2,h-27, text='←  →  浏览     ·     双击打开     ·     退格返回',
                             fill=muted, font=self.faces[0])
        available = h-(40 if small else 125)
        pitch = max(4,min(100,(w-28)/8.8,available/5.2 if not small else available/3.95))
        span = min(count-1, 6)
        center = (h-38)/2
        first = int(self.offset)
        visible = range(first,min(count,first+7+int(self.offset>first)))
        for i in sorted(visible,key=lambda j:(self.weights.get(j,0),-j)):
            f = self.weights.get(i,0)
            slot = i-self.offset-span/2
            x = w/2 + slot*pitch + f*.07*pitch
            y = center - slot*pitch*(.34-.15*f) + .06*pitch*f
            a = pitch*(.58+.33*f)
            half = a*1.03
            self.cards.append((i,x,y,a,half))
            entry = self.entry(i)
            color = marker(i)
            self.sheet(x,y,a,half,color,f,entry.is_dir)
            if a>=19:
                label = f'{i+1:02}' if entry.is_dir else (entry.path.suffix[1:5].upper() or 'FILE')
                self.create_text(x+.05*a,y+.06*a,text=label,fill='#ffffff',
                                 font=('Consolas',-max(9,round(a*.32)),'bold'))
            if len(selected)>1 and self.rows[i] in selected:
                self.create_text(x-.53*a,y+.32*a,text='✓',fill='white',font=self.faces[1])
            if f>.55 and (pitch<50 or small):
                length = min(w-5-x-a, max(8, .62*a))
                self.create_rectangle(x+a,y+half+.5*a-3,x+a+length,y+half+.5*a,
                                      fill=color,outline='')

        # Leave a clear band below the sheets for names. A common slope
        # keeps labels parallel even when the selected sheet comes forward.
        if pitch >= 50 and not small:
            for i,x,y,a,half in self.cards:
                slot = i-self.offset-span/2
                left = w/2 + (slot-.39)*pitch
                top = center + (1.66-.27*slot)*pitch
                width = .90*pitch
                name = self.entry(i).name
                text = self.fit(name,self.faces[0],width-4)
                if not self.entry(i).is_dir and text != name:
                    text = name[:2]+'…'
                fill = marker(i)
                fg = '#25242b' if fill in ('#da9118','#dfb22a','#139995') else 'white'
                self.create_rectangle(left,top,left+width,top+17,outline='',fill=fill)
                self.create_text(left+width/2,top+8,text=text,fill=fg,font=self.faces[0])
                self.labels.append((i,left,top,left+width))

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

        face = '#35363e' if folder else '#526471'
        rim = '#55555c' if folder else '#687882'
        alpha = int(174 + 55*focus)
        contour = [(-1,-.93),(-.92,-1),(.59,-1),(1,-.65),(1,1),(-1,1)]
        plane(contour,face,alpha,rim)
        if folder:
            plane([(-.99,-.92),(-.91,-.98),(.58,-.98),(.98,-.64),(.98,-.47),(-.99,-.47)],
                  '#46454c',alpha-52)
        else:
            plane([(.59,-1),(.59,-.65),(1,-.65)],'#e0e7e7',230)
        plane([(.62,.45),(.95,.45),(.95,.94),(.62,.94)],tint)
        for y0,length in [(-.37,.65),(-.24,.31)]:
            plane([(-.65,y0),(length,y0),(length,y0+.04),(-.65,y0+.04)],'#f6f5ef',165)
        if Image:
            sprite = ImageTk.PhotoImage(tile.resize((size,size),Image.LANCZOS), master=self)
            if len(self.sprites)>=96:
                self.sprites.pop(next(iter(self.sprites)))
            self.sprites[key] = sprite
            self.create_image(x, y, image=sprite)
