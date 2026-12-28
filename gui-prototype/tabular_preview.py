"""UTF-8 / GBK TAB tables: background offset index, bounded viewport, frozen header/ID."""
from __future__ import annotations

from array import array
import os
from pathlib import Path
import queue
import threading
import time
import tkinter as tk
from tkinter import ttk
from tk_lifetime import keep_on_ui_thread

MAX_ROWS = 5_000_000             # compact 64-bit offsets: <= 40 MiB
MAX_LINE_BYTES = 2 * 1024 * 1024
VISIBLE_ROWS = 80
VISIBLE_COLUMNS = 24
MAX_VIEW_BYTES = 2 * 1024 * 1024
MAX_CELL_DISPLAY = 4096


class TabularError(ValueError):
    pass


def _line(stream):
    raw = stream.readline(MAX_LINE_BYTES + 1)
    if len(raw) > MAX_LINE_BYTES:
        raise TabularError('单行超过 2 MiB，无法预览')
    return raw


class _InvalidEncoding(TabularError):
    pass


def _decode(raw, row, encoding):
    if row == 1:
        raw = raw.removeprefix(b'\xef\xbb\xbf')
    if b'\x00' in raw:
        raise TabularError(f'第 {row} 行包含二进制数据')
    try:
        return raw.rstrip(b'\r\n').decode(encoding, errors='strict')
    except UnicodeDecodeError as exc:
        raise _InvalidEncoding(f'第 {row} 行解码失败，文件须统一使用 UTF-8 或 GBK') from exc


def build_index(path, cancelled=lambda: False, on_first_page=None):
    """Read-only O(rows) scan; offsets live in a compact bounded array."""
    path = Path(path)
    before = path.stat()
    # Retry the entire index, never guess independently for each line.
    try:
        return _scan(path, before, 'utf-8', cancelled, on_first_page)
    except _InvalidEncoding:
        pass
    if not cancelled():
        return _scan(path, before, 'gbk', cancelled, on_first_page)


def _scan(path, before, encoding, cancelled, on_first_page):
    signature = (before.st_size, before.st_mtime_ns, encoding)
    offsets = array('Q')
    last_yield = time.perf_counter()
    with path.open('rb') as stream:
        header = _line(stream)
        if not header: raise TabularError('文件为空，没有表头')
        columns = _decode(header, 1, encoding).split('\t')
        max_columns = len(columns)
        if max_columns > 4096: raise TabularError('列数超过 4096，无法预览')
        while not cancelled():
            offset = stream.tell()
            raw = _line(stream)
            if not raw: break
            content = _decode(raw, len(offsets) + 2, encoding)
            max_columns = max(max_columns, content.count('\t') + 1)
            if max_columns > 4096: raise TabularError('列数超过 4096，无法预览')
            offsets.append(offset)
            if on_first_page and len(offsets) % 1024 == 0 and time.perf_counter()-last_yield >= .004:
                time.sleep(.001)
                last_yield = time.perf_counter()
            if len(offsets) > MAX_ROWS: raise TabularError(f'数据行超过 {MAX_ROWS}，无法完整建立索引')
            if len(offsets) == VISIBLE_ROWS and on_first_page is not None:
                first_columns = columns + [f'未命名列 {index + 1}' for index in range(len(columns), max_columns)]
                on_first_page(first_columns, array('Q', offsets), signature)
    if cancelled(): return None
    after = path.stat()
    if signature[:2] != (after.st_size, after.st_mtime_ns): raise TabularError('文件在读取时发生变化，请刷新')
    columns.extend(f'未命名列 {index + 1}' for index in range(len(columns), max_columns))
    return columns, offsets, signature


def filter_rows(path, offsets, query, signature, cancelled=lambda: False):
    """Scan source incrementally; result is compact row indices, not cell copies."""
    matched = array('I')
    needle = query.casefold()
    stat = Path(path).stat()
    if (stat.st_size, stat.st_mtime_ns) != signature[:2]: raise TabularError('文件已变化，请刷新')
    with Path(path).open('rb') as stream:
        _line(stream)
        for index in range(len(offsets)):
            if cancelled(): return None
            line = _decode(_line(stream), index + 2, signature[2])
            if needle in line.casefold(): matched.append(index)
    stat = Path(path).stat()
    if (stat.st_size, stat.st_mtime_ns) != signature[:2]: raise TabularError('文件在筛选时发生变化，请刷新')
    return matched


