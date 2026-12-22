"""Visual components for the two-pane desktop workspace."""
from soft_edges import corners, row_end, rounded_image
import os
import tkinter as tk
from pathlib import Path
from tkinter import ttk

try:
    from PIL import Image, ImageDraw, ImageFont, ImageTk
except ImportError:
    Image = None


def signature(parent):
    mark = tk.Canvas(parent,width=38,height=32,bg='#18273a',bd=0,highlightthickness=0)
    if Image:
        tile = Image.new('RGBA', (152,128))
        for x, y, color, angle in [(58,12,'#6ba194',-12),(35,20,'#317972',0),(14,26,'#efb468',12)]:
            leaf = Image.new('RGBA',(88,96))
            brush = ImageDraw.Draw(leaf)
            brush.rounded_rectangle((10,7,76,87),radius=16,fill=color)
            brush.rounded_rectangle((21,24,54,30),radius=3,fill='#ffffff')
            tile.alpha_composite(leaf.rotate(angle, resample=Image.BICUBIC), (x,y))
        mark._image = ImageTk.PhotoImage(tile.resize((38,32),Image.LANCZOS),master=mark)
        mark.create_image(19,16,image=mark._image)
    else:
        mark.create_text(19,16,text='◉',fill='#6ba194')
    return mark


def glyph(widget, symbol, color, size=16):
    """Use Windows' own glyphs, with the text command as fallback."""
    if not Image:
        return None
    try:
        face = ImageFont.truetype(str(Path(os.environ.get('WINDIR', 'C:/Windows')) /
                                      'Fonts' / 'segmdl2.ttf'), size*3)
    except OSError:
        return None
    tile = Image.new('RGBA', ((size+6)*3, (size+2)*3))
    brush = ImageDraw.Draw(tile)
    left, top, right, bottom = brush.textbbox((0, 0), symbol, font=face)
    brush.text(((size*3+3-left-right)/2, (tile.height-top-bottom)/2), symbol, font=face, fill=color)
    return ImageTk.PhotoImage(tile.resize((size+6, size+2), Image.LANCZOS), master=widget)


def decorate(button, icon, color, compact=False):
    image = glyph(button, chr(icon), color)
    if image:
        button.configure(image=image, compound='none' if compact else 'left')
        button._icon = image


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
        tk.Label(tip, text=button.cget('text'), font=('Microsoft YaHei UI', 9),
                 bg='#273133', fg='white', padx=9, pady=5).pack()
        tip.geometry(f'+{button.winfo_rootx()}+{button.winfo_rooty()+button.winfo_height()+4}')

    def enter(event):
        cancel()
        button._hint_job = button.after(520, show)
    button.bind('<Enter>', enter, add='+')
    for event in ('<Leave>', '<ButtonPress>', '<Destroy>', '<Unmap>'):
        button.bind(event, cancel, add='+')


def command(button, icon, compact=False):
    button._tool_icon = icon
    button._compact = compact
    button._responsive = not compact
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
        self.button.pack(side='right')
        self.label = tk.Label(self, anchor='w', bg='#18273a', fg='#e6edf7',
                              font=('Microsoft YaHei UI',14,'bold'),cursor='hand2')
        self.label.pack(side='left',fill='x',expand=True,padx=(4,8))
        self.label.bind('<Button-1>',lambda e:self.toggle())
        self.label.bind('<Double-Button-1>',lambda e:'break')

    def toggle(self):
        pane = self.pane
        pane.activate()
        if self.expanded:
            pane.tab_bar.pack_forget()
        else:
            pane.tab_bar.pack(before=pane.path_row,fill='x',padx=12,pady=(0,6))
            if hasattr(pane.tab_bar,'refresh'):
                pane.tab_bar._ensure_selected = True
                pane.tab_bar.refresh()
        self.expanded = not self.expanded
        self.update_caption()
        pane.list.focus_set()

    def update_caption(self):
        bar = getattr(self.pane,'tab_bar',None)
        if bar is None:
            return
        selected = bar.select()
        title = bar.tab(selected,'text') if selected else ''
        self.label.config(text=title)
        marker = '▴' if self.expanded else '▾'
        self.button.config(text=f'{len(bar.tabs())} 标签  {marker}')


def tab_class(base):
    class DirectoryTabs(base):
        def _caption(self):
            self.master.heading.update_caption()

        def add(self, *args, **kwargs):
            result = super().add(*args, **kwargs)
            self._caption()
            return result

        def insert(self, *args, **kwargs):
            result = super().insert(*args, **kwargs)
            self._caption()
            return result

        def forget(self, *args, **kwargs):
            result = super().forget(*args, **kwargs)
            self._caption()
            return result

        def tab(self, *args, **kwargs):
            result = super().tab(*args, **kwargs)
            if kwargs:
                self._caption()
            return result

        def select(self, *args, **kwargs):
            result = super().select(*args, **kwargs)
            if args or kwargs:
                self._caption()
            return result

        def _draw(self, available, normal, bold, palette):
            # Reuse the original text wrapping, scroll positions and drag hit boxes.
            super()._draw(available, normal, bold, palette)
            if not palette:
                return
            self.configure(bg=palette['surface'])
            rects = [i for i in self.find_all() if self.type(i) == 'rectangle']
            self._chip = None
            for rect, tab, box in zip(rects, self._tabs, self._boxes):
                current = tab['window'] == self._selected
                x, y, width, height = box
                self.coords(rect, x+1, y+2, x+width-2, y+height-2)
                self.itemconfigure(rect, outline='', fill=palette['primary' if current else 'surface'])
                if current and Image and width > 6:
                    self._chip = rounded_image(self, width-4, height-4, 11,
                                               palette['primary'], palette['surface'])
                    self.itemconfigure(rect, fill='')
                    chip = self.create_image(x+2, y+2, anchor='nw',image=self._chip)
                    self.tag_lower(chip,rect)
    return DirectoryTabs


