"""Index pipe tables off the UI thread and display only the selected page."""
import queue
import re
import threading
import tkinter as tk
from tkinter import ttk, font

MARKDOWN_BYTES = 32 * 1024 * 1024
PAGE_ROWS = 80
MAX_COLUMNS = 12
DIVIDER = re.compile(r':?-+:?')
PIPE = re.compile(r'(?<!\\)\|')


def cells(line):
    line = line.strip()
    parts = PIPE.split(line) if r'\|' in line else line.split('|')
    if parts and not parts[0]: parts.pop(0)
    if parts and not parts[-1]: parts.pop()
    return [cell.strip().replace(r'\|', '|') for cell in parts]


def fast_tables(text, cancelled):
    if cancelled(): return []
    if text.count('|') < 32: return None
    lines = text.splitlines()
    tables = []
    start = i = total = 0
    fence = None
    heavy = False
    while i + 1 < len(lines):
        if i % 128 == 0 and cancelled(): return []
        line = lines[i].lstrip()
        if fence:
            if line.startswith(fence) and not line.rstrip(fence[0] + ' \t'): fence = None
            i += 1
            continue
        if line.startswith(('~~~', '```')):
            fence = line[:len(line) - len(line.lstrip(line[0]))]
            i += 1
            continue
        divider = lines[i + 1]
        if '|' not in line or '|' not in divider or '-' not in divider or divider.strip(' |:-\t'):
            i += 1
            continue
        marks = cells(divider)
        header = cells(line)
        if not marks or not all(DIVIDER.fullmatch(x) for x in marks) or len(header) != len(marks):
            i += 1
            continue
        end = i + 2
        length = len(line)
        while end < len(lines) and '|' in lines[end] and not lines[end].lstrip().startswith(('```', '~~~', '# ')):
            if end % 256 == 0 and cancelled(): return []
            length += len(lines[end])
            end += 1
        total += (end - i - 1) * len(header)
        heavy |= length >= 16384 or len(header) > 12
        tables.append(dict(header=header, lines=lines[i+2:end], before='\n'.join(lines[start:i])))
        start = i = end
    if not tables or (total < 160 and len(tables) < 5 and not heavy): return None
    tail = '\n'.join(lines[start:])
    if len(tables) == 1 and max(len(tables[0]['before']), len(tail)) <= 4096:
        table = tables[0]
        return [(table.pop('before') + '\n', ()), dict(kind='fast_table', **table), (tail, ())]
    # Thousands of embedded Tk windows are expensive even when offscreen.
    tables[-1]['after'] = tail
    return [dict(kind='fast_table', tables=tables)]


def _page(lines, first, offset, cancelled):
    rows = []
    for number in range(first, min(first + PAGE_ROWS, len(lines))):
        if cancelled(): return []
        values = cells(lines[number])[offset:offset+MAX_COLUMNS]
        rows.append((number, [v if len(v) <= 128 else v[:127] + '…' for v in values]))
    return rows


