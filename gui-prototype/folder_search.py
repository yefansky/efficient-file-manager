"""Recursive name and content search for the current directory.

The walker stays on a worker thread, yields bounded batches, and honours
cancellation so the Tk window can keep painting. The GUI is a compact
Toplevel that locates hits back into the originating pane.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import os
import queue
import re
import stat
import threading
import time
import tkinter as tk
from tkinter import ttk

from workspace_icons import paint_control, scale_for
from workspace_ui import command as tool_button, hint

SEARCH_KEY = 'Alt+F7'
NAME_DEBOUNCE_MS = 180
UI_BATCH = 40
UI_POLL_MS = 32
MAX_HITS = 2000
MAX_NOTICES = 2000
MAX_SCAN_BYTES = 2 * 1024 * 1024
MAX_PREVIEW_BYTES = 512 * 1024
MAX_LINE_CHARS = 400
BINARY_SAMPLE = 8192
WORKER_YIELD_EVERY = 24


def _rgb(color):
    value = str(color).lstrip('#')
    if len(value) == 3:
        value = ''.join(ch * 2 for ch in value)
    try:
        return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return (0, 0, 0)


def _luma(color):
    red, green, blue = _rgb(color)
    return (0.2126 * red + 0.7152 * green + 0.0722 * blue) / 255


def contrast_ink(background, palette):
    light = '#ffffff'
    dark = palette.get('text', '#111111')
    if _luma(dark) > 0.45:
        dark = palette.get('page', '#10171f')
    if _luma(dark) > 0.45:
        dark = '#102018'
    return dark if _luma(background) >= 0.55 else light


@dataclass(frozen=True)
class SearchOptions:
    root: Path
    query: str
    mode: str = 'name'
    include_sub: bool = True
    name_filter: str = ''
    extension: str = ''
    days: int = 0
    case_sensitive: bool = False
    regex: bool = False


@dataclass(frozen=True)
class SearchHit:
    rel: str
    path: Path
    is_dir: bool
    line: int
    snippet: str
    kind: str
    encoding: str = ''


@dataclass
class SearchNotice:
    kind: str
    rel: str
    detail: str = ''


@dataclass
class SearchReport:
    hits: list = field(default_factory=list)
    notices: list = field(default_factory=list)
    notice_counts: dict = field(default_factory=dict)
    scanned: int = 0
    truncated: bool = False
    notices_truncated: bool = False
    cancelled: bool = False
    error: str = ''


def remember_notice(report, notice):
    counts = report.notice_counts
    counts[notice.kind] = counts.get(notice.kind, 0) + 1
    if len(report.notices) < MAX_NOTICES:
        report.notices.append(notice)
        return
    report.notices_truncated = True


def _identity(path):
    try:
        info = os.stat(path, follow_symlinks=False)
    except OSError:
        return ('path', os.path.normcase(os.path.abspath(path)))
    if info.st_ino:
        return (info.st_dev, info.st_ino)
    return ('path', os.path.normcase(os.path.abspath(path)))


def _is_reparse(entry):
    try:
        if entry.is_symlink():
            return True
    except OSError:
        return True
    try:
        info = entry.stat(follow_symlinks=False)
    except OSError:
        return True
    return bool(getattr(info, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400))


def _rel(root, path):
    try:
        value = os.path.relpath(path, root)
    except ValueError:
        value = str(path)
    return value.replace('\\', '/')


def compile_matcher(query, *, case_sensitive=False, regex=False):
    if not query:
        return None
    flags = 0 if case_sensitive else re.IGNORECASE
    if regex:
        return re.compile(query, flags)
    return re.compile(re.escape(query), flags)


def name_matches(name, matcher, name_filter, extension, *, case_sensitive=False, is_dir=False):
    if matcher is not None and matcher.search(name) is None:
        return False
    if name_filter:
        hay = name if case_sensitive else name.casefold()
        needle = name_filter if case_sensitive else name_filter.casefold()
        if needle not in hay:
            return False
    if extension and not is_dir:
        suffix = Path(name).suffix.lstrip('.').casefold()
        wanted = extension.lstrip('.').casefold()
        if suffix != wanted:
            return False
    elif extension and is_dir:
        return False
    return True


def _too_old(path, days):
    if not days:
        return False
    try:
        age = time.time() - os.stat(path, follow_symlinks=False).st_mtime
    except OSError:
        return False
    return age > days * 86400


def looks_binary(sample):
    if not sample:
        return False
    if sample.startswith((b'\xff\xfe', b'\xfe\xff')):
        return False
    if b'\x00' in sample:
        return True
    textish = sum(1 for byte in sample if byte in (9, 10, 13) or 32 <= byte <= 126 or byte >= 128)
    return textish / len(sample) < 0.75


def decode_text(data):
    if data.startswith(b'\xef\xbb\xbf'):
        return data.decode('utf-8-sig'), 'utf-8'
    for encoding in ('utf-8', 'gb18030'):
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError:
            continue
        if encoding == 'gb18030':
            controls = sum(1 for char in text if ord(char) < 32 and char not in '\t\n\r')
            if text and controls / len(text) > 0.05:
                return None
        return text, encoding
    return None


def _snippet(line, matcher):
    text = line.replace('\t', ' ').rstrip('\r\n')
    if len(text) <= MAX_LINE_CHARS:
        return text
    found = matcher.search(text) if matcher is not None else None
    if found is None:
        return text[:MAX_LINE_CHARS] + '…'
    start = max(0, found.start() - 80)
    piece = text[start:start + MAX_LINE_CHARS]
    if start:
        piece = '…' + piece
    if start + MAX_LINE_CHARS < len(text):
        piece += '…'
    return piece


def read_search_text(path, limit=MAX_SCAN_BYTES):
    size = os.path.getsize(path)
    truncated = size > limit
    with open(path, 'rb') as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        data = data[:limit]
        truncated = True
    if looks_binary(data[:BINARY_SAMPLE]):
        return None, '', size, truncated, 'binary'
    decoded = decode_text(data)
    if decoded is None:
        return None, '', size, truncated, 'binary'
    text, encoding = decoded
    return text, encoding, size, truncated, ''


def iter_folder(root, include_sub, cancelled):
    root = Path(root)
    stack = [root]
    seen = set()
    while stack:
        if cancelled():
            return
        current = stack.pop()
        ident = _identity(current)
        if ident in seen:
            yield SearchNotice('loop', _rel(root, current), '检测到目录循环，已跳过')
            continue
        seen.add(ident)
        try:
            with os.scandir(current) as listing:
                entries = list(listing)
        except PermissionError:
            yield SearchNotice('permission', _rel(root, current) or '.', '没有读取权限')
            continue
        except OSError as exc:
            yield SearchNotice('error', _rel(root, current) or '.', str(exc))
            continue
        children = []
        for entry in entries:
            if cancelled():
                return
            path = Path(entry.path)
            rel = _rel(root, path)
            try:
                reparse = _is_reparse(entry)
                is_dir = entry.is_dir(follow_symlinks=False)
            except PermissionError:
                yield SearchNotice('permission', rel, '没有读取权限')
                continue
            except OSError as exc:
                yield SearchNotice('error', rel, str(exc))
                continue
            if reparse:
                yield SearchNotice('loop', rel, '跳过链接或重解析点')
                try:
                    link_dir = entry.is_dir(follow_symlinks=True)
                except OSError:
                    link_dir = False
                yield ('entry', path, rel, link_dir, True)
                continue
            yield ('entry', path, rel, is_dir, False)
            if is_dir and include_sub:
                children.append(path)
        stack.extend(reversed(children))


def search_tree(options, cancelled=None, emit=None):
    cancelled = cancelled or (lambda: False)
    report = SearchReport()
    query = options.query.strip()
    if not query:
        return report
    try:
        matcher = compile_matcher(query, case_sensitive=options.case_sensitive, regex=options.regex)
        name_filter_matcher = None
        if options.regex and options.name_filter:
            name_filter_matcher = compile_matcher(options.name_filter, case_sensitive=options.case_sensitive, regex=True)
    except re.error as exc:
        report.error = f'正则表达式无效：{exc}'
        return report

    root = Path(options.root)
    batch = []

    def flush():
        if batch and emit is not None:
            emit(list(batch))
        batch.clear()

    def add_hit(hit):
        report.hits.append(hit)
        batch.append(hit)
        if len(batch) >= UI_BATCH:
            flush()
        return len(report.hits) >= MAX_HITS

    scanned = 0
    for item in iter_folder(root, options.include_sub, cancelled):
        if cancelled():
            report.cancelled = True
            flush()
            return report
        if isinstance(item, SearchNotice):
            remember_notice(report, item)
            continue
        _, path, rel, is_dir, is_link = item
        scanned += 1
        report.scanned = scanned
        if scanned % WORKER_YIELD_EVERY == 0:
            time.sleep(0)
        if _too_old(path, options.days):
            continue
        name = path.name
        if options.mode == 'name':
            matched = name_matches(name, matcher, '' if name_filter_matcher else options.name_filter,
                                   options.extension, case_sensitive=options.case_sensitive, is_dir=is_dir)
            if matched and name_filter_matcher is not None and name_filter_matcher.search(name) is None:
                matched = False
            if matched and add_hit(SearchHit(rel, path, is_dir, 0, name, 'name')):
                report.truncated = True
                break
            continue
        if is_dir:
            continue
        if not name_matches(name, None, '' if name_filter_matcher else options.name_filter,
                            options.extension, case_sensitive=options.case_sensitive, is_dir=False):
            continue
        if name_filter_matcher is not None and name_filter_matcher.search(name) is None:
            continue
        if is_link:
            remember_notice(report, SearchNotice('loop', rel, '跳过链接内容'))
            continue
        try:
            text, encoding, size, truncated, reason = read_search_text(path)
        except PermissionError:
            remember_notice(report, SearchNotice('permission', rel, '没有读取权限'))
            continue
        except OSError as exc:
            remember_notice(report, SearchNotice('error', rel, str(exc)))
            continue
        if reason == 'binary':
            remember_notice(report, SearchNotice('binary', rel, '跳过二进制文件'))
            continue
        if truncated:
            remember_notice(report, SearchNotice('large', rel, f'大文件仅搜索前 {MAX_SCAN_BYTES // (1024 * 1024)} MiB'))
        for index, line in enumerate(text.splitlines(), 1):
            if cancelled():
                report.cancelled = True
                flush()
                return report
            if matcher.search(line) is None:
                continue
            if add_hit(SearchHit(rel, path, False, index, _snippet(line, matcher), 'content', encoding)):
                report.truncated = True
                flush()
                return report
    if cancelled():
        report.cancelled = True
    flush()
    return report


class FolderSearch:
    def __init__(self, app):
        self.app = app
        self.window = None
        self.pane = None
        self.search_root = None
        self.hits = []
        self.notices = []
        self.notice_counts = {}
        self.notices_truncated = False
        self.generation = 0
        self.running = False
        self.located = False
        self._cancel = threading.Event()
        self._queue = queue.Queue()
        self._poll_job = None
        self._debounce_job = None
        self._preview_generation = 0
        self._buttons = []
        self._button_meta = []
        self.return_bar = None
        self.return_label = None
        self.return_entry = None
        self._install_buttons()
        self._bind_shortcut()

    def _install_buttons(self):
        occupied = SEARCH_KEY in self.app.shortcuts.values()
        caption = '搜索' if occupied else f'搜索 ({SEARCH_KEY})'
        for pane in (self.app.left, self.app.right):
            pane.path_entry.pack_forget()
            button = tk.Button(pane.path_row, text=caption, relief='flat', takefocus=True,
                               command=lambda p=pane: self.open_for(p))
            tool_button(button, 'search', True)
            button._hint = ('快捷键已被占用，请点击搜索' if occupied
                            else f'在当前目录搜索名称和内容 ({SEARCH_KEY})')
            button.pack(side='right', padx=(4, 0))
            pane.path_entry.pack(in_=pane.path_row, side='left', fill='x', expand=True, padx=(0, 4), ipady=6)
            pane.folder_search_button = button
            self._buttons.append(button)
            self._button_meta.append((button, caption, button._hint, lambda p=pane: self.open_for(p)))
        self.restyle()

    def _bind_shortcut(self):
        if SEARCH_KEY in self.app.shortcuts.values():
            self.app.status.set(f'{SEARCH_KEY} 已被占用，请点击路径旁的搜索按钮')
            return
        self.app.root.bind('<Alt-F7>', self.open_active)
        self.app.root.bind('<Alt-KeyPress-F7>', self.open_active)

    def restyle(self):
        palette = self.app.palette
        for button in self._buttons:
            if not button.winfo_exists():
                continue
            button.configure(bg=palette['control'], fg=palette['muted'], bd=0, highlightthickness=0,
                             cursor='hand2', activebackground=palette['hover'],
                             activeforeground=palette['text'])
            paint_control(button, 'search', palette['muted'], '搜索', scale=min(1.5, scale_for(button)))
        if self.window is not None and self.window.winfo_exists():
            self._paint_window()
        self._paint_return_bar()

    def open_active(self, event=None):
        if self.app.reading.winfo_manager() == 'pack':
            self.app.show_panels()
        if self.located and self.pane is self.app.active and self._window_alive():
            return self.return_to_search()
        return self.open_for(self.app.active)

    def open_for(self, pane):
        pane.activate()
        root = pane.current_path
        if root is None:
            self.app.status.set('当前目录尚未就绪，稍后再搜索')
            return 'break'
        if self._window_alive():
            if pane is self.pane:
                if self.located:
                    return self.return_to_search()
                self.window.deiconify()
                self.window.lift()
                self.query_entry.focus_set()
                self.query_entry.select_range(0, 'end')
                return 'break'
            self._retarget(pane, root)
            self.window.deiconify()
            self.window.lift()
            self.query_entry.focus_set()
            self.query_entry.select_range(0, 'end')
            return 'break'
        self._begin_session(pane, root)
        self._build_window()
        return 'break'

    def _window_alive(self):
        return self.window is not None and self.window.winfo_exists()

    def _begin_session(self, pane, root):
        self._hide_return_entry()
        self.pane = pane
        self.search_root = Path(root)
        self.located = False

    def _retarget(self, pane, root):
        self._stop_worker()
        self.generation += 1
        self._drain_queue()
        self._begin_session(pane, root)
        self.hits = []
        self.notices = []
        self.notice_counts = {}
        self.notices_truncated = False
        if self._window_alive():
            self.results.delete(0, 'end')
            self._clear_preview()
            self.count_label.configure(text='')
            self._sync_root_label()
            if self.query.get().strip() and self.mode.get() == 'name':
                self._schedule_name_search()
            elif self.query.get().strip():
                self.status.configure(text='已切换到当前栏目录，内容搜索请按 Enter。')
            else:
                self.status.configure(text='输入查询开始搜索')

    def close(self):
        self.close_window()

    def _cancel_jobs(self):
        if self._poll_job is not None:
            try:
                self.app.root.after_cancel(self._poll_job)
            except tk.TclError:
                pass
            self._poll_job = None
        if self._debounce_job is not None:
            try:
                self.app.root.after_cancel(self._debounce_job)
            except tk.TclError:
                pass
            self._debounce_job = None

    def _drain_queue(self):
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                return

    def _reset_results(self):
        self.hits = []
        self.notices = []
        self.notice_counts = {}
        self.notices_truncated = False
        self.located = False
        self.search_root = None

    def _build_window(self):
        self.generation += 1
        self._drain_queue()
        win = self.window = tk.Toplevel(self.app.root)
        win.title('文件夹内搜索')
        win.geometry('920x620')
        win.minsize(720, 460)
        win.transient(self.app.root)
        win.protocol('WM_DELETE_WINDOW', self._on_escape)
        self.mode = tk.StringVar(value='name')
        self.include_sub = tk.BooleanVar(value=True)
        self.case_sensitive = tk.BooleanVar(value=False)
        self.regex = tk.BooleanVar(value=False)
        self.query = tk.StringVar()
        self.name_filter = tk.StringVar()
        self.extension = tk.StringVar()
        self.days = tk.StringVar(value='')
        self.advanced_open = False
        self.hits = []
        self.notices = []
        self.notice_counts = {}
        self.notices_truncated = False
        self.located = False
        self._sash_placed = False

        self.addr = tk.Frame(win)
        self.addr.pack(fill='x', padx=10, pady=(8, 4))
        self.root_label = tk.Label(self.addr, anchor='w', font=('Microsoft YaHei UI', 9))
        self.root_label.pack(side='left', fill='x', expand=True)
        self.sub_check = tk.Checkbutton(self.addr, text='含子目录', variable=self.include_sub,
                                       command=self._on_option, font=('Microsoft YaHei UI', 9))
        self.sub_check.pack(side='right')

        querybar = self.querybar = tk.Frame(win)
        querybar.pack(fill='x', padx=12, pady=(2, 6))
        mode = self.mode_bar = tk.Frame(querybar, highlightthickness=1, bd=0)
        mode.pack(side='left')
        self.mode_name = tk.Button(mode, text='名称', relief='flat', command=lambda: self._set_mode('name'),
                                   font=('Microsoft YaHei UI', 9), padx=12, pady=5)
        self.mode_content = tk.Button(mode, text='内容', relief='flat', command=lambda: self._set_mode('content'),
                                      font=('Microsoft YaHei UI', 9), padx=12, pady=5)
        self.mode_name.pack(side='left')
        self.mode_content.pack(side='left')
        self.query_shell = tk.Frame(querybar, highlightthickness=2, bd=0)
        self.query_shell.pack(side='left', fill='x', expand=True, padx=(8, 6))
        self.query_entry = tk.Entry(self.query_shell, textvariable=self.query, font=('Microsoft YaHei UI', 12),
                                    relief='flat', insertontime=600, highlightthickness=0, bd=0)
        self.query_entry.pack(fill='x', expand=True, padx=8, ipady=6, pady=1)
        self.search_button = tk.Button(querybar, text='搜索', relief='flat', command=self.start_search,
                                       font=('Microsoft YaHei UI', 9, 'bold'), padx=14, pady=5)
        self.search_button.pack(side='left')
        self.count_label = tk.Label(querybar, text='', font=('Microsoft YaHei UI', 9), width=8, anchor='e')
        self.count_label.pack(side='right', padx=(8, 0))

        self.adv_toggle = tk.Button(win, text='▸ 高级筛选', relief='flat', anchor='w',
                                    command=self._toggle_advanced, font=('Microsoft YaHei UI', 9))
        self.adv_toggle.pack(fill='x', padx=10)
        self.adv = tk.Frame(win)
        self._build_advanced()

        body = self.body = tk.PanedWindow(win, orient='horizontal', sashwidth=6, bd=0, sashrelief='flat')
        body.pack(fill='both', expand=True, padx=12, pady=6)
        left = self.result_pane = tk.Frame(body)
        right = self.preview_pane = tk.Frame(body)
        body.add(left, minsize=300)
        body.add(right, minsize=260)
        self.result_head = tk.Label(left, text='搜索结果', anchor='w', font=('Microsoft YaHei UI', 9, 'bold'))
        self.result_head.pack(fill='x', pady=(0, 4))
        list_row = self.list_row = tk.Frame(left, highlightthickness=1, bd=0)
        list_row.pack(fill='both', expand=True)
        self.results = tk.Listbox(list_row, activestyle='none', exportselection=False, relief='flat',
                                  font=('Microsoft YaHei UI', 10), highlightthickness=0, bd=0)
        scroll = ttk.Scrollbar(list_row, orient='vertical', command=self.results.yview, style='File.Vertical.TScrollbar')
        self.results.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        self.results.pack(fill='both', expand=True, padx=4, pady=4)
        self.preview_head = tk.Label(right, text='预览', anchor='w', font=('Microsoft YaHei UI', 9, 'bold'))
        self.preview_head.pack(fill='x', pady=(0, 4))
        preview_row = self.preview_row = tk.Frame(right, highlightthickness=1, bd=0)
        preview_row.pack(fill='both', expand=True)
        self.preview = tk.Text(preview_row, wrap='none', relief='flat', state='disabled',
                               font=('Consolas', 10), highlightthickness=0, padx=8, pady=6, bd=0)
        preview_y = ttk.Scrollbar(preview_row, orient='vertical', command=self.preview.yview, style='File.Vertical.TScrollbar')
        self.preview.configure(yscrollcommand=preview_y.set)
        preview_y.pack(side='right', fill='y')
        self.preview.pack(fill='both', expand=True)

        foot = self.foot = tk.Frame(win)
        foot.pack(fill='x', padx=12, pady=(0, 10))
        hint_col = self.hint_col = tk.Frame(foot)
        hint_col.pack(side='left', fill='x', expand=True)
        self.status = tk.Label(hint_col, text='名称即时搜索；内容请按 Enter。Esc 关闭。', anchor='w',
                               font=('Microsoft YaHei UI', 9))
        self.status.pack(fill='x')
        self.key_hint = tk.Label(hint_col, text='↑↓ 选择    Enter 定位    Esc 关闭', anchor='w',
                                 font=('Microsoft YaHei UI', 8))
        self.key_hint.pack(fill='x')
        self.back_button = tk.Button(foot, text='返回搜索', relief='flat', command=self.return_to_search,
                                     font=('Microsoft YaHei UI', 9), padx=10, pady=4)
        self.locate_button = tk.Button(foot, text='定位', relief='flat', command=self.locate_current,
                                       font=('Microsoft YaHei UI', 9, 'bold'), padx=14, pady=4)
        self.cancel_button = tk.Button(foot, text='取消', relief='flat', command=self.cancel_search,
                                       font=('Microsoft YaHei UI', 9), padx=10, pady=4)
        self.close_button = tk.Button(foot, text='关闭', relief='flat', command=self.close_window,
                                      font=('Microsoft YaHei UI', 9), padx=10, pady=4)
        for button in (self.close_button, self.cancel_button, self.locate_button, self.back_button):
            button.pack(side='right', padx=(6, 0))
        self.back_button.configure(state='disabled')
        self.back_button.pack_forget()

        self.query.trace_add('write', self._on_query)
        self.query_entry.bind('<Return>', self._on_return)
        self.query_entry.bind('<Down>', lambda e: self._move_selection(1))
        self.query_entry.bind('<Up>', lambda e: self._move_selection(-1))
        self.results.bind('<<ListboxSelect>>', self._on_select)
        self.results.bind('<Double-Button-1>', lambda e: self.locate_current())
        self.results.bind('<Return>', lambda e: self.locate_current())
        self.results.bind('<Up>', lambda e: self._move_selection(-1))
        self.results.bind('<Down>', lambda e: self._move_selection(1))
        win.bind('<Escape>', self._on_escape)
        win.bind('<Alt-F7>', self.open_active)
        win.bind('<Map>', lambda e: self._place_result_sash(), add='+')
        self._sync_root_label()
        self._paint_window()
        self._set_mode('name')
        self.query_entry.focus_set()
        win.after_idle(self._place_result_sash)
        self._poll_job = self.app.root.after(UI_POLL_MS, self._drain)

    def _build_advanced(self):
        row = tk.Frame(self.adv)
        row.pack(fill='x', pady=(4, 2))
        tk.Label(row, text='文件名包含', font=('Microsoft YaHei UI', 9)).pack(side='left')
        name = tk.Entry(row, textvariable=self.name_filter, font=('Microsoft YaHei UI', 9), relief='flat',
                        width=16, highlightthickness=1, bd=0)
        name.pack(side='left', padx=(4, 10), ipady=3)
        tk.Label(row, text='扩展名', font=('Microsoft YaHei UI', 9)).pack(side='left')
        ext = tk.Entry(row, textvariable=self.extension, font=('Microsoft YaHei UI', 9), relief='flat',
                       width=8, highlightthickness=1, bd=0)
        ext.pack(side='left', padx=(4, 10), ipady=3)
        tk.Label(row, text='修改时间', font=('Microsoft YaHei UI', 9)).pack(side='left')
        days = ttk.Combobox(row, textvariable=self.days, state='readonly', width=10, style='File.TCombobox',
                            values=('', '7', '30'))
        days.pack(side='left', padx=(4, 10))
        days.bind('<<ComboboxSelected>>', lambda e: self._on_option())
        tk.Checkbutton(row, text='区分大小写', variable=self.case_sensitive, command=self._on_option,
                       font=('Microsoft YaHei UI', 9)).pack(side='left', padx=(0, 8))
        tk.Checkbutton(row, text='正则', variable=self.regex, command=self._on_option,
                       font=('Microsoft YaHei UI', 9)).pack(side='left')
        name.bind('<Return>', self._on_return)
        ext.bind('<Return>', self._on_return)
        self.name_filter.trace_add('write', lambda *_: self._on_filter_typed())
        self.extension.trace_add('write', lambda *_: self._on_filter_typed())
        self._adv_fields = (name, ext, days)

    def _paint_window(self):
        p = self.app.palette
        win = self.window
        win.configure(bg=p['surface'])
        for frame in (self.addr, self.querybar, self.adv, self.foot, self.hint_col,
                      self.result_pane, self.preview_pane, self.mode_bar):
            frame.configure(bg=p['surface'])
        self.body.configure(bg=p['border'])
        for shell in (self.query_shell, self.list_row, self.preview_row, self.mode_bar):
            shell.configure(bg=p['field'] if shell is self.query_shell else p['surface'],
                            highlightbackground=p['accent'] if shell is self.query_shell else p['border'],
                            highlightcolor=p['accent'] if shell is self.query_shell else p['border'])
        self.list_row.configure(bg=p['field'])
        self.preview_row.configure(bg=p['field'])
        for child in self.adv.winfo_children():
            child.configure(bg=p['surface'])
            for item in child.winfo_children():
                try:
                    if type(item) is tk.Entry:
                        item.configure(bg=p['field'], fg=p['text'], insertbackground=p['text'],
                                       highlightthickness=1, highlightbackground=p['border'],
                                       highlightcolor=p['accent'])
                    else:
                        item.configure(bg=p['surface'], fg=p['text'], activebackground=p['surface'],
                                       selectcolor=p['field'], highlightthickness=0)
                except tk.TclError:
                    pass
        self.root_label.configure(bg=p['surface'], fg=p['text'])
        self.sub_check.configure(bg=p['surface'], fg=p['text'], activebackground=p['surface'],
                                 selectcolor=p['field'], highlightthickness=0)
        self.count_label.configure(bg=p['surface'], fg=p['muted'])
        self.adv_toggle.configure(bg=p['surface'], fg=p['accent'], activebackground=p['surface'],
                                  activeforeground=p['text'], bd=0, highlightthickness=0)
        self.result_head.configure(bg=p['surface'], fg=p['text'])
        self.preview_head.configure(bg=p['surface'], fg=p['text'])
        self.status.configure(bg=p['surface'], fg=p['muted'])
        self.key_hint.configure(bg=p['surface'], fg=p['muted'])
        self.query_entry.configure(bg=p['field'], fg=p['text'], insertbackground=p['text'])
        self.results.configure(bg=p['field'], fg=p['text'], selectbackground=p['selected'],
                               selectforeground=p['on_selected'])
        self.preview.configure(bg=p['field'], fg=p['text'], insertbackground=p['text'])
        hit_bg = p['accent']
        self.preview.tag_configure('hit', background=hit_bg, foreground=contrast_ink(hit_bg, p))
        self.preview.tag_configure('line', background=p['primary'])
        self.preview.tag_configure('ln', foreground=p['muted'])
        self.preview.tag_raise('hit')
        for button in (self.mode_name, self.mode_content, self.back_button, self.cancel_button, self.close_button):
            button.configure(bg=p['control'], fg=p['text'], activebackground=p['hover'],
                             activeforeground=p['text'], bd=0, highlightthickness=1,
                             highlightbackground=p['border'], highlightcolor=p['accent'], cursor='hand2')
        for button in (self.search_button, self.locate_button):
            ink = contrast_ink(p['accent'], p)
            button.configure(bg=p['accent'], fg=ink, activebackground=p['hover'],
                             activeforeground=p['text'], bd=0, highlightthickness=1,
                             highlightbackground=p['accent'], highlightcolor=p['accent'], cursor='hand2')
        self._paint_mode()
        for field in getattr(self, '_adv_fields', ()):
            if type(field) is tk.Entry:
                field.configure(bg=p['field'], fg=p['text'], insertbackground=p['text'],
                                highlightthickness=1, highlightbackground=p['border'],
                                highlightcolor=p['accent'])

    def _paint_mode(self):
        p = self.app.palette
        name_on = self.mode.get() == 'name'
        on_ink = contrast_ink(p['accent'], p)
        self.mode_name.configure(bg=p['accent'] if name_on else p['control'],
                                 fg=on_ink if name_on else p['muted'])
        self.mode_content.configure(bg=p['accent'] if not name_on else p['control'],
                                    fg=on_ink if not name_on else p['muted'])

    def _place_result_sash(self):
        if getattr(self, '_sash_placed', False):
            return
        body = getattr(self, 'body', None)
        if body is None:
            return
        try:
            if not body.winfo_exists():
                return
            body.update_idletasks()
            width = body.winfo_width()
        except tk.TclError:
            return
        if width < 80:
            if self.window is not None:
                try:
                    self.window.after(40, self._place_result_sash)
                except tk.TclError:
                    pass
            return
        left = max(300, min(width - 260, int(width * 0.45)))
        try:
            body.sash_place(0, left, 1)
            self._sash_placed = True
        except tk.TclError:
            pass

    def _sync_root_label(self):
        root = self.search_root
        side = self.pane.side if self.pane is not None else ''
        self.root_label.configure(text=f'{side}栏  {root}' if root else '当前目录不可用')

    def _toggle_advanced(self):
        self.advanced_open = not self.advanced_open
        if self.advanced_open:
            self.adv.pack(fill='x', padx=10, after=self.adv_toggle)
            self.adv_toggle.configure(text='▾ 高级筛选')
        else:
            self.adv.pack_forget()
            self.adv_toggle.configure(text='▸ 高级筛选')

    def _set_mode(self, mode):
        self.mode.set(mode)
        self._paint_mode()
        if mode == 'name':
            self.status.configure(text='名称即时搜索。内容模式请按 Enter。')
            self._schedule_name_search()
        else:
            self.status.configure(text='内容搜索请按 Enter。可展开高级筛选组合文件名条件。')

    def _on_query(self, *_):
        if self.mode.get() == 'name':
            self._schedule_name_search()

    def _on_filter_typed(self):
        if self.mode.get() == 'name':
            self._schedule_name_search()

    def _on_option(self):
        if self.mode.get() == 'name':
            self._schedule_name_search()
        elif self.query.get().strip() and self.hits:
            self.start_search()

    def _on_return(self, event=None):
        if self.mode.get() == 'content':
            self.start_search()
        elif self.hits:
            self.locate_current()
        else:
            self.start_search()
        return 'break'

    def _schedule_name_search(self):
        if self._debounce_job is not None:
            self.app.root.after_cancel(self._debounce_job)
        self._debounce_job = self.app.root.after(NAME_DEBOUNCE_MS, self._run_debounced)

    def _run_debounced(self):
        self._debounce_job = None
        if self.mode.get() == 'name':
            self.start_search()

    def _options(self):
        days = self.days.get().strip()
        return SearchOptions(
            root=Path(self.search_root),
            query=self.query.get(),
            mode=self.mode.get(),
            include_sub=self.include_sub.get(),
            name_filter=self.name_filter.get().strip(),
            extension=self.extension.get().strip(),
            days=int(days) if days.isdigit() else 0,
            case_sensitive=self.case_sensitive.get(),
            regex=self.regex.get(),
        )

    def start_search(self):
        if self.window is None or self.pane is None or self.search_root is None:
            return
        query = self.query.get().strip()
        self._stop_worker()
        self.generation += 1
        generation = self.generation
        self.hits = []
        self.notices = []
        self.notice_counts = {}
        self.notices_truncated = False
        self.results.delete(0, 'end')
        self._clear_preview()
        self.count_label.configure(text='')
        if not query:
            self.running = False
            self.status.configure(text='输入查询开始搜索')
            return
        options = self._options()
        self.running = True
        self.status.configure(text='正在搜索…')
        cancel = self._cancel = threading.Event()

        def work():
            def emit(batch):
                if not cancel.is_set():
                    self._queue.put(('hits', generation, batch))

            report = search_tree(options, cancelled=cancel.is_set, emit=emit)
            self._queue.put(('done', generation, report))

        threading.Thread(target=work, daemon=True, name='folder-search').start()

    def cancel_search(self):
        if not self.running:
            return 'break'
        self._cancel.set()
        self.status.configure(text='正在取消…')
        return 'break'

    def _stop_worker(self):
        self._cancel.set()
        self.running = False

    def _drain(self):
        self._poll_job = None
        if self.window is None or not self.window.winfo_exists():
            return
        inserted = 0
        try:
            while inserted < UI_BATCH * 2:
                kind, generation, payload = self._queue.get_nowait()
                if kind == 'preview':
                    self._drain_preview(payload, generation)
                    continue
                if generation != self.generation:
                    continue
                if kind == 'hits':
                    self._append_hits(payload)
                    inserted += len(payload)
                elif kind == 'done':
                    self._finish(payload)
        except queue.Empty:
            pass
        delay = 8 if self.running else UI_POLL_MS
        self._poll_job = self.app.root.after(delay, self._drain)

    def _append_hits(self, batch):
        start = len(self.hits)
        for hit in batch:
            if len(self.hits) >= MAX_HITS:
                break
            self.hits.append(hit)
            self.results.insert('end', self._row_text(hit))
        if start == 0 and self.hits:
            self.results.selection_set(0)
            self.results.activate(0)
            self._preview_hit(self.hits[0])
        self.count_label.configure(text=f'{len(self.hits)} 处')

    def _row_text(self, hit):
        if hit.kind == 'content':
            return f'  {hit.rel}    第 {hit.line} 行    {hit.snippet}'
        return f'  {hit.rel}    名称    {hit.snippet}'

    def _finish(self, report):
        self.running = False
        self.notices = report.notices
        self.notice_counts = dict(report.notice_counts)
        self.notices_truncated = report.notices_truncated
        if report.error:
            self.status.configure(text=report.error)
            return
        parts = [f'{"已取消，" if report.cancelled else ""}{len(self.hits)} 处']
        files = len({hit.rel for hit in self.hits})
        if self.hits:
            parts.append(f'{files} 个文件')
        notes = self._notice_summary(report)
        if notes:
            parts.append(notes)
        if report.truncated:
            parts.append(f'结果已截断，仅显示前 {MAX_HITS} 处')
        if report.notices_truncated:
            parts.append(f'跳过原因仅保留前 {MAX_NOTICES} 条')
        if not self.hits and not report.cancelled:
            extra = [item for item in (notes, f'跳过原因仅保留前 {MAX_NOTICES} 条' if report.notices_truncated else '') if item]
            parts = ['没有命中'] + extra
        self.status.configure(text=' · '.join(parts))
        self.count_label.configure(text=f'{len(self.hits)} 处' if self.hits else '0 处')
        if self.hits and not self.results.curselection():
            self.results.selection_set(0)
            self._preview_hit(self.hits[0])

    def _notice_summary(self, report):
        counts = report.notice_counts or {}
        if not counts:
            for item in report.notices:
                counts[item.kind] = counts.get(item.kind, 0) + 1
        labels = []
        if counts.get('permission'):
            labels.append(f'{counts["permission"]} 处无权限')
        if counts.get('large'):
            labels.append(f'{counts["large"]} 个大文件仅搜索前缀')
        if counts.get('binary'):
            labels.append(f'跳过 {counts["binary"]} 个二进制')
        if counts.get('loop'):
            labels.append(f'跳过 {counts["loop"]} 处循环或链接')
        if counts.get('error'):
            labels.append(f'{counts["error"]} 处读取失败')
        return '，'.join(labels)

    def _on_select(self, event=None):
        hit = self.current_hit()
        if hit is not None:
            self._preview_hit(hit)

    def current_hit(self):
        rows = self.results.curselection()
        if not rows:
            return None
        index = rows[0]
        if 0 <= index < len(self.hits):
            return self.hits[index]
        return None

    def _move_selection(self, delta):
        if not self.hits:
            return 'break'
        rows = self.results.curselection()
        index = rows[0] if rows else 0
        index = max(0, min(len(self.hits) - 1, index + delta))
        self.results.selection_clear(0, 'end')
        self.results.selection_set(index)
        self.results.activate(index)
        self.results.see(index)
        self._preview_hit(self.hits[index])
        return 'break'

    def _clear_preview(self):
        self.preview.config(state='normal')
        self.preview.delete('1.0', 'end')
        self.preview.config(state='disabled')
        self.preview_head.configure(text='预览')

    def _preview_hit(self, hit):
        self._preview_generation += 1
        generation = self._preview_generation
        self.preview_head.configure(text=hit.rel if hit.kind == 'name' else f'{hit.rel}  ·  第 {hit.line} 行')
        if hit.is_dir:
            self._show_preview_text(f'{hit.rel}\n文件夹', 0, None)
            return
        query = self.query.get().strip()
        case_sensitive = self.case_sensitive.get()
        regex = self.regex.get()

        def work():
            try:
                text, encoding, size, truncated, reason = read_search_text(hit.path, MAX_PREVIEW_BYTES)
            except OSError as exc:
                text, encoding, truncated, reason = f'无法预览：{exc}', '', False, 'error'
            self._queue.put(('preview', generation, (hit, text, encoding, truncated, reason, query, case_sensitive, regex)))

        threading.Thread(target=work, daemon=True, name='folder-search-preview').start()

    def _drain_preview(self, payload, generation):
        if generation != self._preview_generation or self.window is None:
            return
        hit, text, encoding, truncated, reason, query, case_sensitive, regex = payload
        if reason == 'binary' or text is None:
            self._show_preview_text('二进制文件，已跳过内容预览', 0, None)
            return
        if reason == 'error':
            self._show_preview_text(text, 0, None)
            return
        matcher = None
        try:
            matcher = compile_matcher(query, case_sensitive=case_sensitive, regex=regex)
        except re.error:
            matcher = None
        self._show_preview_text(text, hit.line, matcher, truncated)

    def _show_preview_text(self, text, focus_line, matcher, truncated=False):
        self.preview.config(state='normal')
        self.preview.delete('1.0', 'end')
        lines = text.splitlines() or ['']
        limit = min(len(lines), 4000)
        for index, line in enumerate(lines[:limit], 1):
            prefix = f'{index:4d}  '
            self.preview.insert('end', prefix, 'ln')
            start = self.preview.index('end-1c')
            self.preview.insert('end', line + '\n')
            if matcher is not None:
                for found in matcher.finditer(line):
                    a = f'{start}+{found.start()}c'
                    b = f'{start}+{found.end()}c'
                    self.preview.tag_add('hit', a, b)
            if focus_line == index:
                self.preview.tag_add('line', f'{index}.0', f'{index}.end')
        if truncated or len(lines) > limit:
            self.preview.insert('end', '\n预览已截断\n', 'ln')
        self.preview.config(state='disabled')
        if focus_line:
            self.preview.see(f'{focus_line}.0')

    def locate_current(self):
        hit = self.current_hit()
        if hit is None or self.pane is None:
            return 'break'
        pane = self.pane
        folder = hit.path.parent
        self.located = True
        self.back_button.configure(state='normal')
        self.app.set_active(pane)
        pane.query.set('')
        if pane.filter_active:
            pane.toggle_filter()
        pane.navigate(folder)
        if self._window_alive():
            self.window.withdraw()
        self._show_return_entry(hit)
        self.app.root.lift()
        self._select_when_ready(hit, pane.nav_generation)
        self.status.configure(text=f'已定位到 {hit.rel}。可返回搜索继续查看。')
        self.app.status.set(f'已定位：{hit.path}。点击「返回搜索」或按 {SEARCH_KEY} 回到原结果')
        return 'break'

    def _select_when_ready(self, hit, generation, attempt=0):
        pane = self.pane
        if pane is None or self.app.closed:
            return
        if pane.nav_generation != generation and pane.nav_pending:
            generation = pane.nav_generation
        if pane.nav_pending or pane.current_path is None:
            if attempt < 200:
                self.app.root.after(30, lambda: self._select_when_ready(hit, generation, attempt + 1))
            return
        target = pane.path_key(hit.path)
        for index, entry_index in enumerate(pane.visible_indices):
            entry = pane.entries[entry_index]
            if pane.path_key(entry.path) == target:
                row = index + 1
                pane.list.selection_clear(0, 'end')
                pane.list.selection_set(row)
                pane.list.activate(row)
                pane.list.see(row)
                pane.selection_changed()
                pane.list.focus_set()
                self.app.status.set(f'已定位：{hit.path}。点击「返回搜索」或按 {SEARCH_KEY} 回到原结果')
                return
        if attempt < 40:
            self.app.root.after(30, lambda: self._select_when_ready(hit, generation, attempt + 1))

    def return_to_search(self):
        if not self._window_alive():
            return 'break'
        self.located = False
        self._hide_return_entry()
        self.window.deiconify()
        try:
            self.window.state('normal')
        except tk.TclError:
            pass
        self.window.lift()
        self._sync_root_label()
        self.results.focus_set()
        self.back_button.configure(state='disabled')
        return 'break'

    def _ensure_return_bar(self, pane):
        alive = False
        if self.return_bar is not None:
            try:
                alive = bool(self.return_bar.winfo_exists())
            except tk.TclError:
                alive = False
        if alive and self.return_bar.master is pane:
            return
        if alive:
            try:
                self.return_bar.destroy()
            except tk.TclError:
                pass
        bar = self.return_bar = tk.Frame(pane)
        self.return_label = tk.Label(bar, anchor='w', font=('Microsoft YaHei UI', 9, 'bold'))
        self.return_label.pack(side='left', fill='x', expand=True, padx=(8, 6), pady=4)
        self.return_entry = tk.Button(bar, text=f'返回搜索 ({SEARCH_KEY})', relief='flat',
                                      command=self.return_to_search, font=('Microsoft YaHei UI', 9, 'bold'),
                                      padx=10, pady=3, cursor='hand2')
        self.return_entry.pack(side='right', padx=8, pady=4)

    def _show_return_entry(self, hit):
        pane = self.pane
        if pane is None:
            return
        for button, caption, hint_text, command in self._button_meta:
            if button is pane.folder_search_button:
                button.configure(text='返回搜索', command=self.return_to_search)
                button._hint = f'回到原搜索结果 ({SEARCH_KEY})'
        self._ensure_return_bar(pane)
        self.return_label.configure(text=f'已定位 {hit.rel}。原搜索目录仍为 {self.search_root}')
        self._paint_return_bar()
        self.return_bar.pack(fill='x', padx=12, pady=(0, 4), after=pane.path_row)

    def _hide_return_entry(self):
        if self.return_bar is not None:
            try:
                self.return_bar.pack_forget()
            except tk.TclError:
                pass
        for button, caption, hint_text, command in self._button_meta:
            try:
                if button.winfo_exists():
                    button.configure(text=caption, command=command)
                    button._hint = hint_text
            except tk.TclError:
                pass

    def _paint_return_bar(self):
        if self.return_bar is None:
            return
        try:
            if not self.return_bar.winfo_exists():
                return
        except tk.TclError:
            return
        palette = self.app.palette
        self.return_bar.configure(bg=palette['accent'])
        if self.return_label is not None:
            self.return_label.configure(bg=palette['accent'], fg=palette['on_selected'])
        if self.return_entry is not None:
            self.return_entry.configure(bg=palette['selected'], fg=palette['on_selected'],
                                        activebackground=palette['hover'], activeforeground=palette['text'],
                                        bd=0, highlightthickness=0)

    def _on_escape(self, event=None):
        if self.located:
            self.return_to_search()
            return 'break'
        if self.running:
            self.cancel_search()
            return 'break'
        self.close_window()
        return 'break'

    def close_window(self):
        self._stop_worker()
        self.generation += 1
        self._cancel_jobs()
        self._drain_queue()
        self._hide_return_entry()
        if self.window is not None:
            try:
                self.window.destroy()
            except tk.TclError:
                pass
            self.window = None
        pane = self.pane
        self._reset_results()
        self.pane = pane
        if pane is not None:
            try:
                pane.list.focus_set()
            except tk.TclError:
                pass


def attach_folder_search(app):
    controller = FolderSearch(app)
    app.folder_search = controller
    return controller
