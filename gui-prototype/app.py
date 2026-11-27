"""A deliberately read-only Windows file manager vertical slice."""
import os
import ctypes
import sys
import queue
import threading
import time
import uuid
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog
from pathlib import Path
from core import locate, read_preview
from yazi_service import YaziDirectoryService
from file_operations import plan_operation, execute_operation, OperationError
from context_menu import ContextMenu, ComparisonSelection, ExternalToolError
from plugin_context.contract import PluginContext
from plugin_context.runner import PluginRunner, PluginError
from session_store import SessionStore, SessionError
from markdown_preview import markdown_segments, prepare_markdown, text_while_loading, render_markdown
from code_highlight import prepare_highlight, apply_highlight
from themes import THEMES, DEFAULT_THEME, BASE_ROLES, load_preference, save_preference
from vcs_status import scan_directory, STATUS_ICONS

BG = '#101a2a'
PANEL = '#18273a'
FG = '#e6edf7'
MUTED = '#9bacbf'
ACCENT = '#50c9bb'

# Rich text is displayed in small, cancellable Tk batches. This limit permits
# ordinary documents with many inline spans while keeping pathological markup
# bounded; longer or denser input remains readable as plain text.
MAX_MARKDOWN_SEGMENTS = 1500

def configure_workspace_style(root, palette=None):
    """One compact visual language for directory and reading tabs."""
    style = ttk.Style(root)
    if style.theme_use() != 'clam':
        style.theme_use('clam')
    p = palette or THEMES[DEFAULT_THEME]
    style.configure('File.TNotebook', background=p['page'], borderwidth=0, tabmargins=(2, 4, 2, 0))
    style.configure('File.TNotebook.Tab', background=p['tab'], foreground=p['tab_text'],
                    padding=(14, 7), borderwidth=1, relief='solid', font=('Microsoft YaHei UI', 10))
    style.map('File.TNotebook.Tab',
              background=[('selected', p['surface']), ('active', p['hover'])],
              foreground=[('selected', p['text']), ('active', p['text'])],
              bordercolor=[('selected', p['accent']), ('!selected', p['border'])],
              lightcolor=[('selected', p['accent']), ('!selected', p['border'])],
              darkcolor=[('selected', p['surface']), ('!selected', p['border'])],
              font=[('selected', ('Microsoft YaHei UI', 10, 'bold'))])
    style.configure('File.TCombobox', fieldbackground=p['field'], background=p['control'],
                    foreground=p['text'], arrowcolor=p['text'], bordercolor=p['border'])
    style.map('File.TCombobox', fieldbackground=[('readonly', p['field'])],
              foreground=[('readonly', p['text'])], selectbackground=[('readonly', p['field'])],
              selectforeground=[('readonly', p['text'])])
    style.configure('File.Vertical.TScrollbar', background=p['control'], troughcolor=p['field'], bordercolor=p['surface'], arrowcolor=p['text'])
    style.configure('File.Horizontal.TScrollbar', background=p['control'], troughcolor=p['field'], bordercolor=p['surface'], arrowcolor=p['text'])
    return style

# Stable, cached text icons; no per-file Windows shell icon extraction.
ICON_BY_SUFFIX = {**dict.fromkeys(('.py','.rs','.js','.ts','.tsx','.jsx','.c','.cpp','.h','.cs','.java','.lua','.go','.sh','.ps1','.bat','.html','.css','.json','.toml','.yaml','.yml'), '‹›'), **dict.fromkeys(('.txt','.md','.log','.ini','.csv'), '▤'), **dict.fromkeys(('.png','.jpg','.jpeg','.gif','.webp','.bmp','.svg'), '▧'), **dict.fromkeys(('.mp3','.wav','.flac','.ogg','.mp4','.mkv','.mov'), '♪'), **dict.fromkeys(('.zip','.7z','.rar','.tar','.gz'), '▣'), **dict.fromkeys(('.pdf','.doc','.docx','.xls','.xlsx','.ppt','.pptx'), '▥')}

def entry_icon(item):
    return '📁' if item.is_dir else ICON_BY_SUFFIX.get(item.path.suffix.casefold(), '▫')

class PluginChooser(simpledialog.Dialog):
    def __init__(self, parent, names):
        self.names = names
        super().__init__(parent, '选择适配插件')

    def body(self, parent):
        tk.Label(parent, text='适配插件以当前用户权限运行，并非沙箱。').pack(anchor='w')
        self.listbox = tk.Listbox(parent, exportselection=False, height=min(10, len(self.names)))
        self.listbox.pack(fill='both', expand=True)
        for name in self.names:
            self.listbox.insert('end', name)
        self.listbox.selection_set(0)
        self.listbox.bind('<Double-Button-1>', lambda event: self.ok())
        return self.listbox

    def apply(self):
        selected = self.listbox.curselection()
        self.result = self.names[selected[0]] if selected else None

def choose_plugin(parent, names):
    return PluginChooser(parent, names).result

