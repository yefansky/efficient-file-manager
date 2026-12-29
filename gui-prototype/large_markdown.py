"""Bound the cost of table-heavy Markdown before markdown-it builds tokens."""
import re
import tkinter as tk
from tkinter import ttk

from markdown_it.rules_block.table import escapedSplit

MARKDOWN_BYTES = 32 * 1024 * 1024
PAGE_ROWS = 80
MAX_COLUMNS = 64
DIVIDER = re.compile(r':?-+:?')


def cells(line):
    parts = escapedSplit(line.strip())
    if parts and not parts[0]: parts.pop(0)
    if parts and not parts[-1]: parts.pop()
    return [cell.strip() for cell in parts]


def fast_tables(text, cancelled):
    """Keep raw lines, splitting cells only for the page on screen."""
    if cancelled(): return []
    if text.count('|') < 200: return None
    lines = text.splitlines()
    blocks = []
    start = i = 0
    fence = None
    def plain(begin, stop):
        raw = '\n'.join(lines[begin:stop]) + '\n'
        blocks.extend((raw[k:k+2048], ()) for k in range(0, len(raw), 2048))

    while i + 1 < len(lines):
        if i % 256 == 0 and cancelled(): return []
        line = lines[i].lstrip()
        if fence:
            if line.rstrip(fence[0] + ' \t') == '' and line.startswith(fence): fence = None
            i += 1
            continue
        if line.startswith(('~~~', '```')):
            fence = line[:len(line) - len(line.lstrip(line[0]))]
            i += 1
            continue
        divider = lines[i + 1]
        if '|' not in line or '|' not in divider or '-' not in divider or len(divider) > 8192:
            i += 1
            continue
        marks = cells(divider)
        if not marks or not all(DIVIDER.fullmatch(x) for x in marks) or len(cells(line)) != len(marks):
            i += 1
            continue
        end = i + 2
        while end < len(lines) and '|' in lines[end] and not lines[end].lstrip().startswith(('```', '~~~', '# ')):
            if end % 512 == 0 and cancelled(): return []
            end += 1
        if end > i + 2 and ((end - i) * len(marks) >= 600 or end - i >= 250):
            if i > start: plain(start, i)
            blocks.append({'kind': 'fast_table', 'header': cells(line), 'lines': lines[i+2:end]})
            start = end
        i = end
    if not blocks: return None
    if start < len(lines): plain(start, len(lines))
    return blocks


def insert_fast_table(widget, block, width):
    lines, header = block['lines'], block['header']
    outer = tk.Frame(widget, width=width, bg=widget.cget('background'))
    controls = ttk.Frame(outer)
    controls.pack(fill='x')
    count = max(1, (len(lines) + PAGE_ROWS - 1) // PAGE_ROWS)
    outer._table_page_count = count
    prev = ttk.Button(controls, text='上一页', width=7)
    nxt = ttk.Button(controls, text='下一页', width=7)
    page = ttk.Entry(controls, width=6)
    for control in (prev, page, nxt): control.pack(side='left')
    ttk.Label(controls, text=f' / {count} 页 · {len(lines)} 行').pack(side='left')
    hint = '前 64 列 · ' if len(header) > MAX_COLUMNS else ''
    ttk.Label(outer, text=hint + '快速预览 · 选行查看完整原文，输入页码后回车跳转').pack(anchor='w')
    frame = ttk.Frame(outer, width=width, height=310)
    frame.pack(fill='x')
    frame.grid_propagate(False)
    frame.columnconfigure(0, weight=1)
    frame.rowconfigure(0, weight=1)
    columns = list(range(min(MAX_COLUMNS, len(header))))
    grid = ttk.Treeview(frame, columns=columns, show='headings', selectmode='browse')
    for col in columns:
        grid.heading(col, text=header[col][:120], anchor='w')
        grid.column(col, width=max(145, (width - 24) // len(columns)), stretch=False)
    grid.grid(row=0, column=0, sticky='nsew')
    for axis, orient, row, col, sticky in [('x','horizontal',1,0,'ew'), ('y','vertical',0,1,'ns')]:
        bar = ttk.Scrollbar(frame, orient=orient, command=getattr(grid, axis+'view'))
        grid.configure(**{axis+'scrollcommand': bar.set})
        bar.grid(row=row, column=col, sticky=sticky)
    detail = tk.Text(outer, height=3, width=1, wrap='word', bg=widget.cget('background'), fg=widget.cget('foreground'))
    detail.pack(fill='x')
    detail.insert('1.0', ' | '.join(header))
    detail.configure(state='disabled')

    def select(event=None):
        selection = grid.selection()
        if not selection: return
        detail.configure(state='normal')
        detail.delete('1.0', 'end')
        detail.insert('1.0', lines[int(selection[0])])
        detail.configure(state='disabled')

    def show(index):
        index = max(0, min(count - 1, index))
        outer._table_page = index
        page.delete(0, 'end')
        page.insert(0, str(index + 1))
        prev.configure(state='normal' if index else 'disabled')
        nxt.configure(state='normal' if index + 1 < count else 'disabled')
        grid.delete(*grid.get_children())
        first = index * PAGE_ROWS
        for number in range(first, min(first + PAGE_ROWS, len(lines))):
            values = cells(lines[number][:16384])[:MAX_COLUMNS]
            grid.insert('', 'end', iid=str(number), values=[s[:256] for s in values])
        if lines:
            grid.selection_set(str(first))
            grid.see(str(first))
            select()

    def jump(event):
        try: target = int(page.get()) - 1
        except ValueError: target = outer._table_page
        show(target)
        return 'break'

    grid.bind('<<TreeviewSelect>>', select)
    page.bind('<Return>', jump)
    prev.configure(command=lambda: show(outer._table_page - 1))
    nxt.configure(command=lambda: show(outer._table_page + 1))
    outer._show_table_page = show
    show(0)
    widget.window_create('end', window=outer)
    widget.insert('end', '\n')
    return outer