def read_window(path, offsets, indices, start, count, signature, cancelled=lambda: False):
    stat = Path(path).stat()
    if (stat.st_size, stat.st_mtime_ns) != signature[:2]: raise TabularError('文件已变化，请刷新')
    result, total, clipped = [], 0, False
    with Path(path).open('rb') as stream:
        for visible_index in range(start, min(start + count, len(indices) if indices is not None else len(offsets))):
            if cancelled(): return None
            row_index = indices[visible_index] if indices is not None else visible_index
            stream.seek(offsets[row_index])
            raw = _line(stream); total += len(raw)
            cells = _decode(raw, row_index + 2, signature[2]).split('\t')
            clipped |= any(len(cell) > MAX_CELL_DISPLAY for cell in cells)
            result.append([cell[:MAX_CELL_DISPLAY] + ('…' if len(cell) > MAX_CELL_DISPLAY else '') for cell in cells])
            if total >= MAX_VIEW_BYTES: break
    return result, clipped


class TabularPreview(tk.Frame):
    """An 80-row/24-column viewport; index and filtering never run on Tk thread."""
    def __init__(self, parent, path, *, switch_to_list=None):
        super().__init__(parent)
        keep_on_ui_thread(self)
        self.path = Path(path); self.closed = False; self.generation = 0
        self.results = queue.Queue(); self.offsets = array('Q'); self.filtered = None
        self.columns = []; self.signature = None; self.row_start = 0; self.col_start = 1; self.indexing = True
        self._selected_cell = None
        self.search_job = None; self.poll_job = None; self.render_generation = 0
        self.window_requests = queue.Queue(maxsize=1)
        header = tk.Frame(self); header.pack(fill='x')
        tk.Label(header, text='搜索 / 筛选 (Ctrl+F)').pack(side='left')
        self.query = tk.StringVar(); self.entry = tk.Entry(header, textvariable=self.query)
        self.entry.pack(side='left', fill='x', expand=True, padx=4); self.entry.config(state='disabled')
        tk.Button(header, text='清除 (Esc)', command=self.clear_filter).pack(side='left')
        self.entry.bind('<Escape>', self.clear_filter)
        tk.Label(header, text='点击单元格 · Ctrl+C 复制 · 滚轮 / ↑↓ 行 · ←→ 列 · PgUp/PgDn 翻页').pack(side='left', padx=4)
        region = tk.Frame(self); region.pack(fill='both', expand=True)
        self.first = ttk.Treeview(region, show='headings', selectmode='browse', height=18)
        self.rest = ttk.Treeview(region, show='headings', selectmode='browse', height=18)
        self.first.pack(side='left', fill='y'); self.rest.pack(side='left', fill='both', expand=True)
        vscroll = ttk.Scrollbar(region, orient='vertical', command=self.scroll_rows)
        vscroll.pack(side='right', fill='y'); self.vscroll = vscroll
        bottom = tk.Frame(self); bottom.pack(fill='x')
        self.hscroll = ttk.Scrollbar(bottom, orient='horizontal', command=self.scroll_columns)
        self.hscroll.pack(fill='x')
        self.rest.bind('<Configure>', self._viewport_resized, add='+')
        self.status = tk.StringVar(value='正在后台建立表格索引…')
        tk.Label(self, textvariable=self.status, anchor='w').pack(fill='x')
        self._query_trace = self.query.trace_add('write', self._schedule_filter)
        for widget in (self.first, self.rest):
            widget.bind('<Button-1>', self._select_cell, add='+')
            widget.bind('<Control-c>', self._copy_cell)
            widget.bind('<Control-C>', self._copy_cell)
            widget.bind('<Button-3>', self._cell_menu)
            widget.bind('<MouseWheel>', self._wheel)
            widget.bind('<Prior>', lambda e: self._move(-self._page_step()))
            widget.bind('<Next>', lambda e: self._move(self._page_step()))
            widget.bind('<Up>', lambda e: self._move(-1))
            widget.bind('<Down>', lambda e: self._move(1))
            widget.bind('<Left>', lambda e: self._move_column(-1))
            widget.bind('<Right>', lambda e: self._move_column(1))
            widget.bind('<Control-f>', lambda e: (self.entry.focus_set(), 'break')[1])
            if switch_to_list:
                widget.bind('<Tab>', lambda e: (switch_to_list(), 'break')[1])
                widget.bind('<Shift-Tab>', lambda e: (switch_to_list(), 'break')[1])
        self.first.bind('<<TreeviewSelect>>', lambda event: self._sync_selection(self.first, self.rest), add='+')
        self.rest.bind('<<TreeviewSelect>>', lambda event: self._sync_selection(self.rest, self.first), add='+')
        self.bind('<Destroy>', self._destroyed, add='+')
        self._scan_stop = threading.Event()
        self._window_stop = threading.Event()
        threading.Thread(target=self._window_worker, args=(self.path, self.window_requests, self.results),
                         daemon=True, name='tab-window').start()
        self._quick_poll_until = time.perf_counter()+.4
        self._start_index(); self.poll_job = self.after(8, self._poll)

    def _destroyed(self, event):
        if event.widget is not self: return
        self.query.trace_remove('write', self._query_trace)
        self.closed = True; self.generation += 1
        self._scan_stop.set()
        self._window_stop.set()
        # A file or window worker may outlive this view. Drop the Tcl
        # variables here instead of finalizing them in that worker.
        self.query = self.status = None
        self.render_generation += 1
        try: self.window_requests.get_nowait()
        except queue.Empty: pass
        self.window_requests.put_nowait(None)
        for job in (self.poll_job, self.search_job):
            if job:
                try: self.after_cancel(job)
                except tk.TclError: pass

    def _start_index(self):
        self.generation += 1; generation = self.generation
        # A blocked reader must never keep the Tk view alive. Each worker
        # receives only file data, a cancellation token and a result queue.
        path, results, cancelled = self.path, self.results, self._scan_stop.is_set
        def work():
            def first_page(columns, offsets, signature):
                if not cancelled():
                    results.put(('partial', generation, (columns, offsets, signature), None))
            try: value = build_index(path, cancelled, first_page); error = None
            except (OSError, TabularError) as exc: value, error = None, str(exc)
            if not cancelled(): results.put(('index', generation, value, error))
        threading.Thread(target=work, daemon=True, name='tab-index').start()

    def _schedule_filter(self, *_):
        if not self.signature or self.indexing: return
        self.generation += 1
        self._scan_stop.set()
        if self.search_job: self.after_cancel(self.search_job)
        self.search_job = self.after(200, self._start_filter)

    def _start_filter(self):
        self.search_job = None; generation = self.generation; query = self.query.get()
        if not query:
            self.filtered = None; self.row_start = 0; self._refresh(); return
        self.status.set('正在后台筛选…')
        self._scan_stop = threading.Event()
        path, offsets, signature = self.path, self.offsets, self.signature
        results, cancelled = self.results, self._scan_stop.is_set
        def work():
            try: value = filter_rows(path, offsets, query, signature, cancelled); error = None
            except (OSError, TabularError) as exc: value, error = None, str(exc)
            if not cancelled(): results.put(('filter', generation, value, error))
        threading.Thread(target=work, daemon=True, name='tab-filter').start()

    def clear_filter(self, event=None):
        self.query.set(''); self.first.focus_set(); return 'break'

    def _poll(self):
        if self.closed: return
        try:
            while True:
                kind, generation, value, error = self.results.get_nowait()
                if kind == 'window':
                    if generation == self.render_generation:
                        if error: self.status.set('无法预览：' + error)
                        elif value is not None: self._display_rows(*value)
                    continue
                if generation != self.generation: continue
                if error: self.indexing = False; self.status.set('无法预览：' + error); continue
                if kind == 'partial' and value:
                    self.columns, self.offsets, self.signature = value
                    self.row_start = 0; self._refresh(); continue
                if kind == 'index' and value:
                    self.columns, self.offsets, self.signature = value
                    self.indexing = False; self.entry.config(state='normal')
                    self.row_start = 0; self._refresh()
                    if self.query.get(): self._schedule_filter()
                elif kind == 'filter' and value is not None:
                    self.filtered = value; self.row_start = 0; self._refresh()
        except queue.Empty: pass
        delay = 8 if time.perf_counter() < self._quick_poll_until else 40
        self.poll_job = self.after(delay, self._poll)

    @staticmethod
    def _window_worker(path, requests, results):
        while True:
            request = requests.get()
            if request is None: return
            generation, start, offsets, indices, signature, cancelled = request
            try:
                value = read_window(path, offsets, indices, start, VISIBLE_ROWS, signature, cancelled)
                error = None
            except (OSError, TabularError) as exc: value, error = None, str(exc)
            if not cancelled():
                results.put(('window', generation, value, error))

    def _refresh(self):
        if not self.columns or not self.signature: return
        self._selected_cell = None
        count = len(self.filtered) if self.filtered is not None else len(self.offsets)
        # Even unusually large records can shorten the loaded window; allow
        # scrolling to every row instead of hiding the last VISIBLE_ROWS rows.
        self.row_start = max(0, min(self.row_start, max(0, count - 1)))
        visible = self.columns[self.col_start:self.col_start + VISIBLE_COLUMNS]
        keys = tuple(f'c{i}' for i in range(len(visible)))
        self.first.configure(columns=('id',)); self.first.heading('id', text=self.columns[0] or 'ID')
        self.first.column('id', width=150, minwidth=80, stretch=False)
        self.rest.configure(columns=keys)
        for key, title in zip(keys, visible):
            self.rest.heading(key, text=title); self.rest.column(key, width=150, minwidth=60, stretch=False)
        self.render_generation += 1
        self._window_stop.set()
        self._window_stop = threading.Event()
        request = (self.render_generation, self.row_start, self.offsets, self.filtered,
                   self.signature, self._window_stop.is_set)
        try: self.window_requests.get_nowait()
        except queue.Empty: pass
        self.window_requests.put_nowait(request)
        self._quick_poll_until = time.perf_counter()+.2
        self.status.set('正在读取可见行…')

    def _display_rows(self, rows, clipped):
        self._selected_cell = None
        count = len(self.filtered) if self.filtered is not None else len(self.offsets)
        visible = self.columns[self.col_start:self.col_start + VISIBLE_COLUMNS]
        self.first.delete(*self.first.get_children()); self.rest.delete(*self.rest.get_children())
        for row in rows:
            self.first.insert('', 'end', values=(row[0] if row else '',))
            self.rest.insert('', 'end', values=tuple(row[self.col_start:self.col_start + len(visible)]))
        self.vscroll.set(self.row_start / max(1, count), min(1, (self.row_start + VISIBLE_ROWS) / max(1, count)))
        self._update_horizontal_thumb()
        hint = ' · 长单元格仅显示前 4096 字符' if clipped else ''
        if len(rows) < min(VISIBLE_ROWS, max(0, count-self.row_start)): hint += ' · 本屏内容较大，向下滚动查看更多'
        prefix = f'已索引至少 {len(self.offsets)} 行，正在索引…' if self.indexing else f'共 {len(self.offsets)} 行，匹配 {count} 行'
        self.status.set(f'{prefix} · 载入 {self.row_start + 1 if count else 0}–{min(count, self.row_start + len(rows))} · {len(self.columns)} 列 · {self.signature[2].upper()}{hint}')

    def _page_step(self):
        # A Treeview may show fewer than the 80 cached rows. Page keys must
        # move by its visible height so they never skip unseen data.
        height = self.rest.winfo_height()
        return max(1, min(VISIBLE_ROWS, (height - 25) // 20)) if height > 25 else 18

    def _visible_column_count(self):
        # Every data column is 150 px and non-stretching. The scrollbar must
        # describe the actual viewport, not the 24-column cache window: on a
        # narrow pane even an eight-column file needs horizontal scrolling.
        width = self.rest.winfo_width()
        return max(1, min(VISIBLE_COLUMNS, max(1, width - 4) // 150))

    def _update_horizontal_thumb(self):
        count = max(0, len(self.columns) - 1)
        start = self.col_start - 1
        visible = self._visible_column_count()
        self.hscroll.set(start / max(1, count), min(1, (start + visible) / max(1, count)))

    def _viewport_resized(self, event=None):
        if self.closed or not self.columns: return
        maximum = max(1, len(self.columns) - self._visible_column_count())
        if self.col_start > maximum:
            self.col_start = maximum
            self._refresh()
        else:
            self._update_horizontal_thumb()

    def _move(self, amount):
        self.row_start += amount; self._refresh(); return 'break'

    def _sync_selection(self, source, target):
        """Both frozen ID and data panes highlight the same visible row."""
        selected = source.selection()
        if not selected: return
        if self._selected_cell is not None:
            owner, item, _ = self._selected_cell
            if source is owner and selected[0] != item:
                self._selected_cell = None
        try:
            index = source.index(selected[0]); items = target.get_children()
            if index < len(items) and target.selection() != (items[index],):
                target.selection_set(items[index])
        except tk.TclError:
            # A queued selection event may arrive as rows are replaced.
            pass

    def _select_cell(self, event):
        """Track only an already-loaded cell; never read the underlying file."""
        tree = event.widget
        if tree.identify_region(event.x, event.y) != 'cell':
            self._selected_cell = None
            return
        item, column = tree.identify_row(event.y), tree.identify_column(event.x)
        if not item or not column.startswith('#'):
            self._selected_cell = None
            return
        try:
            index = int(column[1:]) - 1
            values = tree.item(item, 'values')
            if not 0 <= index < len(values):
                self._selected_cell = None
                return
        except (ValueError, tk.TclError):
            self._selected_cell = None
            return
        self._selected_cell = (tree, item, index)
        tree.focus_set()
        self.status.set('已选择单元格 · Ctrl+C 复制（仅复制当前显示内容）')

    def _copy_cell(self, event=None):
        cell = self._selected_cell
        if cell is None:
            self.status.set('请先点击要复制的单元格')
            return 'break'
        tree, item, index = cell
        try:
            values = tree.item(item, 'values')
            if index >= len(values): raise tk.TclError('cell no longer exists')
            value = str(values[index])
            self.clipboard_clear()
            self.clipboard_append(value)
            self.status.set('已复制单元格（仅复制当前显示内容）')
        except tk.TclError:
            self._selected_cell = None
            self.status.set('单元格已变化，请重新选择')
        return 'break'

    def _cell_menu(self, event):
        self._select_cell(event)
        if self._selected_cell is None: return 'break'
        tree, item, _ = self._selected_cell
        tree.selection_set(item)
        menu = tk.Menu(self, tearoff=False)
        menu.add_command(label='复制单元格 (Ctrl+C)', command=self._copy_cell)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()
            menu.destroy()
        return 'break'

    def _wheel(self, event):
        return self._move(-max(1, abs(event.delta) // 120) * (3 if event.delta > 0 else -3))

    def _move_column(self, amount):
        self.scroll_columns('scroll', amount, 'units'); return 'break'

    def scroll_rows(self, kind, value, unit=None):
        count = len(self.filtered) if self.filtered is not None else len(self.offsets)
        if kind == 'moveto': self.row_start = int(float(value) * count)
        elif kind == 'scroll': self.row_start += int(value) * (self._page_step() if unit == 'pages' else 3)
        self._refresh()

    def scroll_columns(self, kind, value, unit=None):
        count = max(0, len(self.columns)-1)
        if kind == 'moveto': self.col_start = 1 + int(float(value) * count)
        elif kind == 'scroll': self.col_start += int(value) * (self._visible_column_count() if unit == 'pages' else 1)
        self.col_start = max(1, min(self.col_start, max(1, len(self.columns)-self._visible_column_count())))
        self._refresh()