class Pane(tk.Frame):
    def __init__(self, app, parent, side, start):
        super().__init__(parent, bg=PANEL, highlightthickness=2, highlightbackground=PANEL)
        self.app, self.side = app, side
        self.entries, self.matches, self.match_index = [], [], 0
        self.visible_indices = []
        self.filter_active = False
        self.search_generation = 0
        self.search_pending = False
        self.current_path = None
        self.path_error = None
        self.nav_generation = 0
        self.nav_pending = False
        self.vcs_status = {}
        self.row_epoch = 0
        self.tab_states = [{'id': uuid.uuid4().hex, 'path': Path(start), 'selected': None, 'name': None, 'pinned': False}]
        self.tab_index = 0
        self.tab_switching = False
        header = tk.Frame(self, bg=PANEL); header.pack(fill='x', padx=12, pady=(10, 4))
        self.title = tk.Label(header, text=side + '  文件面板', bg=PANEL, fg=ACCENT, font=('Microsoft YaHei UI', 10, 'bold')); self.title.pack(side='left')
        tk.Button(header, text='↑ 上一级 (Alt+↑)', command=self.up, relief='flat', bg='#263b50', fg=FG).pack(side='right')
        tk.Button(header, text='固定当前 (Ctrl+T)', command=self.new_tab, relief='flat', bg='#263b50', fg=FG).pack(side='right', padx=3)
        tk.Button(header, text='关闭标签 (Ctrl+W)', command=self.close_tab, relief='flat', bg='#263b50', fg=FG).pack(side='right')
        drive_row = tk.Frame(self, bg=PANEL); drive_row.pack(fill='x', padx=12, pady=(0, 4))
        tk.Label(drive_row, text='盘符 (Alt+D)', bg=PANEL, fg=MUTED).pack(side='left')
        self.drive = ttk.Combobox(drive_row, state='readonly', width=18, values=self.available_drives(), style='File.TCombobox')
        self.drive.pack(side='left', padx=6); self.drive.bind('<<ComboboxSelected>>', self.choose_drive)
        self.drive.bind('<FocusIn>', self.activate)
        self.tab_bar = ttk.Notebook(self, height=1, style='File.TNotebook')
        self.tab_bar.pack(fill='x', padx=12)
        self.tab_bar.add(tk.Frame(self.tab_bar), text=self.tab_label(Path(start)))
        self.tab_bar.bind('<<NotebookTabChanged>>', self.change_tab)
        self.path = tk.StringVar(value=str(start))
        self.path_entry = tk.Entry(self, textvariable=self.path, bg='#0d1928', fg=FG, insertbackground=FG, relief='flat', font=('Microsoft YaHei UI', 10))
        self.path_entry.pack(fill='x', padx=12, ipady=6); self.path_entry.bind('<Return>', lambda e: self.navigate(self.path.get()))
        self.path_entry.bind('<FocusIn>', self.activate)
        self.error_text = tk.StringVar(value='')
        tk.Label(self, textvariable=self.error_text, bg=PANEL, fg='#ffb4a9', anchor='w', wraplength=400).pack(fill='x', padx=12)
        tk.Label(self, text='名称                                    类型', bg=PANEL, fg=MUTED, anchor='w').pack(fill='x', padx=14, pady=(10,3))
        area = tk.Frame(self, bg=PANEL); area.pack(fill='both', expand=True, padx=12)
        self.list = tk.Listbox(area, bg='#111e2d', fg=FG, selectbackground='#24596a', selectforeground='white', activestyle='none', relief='flat', font=('Microsoft YaHei UI', 10), exportselection=False)
        bar = ttk.Scrollbar(area, orient='vertical', command=self.list.yview, style='File.Vertical.TScrollbar'); self.list.configure(yscrollcommand=bar.set); bar.pack(side='right', fill='y'); self.list.pack(fill='both', expand=True)
        self.list.bind('<FocusIn>', self.activate); self.list.bind('<Button-1>', self.activate)
        self.list.bind('<Double-Button-1>', self.open_selected); self.list.bind('<Return>', self.open_selected)
        self.list.bind('<KeyPress>', self.on_list_key)
        self.list.bind('<<ListboxSelect>>', self.selection_changed)
        self.list.bind('<ButtonRelease-1>', self.selection_changed)
        self.list.bind('<Button-3>', self.context_click)
        bottom = tk.Frame(self, bg=PANEL); bottom.pack(fill='x', padx=12, pady=10)
        tk.Label(bottom, text='定位 Ctrl+F', bg=PANEL, fg=MUTED).pack(side='left')
        self.query = tk.StringVar(); self.query.trace_add('write', self.on_query)
        self.search = tk.Entry(bottom, textvariable=self.query, bg='#0d1928', fg=FG, insertbackground=FG, relief='flat')
        self.search.pack(side='left', fill='x', expand=True, padx=7, ipady=4)
        self.search.bind('<FocusIn>', self.activate)
        self.search.bind('<Escape>', self.clear_search); self.search.bind('<Return>', self.open_selected)
        self.search.bind('<Down>', lambda e: self.move_match(1)); self.search.bind('<Up>', lambda e: self.move_match(-1))
        self.filter_button = tk.Button(bottom, text='过滤 (Ctrl+S)', command=self.toggle_filter, relief='flat', bg='#263b50', fg=FG)
        self.filter_button.pack(side='left', padx=3)
        self.count = tk.Label(bottom, text='', fg=MUTED, bg=PANEL, width=12); self.count.pack(side='right')
        self.navigate(start)

    def activate(self, event=None):
        self.app.set_active(self)

    def navigate(self, path):
        index = self.find_tab(path, exclude=self.tab_index)
        if index is not None:
            self.nav_generation += 1
            self.nav_pending = False
            self.tab_bar.select(index)
            self.app.status.set(f'已切换到已有标签：{path}')
            return True
        # A fixed tab keeps its directory. Navigate in a new working tab only
        # after a different destination is requested, so no duplicate path is
        # created while the user is still viewing the fixed directory.
        state = self.tab_states[self.tab_index]
        if (state.get('pinned') and self.current_path is not None
                and self.path_key(path) != self.path_key(state['path'])):
            self.new_tab(path)
            return True
        self.nav_generation += 1
        self.nav_pending = True
        generation = self.nav_generation
        if self.current_path is not None:
            self.path.set(str(self.current_path))
        self.error_text.set('')
        self.app.status.set(f'{self.side}侧正在读取：{path}')
        self.app.submit_navigation(self, generation, path)
        return True

    def finish_navigation(self, generation, result, error):
        if generation != self.nav_generation:
            return
        self.nav_pending = False
        if error is not None:
            self.path_error = f'{self.side}侧无法打开目录：{error}'
            self.error_text.set(self.path_error)
            self.app.status.set(self.path_error)
            if self.current_path is not None:
                self.path.set(str(self.current_path))
            return
        resolved, entries = result
        existing = self.find_tab(resolved, exclude=self.tab_index)
        if existing is not None:
            # A service may canonicalise a symlink or alias to an existing path.
            # A newly-created transient tab is removed; a pre-existing tab keeps
            # its old path and selection, and we switch to the existing target.
            if self.tab_states[self.tab_index].get('_new'):
                index = self.tab_index
                self.tab_switching = True
                self.tab_bar.forget(index)
                del self.tab_states[index]
                if index < existing: existing -= 1
                self.tab_index = min(index, len(self.tab_states)-1)
                self.tab_bar.select(existing)
                self.tab_index = existing
                self.tab_switching = False
                self.load_tab(existing)
            else:
                self.tab_bar.select(existing)
            self.app.status.set(f'已切换到已有标签：{resolved}')
            return
        self.tab_states[self.tab_index].pop('_new', None)
        self.path_error = None
        self.error_text.set('')
        self.current_path = resolved; self.path.set(str(resolved)); self.entries = entries
        self.vcs_status = {}
        self.tab_states[self.tab_index]['path'] = resolved
        self.tab_bar.tab(self.tab_index, text=self.state_label(self.tab_states[self.tab_index]))
        self.filter_active = False
        self.filter_button.config(text='过滤 (Ctrl+S)')
        self.visible_indices = list(range(len(entries)))
        self.render_entries()
        self.app.submit_vcs_status(self, generation, resolved)
        self.query.set('')
        saved = self.tab_states[self.tab_index].get('selected')
        if saved is not None:
            for index, entry in enumerate(self.entries):
                if str(entry.path) == saved:
                    self.list.selection_set(index + 1); self.list.activate(index + 1); self.list.see(index + 1); break
        self.app.status.set(f'{self.side}侧：{resolved} · {len(entries)} 项（Yazi）')
        self.selection_changed()
        self.app.schedule_session_save()

    @staticmethod
    def available_drives():
        if os.name != 'nt':
            return ('/',)
        mask = ctypes.windll.kernel32.GetLogicalDrives()
        return tuple(f'{chr(65 + i)}:\\' for i in range(26) if mask & (1 << i))

    @staticmethod
    def tab_label(path):
        return path.name or str(path)

    @classmethod
    def state_label(cls, state):
        return ('★ ' if state.get('pinned') else '') + (state.get('name') or cls.tab_label(state['path']))

    @staticmethod
    def path_key(path):
        # Lexical comparison avoids blocking on offline or network paths.
        return os.path.normcase(os.path.normpath(os.path.abspath(os.fspath(path))))

    def find_tab(self, path, exclude=None):
        key = self.path_key(path)
        return next((i for i, state in enumerate(self.tab_states)
                     if i != exclude and self.path_key(state['path']) == key), None)

    def save_tab(self):
        state = self.tab_states[self.tab_index]
        if self.current_path is not None:
            state['path'] = self.current_path
        selected = self.selected()
        state['selected'] = str(selected.path) if selected else None

    def new_tab(self, path=None):
        self.activate()
        if path is None:
            if self.current_path is None or self.nav_pending:
                self.app.status.set('请等待当前目录加载后再固定标签')
                return 'break'
            self.save_tab()
            state = self.tab_states[self.tab_index]
            state['pinned'] = True
            self.tab_bar.tab(self.tab_index, text=self.state_label(state))
            self.app.schedule_session_save()
            self.app.status.set(f'已固定当前目录：{self.current_path}；进入其他目录时自动新建标签')
            return 'break'
        path = Path(path)
        index = self.find_tab(path)
        if index is not None:
            self.tab_bar.select(index)
            self.app.status.set(f'已切换到已有标签：{path}')
            return 'break'
        self.tab_states.append({'id': uuid.uuid4().hex, 'path': path, 'selected': None, 'name': None, 'pinned': False, '_new': True})
        self.tab_bar.add(tk.Frame(self.tab_bar), text=self.tab_label(path))
        self.tab_bar.select(len(self.tab_states) - 1)
        self.activate()
        return 'break'

    def close_tab(self, event=None):
        self.activate()
        if len(self.tab_states) == 1:
            self.app.status.set('每侧至少保留一个标签'); return 'break'
        if self.tab_states[self.tab_index].get('pinned'):
            if not messagebox.askyesno('关闭固定标签', '该标签已固定，仍要关闭吗？', parent=self.app.root):
                return 'break'
        index = self.tab_index
        self.tab_switching = True
        self.nav_generation += 1
        self.tab_bar.forget(index)
        del self.tab_states[index]
        self.tab_index = min(index, len(self.tab_states) - 1)
        self.tab_bar.select(self.tab_index)
        self.tab_switching = False
        self.load_tab(self.tab_index)
        self.app.schedule_session_save()
        return 'break'

    def change_tab(self, event=None):
        if self.tab_switching or not self.tab_bar.select(): return
        index = self.tab_bar.index(self.tab_bar.select())
        if index == self.tab_index: return
        self.save_tab()
        self.tab_index = index
        self.load_tab(index)
        self.activate()
        self.app.schedule_session_save()

    def load_tab(self, index):
        self.nav_generation += 1
        self.current_path = None
        self.path_error = None
        self.entries = []
        self.visible_indices = []
        self.list.delete(0, 'end')
        self.query.set('')
        self.path.set(str(self.tab_states[index]['path']))
        self.navigate(self.tab_states[index]['path'])
        self.selection_changed()

    def choose_drive(self, event=None):
        selected_drive = self.drive.get()
        if not selected_drive: return
        self.activate()
        for index, state in enumerate(self.tab_states):
            if Path(state['path']).anchor.casefold() == selected_drive.casefold():
                self.tab_bar.select(index)
                if index == self.tab_index: self.list.focus_set()
                return
        self.new_tab(selected_drive)

    def context_click(self, event):
        self.activate()
        if self.search_pending:
            self.app.status.set('搜索仍在进行，请稍候')
            return 'break'
        index = self.list.nearest(event.y)
        bounds = self.list.bbox(index) if self.list.size() else None
        item = None
        if bounds and bounds[1] <= event.y < bounds[1] + bounds[3]:
            if not self.list.selection_includes(index):
                self.list.selection_clear(0, 'end'); self.list.selection_set(index); self.list.activate(index)
            if index > 0 and index - 1 < len(self.visible_indices):
                item = self.entries[self.visible_indices[index - 1]]
        if hasattr(self.app, 'show_context_menu'):
            self.app.show_context_menu(self, item, event)
        return 'break'

    def selection_changed(self, event=None):
        if hasattr(self.app, 'update_preview'):
            self.app.update_preview(self)

    def up(self):
        self.activate()
        current = self.current_path
        if current is None or self.nav_pending:
            return
        parent = current.parent
        if parent == current:
            return
        self.tab_states[self.tab_index]['selected'] = str(current)
        self.navigate(parent)

    def selected(self):
        selection = self.list.curselection()
        index = selection[0] - 1 if selection else -1
        return self.entries[self.visible_indices[index]] if not self.search_pending and 0 <= index < len(self.visible_indices) else None

    def open_selected(self, event=None):
        if self.list.curselection() == (0,):
            self.up()
            return 'break'
        item = self.selected()
        if item:
            if item.is_dir:
                self.navigate(item.path); self.list.focus_set()
            else:
                self.app.open_file(item.path)
        return 'break'

    def on_list_key(self, event):
        if event.keysym == 'Escape':
            return self.clear_search(event)
        if not (event.state & (0x1 | 0x4 | 0x8 | 0x20000)):
            if event.keysym in ('BackSpace', 'Left'):
                self.up()
                return 'break'
            if event.keysym == 'Right':
                if self.list.curselection() == (0,):
                    self.up()
                    return 'break'
                item = self.selected()
                if item and item.is_dir:
                    self.navigate(item.path)
                return 'break'
        if event.char and event.char.isprintable() and not (event.state & 0x4):
            # Transfer ordinary typing to a real text input; Tk owns text input/IME.
            self.search.focus_set(); self.search.insert('end', event.char)
            return 'break'

    def on_query(self, *_):
        self.search_generation += 1
        generation = self.search_generation
        query = self.query.get()
        self.search_pending = False
        if len(self.entries) < 1000 or not query:
            self.finish_search(generation, locate(self.entries, query))
            return
        self.search_pending = True
        self.list.selection_clear(0, 'end')
        self.count.config(text='搜索中…')
        entries = tuple(self.entries)
        def work():
            self.app.search_results.put((self, generation, locate(entries, query)))
        threading.Thread(target=work, daemon=True, name=f'search-{self.side}-{generation}').start()

    def finish_search(self, generation, matches):
        if generation != self.search_generation:
            return
        self.search_pending = False
        self.matches = matches
        self.match_index = 0
        if self.filter_active:
            self.visible_indices = list(matches) if self.query.get() else list(range(len(self.entries)))
            self.render_entries()
        self.highlight_match()

    def render_entries(self):
        self.row_epoch += 1
        self.list.delete(0, 'end')
        self.list.insert('end', '↰  ..  上一级')
        for index in self.visible_indices:
            item = self.entries[index]
            self.list.insert('end', self.entry_text(item))

    def entry_text(self, item):
        icon = STATUS_ICONS.get(self.vcs_status.get(item.name, self.vcs_status.get('\0')), '')
        return f'{icon}  {entry_icon(item)}  {item.name}' if icon else f'{entry_icon(item)}  {item.name}'

    def apply_vcs_status(self, generation, path, statuses):
        if generation != self.nav_generation or self.nav_pending or self.current_path != path:
            return
        self.vcs_status = statuses
        epoch = self.row_epoch
        def batch(start):
            if (self.app.closed or generation != self.nav_generation or self.nav_pending
                    or self.current_path != path or epoch != self.row_epoch): return
            end = min(start + 80, len(self.visible_indices))
            selected = self.list.curselection()
            active = self.list.index('active')
            y = self.list.yview()[0]; x = self.list.xview()[0]
            for pos in range(start, end):
                row = pos + 1
                item = self.entries[self.visible_indices[pos]]
                value = self.entry_text(item)
                if self.list.get(row) != value:
                    self.list.delete(row); self.list.insert(row, value)
            self.list.selection_clear(0, 'end')
            for row in selected: self.list.selection_set(row)
            self.list.activate(active); self.list.yview_moveto(y); self.list.xview_moveto(x)
            if end < len(self.visible_indices): self.after(1, lambda: batch(end))
        batch(0)

    def toggle_filter(self, event=None):
        self.filter_active = not self.filter_active
        self.filter_button.config(text=('显示全部 (Ctrl+S)' if self.filter_active else '过滤 (Ctrl+S)'))
        if not self.search_pending:
            self.visible_indices = list(self.matches) if self.filter_active and self.query.get() else list(range(len(self.entries)))
            self.render_entries()
            self.highlight_match()
        return 'break'

    def highlight_match(self):
        query = self.query.get()
        if not query:
            self.count.config(text=''); return
        self.count.config(text=(f'{self.match_index + 1}/{len(self.matches)}' if self.matches else '无匹配'))
        self.list.selection_clear(0, 'end')
        if self.matches:
            index = self.matches[self.match_index]
            if index in self.visible_indices:
                row = self.visible_indices.index(index) + 1
                self.list.selection_set(row); self.list.activate(row); self.list.see(row)

    def move_match(self, delta):
        if self.matches:
            self.match_index = (self.match_index + delta) % len(self.matches); self.highlight_match()
        return 'break'

    def clear_search(self, event=None):
        self.query.set(''); self.list.focus_set(); return 'break'

