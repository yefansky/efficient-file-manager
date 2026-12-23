"""A wrapping directory tab strip with the subset of Notebook's API in use."""
import tkinter as tk
from tkinter import font as tkfont, ttk


class WrappedTabs(tk.Canvas):
    def __init__(self, parent, **kwargs):
        self._style = kwargs.pop('style', 'File.TNotebook')
        super().__init__(parent, height=1, highlightthickness=0, borderwidth=0, **kwargs)
        self._tabs = []
        self._selected = ''
        self._boxes = []
        self._layout_job = None
        self._select_job = None
        self._ensure_selected = False
        self.on_select = None
        self._scrollbar = ttk.Scrollbar(self, orient='vertical', command=self.yview)
        self.configure(yscrollcommand=self._scrollbar.set)
        self.bind('<Configure>', self.refresh, add='+')
        self._parent_binding = parent.bind('<Configure>', self.refresh, add='+')
        self.bind('<ButtonPress-1>', self._click, add='+')
        self.bind('<MouseWheel>', self._wheel, add='+')
        self.bind('<Destroy>', self._cancel_layout, add='+')

    def _cancel_layout(self, event):
        if event.widget is self and self._layout_job is not None:
            self.after_cancel(self._layout_job)
            self._layout_job = None
        if event.widget is self:
            if self._select_job is not None:
                self.after_cancel(self._select_job)
                self._select_job = None
            self.master.unbind('<Configure>', self._parent_binding)

    def cget(self, key):
        return self._style if key == 'style' else super().cget(key)

    def tabs(self):
        return tuple(item['window'] for item in self._tabs)

    def index(self, value):
        return self._index(value)

    def _index(self, value):
        if isinstance(value, str) and value.startswith('@'):
            x, y = map(int, value[1:].split(','))
            y = self.canvasy(y)
            for i, (left, top, width, height) in enumerate(self._boxes):
                if left <= x < left + width and top <= y < top + height:
                    return i
            raise tk.TclError('no tab at position')
        if value == 'end': return len(self._tabs)
        if isinstance(value, int) or str(value).isdigit():
            index = int(value)
            if 0 <= index < len(self._tabs): return index
            raise tk.TclError('tab index out of range')
        try: return self.tabs().index(str(value))
        except ValueError: raise tk.TclError('tab not found')

    def add(self, child, **options):
        self.insert('end', child, **options)

    def insert(self, position, child, **options):
        name = str(child)
        existing = next((item for item in self._tabs if item['window'] == name), None)
        if existing:
            self._tabs.remove(existing)
            item = existing
        else:
            item = {'window': name, 'text': options.get('text', '')}
        index = len(self._tabs) if position == 'end' else int(position)
        self._tabs.insert(index, item)
        if not self._selected: self._selected = name
        self.refresh()

    def forget(self, value):
        index = self.index(value)
        item = self._tabs.pop(index)
        if self._selected == item['window']:
            self._selected = self._tabs[min(index, len(self._tabs)-1)]['window'] if self._tabs else ''
        self.refresh()

    def tab(self, value, option=None, **options):
        item = self._tabs[self.index(value)]
        if any(item.get(key) != value for key, value in options.items()):
            item.update(options)
            self.refresh()
        if option: return item[option.lstrip('-')]
        return dict(item)

    def select(self, value=None):
        if value is None: return self._selected
        selected = self._tabs[self._index(value)]['window']
        if selected != self._selected:
            self._selected = selected
            self._ensure_selected = True
            self.refresh()
            if self.on_select and self._select_job is None:
                self._select_job = self.after_idle(self._notify_select)
        return self._selected

    def _notify_select(self):
        self._select_job = None
        if self.on_select: self.on_select()

    def flush_selection(self):
        """A key for the file area belongs to the last tab already selected."""
        if self._select_job is not None:
            self.after_cancel(self._select_job)
            self._notify_select()

    def bbox(self, value):
        i = self.index(value)
        if i >= len(self._boxes): return ()
        x, y, width, height = self._boxes[i]
        return x, y - self.canvasy(0), width, height

    def _wheel(self, event):
        if event.state & 0x4:  # Preserve the workspace Ctrl+wheel zoom shortcut.
            return None
        if self._scrollbar.winfo_ismapped():
            self.yview_scroll(-1 if event.delta > 0 else 1, 'units')
            return 'break'

    def _click(self, event):
        try: self.select(self.index(f'@{event.x},{event.y}'))
        except tk.TclError: pass

    def refresh(self, event=None):
        if self._layout_job is None:
            self._layout_job = self.after_idle(self._layout)

    _workspace_font_changed = refresh

    def _layout(self):
        self._layout_job = None
        style = ttk.Style(self)
        normal = tkfont.Font(root=self, font=style.lookup('File.TNotebook.Tab', 'font'))
        bold = tkfont.Font(root=self, font=style.lookup('File.TNotebook.Tab', 'font', ('selected',)))
        self._fonts = (normal, bold)
        palette = getattr(self.winfo_toplevel(), '_workspace_palette', {})
        self.configure(background=palette.get('page', '#eee'))
        self.delete('all')
        available = max(1, self.winfo_width())
        max_height = max(100, self.master.winfo_height() // 3)
        self._draw(available, normal, bold, palette)
        height = self._content_height
        if height > max_height:
            self._draw(max(1, available - 16), normal, bold, palette)
            height = self._content_height
            self._scrollbar.place(relx=1, x=-16, y=0, width=16, relheight=1)
        else:
            self._scrollbar.place_forget()
            self.yview_moveto(0)
        self.configure(height=max(1, min(height, max_height)), scrollregion=(0, 0, available, height))
        if self._ensure_selected and self._selected in self.tabs() and height > max_height:
            _, top, _, item_height = self._boxes[self._index(self._selected)]
            visible_top = self.canvasy(0)
            if top < visible_top:
                self.yview_moveto(top / height)
            elif top + item_height > visible_top + max_height:
                self.yview_moveto((top + item_height - max_height) / height)
        self._ensure_selected = False

    def _draw(self, available, normal, bold, palette):
        self.delete('all')
        x = y = row_height = 0
        self._boxes = []
        line_height = max(normal.metrics('linespace'), bold.metrics('linespace'))
        for item in self._tabs:
            selected = item['window'] == self._selected
            face = bold if selected else normal
            text = item.get('text', '')
            padding = 14
            measured = max(normal.measure(text), bold.measure(text))
            width = min(available, max(1, measured + padding * 2))
            # Long names must remain readable even when one name exceeds a pane.
            limit = max(1, width - padding * 2)
            lines = [text]
            if measured > limit:
                lines, line = [], ''
                for char in text:
                    if line and face.measure(line + char) > limit:
                        lines.append(line); line = char
                    else: line += char
                lines.append(line)
            height = line_height * len(lines) + 14
            if x and x + width > available:
                x = 0; y += row_height; row_height = 0
            self._boxes.append((x, y, width, height))
            self._draw_tab(x, y, width, height, selected, lines, face, palette)
            x += width; row_height = max(row_height, height)
        self._content_height = y + row_height

    def _draw_tab(self, x, y, width, height, selected, lines, face, palette):
        self.create_rectangle(x, y, x + width - 1, y + height - 1,
                              fill=palette.get('surface' if selected else 'tab', '#eee'),
                              outline=palette.get('accent' if selected else 'border', '#888'))
        self.create_text(x + width / 2, y + height / 2, text='\n'.join(lines), font=face,
                         fill=palette.get('text' if selected else 'tab_text', '#111'), justify='center')
