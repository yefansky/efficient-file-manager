"""Small anti-aliased edges for native Tk surfaces and canvas highlights."""
import tkinter as tk
try:
    from PIL import Image, ImageDraw, ImageTk
except ImportError:
    Image = None


def rounded_image(master, width, height, radius, fill, background, *, outline=None):
    if not Image:
        return None
    scale = 4
    w, h = width * scale, height * scale
    picture = Image.new('RGB', (w, h), background)
    ImageDraw.Draw(picture).rounded_rectangle((0, 0, w-1, h-1), radius*scale, fill=fill,
                                              outline=outline, width=scale)
    return ImageTk.PhotoImage(picture.resize((width, height), Image.LANCZOS), master=master)


def corners(widget, outside, radius, inside=None, *, behind=False):
    """Only paint in the content-free margins, without resizing the native widget."""
    if not Image:
        return
    inside = inside or widget.cget('background')
    key = (str(outside), str(inside), radius)
    if getattr(widget, '_corner_style', None) == key:
        return
    widget._corner_style = key
    if not hasattr(widget, '_edges'):
        widget._edges = []
        for anchor in ('nw','ne','sw','se'):
            patch = tk.Label(widget, borderwidth=0, highlightthickness=0, padx=0, pady=0,
                             takefocus=False)
            patch.place(relx=int('e' in anchor), rely=int('s' in anchor), anchor=anchor, bordermode="outside")
            if isinstance(widget, tk.Button):
                patch.bind('<ButtonRelease-1>', lambda e: widget.invoke())
            widget._edges.append(patch)
    side = radius*8
    base = Image.new('RGB',(side,side),str(outside))
    ImageDraw.Draw(base).ellipse((0,0,side-1,side-1), fill=str(inside))
    base = base.resize((2*radius,2*radius), Image.LANCZOS)
    for i, patch in enumerate(widget._edges):
        x, y = (i%2)*radius, (i//2)*radius
        icon = ImageTk.PhotoImage(base.crop((x,y,x+radius,y+radius)),master=widget)
        patch.configure(image=icon)
        patch._corner = icon
        # Only unused corner pixels belong to the frame. Keep its children clickable.
        if behind:
            patch.lower()
        else:
            patch.lift()


def row_end(strip, right, top, height, fill, bg):
    """Match the native Listbox selection without redrawing the file text."""
    radius = min(10, height//2)
    key = (height, fill, bg, right)
    if not hasattr(strip,'_ends'):
        strip._ends = {}
    if key not in strip._ends and Image:
        if len(strip._ends) > 24:
            strip._ends.clear()
        strip._ends[key] = rounded_image(strip, 2*radius, height, radius, fill, bg)
    w = int(strip.cget('width'))
    if not Image:
        strip.create_rectangle(0,top,w,top+height,fill=fill,outline='')
        return
    x = w-2*radius if right else 0
    strip.create_image(x,top,anchor='nw',image=strip._ends[key])
    strip.create_rectangle(0 if right else radius, top, w-radius if right else w,
                           top+height,fill=fill,outline='')