def file_art(master, kind):
    if not Image:
        return None
    tile = Image.new('RGBA', (80, 80))
    d = ImageDraw.Draw(tile)
    if kind == 'folder':
        d.rounded_rectangle((4, 13, 38, 34), 6, fill='#c48847')
        d.rounded_rectangle((4, 20, 76, 67), 7, fill='#d8964c')
        d.rounded_rectangle((11, 25, 69, 49), 3, fill='#fff0cc')
        d.rounded_rectangle((4, 30, 76, 68), 12, fill='#efb56a')
        d.line((11, 31, 69, 31), fill='#ffdaa0', width=2)
    else:
        color = {'md':'#5082c0', 'csv':'#36977b', 'image':'#9975b5',
                 'code':'#568eb2', 'pdf':'#c15b56'}.get(kind,'#82919c')
        d.polygon([(15,7),(49,7),(66,24),(66,73),(15,73)],fill=color)
        d.polygon([(48,7),(48,25),(66,25)],fill='#dae7ea')
        for i in range(3):
            d.line((25,36+10*i,52-6*(i==2),36+10*i),fill='white',width=4)
    return ImageTk.PhotoImage(tile.resize((20,20),Image.LANCZOS),master=master)


class RowMargins:
    """Decorate only the visible Listbox rows. No directory or metadata I/O."""
    def __init__(self, pane, area, bar):
        self.pane, self.box, self.bar = pane, pane.list, bar
        self.left = tk.Canvas(area, width=42, bd=0, highlightthickness=0)
        self.right = tk.Canvas(area, width=88, bd=0, highlightthickness=0)
        self.icons = {}
        self.job = None
        self.show(True)
        self.box.configure(yscrollcommand=self.scroll)
        self.box.bind('<Configure>', self.refresh, add='+')
        self.box.bind('<<ListboxSelect>>', self.refresh, add='+')
        self.box.bind('<Destroy>', self.dispose, add='+')
        for strip in (self.left, self.right):
            for event in ('<ButtonPress-1>', '<ButtonRelease-1>', '<Button-3>',
                          '<Motion>', '<MouseWheel>'):
                strip.bind(event, lambda e, seq=event: self.forward(e,seq))
            strip.bind('<Leave>', pane.shelf.clear_hover, add='+')

    def forward(self,event,seq):
        opts = dict(x=3,y=event.y,state=event.state)
        if seq == '<MouseWheel>':
            opts['delta'] = event.delta
        self.box.event_generate(seq, **opts)
        return 'break'

    def show(self, visible):
        if visible:
            self.left.pack(side='left',fill='y',before=self.box)
            self.right.pack(side='right',fill='y',before=self.box)
            self.refresh()
        else:
            self.left.pack_forget()
            self.right.pack_forget()

    def dispose(self,event):
        if self.job:
            self.box.after_cancel(self.job)
        self.icons.clear()

    def scroll(self, first, last):
        self.bar.set(first,last)
        self.refresh()

    def refresh(self,event=None):
        if self.job is None and self.left.winfo_manager():
            self.job = self.box.after_idle(self.paint)

    def paint(self):
        self.job = None
        box, pane = self.box, self.pane
        p = pane.app.palette
        for strip in (self.left,self.right):
            strip.delete('all')
            strip.configure(bg=p['field'])
        if not box.size() or not self.left.winfo_manager():
            return
        start, end = box.yview()
        if start <= 0 and end >= 1:
            if self.bar.winfo_manager():
                self.bar.pack_forget()
        elif not self.bar.winfo_manager():
            self.bar.pack(side='right', fill='y', before=self.right)
        first, last = box.nearest(0), box.nearest(box.winfo_height())
        for row in range(first, last+1):
            bounds = box.bbox(row)
            if not bounds or row > len(pane.visible_indices):
                continue
            _, y, _, height = bounds
            cy = y+height/2

            selected = box.selection_includes(row)
            if selected or row == pane.shelf.hover_row:
                for strip in (self.left,self.right):
                    row_end(strip, strip is self.right, y, height+1,
                            p['selected' if selected else 'hover'], p['field'])
            if row == 0:
                self.left.create_text(21,cy,text='↑',font=('Segoe UI',13),fill=p['muted'])
                continue
            item = pane.entries[pane.visible_indices[row-1]]
            ext = item.path.suffix[1:].lower()
            kind = 'folder' if item.is_dir else ext
            if not item.is_dir:
                if ext in ('jpg','png','webp','jpeg','gif','svg'):
                    kind = 'image'
                elif ext in ('py','js','cpp','rs','ts','json'):
                    kind = 'code'
                elif ext not in ('md','csv','pdf'):
                    kind = 'file'
            if kind not in self.icons:
                self.icons[kind] = file_art(self.left,kind)
            if self.icons[kind]:
                self.left.create_image(21,cy,image=self.icons[kind])
            else:
                self.left.create_text(21,cy,text='▰' if item.is_dir else '▤',fill=p['accent'])
            label = '文件夹' if item.is_dir else (ext[:8].upper() or '文件')
            self.right.create_text(75 if self.bar.winfo_manager() else 65,cy,anchor='e',text=label,font=('Microsoft YaHei UI',9),
                                   fill=p['on_selected' if selected else 'muted'])