class App:
    def __init__(self, root, left, right, service=None):
        executable = os.environ.get('YAZI_GUI_BRIDGE', '')
        self.service = service or YaziDirectoryService(executable)
        self.results = queue.Queue()
        self.search_results = queue.Queue()
        self.vcs_results = queue.Queue()
        self._vcs_workers = set()
        self._vcs_workers_lock = threading.Lock()
        self.operation_results = queue.Queue()
        self.operation_running = False
        self.comparison = ComparisonSelection()
        self.plugin_results = queue.Queue()
        self.plugin_running = False
        self.session_store = None
        self.session_job = None
        self.session_warning_job = None
        self.session_error = None
        self.appearance_error = None
        self.appearance_path = None
        self.theme_name = DEFAULT_THEME
        self.palette = THEMES[self.theme_name]
        session_data = None
        session_path = os.environ.get('YAZI_GUI_SESSION')
        if session_path:
            try:
                store = SessionStore(session_path)
                store.acquire()
                session_data = store.load()
                self.session_store = store
                self.appearance_path = Path(session_path).with_name('appearance.json')
                try:
                    self.theme_name = load_preference(self.appearance_path)
                    self.palette = THEMES[self.theme_name]
                except (OSError, ValueError) as exc:
                    self.appearance_path = None
                    self.appearance_error = f'配色记录无法读取，未覆盖：{exc}'
            except (OSError, SessionError) as exc:
                if 'store' in locals(): store.close()
                self.session_error = f'标签记录未启用，原记录不会覆盖：{exc}'
        self.preview_results = queue.Queue()
        self.reading_results = queue.Queue()
        self.preview_generation = 0
        self._preview_is_directory = False
        self.preview_job = None
        self.focus_mode = False
        self.closed = False
        self.root = root; root.title('私有文件管理器 · 图形原型'); root.geometry('1200x760'); root.minsize(760, 500); root.configure(bg=BG)
        configure_workspace_style(root, self.palette)
        self.status = tk.StringVar(value='只读原型')
        root.protocol('WM_DELETE_WINDOW', self.close)
        self.poll_job = root.after(30, self.poll_results)
        top = tk.Frame(root, bg=BG); top.pack(fill='x', padx=12, pady=(8, 4))
        self.toolbar = top
        self.comparison_status = tk.StringVar(value='比较：未选择')
        self.mode_button = tk.Button(top, text='单栏预览 (Ctrl+M)', command=self.mode_button_action, bg='#24596a', fg=FG, relief='flat', padx=9, pady=4)
        self.mode_button.pack(side='left', padx=(0, 8))
        tk.Button(top, text='切换栏 (Tab / F4)', command=self.switch_active_button, bg='#263b50', fg=FG, relief='flat', padx=9, pady=4).pack(side='left', padx=(0, 12))
        tk.Label(top, text='文件工作台', bg=BG, fg=FG, font=('Microsoft YaHei UI', 12, 'bold')).pack(side='left')
        self.theme_var = tk.StringVar(value=self.theme_name)
        self.theme_selector = ttk.Combobox(top, textvariable=self.theme_var, state='readonly', width=7,
                                           values=tuple(THEMES), style='File.TCombobox')
        self.theme_selector.pack(side='right')
        self.theme_selector.bind('<<ComboboxSelected>>', self.on_theme_chosen)
        tk.Label(top, text='配色 (Alt+H)', bg=BG, fg=MUTED).pack(side='right', padx=(8, 6))
        actions = tk.Frame(root, bg=BG); actions.pack(fill='x', padx=12, pady=(0, 4))
        for label, action in [('复制至另一侧 F5', 'copy'), ('移动至另一侧 F6', 'move')]:
            tk.Button(actions, text=label, command=lambda a=action: self.operate_active(a), bg='#263b50', fg=FG, relief='flat').pack(side='left', padx=3)
        tk.Button(actions, text='比较第一项 Ctrl+Shift+1', command=self.compare_choose, bg='#263b50', fg=FG, relief='flat').pack(side='left', padx=3)
        tk.Button(actions, text='比较第二项 Ctrl+Shift+2', command=self.compare_second, bg='#263b50', fg=FG, relief='flat').pack(side='left', padx=3)
        tk.Button(actions, text='取消比较', command=self.compare_clear, bg='#263b50', fg=FG, relief='flat').pack(side='left', padx=3)
        tk.Button(actions, text='适配插件 (Ctrl+P)', command=self.run_plugin, bg='#263b50', fg=FG, relief='flat').pack(side='left', padx=3)
        self.body = tk.Frame(root, bg=BG); self.body.pack(fill='both', expand=True, padx=12, pady=4)
        self.panels = tk.Frame(self.body, bg=BG); self.panels.pack(fill='both', expand=True)
        self.left = Pane(self, self.panels, '左', left); self.right = Pane(self, self.panels, '右', right)
        if session_data:
            self.restore_session(session_data)
        startup_errors = [pane.path_error for pane in (self.left, self.right) if pane.path_error]
        if startup_errors:
            self.status.set('；'.join(startup_errors))
        self.left.pack(side='left', fill='both', expand=True, padx=(0,5)); self.right.pack(side='left', fill='both', expand=True, padx=(5,0))
        self.preview_frame = tk.Frame(self.panels, bg=PANEL)
        tk.Label(self.preview_frame, text='预览 · 只读文本 / Markdown', bg=PANEL, fg=ACCENT, anchor='w').pack(fill='x', padx=10, pady=7)
        self.preview = tk.Text(self.preview_frame, wrap='none', bg='#111e2d', fg=FG, state='disabled')
        preview_y = ttk.Scrollbar(self.preview_frame, orient='vertical', command=self.preview.yview, style='File.Vertical.TScrollbar')
        preview_x = ttk.Scrollbar(self.preview_frame, orient='horizontal', command=self.preview.xview, style='File.Horizontal.TScrollbar')
        self.preview.configure(yscrollcommand=preview_y.set, xscrollcommand=preview_x.set)
        preview_y.pack(side='right', fill='y'); preview_x.pack(side='bottom', fill='x'); self.preview.pack(fill='both', expand=True, padx=8, pady=5)
        self.reading = tk.Frame(self.body, bg=PANEL)
        reading_header = tk.Frame(self.reading, bg=PANEL); reading_header.pack(fill='x', padx=12, pady=(8, 4))
        tk.Label(reading_header, text='阅读工作区 · 只读', bg=PANEL, fg=ACCENT, font=('Microsoft YaHei UI', 11, 'bold')).pack(side='left')
        tk.Button(reading_header, text='关闭文件 (Ctrl+W)', command=self.close_current_tab, bg='#263b50', fg=FG, relief='flat').pack(side='right')
        self.notebook = ttk.Notebook(self.reading, style='File.TNotebook'); self.notebook.pack(fill='both', expand=True, padx=12, pady=(0,12))
        self.tabs = {}
        tk.Label(root, textvariable=self.status, anchor='w', bg='#0a1421', fg=MUTED, padx=18, pady=7).pack(fill='x', side='bottom')
        tk.Label(root, textvariable=self.comparison_status, anchor='w', bg='#0a1421', fg=ACCENT, padx=18).pack(fill='x', side='bottom')
        self.set_active(self.left); self.left.list.focus_set()
        self.apply_theme(self.theme_name, persist=False)
        if self.appearance_error:
            self.status.set(self.appearance_error)
        if self.session_error:
            self.session_warning_job = self.root.after(100, self.show_session_warning)
        root.bind('<Tab>', self.switch_pane)
        root.bind('<F4>', self.switch_pane_shortcut)
        root.bind('<Control-m>', lambda e: self.mode_button_action())
        root.bind('<Control-t>', self.new_directory_tab)
        root.bind('<Control-w>', self.close_current_tab)
        root.bind('<Control-Tab>', self.next_tab)
        root.bind('<Alt-d>', self.focus_drives)
        root.bind('<Alt-Up>', lambda e: (self.active.up(), 'break')[1])
        root.bind('<F5>', lambda e: self.operate_active('copy', require_list=True))
        root.bind('<F6>', lambda e: self.operate_active('move', require_list=True))
        root.bind('<Shift-F10>', self.keyboard_context_menu)
        root.bind('<Control-Shift-KeyPress-1>', lambda e: self.compare_choose())
        root.bind('<Control-Shift-KeyPress-2>', lambda e: self.compare_second())
        root.bind('<Control-Shift-exclam>', lambda e: self.compare_choose())
        root.bind('<Control-Shift-at>', lambda e: self.compare_second())
        root.bind('<Control-r>', lambda e: self.refresh_pane(self.active))
        root.bind('<Control-p>', lambda e: self.run_plugin())
        root.bind('<Control-s>', self.filter_shortcut)
        root.bind('<Alt-h>', self.focus_theme_selector)
        root.bind('<Control-f>', self.focus_search)

    def submit_navigation(self, pane, generation, path):
        def work():
            try:
                result = self.service.list_directory(path)
                self.results.put((pane, generation, result, None))
            except Exception as exc:
                self.results.put((pane, generation, None, exc))
        threading.Thread(target=work, daemon=True, name=f'Yazi-{pane.side}-{generation}').start()

    def submit_vcs_status(self, pane, generation, path):
        def cancelled(): return self.closed or pane.nav_generation != generation
        def work():
            try:
                status = scan_directory(path, cancelled)
                if not cancelled(): self.vcs_results.put((pane, generation, path, status))
            finally:
                with self._vcs_workers_lock:
                    self._vcs_workers.discard(threading.current_thread())
        worker = threading.Thread(target=work, daemon=True, name=f'vcs-{pane.side}-{generation}')
        with self._vcs_workers_lock:
            self._vcs_workers.add(worker)
        worker.start()

    def poll_results(self):
        if self.closed:
            return
        while True:
            try:
                pane, generation, result, error = self.results.get_nowait()
            except queue.Empty:
                break
            pane.finish_navigation(generation, result, error)
        while True:
            try:
                pane, generation, path, status = self.vcs_results.get_nowait()
            except queue.Empty:
                break
            pane.apply_vcs_status(generation, path, status)
        while True:
            try:
                pane, generation, matches = self.search_results.get_nowait()
            except queue.Empty:
                break
            pane.finish_search(generation, matches)
        while True:
            try:
                generation, value, segments, spans = self.preview_results.get_nowait()
            except queue.Empty:
                break
            if generation == self.preview_generation and self.focus_mode:
                self.set_preview(value, segments, spans, directory=self._preview_is_directory)
        while True:
            try:
                key, frame, widget, value, segments, spans = self.reading_results.get_nowait()
            except queue.Empty:
                break
            if self.tabs.get(key) is frame and widget.winfo_exists():
                if segments is False:
                    self.notebook.forget(frame); del self.tabs[key]; frame.destroy()
                    self.status.set(value)
                    if not self.tabs: self.show_panels()
                    continue
                self.invalidate_markdown_render(widget)
                widget.config(state='normal'); widget.delete('1.0', 'end')
                widget.insert('end', value)
                widget._markdown_blocks = segments
                widget._markdown_prefix = value
                widget._code_spans = spans
                if segments is not None:
                    self.render_markdown_incrementally(widget, segments,
                        lambda key=key, frame=frame: self.tabs.get(key) is not frame)
                    self.apply_workspace_colors(widget)
                elif spans:
                    apply_highlight(widget, spans, self.palette)
                widget.config(state='disabled')
        while True:
            try:
                ok, text, source_pane, source_dir, target_pane, target_dir = self.operation_results.get_nowait()
            except queue.Empty:
                break
            self.operation_running = False
            self.status.set(text)
            if not ok:
                messagebox.showerror('文件操作失败', text, parent=self.root)
            else:
                if source_pane.current_path == source_dir and not source_pane.nav_pending:
                    source_pane.navigate(source_dir)
                if target_pane.current_path == target_dir and not target_pane.nav_pending:
                    target_pane.navigate(target_dir)
        while True:
            try:
                ok, text = self.plugin_results.get_nowait()
            except queue.Empty:
                break
            self.plugin_running = False
            self.status.set(text)
            if not ok:
                messagebox.showerror('插件执行失败', text, parent=self.root)
        self.poll_job = self.root.after(30, self.poll_results)

    def close(self):
        if self.operation_running or self.plugin_running:
            messagebox.showwarning('任务进行中', '请等待文件操作或插件完成后再关闭窗口。', parent=self.root)
            return
        if self.session_job:
            self.root.after_cancel(self.session_job)
            self.session_job = None
        if self.session_warning_job:
            self.root.after_cancel(self.session_warning_job)
            self.session_warning_job = None
        if self.session_store:
            try:
                self.save_session()
            except SessionError as exc:
                if not messagebox.askyesno('标签保存失败', f'{exc}\n原记录已保留。仍要退出并放弃本次标签变更吗？', parent=self.root, default='no'):
                    return
            self.session_store.close()
        self.closed = True
        if self.preview_job:
            self.root.after_cancel(self.preview_job)
            self.preview_job = None
        self.root.after_cancel(self.poll_job)
        self.service.close()
        # Cancellation kills each state subprocess; wait for its handles to be
        # released before callers tear down the directories just displayed.
        with self._vcs_workers_lock:
            workers = tuple(self._vcs_workers)
        deadline = time.monotonic() + 4
        for worker in workers:
            worker.join(timeout=max(0, deadline - time.monotonic()))
        # Complete Tk's deferred theme/layout notifications before teardown.
        self.root.update_idletasks()
        self.root.destroy()

    def show_session_warning(self):
        self.session_warning_job = None
        messagebox.showwarning('标签记录', self.session_error, parent=self.root)

    def restore_session(self, data):
        duplicate = any(len({Pane.path_key(item['path']) for item in data[side]['tabs']}) != len(data[side]['tabs'])
                        for side in ('left', 'right'))
        if duplicate and self.session_store:
            try:
                backup = self.session_store.backup_original()
                self.session_error = f'旧标签记录含重复路径，已备份至 {backup}；每侧已合并重复标签。'
            except (OSError, SessionError) as exc:
                self.session_store.close()
                self.session_store = None
                self.session_error = f'旧标签记录含重复路径，备份失败，本次标签变化不会写入，原记录保留：{exc}'
        for pane, side in ((self.left, 'left'), (self.right, 'right')):
            pane.tab_switching = True
            while pane.tab_bar.tabs():
                pane.tab_bar.forget(0)
            pane.tab_states = []
            indices = {}
            active = data[side]['active']
            active_index = 0
            for old_index, item in enumerate(data[side]['tabs']):
                key = Pane.path_key(item['path'])
                if key in indices:
                    index = indices[key]
                    state = pane.tab_states[index]
                    state['pinned'] = state['pinned'] or item['pinned']
                    if old_index == active and item['name']:
                        state['name'] = item['name']
                    elif not state['name']:
                        state['name'] = item['name']
                    pane.tab_bar.tab(index, text=pane.state_label(state))
                    if old_index == active: active_index = index
                    continue
                state = {'id': uuid.uuid4().hex, 'path': Path(item['path']), 'selected': None,
                         'name': item['name'], 'pinned': item['pinned']}
                indices[key] = len(pane.tab_states)
                if old_index == active: active_index = len(pane.tab_states)
                pane.tab_states.append(state)
                pane.tab_bar.add(tk.Frame(pane.tab_bar), text=pane.state_label(state))
            pane.tab_index = active_index
            pane.tab_bar.select(pane.tab_index)
            pane.tab_switching = False
            pane.load_tab(pane.tab_index)

    def session_snapshot(self):
        result = {'version': 1}
        for pane, side in ((self.left, 'left'), (self.right, 'right')):
            result[side] = {'active': pane.tab_index, 'tabs': [
                {'path': str(tab['path']), 'name': tab.get('name'), 'pinned': bool(tab.get('pinned', False))}
                for tab in pane.tab_states]}
        return result

    def schedule_session_save(self):
        if not self.session_store or not hasattr(self, 'left') or not hasattr(self, 'right'):
            return
        if self.session_job:
            self.root.after_cancel(self.session_job)
        self.session_job = self.root.after(1000, self.save_session_scheduled)

    def save_session_scheduled(self):
        self.session_job = None
        try:
            self.save_session()
        except SessionError as exc:
            self.status.set(f'标签保存失败，原记录保留：{exc}')

    def save_session(self):
        if self.session_store:
            self.session_store.save(self.session_snapshot())

    def mode_button_action(self):
        if self.reading.winfo_manager() == 'pack':
            self.show_panels()
            return 'break'
        return self.toggle_focus_mode()

    def toggle_focus_mode(self):
        if self.reading.winfo_ismapped():
            self.reading.pack_forget(); self.panels.pack(fill='both', expand=True)
        self.focus_mode = not self.focus_mode
        self.left.pack_forget(); self.right.pack_forget(); self.preview_frame.pack_forget()
        if self.focus_mode:
            self.active.pack(side='left', fill='both', expand=True, padx=(0, 5))
            self.preview_frame.pack(side='left', fill='both', expand=True, padx=(5, 0))
            self.mode_button.config(text='返回双栏 (Ctrl+M)')
            self.update_preview(self.active)
        else:
            self.preview_generation += 1
            self.left.pack(side='left', fill='both', expand=True, padx=(0, 5))
            self.right.pack(side='left', fill='both', expand=True, padx=(5, 0))
            self.mode_button.config(text='单栏预览 (Ctrl+M)')
        self.active.list.focus_set()
        return 'break'

    def next_tab(self, event=None):
        if self.reading.winfo_manager() == 'pack':
            tabs = self.notebook.tabs()
            if tabs:
                self.notebook.select((self.notebook.index(self.notebook.select()) + 1) % len(tabs))
            return 'break'
        pane = self.active
        pane.tab_bar.select((pane.tab_index + 1) % len(pane.tab_states))
        return 'break'

    def new_directory_tab(self, event=None):
        if self.reading.winfo_manager() == 'pack':
            self.show_panels()
        return self.active.new_tab()

    def close_current_tab(self, event=None):
        if self.reading.winfo_manager() != 'pack':
            return self.active.close_tab()
        selected = self.notebook.select()
        if not selected:
            return 'break'
        for key, frame in list(self.tabs.items()):
            if str(frame) == selected:
                del self.tabs[key]
                self.notebook.forget(frame)
                frame.destroy()
                break
        if not self.notebook.tabs():
            self.show_panels()
        return 'break'

    def focus_search(self, event=None):
        if self.reading.winfo_manager() == 'pack':
            self.show_panels()
        self.active.search.focus_set()
        return 'break'

    def focus_drives(self, event=None):
        self.active.drive.focus_set()
        return 'break'

    def set_preview(self, value, segments=None, spans=None, *, directory=False):
        self.invalidate_markdown_render(self.preview)
        self.preview.config(state='normal'); self.preview.delete('1.0', 'end')
        # Folder icons need breathing room; reset when switching to text or code.
        self.preview.configure(wrap='word' if segments is not None else 'none',
                               spacing1=3 if directory else 0,
                               spacing3=3 if directory else 0)
        self.preview.insert('1.0', value)
        self.preview._markdown_blocks = segments
        self.preview._markdown_prefix = value
        self.preview._code_spans = spans
        if segments is not None:
            generation = self.preview_generation
            self.render_markdown_incrementally(self.preview, segments,
                lambda: generation != self.preview_generation or not self.focus_mode)
            self.apply_workspace_colors(self.preview)
        elif spans:
            apply_highlight(self.preview, spans, self.palette)
        self.preview.config(state='disabled')

    @staticmethod
    def invalidate_markdown_render(widget):
        widget._markdown_render_epoch = getattr(widget, '_markdown_render_epoch', 0) + 1

    def render_markdown_incrementally(self, widget, segments, is_stale=lambda: False):
        epoch = getattr(widget, '_markdown_render_epoch', 0)
        def cancelled():
            return (self.closed or getattr(widget, '_markdown_render_epoch', 0) != epoch
                    or is_stale() or not widget.winfo_exists())
        render_markdown(widget, segments, self.palette, incremental=True, cancelled=cancelled)

    def update_preview(self, pane):
        if not self.focus_mode or pane is not self.active or not hasattr(self, 'preview'):
            return
        self.preview_generation += 1
        generation = self.preview_generation
        if self.preview_job:
            self.root.after_cancel(self.preview_job)
            self.preview_job = None
        item = pane.selected()
        self._preview_is_directory = bool(item and item.is_dir)
        if item is None:
            self.set_preview('选择文件查看预览；目录按 Enter 进入。')
            return
        self.set_preview('正在读取目录…' if item.is_dir else '正在读取预览…', directory=item.is_dir)
        # Merge rapid cursor movement into one preview job. Like Yazi's preview
        # scope, every older job is invalidated immediately when selection changes.
        self.preview_job = self.root.after(100, lambda: self.start_preview(item, generation))

    def start_preview(self, item, generation):
        self.preview_job = None
        if self.closed or generation != self.preview_generation or not self.focus_mode:
            return
        def work():
            try:
                cancelled = lambda: self.closed or generation != self.preview_generation
                if item.is_dir:
                    resolved, entries = self.service.list_directory(item.path)
                    if cancelled(): return
                    shown = entries[:200]
                    lines = [f'目录：{resolved}  ·  {len(entries)} 项', '按 Enter 进入。', '']
                    lines.extend(f'{entry_icon(entry)}  {entry.name}' for entry in shown)
                    if not entries: lines.append('（空目录）')
                    if len(entries) > len(shown): lines.append(f'… 仅显示前 {len(shown)} 项，请进入目录查看更多')
                    self.preview_results.put((generation, '\n'.join(lines), None, None))
                    return
                text, encoding = read_preview(item.path)
                if cancelled(): return
                is_markdown = item.path.suffix.casefold() in ('.md', '.markdown')
                value = f'{item.path}  ·  {encoding}  ·  只读\n\n' + ('' if is_markdown else text)
                if is_markdown:
                    # Preview is intentionally bounded; the reading tab still has
                    # the full document, preventing huge rich Tk trees on selection.
                    if len(text) > 65536:
                        # Do not feed incomplete fences, tables or formulas to
                        # the renderer. Reading the document remains unabridged.
                        excerpt = text[:65536].rsplit('\n', 1)[0]
                        value += '[文档较长，预览以原文显示前 65536 字符；打开文件可阅读完整内容]\n\n' + excerpt
                        self.preview_results.put((generation, value, None, None))
                        return
                    loading = text_while_loading(text)
                    if len(loading) > MAX_MARKDOWN_SEGMENTS:
                        self.preview_results.put((generation, value + '[文档格式较复杂，预览显示原文；阅读区同样可能显示原文]\n\n' + text, None, None))
                        return
                    self.preview_results.put((generation, value, loading, None))
                    if cancelled(): return
                    segments = prepare_markdown(text, document_path=item.path,
                                                cancelled=cancelled)
                    table_cells = sum(sum(len(row) for row in block.get('rows', ()))
                                      for block in segments if isinstance(block, dict) and block.get('kind') == 'table')
                    if len(segments) > MAX_MARKDOWN_SEGMENTS or table_cells > 400:
                        self.preview_results.put((generation, value + '[文档格式较复杂，预览显示原文；阅读区同样可能显示原文]\n\n' + text, None, None))
                        return
                    spans = None
                else:
                    segments = None
                    if len(text) > 65536:
                        text = text[:65536]
                        value = f'{item.path}  ·  {encoding}  ·  只读\n\n[预览仅显示前 65536 字符；打开文件可阅读完整内容]\n\n' + text
                    spans = prepare_highlight(item.path, text, cancelled=cancelled)
                    # Translate file-relative indices past the header and optional notice.
                    offset = value[:-len(text)].count('\n') if text else value.count('\n')
                    spans = [(tag, f'{int(start.split(".")[0]) + offset}.{start.split(".")[1]}',
                                   f'{int(end.split(".")[0]) + offset}.{end.split(".")[1]}')
                             for tag, start, end in spans]
            except Exception as exc:
                value = f'无法预览：{exc}'
                segments = None
                spans = None
            if not self.closed and generation == self.preview_generation:
                self.preview_results.put((generation, value, segments, spans))
        threading.Thread(target=work, daemon=True, name=f'preview-{generation}').start()

    def context_snapshot(self):
        """Freeze the current, fully loaded source and target for controlled probes."""
        if any(pane.current_path is None or pane.nav_pending or pane.path_error is not None for pane in (self.left, self.right)):
            raise ValueError('双栏尚未完成加载，无法取得操作上下文')
        source = self.active
        target = self.right if source is self.left else self.left
        selected = source.selected()
        return {
            'active_side': 'left' if source is self.left else 'right',
            'source_dir': str(source.current_path),
            'target_dir': str(target.current_path),
            'selected_paths': [str(selected.path)] if selected else [],
        }

    def refresh_pane(self, pane):
        if pane.current_path is not None and not pane.nav_pending:
            pane.navigate(pane.current_path)
        return 'break'

    def focus_theme_selector(self, event=None):
        self.theme_selector.focus_set()
        return 'break'

    def on_theme_chosen(self, event=None):
        self.apply_theme(self.theme_var.get(), persist=True)
        return 'break'

    def apply_workspace_colors(self, widget):
        """Map a widget's original semantic roles without changing its state."""
        if not hasattr(widget, '_file_theme_roles'):
            roles = {}
            try:
                keys = widget.keys()
                for key in ('background', 'foreground', 'activebackground', 'activeforeground',
                            'insertbackground', 'selectbackground', 'selectforeground',
                            'highlightbackground', 'highlightcolor', 'troughcolor'):
                    if key not in keys:
                        continue
                    value = str(widget.cget(key)).lower()
                    role = BASE_ROLES.get(value)
                    if key == 'selectforeground' and value == 'white': role = 'on_selected'
                    if role: roles[key] = role
            except tk.TclError:
                roles = {}
            widget._file_theme_roles = roles
        if widget._file_theme_roles:
            try:
                widget.configure(**{key:self.palette[role] for key, role in widget._file_theme_roles.items()})
            except tk.TclError:
                pass
        for child in widget.winfo_children():
            self.apply_workspace_colors(child)

    def apply_theme(self, name, persist=False):
        if name not in THEMES:
            raise ValueError('未知配色')
        self.theme_name, self.palette = name, THEMES[name]
        self.root._workspace_palette = self.palette
        self.theme_var.set(name)
        configure_workspace_style(self.root, self.palette)
        self.root.option_add('*TCombobox*Listbox.background', self.palette['field'])
        self.root.option_add('*TCombobox*Listbox.foreground', self.palette['text'])
        self.root.option_add('*TCombobox*Listbox.selectBackground', self.palette['selected'])
        self.root.option_add('*TCombobox*Listbox.selectForeground', self.palette['on_selected'])
        self.apply_workspace_colors(self.root)
        if hasattr(self, 'active'): self.set_active(self.active)
        for widget in [getattr(self, 'preview', None), *self._reading_text_widgets()]:
            if widget is None:
                continue
            if getattr(widget, '_markdown_blocks', None) is None:
                if getattr(widget, '_code_spans', None):
                    apply_highlight(widget, widget._code_spans, self.palette)
                continue
            position = widget.yview()[0]
            self.invalidate_markdown_render(widget)
            widget.config(state='normal'); widget.delete('1.0', 'end')
            widget.insert('end', widget._markdown_prefix)
            self.render_markdown_incrementally(widget, widget._markdown_blocks)
            self.apply_workspace_colors(widget)
            widget.config(state='disabled'); widget.yview_moveto(position)
        if persist and self.appearance_path is not None:
            try:
                save_preference(self.appearance_path, name)
            except (OSError, ValueError) as exc:
                self.status.set(f'配色已切换，但保存失败：{exc}')
        elif persist and self.session_store is None:
            self.status.set('配色已切换；标签存储不可用，本次配色不会保存')
        elif persist and self.appearance_path is None:
            self.status.set('配色已切换；原配色记录异常，本次未覆盖')

    def _reading_text_widgets(self):
        result = []
        for frame in getattr(self, 'tabs', {}).values():
            result.extend(child for child in frame.winfo_children() if isinstance(child, tk.Text))
        return result

    def filter_shortcut(self, event):
        if event.widget in (self.active.list, self.active.search):
            return self.active.toggle_filter()

    def run_plugin(self):
        if self.plugin_running:
            messagebox.showwarning('适配插件', '请等待当前插件完成。', parent=self.root)
            return 'break'
        try:
            snapshot = self.context_snapshot()
            target = self.right if self.active is self.left else self.left
            snapshot.update(active_tab_id=self.active.tab_states[self.active.tab_index]['id'],
                            target_tab_id=target.tab_states[target.tab_index]['id'],
                            mode='focus' if self.focus_mode else 'dual')
            context = PluginContext.from_snapshot(snapshot)
            exe = os.environ.get('YAZI_GUI_PLUGIN_RUNNER', '')
            config = os.environ.get('YAZI_GUI_PLUGIN_CONFIG', '')
            runtime = os.environ.get('YAZI_GUI_PLUGIN_RUNTIME', '')
            if not all((exe, config, runtime)):
                raise PluginError('插件运行器未配置，请使用双击启动入口')
            runner = PluginRunner(exe, config, runtime)
            names = runner.discover()
            if not names:
                raise PluginError(f'未发现声明 gui-context-v1 的适配插件。插件目录：{config}')
            name = choose_plugin(self.root, names)
            if not name:
                return 'break'
            if name not in names:
                raise PluginError('插件名称不在可用列表中')
        except (ValueError, OSError, PluginError) as exc:
            messagebox.showerror('适配插件', str(exc), parent=self.root)
            return 'break'
        self.status.set(f'正在运行适配插件：{name}')
        self.plugin_running = True
        def work():
            try:
                result = runner.run(name, context)
                self.plugin_results.put((True, f'插件 {name} 完成：{result}'))
            except Exception as exc:
                self.plugin_results.put((False, f'插件 {name} 失败：{exc}'))
        threading.Thread(target=work, daemon=True, name='gui-plugin').start()
        return 'break'

    def operate_active(self, kind, require_list=False):
        if self.reading.winfo_ismapped() or (require_list and self.root.focus_get() not in (self.left.list, self.right.list)):
            self.status.set('请先聚焦文件列表，再执行跨栏操作')
            return 'break'
        pane = self.active
        item = pane.selected()
        if item is None:
            messagebox.showinfo('文件操作', '请先选择源文件。', parent=self.root)
        else:
            self.start_operation(kind, pane, item.path)
        return 'break'

    def start_operation(self, kind, pane, source, target_dir=None):
        if self.operation_running:
            messagebox.showwarning('文件操作', '请等待当前文件操作完成。', parent=self.root)
            return
        target = self.right if pane is self.left else self.left
        if pane.nav_pending or target.nav_pending or pane.path_error or target.path_error or target.current_path is None:
            messagebox.showerror('文件操作', '请等待两侧目录成功加载后再操作。', parent=self.root)
            return
        # A menu invocation may already have frozen the target directory.
        target_dir = Path(target_dir) if target_dir is not None else target.current_path
        try:
            plan = plan_operation(kind, source, target_dir)
        except OperationError as exc:
            messagebox.showerror('无法准备文件操作', str(exc), parent=self.root)
            return
        label = '复制' if kind == 'copy' else '移动（剪切迁移）'
        size_label = '目录大小需扫描' if plan.is_directory else f'{plan.size} 字节'
        if not messagebox.askyesno('确认' + label, f'{label}所选对象？\n\n源：{plan.source}\n目标：{plan.destination}\n大小：{size_label}\n\n不会覆盖已存在的文件。操作期间请勿通过其他程序重命名或替换源文件及源、目标目录；并发替换保护尚未完成。', parent=self.root, default='no'):
            self.status.set('操作已取消，文件未修改')
            return
        self.status.set(f'正在{label}：{plan.source} → {plan.destination}')
        self.operation_running = True
        def work():
            try:
                result = execute_operation(plan, confirmed=True)
                self.operation_results.put((True, f'{label}完成：{result}', pane, plan.source.parent, target, target_dir))
            except Exception as exc:
                self.operation_results.put((False, f'{label}失败：{exc}', pane, plan.source.parent, target, target_dir))
        threading.Thread(target=work, daemon=True, name='file-operation').start()

    def show_context_menu(self, pane, item, event):
        target = self.right if pane is self.left else self.left
        frozen_target = target.current_path
        callbacks = {
            'open': self.open_file,
            'enter': lambda path: pane.navigate(path),
            'refresh': lambda: self.refresh_pane(pane),
            'comparison_changed': lambda path: self.comparison_status.set(f'比较第一项：{path}' if path else '比较：未选择'),
        }
        if frozen_target is not None and not target.nav_pending and not target.path_error:
            callbacks.update(copy=lambda path: self.start_operation('copy', pane, path, frozen_target), move=lambda path: self.start_operation('move', pane, path, frozen_target))
        ContextMenu(self.root, callbacks, self.comparison).show(event.x_root, event.y_root, item.path if item else None, item.is_dir if item else False)

    def keyboard_context_menu(self, event=None):
        pane = self.active
        class Position: pass
        pos = Position()
        pos.x_root = pane.list.winfo_rootx() + 20
        pos.y_root = pane.list.winfo_rooty() + 20
        self.show_context_menu(pane, pane.selected(), pos)
        return 'break'

    def compare_choose(self):
        item = self.active.selected()
        try:
            if item is None: raise ExternalToolError('请先选择文件或文件夹')
            self.comparison.select_first(item.path)
            self.comparison_status.set(f'比较第一项：{item.path}')
        except ExternalToolError as exc:
            messagebox.showerror('比较', str(exc), parent=self.root)
        return 'break'

    def compare_clear(self):
        self.comparison.clear()
        self.comparison_status.set('比较：未选择')
        return 'break'

    def compare_second(self):
        item = self.active.selected()
        try:
            if item is None: raise ExternalToolError('请先选择比较的第二项')
            self.comparison.compare(item.path)
        except ExternalToolError as exc:
            messagebox.showerror('比较', str(exc), parent=self.root)
        return 'break'

    def set_active(self, pane):
        self.active = pane
        for current in (getattr(self, 'left', None), getattr(self, 'right', None)):
            if current:
                current.config(highlightbackground=self.palette['accent'] if current is pane else self.palette['surface'])
                current.title.config(text=f'{current.side}侧 · 来源' if current is pane else f'{current.side}侧 · 目标',
                                     fg=self.palette['accent'] if current is pane else self.palette['muted'])

    def switch_active_button(self):
        other = self.right if self.active is self.left else self.left
        if self.focus_mode:
            self.active.pack_forget()
            other.pack(side='left', fill='both', expand=True, padx=(0, 5), before=self.preview_frame)
        self.set_active(other)
        other.list.focus_set()
        if self.focus_mode: self.update_preview(other)
        return 'break'

    def switch_pane(self, event):
        if self.panels.winfo_ismapped() and event.widget in (self.left.list, self.right.list):
            return self.switch_active_button()

    def switch_pane_shortcut(self, event=None):
        if self.panels.winfo_manager() == 'pack':
            return self.switch_active_button()
        return 'break'

    def open_file(self, path):
        key = str(path)
        if key in self.tabs:
            self.notebook.select(self.tabs[key]); self.show_reading(); return
        if path.suffix.casefold() in ('.md', '.markdown'):
            self.open_markdown(path, key)
            return
        frame = tk.Frame(self.notebook, bg=PANEL)
        tk.Label(frame, text=f'{path}   ·   只读', bg=PANEL, fg=MUTED, anchor='w').pack(fill='x', padx=8, pady=5)
        text = tk.Text(frame, wrap='none', bg='#111e2d', fg=FG, insertbackground=FG, relief='flat', font=('Consolas', 11))
        bar = ttk.Scrollbar(frame, orient='vertical', command=text.yview, style='File.Vertical.TScrollbar'); text.configure(yscrollcommand=bar.set); bar.pack(side='right', fill='y'); text.pack(fill='both', expand=True)
        text.insert('1.0', '正在读取…')
        text.configure(state='disabled')
        self.notebook.add(frame, text=path.name); self.tabs[key] = frame; self.notebook.select(frame)
        self.apply_workspace_colors(frame)
        self.status.set(f'只读打开：{path}'); self.show_reading()
        def work():
            try:
                cancelled = lambda: self.closed or self.tabs.get(key) is not frame
                content, encoding = read_preview(path)
                if cancelled(): return
                spans = prepare_highlight(path, content, cancelled=cancelled)
                if not cancelled(): self.reading_results.put((key, frame, text, content, None, spans))
            except Exception as exc:
                self.reading_results.put((key, frame, text, f'无法阅读 {path.name}：{exc}', False, None))
        threading.Thread(target=work, daemon=True, name='code-reading').start()

    def open_markdown(self, path, key):
        frame = tk.Frame(self.notebook, bg=PANEL)
        tk.Label(frame, text=f'{path}   ·   Markdown 只读', bg=PANEL, fg=MUTED, anchor='w').pack(fill='x', padx=8, pady=5)
        widget = tk.Text(frame, wrap='word', bg='#111e2d', fg=FG, relief='flat', font=('Microsoft YaHei UI', 10))
        bar = ttk.Scrollbar(frame, orient='vertical', command=widget.yview, style='File.Vertical.TScrollbar')
        widget.configure(yscrollcommand=bar.set); bar.pack(side='right', fill='y'); widget.pack(fill='both', expand=True)
        widget.insert('1.0', '正在读取 Markdown…'); widget.config(state='disabled')
        self.notebook.add(frame, text=path.name); self.tabs[key] = frame; self.notebook.select(frame)
        self.apply_workspace_colors(frame)
        self.show_reading()
        def work():
            try:
                source, encoding = read_preview(path)
                cancelled = lambda: self.closed or self.tabs.get(key) is not frame
                if cancelled(): return
                fallback = '[文档较长或格式复杂，为保持流畅显示完整原文；富内容未渲染]\n\n' + source
                if len(source) > 65536:
                    self.reading_results.put((key, frame, widget, fallback, None, None)); return
                loading = text_while_loading(source)
                if cancelled(): return
                if len(loading) > MAX_MARKDOWN_SEGMENTS:
                    self.reading_results.put((key, frame, widget, fallback, None, None)); return
                self.reading_results.put((key, frame, widget, '', loading, None))
                blocks = prepare_markdown(source, document_path=path,
                                          cancelled=cancelled)
                if cancelled(): return
                cells = sum(sum(len(row) for row in block.get('rows', ()))
                            for block in blocks if isinstance(block, dict) and block.get('kind') == 'table')
                if len(blocks) > MAX_MARKDOWN_SEGMENTS or cells > 400:
                    self.reading_results.put((key, frame, widget, fallback, None, None)); return
                self.reading_results.put((key, frame, widget, '', blocks, None))
            except Exception as exc:
                self.reading_results.put((key, frame, widget, f'无法阅读 {path.name}：{exc}', None, None))
        threading.Thread(target=work, daemon=True, name='markdown-reading').start()

    def show_reading(self):
        self.panels.pack_forget(); self.reading.pack(fill='both', expand=True)
        self.mode_button.config(text='返回文件列表 (Ctrl+M)')

    def show_panels(self):
        self.reading.pack_forget(); self.panels.pack(fill='both', expand=True)
        if self.focus_mode:
            self.toggle_focus_mode()
        else:
            self.mode_button.config(text='单栏预览 (Ctrl+M)')
        self.active.list.focus_set()

if __name__ == '__main__':
    start = Path.cwd()
    left = Path(sys.argv[1]) if len(sys.argv) > 1 else start
    right = Path(sys.argv[2]) if len(sys.argv) > 2 else start
    root = tk.Tk(); App(root, left, right); root.mainloop()
