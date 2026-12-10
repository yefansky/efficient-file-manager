"""Windows shell file drag source for a pane's existing file list."""
from pathlib import Path
import os
import tkinter as tk


def register_external_drag(pane):
    """Expose CF_HDROP and plain path text; leave handling to the drop target.

    The parent row and blank list space never start a file drag.  Only COPY is
    advertised, so dragging cannot implicitly remove the source file.
    """
    if os.name != 'nt':
        return False
    try:
        from tkinterdnd2 import TkinterDnD
        root = pane.winfo_toplevel()
        if not getattr(root, '_external_drag_ready', False):
            TkinterDnD._require(root)
            root._external_drag_ready = True
        widget = pane.list
        captured = [None]

        def capture(event):
            captured[0] = None
            if pane.search_pending or not widget.size():
                return
            row = widget.nearest(event.y)
            bounds = widget.bbox(row)
            if not bounds or not (bounds[1] <= event.y < bounds[1] + bounds[3]):
                return
            if 0 < row <= len(pane.visible_indices):
                captured[0] = Path(pane.entries[pane.visible_indices[row - 1]].path)

        def drag_init():
            path = captured[0]
            if len(widget.curselection()) > 1:
                pane.app.status.set('批量拖放尚未实现，请先选择单个文件')
                return 'refuse_drop'
            if path is None:
                return 'refuse_drop'
            # Separate file and text payloads: file managers receive CF_HDROP,
            # while a text field receives the path without Tcl list quoting.
            return (('copy',), ('DND_Files', (str(path),), 'DND_Text', str(path)))

        widget.bind('<ButtonPress-1>', capture, add='+')
        callback = widget.register(drag_init)
        widget.tk.call('bind', widget._w, '<<DragInitCmd>>', callback)
        widget.tk.call('tkdnd::drag_source', 'register', widget._w, ('DND_Files', 'DND_Text'), 1)
        return True
    except (ImportError, RuntimeError, OSError, tk.TclError) as exc:
        message = f'外部拖拽不可用：{exc}'
        pane.app.status.set(message)
        # Navigation updates can overwrite the startup status. Repeat the
        # actionable reason if the user actually tries to drag a list item.
        try:
            pane.list.bind('<B1-Motion>', lambda event: pane.app.status.set(message), add='+')
        except tk.TclError:
            pass
        return False