def insert_fast_table(widget, block, width, *, incremental=False):
    from tk_lifetime import keep_on_ui_thread
    keep_on_ui_thread(widget)
    tables = block.get('tables') or [block]
    bg, fg = widget.cget('background'), widget.cget('foreground')
    outer = tk.Frame(widget, width=width, bg=bg)
    current = 0
    offset = 0
    pending = None
    stop = threading.Event()
    line_height = font.nametofont('TkDefaultFont', root=widget).metrics('linespace')
    style = ttk.Style(widget)
    style.configure('Markdown.Treeview', rowheight=max(30, line_height + 12), font='TkDefaultFont')

    def controls(label, move, jump):
        row = ttk.Frame(outer)
        row.pack(fill='x')
        prev = ttk.Button(row, text='上一'+label, width=6, command=lambda: move(-1))
        entry = ttk.Entry(row, width=5)
        nxt = ttk.Button(row, text='下一'+label, width=6, command=lambda: move(1))
        status = ttk.Label(row)
        for control in (prev, entry, nxt, status): control.pack(side='left', padx=2)

        def submit(event):
            try: target = int(entry.get()) - 1
            except ValueError: return 'break'
            jump(target)
            return 'break'

        def update(index, count, note):
            entry.delete(0, 'end')
            entry.insert(0, str(index + 1))
            prev.configure(state='normal' if index else 'disabled')
            nxt.configure(state='normal' if index + 1 < count else 'disabled')
            status.configure(text=f'/ {count} {label}  {note}')
        entry.bind('<Return>', submit)
        return update

    if len(tables) > 1:
        table_status = controls('表', lambda d: change_table(current+d), lambda i: change_table(i))
    page_status = controls('页', lambda d: show(outer._table_page+d), lambda i: show(i))
    wide = any(len(t['header']) > MAX_COLUMNS for t in tables)
    if wide:
        col_status = controls('组', lambda d: change_columns(offset//MAX_COLUMNS+d), lambda i: change_columns(i))

    def reader(height):
        box = tk.Frame(outer, bg=bg)
        view = tk.Text(box, height=height, width=1, wrap='word', bg=bg, fg=fg,
                       font='TkDefaultFont', relief='flat', padx=6, pady=4)
        bar = ttk.Scrollbar(box, command=view.yview)
        view.configure(yscrollcommand=bar.set)
        bar.pack(side='right', fill='y')
        view.pack(fill='both', expand=True)
        # Even one unbroken formula can make Tk spend seconds wrapping a line.
        # Keep the entire source accessible without laying it all out at once.
        pager = ttk.Frame(box)
        label = ttk.Label(pager)
        state = ['', 0]

        def part(index):
            value = state[0]
            count = max(1, (len(value)+4095)//4096)
            state[1] = max(0, min(count-1, index))
            start = state[1]*4096
            label.configure(text=f'第 {state[1]+1}/{count} 段')
            if count > 1: pager.pack(side='bottom', fill='x', before=view)
            else: pager.pack_forget()
            replace_text(view, value[start:start+4096])

        def set_value(value):
            state[0] = value
            part(0)

        ttk.Button(pager, text='上段', width=5, command=lambda: part(state[1]-1)).pack(side='left')
        ttk.Button(pager, text='下段', width=5, command=lambda: part(state[1]+1)).pack(side='left')
        label.pack(side='left')
        return box, set_value

    def replace_text(view, value):
        view.configure(state='normal')
        view.delete('1.0', 'end')
        view.insert('1.0', value)
        view.configure(state='disabled')

    before_box, before = reader(3)
    frame = ttk.Frame(outer, width=width, height=320)
    frame.pack(fill='x')
    frame.grid_propagate(False)
    frame.columnconfigure(0, weight=1)
    frame.rowconfigure(0, weight=1)
    grid = ttk.Treeview(frame, show='headings', selectmode='browse', style='Markdown.Treeview')
    grid.grid(row=0, column=0, sticky='nsew')
    for axis, orient, row, col, sticky in [('x','horizontal',1,0,'ew'), ('y','vertical',0,1,'ns')]:
        bar = ttk.Scrollbar(frame, orient=orient, command=getattr(grid, axis+'view'))
        grid.configure(**{axis+'scrollcommand': bar.set})
        bar.grid(row=row, column=col, sticky=sticky)
    detail_box, detail = reader(4)
    detail_box.pack(fill='x')
    after_box, after = reader(3)

    def select(event=None):
        selection = grid.selection()
        if not selection: return
        number = int(selection[0])
        raw = tables[current]['lines'][number]
        detail(f'第 {number + 1} 行  ·  原文\n' + raw)

    def show_cell(event):
        item = grid.identify_row(event.y)
        column = grid.identify_column(event.x)
        if not item or not column: return
        index = offset + int(column[1:]) - 1
        table = tables[current]
        if not 0 <= index < len(table['header']): return
        raw = table['lines'][int(item)]
        if len(raw) > 65536: return
        row = cells(raw)
        if index < len(row):
            detail(f"{table['header'][index]} · 第 {int(item)+1} 行\n{row[index]}")

    def cancel():
        nonlocal pending
        stop.set()
        if pending is not None:
            outer.after_cancel(pending)
            pending = None

    def show(index):
        nonlocal pending, stop
        cancel()
        stop = threading.Event()
        lines = tables[current]['lines']
        count = max(1, (len(lines) + PAGE_ROWS - 1) // PAGE_ROWS)
        index = max(0, min(count - 1, index))
        outer._table_page, outer._table_page_count = index, count
        page_status(index, count, f'共 {len(lines)} 行 · 双击看单元格')
        grid.delete(*grid.get_children())
        first = index * PAGE_ROWS
        detail('正在读取…' if lines else '空表')

        def display(rows):
            for number, values in rows:
                grid.insert('', 'end', iid=str(number), values=values)
            if rows:
                grid.selection_set(str(first))
                grid.see(str(first))

        if not incremental:
            display(_page(lines, first, offset, stop.is_set))
            return
        result = queue.SimpleQueue()
        def prepare(column=offset, token=stop):
            result.put(_page(lines, first, column, token.is_set))
        def poll():
            nonlocal pending
            pending = None
            try: rows = result.get_nowait()
            except queue.Empty:
                pending = outer.after(10, poll)
                return
            display(rows)
        threading.Thread(target=prepare, name='markdown-page', daemon=True).start()
        pending = outer.after(5, poll)

    def change_columns(group):
        nonlocal offset
        header = tables[current]['header']
        groups = (len(header)+MAX_COLUMNS-1)//MAX_COLUMNS
        group = max(0, min(groups-1, group))
        offset = group * MAX_COLUMNS
        if wide:
            col_status(group, groups, f'第 {offset+1}–{min(offset+MAX_COLUMNS, len(header))} 列')
        headings = header[offset:offset+MAX_COLUMNS]
        grid.configure(columns=list(range(len(headings))))
        for col, name in enumerate(headings):
            grid.heading(col, text=name[:120], anchor='w')
            grid.column(col, minwidth=145, width=max(195, min(410, len(name)*16+36)), stretch=True)
        grid.xview_moveto(0)
        show(outer._table_page)

    def change_table(index):
        nonlocal current
        current = max(0, min(len(tables)-1, index))
        if len(tables) > 1: table_status(current, len(tables), '输入编号回车跳转')
        table = tables[current]
        for box, view, key in [(before_box, before, 'before'), (after_box, after, 'after')]:
            value = table.get(key, '').strip()
            if value:
                view(value)
                if key == 'before': box.pack(fill='x', before=frame)
                else: box.pack(fill='x')
            else: box.pack_forget()
        outer._table_page = 0
        change_columns(0)

    def resize(event):
        frame.configure(width=max(140, event.width - 36))

    binding = widget.bind('<Configure>', resize, add='+')
    def destroy(event):
        if event.widget is outer:
            cancel()
            widget.unbind('<Configure>', binding)
    outer.bind('<Destroy>', destroy)
    grid.bind('<<TreeviewSelect>>', select)
    grid.bind('<Double-Button-1>', show_cell)
    outer._show_table_page = show
    outer._show_table = change_table
    change_table(0)
    widget.window_create('end', window=outer)
    widget.insert('end', '\n')
    return outer