def style_tools(app):
    p = app.palette
    app.toolbar.master.configure(bg=p['surface'])
    app.toolbar.configure(bg=p['surface'])
    corners(app.toolbar.master,p['page'],22)
    app.views.restyle()
    for n,button in enumerate(app.views.buttons):
        decorate(button,(0xe8fd,0xe91b)[n],p['accent'])
    for button in app.toolbar.items:
        if not isinstance(button, (tk.Button,tk.Menubutton)):
            continue
        button.configure(bd=0, cursor='hand2', font=('Microsoft YaHei UI',10),
                         bg=p['surface'], fg=p['text'], activebackground=p['surface'],
                         activeforeground=p['accent'], padx=9, pady=8)
        if hasattr(button,'_tool_icon'):
            decorate(button,button._tool_icon,p['muted'],button._compact)
    for pane in (app.left,app.right):
        corners(pane,p['page'],20,p['surface'])
        pane.shelf.restyle()
        pane.list.configure(highlightthickness=0, selectborderwidth=0)
        pane.heading.button.configure(bg=p['surface'],fg=p['muted'],activebackground=p['control'],activeforeground=p['accent'])
        pane.heading.label.configure(bg=p['surface'],fg=p['text'])
        pane.heading.configure(bg=p['surface'])
        pane.heading.update_caption()
        pane.margins.refresh()
        for button in (pane.up_button,pane.tab_actions,pane.filter_button):
            button.configure(bg=p['control'] if button is pane.up_button else p['surface'],fg=p['muted'],bd=0,cursor='hand2',padx=6,
                             activebackground=p['hover'],activeforeground=p['text'],pady=4)
            decorate(button,button._tool_icon,p['muted'],True)
        decorate(pane.find_icon,0xe721,p['muted'])
        pane.search.configure(bg=p['control'])
        pane.find_icon.configure(bg=p['control'])
        pane.path_entry.configure(bg=p['control'])
        pane.path_row.configure(bg=p['control'])
        pane.trail.paint()
        pane.filter_button.configure(bg=p['primary' if pane.filter_active else 'control'])
        pane.columns.configure(bg=p['surface'])
        pane.search_row.configure(bg=p['control'])
        corners(pane.search_row,p['surface'],16)
        corners(pane.path_row,p['surface'],15)
        pane.heading.button.configure(bg=p['control'],padx=14)
        corners(pane.heading.button,p['surface'],14)
    corners(app.preview_frame,p['page'],10,p['surface'])
    corners(app.reading,p['page'],10,p['surface'])
    style=ttk.Style(app.root)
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
        pane.path.trace_add('write', self.paint)
        self.show()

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
        self.configure(bg=p['control'])
        self.delete('all')
        self.segments.clear()
        path = Path(self.pane.path.get())
        if not path.parts:
            return
        segments = list(reversed((path,*path.parents)))
        if path.anchor and path.anchor == self.pane.drive.get() and len(segments)>1:
            segments.pop(0)
        size = self.entry.cget('font')
        def measure(text):
            return int(self.tk.call('font','measure',size,text))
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
            item = self.create_text(x,y,anchor='w',text=label,font=size,
                                    fill=p['text' if last else 'muted'])
            end = x + measure(label)
            if not last:
                self.segments.append((x,end,segment,item))
                self.create_text(end+12,y,text='›',font=('Segoe UI',13),fill=p['muted'])
            x = end+24

    def hover(self,event):
        p = self.pane.app.palette
        pointer = False
        for left,right,path,item in self.segments:
            hot = event is not None and left<=event.x<=right
            self.itemconfigure(item,fill=p['accent' if hot else 'muted'])
            pointer |= hot
        self.config(cursor='hand2' if pointer else 'xterm')

    def click(self,event):
        self.pane.activate()
        for left,right,path,item in self.segments:
            if left<=event.x<=right:
                self.pane.list.focus_set()
                self.pane.navigate(path)
                return
        self.place_forget()
        self.entry.focus_set()
        self.entry.selection_range(0,'end')
        self.entry.icursor('end')
