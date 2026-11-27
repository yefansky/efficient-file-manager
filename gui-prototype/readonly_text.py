"""Selection and copying for read-only preview text widgets."""
import tkinter as tk


def bind_selectable_link(widget, tag, open_link):
    """Open on a click, but let a drag starting on link text select it."""
    start = [None]

    def press(event):
        start[0] = (event.x, event.y)

    def release(event):
        origin, start[0] = start[0], None
        if origin is not None and abs(event.x - origin[0]) <= 3 and abs(event.y - origin[1]) <= 3:
            open_link()

    widget.tag_bind(tag, '<ButtonPress-1>', press)
    widget.tag_bind(tag, '<ButtonRelease-1>', release)


def install_readonly_selection(widget, palette=None):
    """Keep text immutable while making selection, copying and focus explicit."""
    if getattr(widget, '_readonly_selection_installed', False):
        return
    widget._readonly_selection_installed = True
    widget.configure(cursor='xterm', exportselection=False)
    if palette:
        widget.configure(selectbackground=palette['selected'], selectforeground=palette['on_selected'])

    def copy_selection(event=None):
        try:
            value = widget.get('sel.first', 'sel.last')
        except tk.TclError:
            return 'break'
        if value:
            widget.clipboard_clear()
            widget.clipboard_append(value)
        return 'break'

    def select_all(event=None):
        widget.tag_add('sel', '1.0', 'end-1c')
        widget.mark_set('insert', '1.0')
        widget.focus_set()
        return 'break'

    def popup(event):
        widget.focus_set()
        menu = tk.Menu(widget, tearoff=False)
        menu.add_command(label='复制 (Ctrl+C)', command=copy_selection,
                         state='normal' if widget.tag_ranges('sel') else 'disabled')
        menu.add_command(label='全选 (Ctrl+A)', command=select_all)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()
            menu.destroy()
        return 'break'

    widget.bind('<Button-1>', lambda event: widget.focus_set(), add='+')
    widget.bind('<Control-c>', copy_selection)
    widget.bind('<Control-C>', copy_selection)
    widget.bind('<Control-a>', select_all)
    widget.bind('<Control-A>', select_all)
    widget.bind('<Button-3>', popup)
