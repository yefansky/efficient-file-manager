"""A deliberately read-only Windows file manager vertical slice."""
import os
import io
import ctypes
import sys
import queue
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Callable
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog, filedialog
from pathlib import Path
from core import MAX_PREVIEW_BYTES, locate, read_preview
from large_markdown import fast_tables, MARKDOWN_BYTES
from yazi_service import YaziDirectoryService
from file_operations import plan_operation, execute_operation, OperationError, CrossVolumeMoveResult
from windows_file_actions import write_clipboard, read_clipboard, clear_if_unchanged, perform, ShellOperationError
from context_menu import ContextMenu, ComparisonSelection, ExternalToolError, open_console
from rename_entry import RenameDialog, RenameError, names_text, rename_path
from open_here import OpenHereError, OpenHereManager, OpenHereStore, refresh_tools_async
from plugin_context.contract import PluginContext
from plugin_context.runner import PluginRunner, PluginError
from session_store import SessionStore, SessionError, SessionLocked
from tab_exchange import export_data, write_exchange, read_exchange, merge_import
from markdown_preview import markdown_segments, prepare_markdown, text_while_loading, render_markdown
from readonly_text import install_readonly_selection
from preview_registry import PreviewResult, builtin_registry
from external_drag import register_external_drag
import code_theme
from code_highlight import LEXERS, prepare_highlight, apply_highlight
from html_preview import render_html_preview
from interactive_html import InteractiveHtmlHost, MAX_LOCAL_RESOURCE_BYTES
from tabular_preview import TabularPreview
from tk_lifetime import keep_on_ui_thread
from zoom import ZoomController
from workspace_ui import (AddressTrail, DirectoryPreview, DirectoryTabs, Heading, INSET,
                          PreviewHeading, RowMargins, command as tool_button,
                          fit_toolbar, hint, refresh_art, signature, style_filter, style_role, style_tools)
from folder_shelf import FolderShelf, WorkspaceList, ViewSwitch
from folder_search import attach_folder_search
from themes import THEMES, DEFAULT_THEME, BASE_ROLES, load_preference, save_preference
from vcs_status import scan_directory, STATUS_ICONS
from shortcut_settings import DEFAULTS, ShortcutDialog, ShortcutError, ShortcutStore, display_shortcuts, relabel_shortcuts, tk_sequences
from fs_watch import DirectoryWatcher
from windows_identity import (APP_USER_MODEL_ID, apply_windows_window_identity, brand_icon_path,
                              read_window_app_properties, set_windows_app_identity)

BG = '#101a2a'
PANEL = '#18273a'
FG = '#e6edf7'
MUTED = '#9bacbf'
ACCENT = '#50c9bb'
REFRESH_DEBOUNCE_MS = 180

# Rich rendering uses bounded background parsing and cancellable Tk batches.
# The text reader still enforces its separate 2 MiB file-size limit.
MAX_MARKDOWN_SEGMENTS = 12000
MAX_MARKDOWN_CHARS = 512 * 1024
MARKDOWN_SKELETON_CHARS = 3072
PREVIEW_DEBOUNCE_MS = 38


@dataclass(frozen=True)
class PreviewUpdate:
    """A worker result. Optional refinement starts only after the first paint."""
    value: str | DirectoryPreview | PreviewResult
    segments: list | None = None
    spans: list | None = None
    refine: Callable | None = None

def markdown_plain_fallback(source, notice):
    """Preserve extreme documents while sharing the cancellable Tk scheduler."""
    return [(notice, ())] + [(source[i:i + 2048], ()) for i in range(0, len(source), 2048)]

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
    for axis in ('Vertical', 'Horizontal'):
        key = f'File.{axis}.TScrollbar'
        style.configure(key, lightcolor=p['control'], darkcolor=p['control'], arrowsize=12)
        style.map(key, background=[('active', p['border']), ('!active', p['control'])])
    return style


class FlowRow(tk.Frame):
    """Keep actions visible at narrow widths and larger text sizes."""
    def __init__(self, parent, **kwargs):
        super().__init__(parent, height=1, **kwargs)
        self.pack_propagate(False)
        self.items = []
        self._layout_job = None
        self.bind('<Configure>', self._schedule_layout, add='+')
        self.bind('<Destroy>', self._cancel_layout, add='+')

    def _cancel_layout(self, event):
        if event.widget is self and self._layout_job is not None:
            try: self.after_cancel(self._layout_job)
            except tk.TclError: pass
            self._layout_job = None

    def add(self, widget):
        self.items.append(widget)
        widget.bind('<Configure>', self._schedule_layout, add='+')
        self._schedule_layout()
        return widget

    def _schedule_layout(self, event=None):
        if self._layout_job is None:
            self._layout_job = self.after_idle(self._layout)

    def _layout(self):
        self._layout_job = None
        if not self.winfo_exists() or not self.items:
            return
        available = self.winfo_width()
        if available <= 1:
            return
        gap = 4
        visible = fit_toolbar(self, available, gap)
        x = y = line_height = 0
        row = []

        def place_row():
            shift = 0
            for child, left, width, height in row:
                if getattr(child, '_right_group', False):
                    shift = max(0, available-row[-1][1]-row[-1][2])
                left += shift
                child.place(x=left, y=y+(line_height-height)//2, width=width, height=height)
            row.clear()

        for widget in visible:
            width = min(available, widget.winfo_reqwidth())
            height = widget.winfo_reqheight()
            if x and x + width > available:
                place_row()
                y += line_height + gap
                x = line_height = 0
            row.append((widget, x, width, height))
            x += width + (16 if widget is self.items[0] else gap)
            line_height = max(line_height, height)
        place_row()
        required = y + line_height
        if int(self.cget('height')) != required:
            self.configure(height=required)

# Stable, cached text icons; no per-file Windows shell icon extraction.
ICON_BY_SUFFIX = {**dict.fromkeys(('.py','.rs','.js','.ts','.tsx','.jsx','.c','.cpp','.h','.cs','.java','.lua','.go','.sh','.ps1','.bat','.html','.css','.json','.toml','.yaml','.yml'), '‹›'), **dict.fromkeys(('.txt','.md','.log','.ini','.csv'), '▤'), **dict.fromkeys(('.png','.jpg','.jpeg','.gif','.webp','.bmp','.svg'), '▧'), **dict.fromkeys(('.mp3','.wav','.flac','.ogg','.mp4','.mkv','.mov'), '♪'), **dict.fromkeys(('.zip','.7z','.rar','.tar','.gz'), '▣'), **dict.fromkeys(('.pdf','.doc','.docx','.xls','.xlsx','.ppt','.pptx','.tab'), '▥')}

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
        super().__init__(parent, bg=PANEL, width=1, height=1, highlightthickness=1, highlightbackground=PANEL)
        # The panes share available width instead of expanding to fit labels.
        self.pack_propagate(False)
        self.app, self.side = app, side
        self.entries, self.matches, self.match_index = [], [], 0
        self.visible_indices = []
        self.filter_active = False
        self.search_generation = 0
        self.search_pending = False
        self.search_job = None
        self._query_during_load = False
        self._nav_moves = []
        self.current_path = None
        self.path_error = None
        self.nav_generation = 0
        self.nav_pending = False
        self.refresh_generation = 0
        self.refresh_inflight = False
        self.refresh_inflight_listing = False
        self.refresh_again = False
        self.refresh_again_listing = False
        self.refresh_need_listing = False
        self._refresh_tail_dirs = []
        self._listing_rename = None
        self.status_generation = 0
        self.vcs_status = {}
        self.row_epoch = 0
        self.tab_states = [{'id': uuid.uuid4().hex, 'path': Path(start), 'selected': None, 'name': None, 'pinned': False}]
        self.tab_index = 0
        self.tab_switching = False
        header = tk.Frame(self, bg=PANEL)
        header.pack(fill='x', padx=INSET, pady=(12, 8))
        self.title = tk.Label(header, bg=PANEL, fg=ACCENT, font=('Microsoft YaHei UI', 9, 'bold'), padx=8, pady=4, bd=0)
        self.title.pack(side='left', pady=4, padx=(0, 8))
        tab_actions = self.tab_actions = tool_button(tk.Menubutton(header, text='标签 ▾', relief='flat', bg=PANEL, fg=FG, takefocus=True), 'more', True)
        tab_menu = tk.Menu(tab_actions, tearoff=False)
        tab_menu.add_command(label='新建标签 (Ctrl+T)', command=self.new_tab)
        tab_menu.add_command(label='关闭标签 (Ctrl+W)', command=self.close_tab)
        tab_menu.configure(postcommand=lambda: [tab_menu.entryconfigure(i, label=self.app.shortcut_text(label)) for i, label in enumerate(('新建标签 (Ctrl+T)', '关闭标签 (Ctrl+W)'))])
        tab_actions.configure(menu=tab_menu)
        tab_actions.pack(side='right', padx=(4, 0))
        drive_row = self.path_row = tk.Frame(self, bg=PANEL)
        self.up_button = tool_button(tk.Button(drive_row, text='↑ 上级 (Alt+↑)', command=self.up, relief='flat'), 'up', True)
        self.up_button.pack(side='left', padx=(6, 2))
        self.drive = ttk.Combobox(drive_row, state='readonly', width=4, font=('Microsoft YaHei UI', 10), values=self.available_drives(), style='File.TCombobox')
        self.drive.pack(side='left', padx=(0, 8)); self.drive.bind('<<ComboboxSelected>>', self.choose_drive)
        self.drive.bind('<FocusIn>', self.activate)
        self.app.bind_selector_exit(self.drive)
        self.drive.bind('<BackSpace>', lambda event: self.app.workspace_backspace(event, self))
        self.tab_bar = DirectoryTabs(self, style='File.TNotebook')
        self.heading = Heading(self,header)
        self.heading.pack(side='left',fill='x',expand=True)
        self.tab_bar.add(tk.Frame(self.tab_bar), text=self.tab_label(Path(start)))
        self.tab_bar.on_select = self.change_tab
        self.tab_bar.bind('<Button-3>', self.tab_context_menu)
        self.tab_bar.bind('<Double-Button-1>', self.tab_double_click)
        self.tab_bar.bind('<ButtonPress-1>', self.tab_drag_start, add='+')
        self.tab_bar.bind('<ButtonRelease-1>', self.tab_drag_end, add='+')
        self._tab_drag = None
        self.tab_menu = tk.Menu(self.tab_bar, tearoff=False)
        self.path = tk.StringVar(value=str(start))
        self.path_entry = tk.Entry(self, textvariable=self.path, bd=0, highlightthickness=0, bg='#0d1928', fg=FG, insertbackground=FG, relief='flat', font=('Microsoft YaHei UI', 10))
        drive_row.pack(fill='x', padx=INSET)
        self.path_entry.pack(in_=drive_row, side='left', fill='x', expand=True, padx=(0, INSET), ipady=6)
        self.path_entry.bind('<Return>', self.submit_path)
        self.path_entry.bind('<FocusIn>', self.activate)
        self.path_entry.bind('<Button-3>', self.app.path_context_menu)
        self.trail = AddressTrail(self)
        self.trail.bind('<Button-3>', self.app.path_context_menu)
        self.error_text = tk.StringVar(value='')
        error_label = tk.Label(self, textvariable=self.error_text, bg=PANEL, fg='#ffb4a9', anchor='w', wraplength=400)
        def show_error(*_):
            if self.error_text.get():
                error_label.pack(before=area, fill='x', padx=12)
            else:
                error_label.pack_forget()
        self._error_trace = self.error_text.trace_add('write', show_error)
        self.columns = tk.Frame(self, bg=PANEL)
        self.show_columns()
        column = dict(fg=MUTED, bg=PANEL, font=('Microsoft YaHei UI', 9), bd=0, padx=0, pady=0)
        self.column_name = tk.Label(self.columns, text='名称', anchor='w', **column)
        self.column_name.pack(side='left')
        self.column_count = tk.Label(self.columns, anchor='e', **column)
        self.column_count.pack(side='right', fill='x', expand=True)
        area = tk.Frame(self, bg=PANEL)
        area.pack(fill='both', expand=True, padx=INSET)

        self.list = WorkspaceList(area, bd=0, bg='#111e2d', fg=FG, selectbackground='#24596a', selectforeground='white', activestyle='none', relief='flat', font=('Microsoft YaHei UI', 12), exportselection=False, selectmode='extended')
        bar = ttk.Scrollbar(area, orient='vertical', command=self.list.yview, style='File.Vertical.TScrollbar'); self.list.configure(yscrollcommand=bar.set); bar.pack(side='right', fill='y'); self.list.pack(fill='both', expand=True)
        self.list.bind('<FocusIn>', self.activate); self.list.bind('<Button-1>', self.activate)
        self.list.bind('<Double-Button-1>', self.open_selected); self.list.bind('<Return>', self.open_selected)
        # An explicit widget-level binding wins over generic KeyPress, the Tk
        # class bindings and the root's read-view Backspace handler.
        self.list.bind('<BackSpace>', self.on_list_backspace)
        self.list.bind('<KeyPress>', self.on_list_key)
        self.list.bind('<<ListboxSelect>>', self.selection_changed)
        self.list.bind('<ButtonRelease-1>', self.selection_changed)
        self.list.bind('<Button-3>', self.context_click)
        for sequence, action in (('<Control-c>', 'copy'), ('<Control-x>', 'cut'), ('<Control-v>', 'paste'), ('<Delete>', 'recycle'), ('<Shift-Delete>', 'delete')):
            self.list.bind(sequence, lambda event, a=action: self.app.daily_file_action(self, a))
        register_external_drag(self)
        bottom = tk.Frame(self, bg=PANEL); bottom.pack(side='bottom', fill='x', padx=INSET, pady=(8, INSET), before=area)
        search_row = self.search_row = tk.Frame(bottom, bg=PANEL); search_row.pack(fill='x')
        self.find_icon = tk.Label(search_row, text='查找', bg=PANEL, fg=MUTED, padx=7, pady=4, compound='left')
        self.find_icon.pack(side='left', fill='y', padx=(4, 0))
        self.count = tk.Label(search_row, text='', fg=ACCENT, bg='#263b50', padx=0, bd=0,
                              font=('Microsoft YaHei UI', 9))
        self.count.pack(side='right', padx=(0, 4))
        self.query = tk.StringVar()
        self._query_trace = self.query.trace_add('write', self.on_query)
        self.search = tk.Entry(search_row, textvariable=self.query, font=('Microsoft YaHei UI', 10), bg='#0d1928', fg=FG, insertbackground=FG, relief='flat')
        self.search.pack(side='left', fill='x', expand=True, padx=(0, 3), ipady=7)
        self.search.bind('<FocusIn>', self.activate)
        self.search.bind('<Escape>', self.clear_search); self.search.bind('<Return>', self.open_selected)
        self.search.bind('<Down>', lambda e: self.move_match(1)); self.search.bind('<Up>', lambda e: self.move_match(-1))
        self.filter_button = tk.Button(search_row, text='过滤 (Ctrl+S)', command=self.toggle_filter, relief='flat', bg='#263b50', fg=FG)
        self.filter_button.pack(side='right', before=self.count, padx=(0, 14))
        tool_button(self.filter_button,'filter',True)
        self.shelf = FolderShelf(self, area, bar)
        self.margins = RowMargins(self, area, bar)
        self.navigate(start)

    def destroy(self):
        # Tcl variable traces own their callbacks independently of the widgets.
        # Release them while the interpreter is still on its owner thread.
        self._cancel_search()
        self.query.trace_remove('write', self._query_trace)
        self.error_text.trace_remove('write', self._error_trace)
        super().destroy()

    def show_columns(self, **options):
        self.columns.pack(fill='x', padx=INSET, pady=(12, 4), **options)

    def activate(self, event=None):
        self.app.set_active(self)

    @property
    def file_view(self):
        return self.shelf if self.shelf.enabled else self.list

    def submit_path(self, event=None):
        # Hand off on the initiating keystroke. A late directory result must
        # never take focus from a search box or another pane.
        self.activate()
        self.navigate(self.path.get())
        self.list.focus_set()
        return 'break'

    def navigate(self, path, *, load_existing=False):
        if self.current_path is not None and self.path_key(path) == self.path_key(self.current_path):
            load_existing = True
        index = None if load_existing else self.find_tab(path, exclude=self.tab_index)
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
        if (state.get('pinned') and state.get('lock_mode', 'fixed') != 'changeable' and self.current_path is not None
                and self.path_key(path) != self.path_key(state['path'])):
            self.new_tab(path)
            return True
        self.nav_generation += 1
        self.nav_pending = True
        self._nav_moves.clear()
        self._query_during_load = False
        self._cancel_search()
        self.nav_load_existing = load_existing
        generation = self.nav_generation
        if self.current_path is not None and self.path.get() != str(self.current_path):
            self.path.set(str(self.current_path))
        self.error_text.set('')
        self.app.status.set(f'{self.side}侧正在读取：{path}')
        self.app.submit_navigation(self, generation, path)
        self.margins.refresh()
        if self.shelf.enabled:
            self.shelf.draw()
        return True

    def finish_navigation(self, generation, result, error):
        if generation != self.nav_generation:
            return
        self.nav_pending = False
        moves, self._nav_moves = self._nav_moves, []
        new_query = self._query_during_load and self.query.get()
        if error is not None:
            self.path_error = f'{self.side}侧无法打开目录：{error}'
            self.error_text.set(self.path_error)
            self.app.status.set(self.path_error)
            if self.current_path is not None:
                self.path.set(str(self.current_path))
            if self.query.get():
                self.on_query()
            self.shelf.sync()
            return
        resolved, entries = result
        same_directory = self.current_path is not None and self.path_key(resolved) == self.path_key(self.current_path)
        previous = None
        keep_query = ''
        keep_filter = False
        if same_directory:
            selected = self.selected()
            remembered = getattr(self, '_last_list_selection', None)
            if selected is not None:
                previous = (selected.path, [self.entries[i].path for i in self.visible_indices])
            elif remembered and remembered[0] == self.path_key(self.current_path):
                previous = (remembered[1], [self.entries[i].path for i in self.visible_indices])
            keep_query = self.query.get()
            keep_filter = self.filter_active
            entries = self.ordered_refresh_entries(self.entries, entries)
        else:
            self._refresh_tail_dirs = []
            self._listing_rename = None
        existing = None if self.nav_load_existing else self.find_tab(resolved, exclude=self.tab_index)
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
        self.tab_states[self.tab_index].pop('_duplicate', None)
        self.path_error = None
        self.error_text.set('')
        self.current_path = resolved; self.path.set(str(resolved)); self.entries = entries
        self.drive.set(resolved.anchor if resolved.anchor in self.drive['values'] else '')
        self.trail.paint()
        self.vcs_status = {}
        self.tab_states[self.tab_index]['path'] = resolved
        self.tab_bar.tab(self.tab_index, text=self.state_label(self.tab_states[self.tab_index]))
        self.filter_active = False
        if not same_directory:
            self.filter_button.config(text=self.app.shortcut_text('过滤 (Ctrl+S)'))
            style_filter(self)
        self.visible_indices = list(range(len(entries)))
        self.render_entries()
        self.app.submit_vcs_status(self, generation, resolved)
        self.app.sync_directory_watches()
        if new_query:
            # A search typed while this directory was loading belongs to the
            # new entries. Never replace it with the old tab's saved cursor.
            self.on_query()
            if self is getattr(self.app, 'active', None):
                self.show_location()
            self.app.schedule_session_save()
            return
        if same_directory and keep_query:
            self.query.set(keep_query)
        else:
            self.query.set('')
        saved = str(previous[0]) if previous else self.tab_states[self.tab_index].get('selected')
        restored = False
        if saved is not None:
            saved_name = Path(saved).name
            for index, entry in enumerate(self.entries):
                if entry.name == saved_name and str(entry.path) == saved:
                    self.list.selection_set(index + 1); self.list.activate(index + 1); self.list.selection_anchor(index + 1); self.list.see(index + 1); restored = True; break
        if previous and not restored and previous[0] in previous[1]:
            old_index = previous[1].index(previous[0])
            candidates = previous[1][old_index + 1:] + list(reversed(previous[1][:old_index]))
            # Both snapshots are of this same directory. Hashing every Path on
            # Windows would parse and normalize every component on the UI thread.
            current = {entry.name: index + 1 for index, entry in enumerate(self.entries)}
            row = next((current[path.name] for path in candidates if path.name in current), None)
            if row is not None:
                self.list.selection_set(row); self.list.activate(row); self.list.selection_anchor(row); self.list.see(row)
        if moves and self.list.size():
            rows = self.list.curselection()
            minimum = 1 if self.shelf.enabled and entries else 0
            row = rows[0] if rows else (minimum if self.shelf.enabled else None)
            for delta in moves:
                row = min(self.list.size()-1, max(minimum, row + delta if row is not None else 1))
            self.list.selection_clear(0, 'end')
            self.list.selection_set(row); self.list.activate(row)
            self.list.selection_anchor(row); self.list.see(row)
        if same_directory and keep_query:
            if keep_filter:
                self.filter_active = True
                self.filter_button.config(text=self.app.shortcut_text('显示全部 (Ctrl+S)'))
                style_filter(self)
            self.on_query()
            if previous:
                self.reselect_visible_path(previous[0])
        if self is getattr(self.app, 'active', None):
            self.show_location()
        self.selection_changed()
        self.app.schedule_session_save()

    def ordered_refresh_entries(self, previous, listed):
        if not previous:
            self._refresh_tail_dirs = []
            self._listing_rename = None
            return listed
        key = self.path_key
        listed_by_key = {key(entry.path): entry for entry in listed}
        rename = self._listing_rename
        rename_from = key(rename[0]) if rename else None
        rename_to = key(rename[1]) if rename else None
        previous_keys = []
        seen = set()
        for entry in previous:
            item_key = key(entry.path)
            if rename_from is not None and item_key == rename_from:
                item_key = rename_to
            if item_key in seen:
                continue
            previous_keys.append(item_key)
            seen.add(item_key)
        surviving = []
        surviving_keys = set()
        for item_key in previous_keys:
            entry = listed_by_key.get(item_key)
            if entry is None:
                continue
            surviving.append(entry)
            surviving_keys.add(item_key)
        newcomers = [entry for entry in listed if key(entry.path) not in surviving_keys]
        new_files = sorted((entry for entry in newcomers if not entry.is_dir),
                           key=lambda entry: entry.name.casefold())
        new_dirs = sorted((entry for entry in newcomers if entry.is_dir),
                          key=lambda entry: entry.name.casefold())
        tail_keys = set(self._refresh_tail_dirs)
        if rename_from in tail_keys:
            tail_keys.discard(rename_from)
            if rename_to:
                tail_keys.add(rename_to)
        body, tail = [], []
        for entry in surviving:
            if entry.is_dir and key(entry.path) in tail_keys:
                tail.append(entry)
            else:
                body.append(entry)
        self._refresh_tail_dirs = [key(entry.path) for entry in tail + new_dirs]
        self._listing_rename = None
        return body + new_files + tail + new_dirs

    def reselect_visible_path(self, path):
        target = str(path)
        name = Path(path).name
        for row, index in enumerate(self.visible_indices, 1):
            entry = self.entries[index]
            if entry.name == name and str(entry.path) == target:
                self.list.selection_clear(0, 'end')
                self.list.selection_set(row)
                self.list.activate(row)
                self.list.selection_anchor(row)
                self.list.see(row)
                return True
        return False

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
        if self.nav_pending and self.current_path is None:
            return  # Passing through a loading tab must not erase its saved row.
        if self.current_path is not None:
            state['path'] = self.current_path
        selected = self.selected()
        state['selected'] = str(selected.path) if selected else None

    def new_tab(self, path=None, *, duplicate_index=None):
        self.activate()
        empty = not self.tab_states
        duplicate = path is None or duplicate_index is not None
        if duplicate:
            index = self.tab_index if duplicate_index is None else duplicate_index
            path = self.tab_states[index]['path'] if self.tab_states else Path('C:\\')
            if index == self.tab_index and self.current_path is not None:
                path = self.current_path
        path = Path(path)
        index = None if duplicate else self.find_tab(path)
        if index is not None:
            self.tab_bar.select(index)
            self.app.status.set(f'已切换到已有标签：{path}')
            return 'break'
        self.tab_states.append({'id': uuid.uuid4().hex, 'path': path, 'selected': None, 'name': None, 'pinned': False, '_new': True, '_duplicate': duplicate})
        self.tab_bar.add(tk.Frame(self.tab_bar), text=self.tab_label(path))
        self.tab_bar.select(len(self.tab_states) - 1)
        if empty:
            self.tab_index = 0
            self.load_tab(0)
        self.activate()
        return 'break'

    def tab_context_menu(self, event):
        try:
            index = self.tab_bar.index(f'@{event.x},{event.y}')
        except tk.TclError:
            return 'break'
        self.activate()
        self.list.focus_set()
        menu = self.tab_menu
        menu.delete(0, 'end')
        state = self.tab_states[index]
        mode = state.get('lock_mode') or ('fixed' if state.get('pinned') else None)
        menu.add_command(label=self.app.shortcut_text('复制此标签 (Ctrl+T)'), command=lambda: self.new_tab(duplicate_index=index))
        menu.add_command(label='重命名/锁定此标签…', command=lambda: self.rename_lock_tab(index))
        menu.add_command(label=('✓ ' if mode == 'fixed' else '') + '锁定此标签', command=lambda: self.set_tab_lock(index, None if mode == 'fixed' else 'fixed'))
        menu.add_command(label=('✓ ' if mode == 'changeable' else '') + '锁定此标签（可更改文件夹）', command=lambda: self.set_tab_lock(index, None if mode == 'changeable' else 'changeable'))
        menu.add_separator()
        menu.add_command(label='复制此标签到对面 (Ctrl+Shift+Y)', command=lambda: self.transfer_tab(index, copy=True))
        menu.add_separator()
        menu.add_command(label='导出标签…', command=lambda: self.app.export_tabs(self))
        menu.add_command(label='导出标签（两侧面板）…', command=lambda: self.app.export_tabs(self, both=True))
        menu.add_command(label='导入标签（保留现有标签）…', command=lambda: self.app.import_tabs(self))
        menu.add_command(label='导入标签（替换现有标签）…', command=lambda: self.app.import_tabs(self, replace=True))
        menu.add_separator()
        menu.add_command(label=self.app.shortcut_text('关闭此标签 (Ctrl+W)'), command=lambda: self.close_tab_at(index))
        menu.add_command(label='关闭所有标签 (Ctrl+Shift+W)', command=lambda: self.close_all_tabs(index))
        menu.add_command(label='关闭重复的标签', command=self.close_duplicate_tabs)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()
        return 'break'

    def set_tab_lock(self, index, mode):
        state = self.tab_states[index]
        state['pinned'] = mode is not None
        state['lock_mode'] = mode
        state['lock_root'] = str(state['path']) if mode else None
        self.tab_bar.tab(index, text=self.state_label(state))
        self.app.schedule_session_save()
        self.app.status.set('标签锁定状态已更新')
        return 'break'

    def tab_double_click(self, event):
        # The second press must not leave a pending drag for the release event.
        self._tab_drag = None
        try:
            index = self.tab_bar.index(f'@{event.x},{event.y}')
        except tk.TclError:
            return 'break'
        return self.close_tab_at(index)

    def tab_drag_start(self, event):
        try:
            index = self.tab_bar.index(f'@{event.x},{event.y}')
            self._tab_drag = (self.tab_states[index]['id'], event.x_root, event.y_root)
            self.activate()
            self.list.focus_set()
        except (tk.TclError, IndexError):
            self._tab_drag = None

    def tab_drag_end(self, event):
        drag, self._tab_drag = self._tab_drag, None
        if not drag: return
        if abs(event.x_root-drag[1]) + abs(event.y_root-drag[2]) < 8:
            state = self.tab_states[self.tab_index]
            if state['id'] == drag[0] and state.get('lock_mode') == 'changeable' and state.get('lock_root') and self.path_key(state['path']) != self.path_key(state['lock_root']):
                self.navigate(state['lock_root'], load_existing=True)
            return
        index = next ( (i for i, s in enumerate(self.tab_states) if s['id'] == drag[0]), None )
        if index is None: return
        for target in (self.app.left, self.app.right):
            bar = target.tab_bar
            if not bar.winfo_ismapped(): continue
            x, y = event.x_root-bar.winfo_rootx(), event.y_root-bar.winfo_rooty()
            if 0 <= x < bar.winfo_width() and 0 <= y < bar.winfo_height():
                try:
                    position = bar.index(f'@{x},{y}')
                    box = bar.bbox(position)
                    if box and x > box[0] + box[2] / 2: position += 1
                except tk.TclError:
                    position = len(target.tab_states)
                self.transfer_tab(index, target=target, position=position)
                return 'break'

    def transfer_tab(self, index, *, copy=False, target=None, position=None):
        target = target or (self.app.right if self is self.app.left else self.app.left)
        if not 0 <= index < len(self.tab_states): return 'break'
        if target is self:
            position = len(self.tab_states) if position is None else position
            if position > index: position -= 1
            if position == index: return 'break'
            selected_id = self.tab_states[self.tab_index]['id']
            self.tab_switching = True
            state = self.tab_states.pop(index)
            self.tab_states.insert(position, state)
            self.tab_bar.insert(position, self.tab_bar.tabs()[index])
            self.tab_index = next(i for i, s in enumerate(self.tab_states) if s['id'] == selected_id)
            self.tab_switching = False
        else:
            if not copy and len(self.tab_states) == 1:
                self.app.status.set('每侧至少保留一个标签，无法移动最后一个标签')
                return 'break'
            if index == self.tab_index: self.save_tab()
            state = dict(self.tab_states[index])
            state.pop('_new', None); state.pop('_duplicate', None)
            if copy: state['id'] = uuid.uuid4().hex
            position = len(target.tab_states) if position is None else position
            target.save_tab()
            target.tab_switching = True
            target.tab_states.insert(position, state)
            target.tab_bar.insert('end' if position == len(target.tab_states)-1 else position, tk.Frame(target.tab_bar), text=target.state_label(state))
            target.tab_index = position
            target.tab_bar.select(position)
            target.tab_switching = False
            if not copy:
                selected = self.tab_states[self.tab_index]['id']
                self.tab_switching = True
                self.tab_bar.forget(index)
                del self.tab_states[index]
                self.tab_index = next((i for i, s in enumerate(self.tab_states) if s['id'] == selected), min(index, len(self.tab_states)-1))
                self.tab_bar.select(self.tab_index)
                self.tab_switching = False
                if selected == state['id']: self.load_tab(self.tab_index)
            target.load_tab(position)
            if self.app.focus_mode and target is not self.app.active:
                self.app.switch_active_button()
            else:
                target.activate()
                target.list.focus_set()
        self.app.schedule_session_save()
        return 'break'

    def rename_lock_tab(self, index):
        state = self.tab_states[index]
        class RenameLockDialog(simpledialog.Dialog):
            def body(dialog, parent):
                tk.Label(parent, text='标签别名（留空使用目录名）').grid(row=0, column=0, sticky='w')
                dialog.name = tk.Entry(parent, width=36)
                dialog.name.insert(0, state.get('name') or '')
                dialog.name.grid(row=1, column=0, sticky='ew')
                tk.Label(parent, text='锁定方式').grid(row=2, column=0, sticky='w')
                dialog.mode = ttk.Combobox(parent, state='readonly', values=('不锁定', '锁定目录', '锁定但可更改文件夹'))
                mode = state.get('lock_mode') or ('fixed' if state.get('pinned') else None)
                dialog.mode.current({None: 0, 'fixed': 1, 'changeable': 2}[mode])
                dialog.mode.grid(row=3, column=0, sticky='ew')
                return dialog.name
            def validate(dialog):
                if len(dialog.name.get().strip()) > 255:
                    messagebox.showerror('重命名标签', '别名不能超过 255 个字符。', parent=dialog)
                    return False
                return True
            def apply(dialog):
                dialog.result = (dialog.name.get().strip() or None, (None, 'fixed', 'changeable')[dialog.mode.current()])
        result = RenameLockDialog(self.app.root, title='重命名/锁定标签').result
        if result is None: return
        name, mode = result
        old_mode = state.get('lock_mode') or ('fixed' if state.get('pinned') else None)
        state['name'] = name
        if mode != old_mode: self.set_tab_lock(index, mode)
        self.tab_bar.tab(index, text=self.state_label(state))
        self.app.schedule_session_save()

    def rename_tab(self, index):
        state = self.tab_states[index]
        name = simpledialog.askstring('重命名标签', '输入标签别名（留空恢复目录名称）：',
                                      initialvalue=state.get('name') or '', parent=self.app.root)
        if name is None:
            return
        name = name.strip()
        if len(name) > 255 or '\x00' in name:
            messagebox.showerror('重命名标签', '别名不能超过 255 个字符或包含空字符。', parent=self.app.root)
            return
        state['name'] = name or None
        self.tab_bar.tab(index, text=self.state_label(state))
        self.app.schedule_session_save()
        self.app.status.set('标签别名已更新' if name else '已恢复目录名称')

    def close_tab(self, event=None):
        return self.close_tab_at(self.tab_index)

    def close_tab_at(self, index):
        """Close the selected context-menu tab, not necessarily the active tab."""
        return self._close_tabs([index])

    def close_all_tabs(self, keep_index=None):
        """Keep one working tab in the pane, as required by its state model."""
        if keep_index is None: keep_index = self.tab_index
        if not 0 <= keep_index < len(self.tab_states): return 'break'
        return self._close_tabs([i for i in range(len(self.tab_states)) if i != keep_index])

    def close_duplicate_tabs(self):
        """Keep the active tab for its path; otherwise prefer a pinned tab."""
        groups = {}
        for index, state in enumerate(self.tab_states):
            groups.setdefault(self.path_key(state['path']), []).append(index)
        remove = []
        for indices in groups.values():
            if len(indices) < 2: continue
            keep = (self.tab_index if self.tab_index in indices else
                    next((i for i in indices if self.tab_states[i].get('pinned')), indices[0]))
            remove.extend(i for i in indices if i != keep)
        return self._close_tabs(remove)

    def _close_tabs(self, indices):
        indices = sorted({i for i in indices if 0 <= i < len(self.tab_states)})
        if not indices:
            self.app.status.set('没有需要关闭的标签')
            return 'break'
        if len(indices) >= len(self.tab_states):
            self.app.status.set('每侧至少保留一个标签')
            return 'break'
        pinned = sum(bool(self.tab_states[i].get('pinned')) for i in indices)
        if pinned and not messagebox.askyesno('关闭固定标签',
                f'将关闭 {pinned} 个固定标签，仍要继续吗？', parent=self.app.root):
            return 'break'
        active_id = self.tab_states[self.tab_index]['id']
        active_removed = self.tab_index in indices
        old_index = self.tab_index
        self.tab_switching = True
        if active_removed: self.nav_generation += 1
        for index in reversed(indices):
            child = self.tab_bar.nametowidget(self.tab_bar.tabs()[index])
            self.tab_bar.forget(index)
            child.destroy()
            del self.tab_states[index]
        if active_removed:
            self.tab_index = min(old_index - sum(i < old_index for i in indices), len(self.tab_states)-1)
        else:
            self.tab_index = next(i for i, state in enumerate(self.tab_states) if state['id'] == active_id)
        self.tab_bar.select(self.tab_index)
        self.tab_switching = False
        if active_removed: self.load_tab(self.tab_index)
        self.activate()
        self.list.focus_set()
        self.app.schedule_session_save()
        self.app.status.set(f'已关闭 {len(indices)} 个标签')
        return 'break'

    def change_tab(self, event=None):
        if self.tab_switching or not self.tab_bar.select(): return
        index = self.tab_bar.index(self.tab_bar.select())
        if index == self.tab_index: return
        self.save_tab()
        self.tab_index = index
        state = self.tab_states[index]
        if state.get('lock_mode') == 'changeable' and state.get('lock_root'):
            state['path'] = Path(state['lock_root'])
        self.load_tab(index)
        self.activate()
        self.list.focus_set()
        self.app.schedule_session_save()

    def load_tab(self, index):
        self.nav_generation += 1
        self.nav_pending = False
        self.current_path = None
        self.path_error = None
        self.entries = []
        self._refresh_tail_dirs = []
        self._listing_rename = None
        self.visible_indices = []
        self.list.row_text = None
        self.list.delete(0, 'end')
        self.shelf.reset()
        self.column_count.summary = ''
        self.drive.set('')
        self.query.set('')
        self.path.set(str(self.tab_states[index]['path']))
        state = self.tab_states[index]
        self.navigate(state['path'], load_existing=not state.get('_new') or state.get('_duplicate', False))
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
        self.list.focus_set()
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
        # The parent row is navigation, never a member of a file selection.
        if len(self.list.curselection()) > 1 and self.list.selection_includes(0):
            self.list.selection_clear(0)
        self.shelf.sync()
        item = self.selected()
        if item is not None and self.current_path is not None:
            self._last_list_selection = (self.path_key(self.current_path), item.path)
        if hasattr(self.app, 'update_preview'):
            self.app.update_preview(self)

    def up(self):
        self.activate()
        self.list.focus_set()
        current = self.current_path
        if current is None:
            return
        parent = current.parent
        if parent == current:
            return
        self.tab_states[self.tab_index]['selected'] = str(current)
        self.navigate(parent)

    def show_location(self):
        if self.current_path and not self.nav_pending:
            self.app.status.set(f'{self.side}栏    {self.current_path}    ·    {len(self.entries)} 项')

    def selected(self):
        selection = self.list.curselection()
        active = self.list.index('active')
        row = active if active in selection else (selection[0] if selection else 0)
        index = row - 1
        return self.entries[self.visible_indices[index]] if not self.search_pending and 0 <= index < len(self.visible_indices) else None

    def open_selected(self, event=None):
        self.tab_bar.flush_selection()
        if self.nav_pending:
            return 'break'
        if self.list.curselection() == (0,):
            self.up()
            return 'break'
        item = self.selected()
        if item:
            if item.is_dir:
                self.navigate(item.path); self.list.focus_set()
            elif self.app.focus_mode and event is not None and getattr(event, 'keysym', '') == 'Return':
                self.app.focus_file_preview()
            else:
                self.app.open_file(item.path)
        return 'break'

    def on_list_backspace(self, event):
        return self.app.workspace_backspace(event, self)

    def on_list_key(self, event):
        self.tab_bar.flush_selection()
        if event.keysym == 'Escape':
            return self.clear_search(event)
        if not (event.state & (0x1 | 0x4 | (0 if os.name == 'nt' else 0x8) | 0x20000)):
            if event.keysym in ('Up', 'Down'):
                if self.nav_pending:
                    self._nav_moves.append(1 if event.keysym == 'Down' else -1)
                    return 'break'
                if self.search_pending or not self.list.size(): return 'break'
                rows = self.list.curselection()
                active = self.list.index('active')
                current = active if active in rows else (rows[0] if rows else None)
                if current is not None:
                    row = max(0, min(self.list.size() - 1, current + (1 if event.keysym == 'Down' else -1)))
                else:
                    row = 1 if self.list.size() > 1 else 0
                    remembered = getattr(self, '_last_list_selection', None)
                    if remembered and self.current_path is not None and remembered[0] == self.path_key(self.current_path):
                        name = remembered[1].name
                        row = next((pos for pos, index in enumerate(self.visible_indices, 1)
                                    if self.entries[index].name == name and self.entries[index].path == remembered[1]), row)
                self.list.selection_clear(0, 'end'); self.list.selection_set(row)
                self.list.activate(row); self.list.selection_anchor(row); self.list.see(row)
                self.selection_changed()
                return 'break'
            if event.keysym in ('BackSpace', 'Left'):
                self.up()
                return 'break'
            if event.keysym in ('Right', 'space'):
                if self.nav_pending:
                    return 'break'
                if self.list.curselection() == (0,):
                    self.up()
                    return 'break'
                item = self.selected()
                if item and item.is_dir and event.keysym == 'Right':
                    self.navigate(item.path)
                elif item and not item.is_dir and self.app.focus_mode:
                    self.app.focus_file_preview()
                return 'break'
        if event.char and event.char.isprintable() and not (event.state & (0x4 | 0x20000 | (0 if os.name == 'nt' else 0x8))):
            # Transfer ordinary typing to a real text input; Tk owns text input/IME.
            self.search.focus_set(); self.search.insert('end', event.char)
            return 'break'

    def _cancel_search(self):
        self.search_generation += 1
        if self.search_job is not None:
            self.after_cancel(self.search_job)
            self.search_job = None
        self.search_pending = False

    def on_query(self, *_):
        self._cancel_search()
        generation = self.search_generation
        query = self.query.get()
        if self.nav_pending:
            self._nav_moves.clear()
            self._query_during_load = True
            if query:
                self.count.config(text='正在读取…')
                return
        pinyin = query.isascii() and any(c.isalpha() for c in query)
        if not query or len(self.entries) < (128 if pinyin else 1000):
            self.finish_search(generation, locate(self.entries, query))
            return
        self.search_pending = True
        self.matches = []
        self.list.selection_clear(0, 'end')
        self.count.config(text='搜索中…')
        self.search_job = self.after(35, self._start_search, generation, query)

    def _start_search(self, generation, query):
        self.search_job = None
        entries = self.entries
        def cancelled():
            return self.app.closed or generation != self.search_generation
        def work():
            matches = locate(entries, query, cancelled=cancelled)
            if not cancelled():
                self.app.search_results.put((self, generation, matches))
        self.app._expect_result()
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
        if self.query.get():
            self.selection_changed()

    def render_entries(self):
        self.row_epoch += 1
        self.list.replace_rows(len(self.visible_indices), self.row_text, custom_paint=self.margins.body is not None)
        folders = sum(self.entries[i].is_dir for i in self.visible_indices)
        files = len(self.visible_indices) - folders
        counts = [f'{n} 个{kind}' for n, kind in ((folders, '文件夹'), (files, '文件')) if n]
        self.column_count.summary = '  ·  '.join(counts) or '0 项'
        self.shelf.reset()

    def row_text(self, index):
        return self.entry_text(self.entries[self.visible_indices[index]])

    def entry_text(self, item):
        icon = STATUS_ICONS.get(self.vcs_status.get(item.name, self.vcs_status.get('\0')), '')
        return f'{icon}  {item.name}' if icon else item.name

    def apply_vcs_status(self, generation, path, statuses):
        if generation != self.nav_generation or self.nav_pending or self.current_path != path:
            return
        if not statuses and not self.vcs_status:
            return
        self.vcs_status = statuses
        if self.list.row_text is not None:
            self.margins.refresh()
            return
        epoch = self.row_epoch
        def batch(start):
            if (self.app.closed or generation != self.nav_generation or self.nav_pending
                    or self.current_path != path or epoch != self.row_epoch): return
            end = min(start + 80, len(self.visible_indices))
            selected = self.list.curselection()
            active = self.list.index('active')
            anchor = self.list.index('anchor')
            y = self.list.yview()[0]; x = self.list.xview()[0]
            for pos in range(start, end):
                row = pos + 1
                item = self.entries[self.visible_indices[pos]]
                value = self.entry_text(item)
                if self.list.get(row) != value:
                    self.list.delete(row); self.list.insert(row, value)
            self.list.selection_clear(0, 'end')
            for row in selected: self.list.selection_set(row)
            self.list.activate(active); self.list.selection_anchor(anchor)
            self.list.yview_moveto(y); self.list.xview_moveto(x)
            self.margins.refresh()
            if end < len(self.visible_indices): self.after(1, lambda: batch(end))
        batch(0)

    def apply_quiet_listing(self, entries):
        selected_paths = []
        for row in self.list.curselection():
            if row and row - 1 < len(self.visible_indices):
                selected_paths.append(self.entries[self.visible_indices[row - 1]].path)
        active_path = None
        active = self.list.index('active')
        if active and active - 1 < len(self.visible_indices):
            active_path = self.entries[self.visible_indices[active - 1]].path
        y, x = self.list.yview()[0], self.list.xview()[0]
        query = self.query.get()
        filter_active = self.filter_active
        previous_names = [entry.name for entry in self.entries]
        entries = self.ordered_refresh_entries(self.entries, entries)
        self.entries = entries
        self.filter_active = filter_active
        if query:
            self.visible_indices = list(range(len(entries)))
            self.render_entries()
            self.on_query()
        else:
            self.visible_indices = list(range(len(entries)))
            self.render_entries()
        current = {self.entries[index].path: row for row, index in enumerate(self.visible_indices, 1)}
        rows = [current[path] for path in selected_paths if path in current]
        if not rows and selected_paths:
            gone = selected_paths[0].name
            if gone in previous_names:
                old = previous_names.index(gone)
                candidates = previous_names[old + 1:] + list(reversed(previous_names[:old]))
                by_name = {self.entries[index].name: row for row, index in enumerate(self.visible_indices, 1)}
                row = next((by_name[name] for name in candidates if name in by_name), None)
                if row is not None:
                    rows = [row]
        if rows:
            self.list.selection_clear(0, 'end')
            for row in rows:
                self.list.selection_set(row)
            active_row = current.get(active_path, rows[0])
            self.list.activate(active_row)
            self.list.selection_anchor(rows[0])
        self.list.yview_moveto(y)
        self.list.xview_moveto(x)
        self.shelf.sync()
        self.margins.refresh()
        if self is getattr(self.app, 'active', None):
            self.show_location()
        if rows:
            self.selection_changed()

    def toggle_filter(self, event=None):
        self.activate()
        if self.app.root.focus_get() is not self.search:
            self.list.focus_set()
        self.filter_active = not self.filter_active
        self.filter_button.config(text=self.app.shortcut_text('显示全部 (Ctrl+S)' if self.filter_active else '过滤 (Ctrl+S)'))
        style_filter(self)
        if not self.search_pending and self.query.get():
            selected = [self.visible_indices[row-1] for row in self.list.curselection() if row]
            active = self.list.index('active')
            current = self.visible_indices[active-1] if 0 < active <= len(self.visible_indices) else None
            if current in selected and current in self.matches:
                self.match_index = self.matches.index(current)
            self.visible_indices = list(self.matches) if self.filter_active else list(range(len(self.entries)))
            self.render_entries()
            self.highlight_match()
            if len(selected) > 1:
                keep = set(selected)
                rows = [row for row, index in enumerate(self.visible_indices, 1) if index in keep]
                if rows:
                    self.list.selection_clear(0, 'end')
                    for row in rows:
                        self.list.selection_set(row)
                    row = self.visible_indices.index(current)+1 if current in keep and current in self.visible_indices else rows[0]
                    self.list.activate(row)
                    self.list.selection_anchor(rows[0])
                    self.list.see(row)
            self.selection_changed()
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
        if not self.query.get():
            self.list.focus_set()
            self.file_view.event_generate('<Down>' if delta > 0 else '<Up>')
            return 'break'
        if self.matches:
            self.match_index = (self.match_index + delta) % len(self.matches); self.highlight_match()
            self.selection_changed()
        return 'break'

    def clear_search(self, event=None):
        # Clearing the query invalidates outstanding async search results. When
        # filtering was active, restore the complete list and its selection
        # before returning focus; Backspace will then navigate to the parent.
        selected = self.selected()
        self.query.set('')
        self.filter_active = False
        self.filter_button.config(text=self.app.shortcut_text('过滤 (Ctrl+S)'))
        style_filter(self)
        if selected is not None:
            for row, index in enumerate(self.visible_indices, 1):
                if self.entries[index].path == selected.path:
                    self.list.selection_clear(0, 'end')
                    self.list.selection_set(row); self.list.activate(row); self.list.see(row)
                    break
        self.list.focus_set()
        self.app.status.set('已退出定位，Backspace 返回上一级')
        return 'break'

def html_initial_source(path):
    """Worker only. The browser streams the document itself, not this source hint."""
    size = path.stat().st_size
    if size > MAX_LOCAL_RESOURCE_BYTES:
        raise ValueError(f'网页超过本地资源上限 {MAX_LOCAL_RESOURCE_BYTES // (1024 * 1024)} MiB')
    return read_preview(path)[0] if size <= MAX_PREVIEW_BYTES else None


def large_html_prefix(path):
    # Bound the source fallback even when the browser cannot start. An
    # incremental decoder ignores an incomplete final multibyte character.
    import codecs
    with path.open('rb') as stream:
        data = stream.read(48 * 1024)
    if data.startswith((b'\xff\xfe', b'\xfe\xff')):
        encoding = 'utf-16'
    else:
        data = data.removeprefix(b'\xef\xbb\xbf')
        encoding = 'utf-8'
    try:
        prefix = codecs.getincrementaldecoder(encoding)().decode(data)
    except UnicodeDecodeError:
        prefix = data.decode('gbk', errors='replace')
    return prefix + '\n[大文件原始源码仅显示开头，页面按完整文件加载]'


class App:
    def __init__(self, root, left, right, service=None, session_store=None):
        keep_on_ui_thread(root)
        executable = os.environ.get('YAZI_GUI_BRIDGE', '')
        self.service = service or YaziDirectoryService(executable)
        self.results = queue.Queue()
        self.search_results = queue.Queue()
        self.vcs_results = queue.Queue()
        self.refresh_results = queue.Queue()
        self.watch_events = queue.Queue()
        self.watch_refresh_count = 0
        self._watch_dirty = {}
        self._watch_job = None
        self._directory_watcher = None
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
        self.code_path = None
        self.code_name, self.code_backgrounds = code_theme.DEFAULT, {}
        self.appearance_path = None
        self.theme_name = DEFAULT_THEME
        self.shortcuts = dict(DEFAULTS)
        self.shortcut_store = None
        self.shortcut_error = None
        self.open_here_store = None
        self.open_here_tools = []
        self._rename_dialog = None
        self.palette = THEMES[self.theme_name]
        session_data = None
        session_path = os.environ.get('YAZI_GUI_SESSION')
        if session_path:
            try:
                store = session_store or SessionStore(session_path)
                store.acquire()
                session_data = store.load()
                self.session_store = store
                self.code_path = Path(session_path).with_name('code-theme.json')
                try:
                    self.code_name, self.code_backgrounds = code_theme.load(self.code_path)
                except (OSError, ValueError) as exc:
                    self.code_path = None
                    self.appearance_error = f'代码主题记录无法读取，未覆盖：{exc}'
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
        shortcut_path = Path(session_path).with_name('shortcuts.json') if session_path else None
        self.shortcut_store = ShortcutStore(shortcut_path, writable=self.session_store is not None)
        try:
            self.shortcuts = self.shortcut_store.load()
        except ShortcutError as exc:
            self.shortcut_error = str(exc)
        open_here_path = Path(session_path).with_name('open_here.json') if session_path else None
        self.open_here_store = OpenHereStore(open_here_path, writable=self.session_store is not None)
        try:
            self.open_here_tools = self.open_here_store.load()
        except OpenHereError as exc:
            self.shortcut_error = self.shortcut_error or str(exc)
        refresh_tools_async(self.open_here_tools)
        self.preview_results = queue.Queue()
        self.reading_results = queue.Queue()
        self.html_results = queue.Queue()
        self.preview_generation = 0
        self._preview_is_directory = False
        self._preview_incomplete = False
        self._excel_warming = False
        self.preview_job = None
        self.preview_detail_job = None
        self.focus_mode = False
        self.closed = False
        self.root = root; root.title('高效文件管理器'); root.geometry('1200x760'); root.minsize(760, 500); root.configure(bg=BG)
        self._workspace_zoom_factor = 1.0
        root.bind('<Configure>', self._workspace_min_size, add='+')
        # Resolve from the source tree, independent of the launcher's cwd.
        icon_path = brand_icon_path()
        if icon_path.is_file():
            try:
                root.iconbitmap(default=str(icon_path))
                root.iconbitmap(str(icon_path))
            except tk.TclError:
                # A missing icon must not stop access to the file manager.
                pass
        apply_windows_window_identity(root, icon_path)
        root.after_idle(lambda: apply_windows_window_identity(root, icon_path))
        configure_workspace_style(root, self.palette)
        self.status = tk.StringVar(value='只读原型')
        root.protocol('WM_DELETE_WINDOW', self.close)
        self._quick_poll_until = 0
        self.poll_job = root.after(30, self.poll_results)
        rail = tk.Frame(root,bg=PANEL)
        rail.pack(fill='x', padx=12, pady=(12, 10))
        top = FlowRow(rail, bg=PANEL); top.pack(fill='x', padx=INSET, pady=8)
        top.add(signature(top))
        self.toolbar = top
        self.views = top.views = top.add(ViewSwitch(top, self))
        for button in self.views.buttons:
            hint(button)
        self.comparison_status = tk.StringVar()
        self.mode_button = tk.Button(top, text='单栏预览 (F3)', command=self.mode_button_action, bg='#24596a', fg=FG, relief='flat', padx=9, pady=4)
        top.add(tool_button(self.mode_button,'mode'))
        self.switch_keys = [self.shortcuts['switch_pane']]
        self.switch_button = tk.Button(top, text='切换栏 (Tab / F4)', command=self.switch_pane_shortcut, bg='#263b50', fg=FG, relief='flat', padx=9, pady=4)
        top.add(tool_button(self.switch_button,'switch',True))
        self.theme_var = tk.StringVar(value=self.theme_name)
        theme_group = tk.Frame(top, bg=PANEL)
        self.theme_selector = ttk.Combobox(theme_group, textvariable=self.theme_var, state='readonly', width=4,
                                           font=('Microsoft YaHei UI', 10),
                                           values=tuple(THEMES), style='Rail.TCombobox')
        self.theme_selector.pack(side='left')
        self.theme_key = tk.Label(theme_group, bd=0, highlightthickness=0, cursor='hand2')
        self.theme_key.bind('<Button-1>', self.focus_theme_selector)
        self.theme_selector.bind('<<ComboboxSelected>>', self.on_theme_chosen)
        self.bind_selector_exit(self.theme_selector)
        actions = top
        actions.add(tk.Frame(top, width=1, height=18, bg=BG))
        for label, action in [('复制  F5', 'copy'), ('移动  F6', 'move')]:
            actions.add(tool_button(tk.Button(actions, text=label, command=lambda a=action: self.operate_active(a), relief='flat'), action))
        compare_button = tk.Menubutton(actions, text='比较 ▾', bg='#263b50', fg=FG, relief='flat', padx=7, pady=3, takefocus=True)
        compare_menu = tk.Menu(compare_button, tearoff=False)
        compare_labels = ('比较第一项 Ctrl+Shift+1', '比较第二项 Ctrl+Shift+2', '取消比较 Ctrl+Shift+0')
        for label, command in zip(compare_labels, (self.compare_choose, self.compare_second, self.compare_clear)):
            compare_menu.add_command(label=label, command=command)
        compare_menu.configure(postcommand=lambda: [compare_menu.entryconfigure(i, label=self.shortcut_text(label)) for i, label in enumerate(compare_labels)])
        compare_button.configure(menu=compare_menu)
        actions.add(tool_button(compare_button,'compare'))
        top.add(theme_group)
        theme_group._right_group = True
        for label, callback, icon in (('当前目录控制台',self.open_current_console,'console'),
                                      ('适配插件 (Ctrl+P)',self.run_plugin,'plugins'),
                                      ('设置 (F1)',self.open_settings,'settings')):
            top.add(tool_button(tk.Button(top, text=label, command=callback, relief='flat'),icon,True))
        self.body = tk.Frame(root, bg=BG); self.body.pack(fill='both', expand=True, padx=12, pady=2)
        self.panels = tk.Frame(self.body, bg=BG); self.panels.pack(fill='both', expand=True)
        self.left = Pane(self, self.panels, '左', left); self.right = Pane(self, self.panels, '右', right)
        if session_data:
            self.restore_session(session_data)
            for pane in (self.left, self.right):
                if any(tab['pinned'] for tab in pane.tab_states):
                    pane.heading.set_expanded(True)
        startup_errors = [pane.path_error for pane in (self.left, self.right) if pane.path_error]
        if startup_errors:
            self.status.set('；'.join(startup_errors))
        self._split_ratios = {False: .5, True: .5}
        self._split_offset = None
        self.divider = tk.Canvas(self.panels, width=12, height=1, bg=BG,
                                 highlightthickness=0, cursor='sb_h_double_arrow', takefocus=False)
        self.divider.bind('<Configure>', self._paint_divider)
        self.divider.bind('<Enter>', lambda e: self._paint_divider(hover=True))
        self.divider.bind('<Leave>', self._paint_divider)
        self.divider.bind('<ButtonPress-1>', self._begin_split)
        self.divider.bind('<B1-Motion>', self._drag_split)
        self.divider.bind('<ButtonRelease-1>', self._end_split)
        self.divider.bind('<Double-Button-1>', self._reset_split)
        self.panels.bind('<Configure>', self._size_split, add='+')
        self.left.pack(side='left', fill='both')
        self.divider.pack(side='left', fill='y')
        self.right.pack(side='left', fill='both', expand=True)
        self.preview_frame = tk.Frame(self.panels, bg=PANEL, width=1, height=1)
        self.preview_frame.pack_propagate(False)
        self._tabular_view = None
        self.preview_heading = PreviewHeading(self.preview_frame, self)
        self.preview_heading.pack(fill='x', padx=INSET, pady=(12, 8))
        self.preview_header_label = self.preview_heading.help
        self.code_label = tk.StringVar(root, self.code_name + ' ▾')
        self.code_palette = code_theme.resolve(self.code_name, self.code_backgrounds, self.palette)
        self.code_picker = code_theme.button(self.preview_heading.title.master, self)
        preview_header = tk.Frame(self.preview_frame, bg=PANEL, height=1)
        preview_header.pack(fill='x', padx=INSET)
        self.html_preview_button = tk.Button(preview_header, text='显示源码 (Ctrl+Shift+H)', command=self.toggle_html, bg='#263b50', fg=FG, relief='flat')
        self.html_network_button = tk.Button(preview_header, text='联网关闭 (Alt+N)', command=self.toggle_html_network, bg='#263b50', fg=FG, relief='flat')
        self.html_navigation_buttons = [tk.Button(preview_header, text=label, command=lambda a=action: self.html_navigation(a), bg='#263b50', fg=FG, relief='flat')
                                        for label, action in (('后退 (Alt+←)', 'back'), ('前进 (Alt+→)', 'forward'), ('刷新 (Ctrl+Shift+R)', 'refresh'))]
        self.preview = tk.Text(self.preview_frame, wrap='none', bg='#111e2d', fg=FG, state='disabled',
                               bd=0, relief='flat', highlightthickness=0, padx=0)
        # Text's class-level Shift+Tab binding returns break, so bind both keys
        # on the widget before that class binding can consume them.
        self.preview._workspace_switch = self.switch_pane
        # Disabled Text consumes Backspace in its class bindings before the
        # root sees it.  Preview focus is still file-browsing focus.
        self.preview._reading_back = self.preview_back
        self.preview.bind('<BackSpace>', self.preview_back)
        self.preview.bind('<Escape>', self.preview_back)
        self.preview.bind('<Left>', self.preview_back)
        # Markdown owns the widget's Return binding for links. Keep directory
        # navigation separate so it still works after previewing a document.
        self.preview.bindtags(('DirectoryPreview', *self.preview.bindtags()))
        self.preview.bind_class('DirectoryPreview', '<Return>', self.enter_preview_directory)
        self.preview.bind('<MouseWheel>', self.preview_image_wheel)
        self.preview.bind('<Control-0>', lambda event: self.preview_image_zoom(0))
        self.preview.bind('<ButtonPress-1>', self.preview_image_drag_start, add='+')
        self.preview.bind('<B1-Motion>', self.preview_image_drag, add='+')
        for key in ('<Control-plus>', '<Control-equal>', '<Control-KP_Add>'):
            self.preview.bind(key, lambda event: self.preview_image_zoom(1))
        for key in ('<Control-minus>', '<Control-KP_Subtract>'):
            self.preview.bind(key, lambda event: self.preview_image_zoom(-1))
        self.preview.bind('<Tab>', self.switch_pane)
        self.preview.bind('<Shift-Tab>', self.switch_pane)
        self.install_table_shortcuts(self.preview)
        preview_y = ttk.Scrollbar(self.preview_frame, orient='vertical', command=self.preview.yview, style='File.Vertical.TScrollbar')
        preview_x = ttk.Scrollbar(self.preview_frame, orient='horizontal', command=self.preview.xview, style='File.Horizontal.TScrollbar')
        def preview_scroll(bar, side, axis, first, last):
            bar.set(first, last)
            if not self.preview.winfo_manager():
                return
            if float(first) <= 0 and float(last) >= 1:
                if bar.winfo_manager():
                    bar.pack_forget()
            elif not bar.winfo_manager():
                bar.pack(side=side, fill=axis, before=self.preview)
        self.preview.configure(yscrollcommand=lambda *args: preview_scroll(preview_y, 'right', 'y', *args),
                               xscrollcommand=lambda *args: preview_scroll(preview_x, 'bottom', 'x', *args))
        self.preview.pack(fill='both', expand=True, padx=INSET, pady=(0, INSET))
        self.preview._html_scrollbars = (preview_y, preview_x)
        self.reading = tk.Frame(self.body, bg=PANEL)
        reading_header = tk.Frame(self.reading, bg=PANEL); reading_header.pack(fill='x', padx=12, pady=(8, 4))
        tk.Label(reading_header, text='阅读工作区 · 只读', bg=PANEL, fg=ACCENT, font=('Microsoft YaHei UI', 11, 'bold')).pack(side='left')
        tk.Button(reading_header, text='返回列表 (Backspace / Esc)', command=self.reading_back, bg='#263b50', fg=FG, relief='flat').pack(side='left', padx=8)
        tk.Button(reading_header, text='关闭文件 (Ctrl+W)', command=self.close_current_tab, bg='#263b50', fg=FG, relief='flat').pack(side='right')
        self.notebook = ttk.Notebook(self.reading, style='File.TNotebook'); self.notebook.pack(fill='both', expand=True, padx=12, pady=(0,12))
        self.tabs = {}
        self.notebook.bind('<<NotebookTabChanged>>', self.html_tab_changed, add='+')
        status_row = tk.Frame(root, bg='#0a1421')
        status_row.pack(fill='x', side='bottom', padx=20, pady=4)
        self.key_help = tk.Button(status_row, command=self.open_settings, bd=0, highlightthickness=0,
                                  relief='flat', cursor='hand2', text='快捷键')
        self.key_help.pack(side='right')
        self.key_help._round_hover = True
        hint(self.key_help)
        tk.Label(status_row, textvariable=self.comparison_status, anchor='e', bg='#0a1421', fg=ACCENT, font=('Microsoft YaHei UI', 9), padx=8).pack(side='right')
        tk.Label(status_row, textvariable=self.status, anchor='w', bg='#0a1421', fg=MUTED, font=('Microsoft YaHei UI', 9), padx=8).pack(side='left', fill='x', expand=True)
        self.set_active(self.left); self.left.list.focus_set()
        self.apply_theme(self.theme_name, persist=False)
        if self.appearance_error:
            self.status.set(self.appearance_error)
        if self.shortcut_error:
            self.status.set(self.shortcut_error)
        if self.session_error:
            self.session_warning_job = self.root.after(100, self.show_session_warning)
        root.bind('<Tab>', self.switch_pane)
        root.bind('<Shift-Tab>', self.switch_pane)
        root.bind('<Control-Prior>', lambda event: self.page_table(event, -1))
        root.bind('<Control-Next>', lambda event: self.page_table(event, 1))
        root.bind('<BackSpace>', self.workspace_backspace)
        root.bind('<Escape>', self.workspace_escape)
        self._focus_job = None
        self._unmapped_focus = None
        root.bind('<FocusIn>', self.recover_focus, add='+')
        root.bind('<FocusOut>', self.recover_focus, add='+')
        root.bind('<Unmap>', self.recover_focus, add='+')
        for key in ('<Up>', '<Down>'):
            root.bind(key, self.resume_navigation, add='+')
        root.bind('<Alt-Up>', lambda e: (self.active.up(), 'break')[1])
        root.bind('<F1>', lambda event: self.open_settings())
        zoom_path = self.appearance_path.with_name('zoom.json') if self.appearance_path is not None else None
        self.zoom_controller = ZoomController(root, zoom_path, notify=self.status.set,
                                              images_changed=self.refresh_zoom_images)
        self.zoom_controller.install_mouse()
        self.zoom_controller.set(self.zoom_controller.value, persist=False)
        if self.zoom_controller.error:
            self.status.set(f'缩放设置无法读取，原记录保留：{self.zoom_controller.error}')
        self._shortcut_bindings = []
        self._html_fixed_bindings = []
        self._shortcut_widgets = [self.preview]
        self._readonly_shortcut_widgets = [self.preview]
        self._install_shortcuts(self.shortcuts)
        self.refresh_shortcut_labels()
        attach_folder_search(self)
        self.local_api = None
        try:
            from local_api import start_from_environment
            self.local_api = start_from_environment(self)
        except (OSError, ValueError) as exc:
            self.status.set(f'本机 API 未启动：{exc}')

    def shortcut_text(self, text):
        return display_shortcuts(text, self.shortcuts)

    def open_settings(self, event=None):
        appearance = {'themes': tuple(THEMES), 'theme': self.theme_name,
                      'set_theme': lambda value: self.apply_theme(value, persist=True),
                      'code_button': lambda parent: code_theme.button(parent, self),
                      'zoom_value': lambda: f'{self.zoom_controller.value}%',
                      'zoom_change': self.zoom_controller.change,
                      'zoom_reset': self.zoom_controller.reset}
        dialog = ShortcutDialog(self.root, self.shortcuts, self.save_shortcuts, theme=self.palette, appearance=appearance)
        dialog.bind('<Destroy>', lambda e: self.recover_focus() if e.widget is dialog else None, add='+')
        return 'break'

    def save_shortcuts(self, mapping):
        # Store checks the held session lock and protects changed/corrupt files.
        previous = dict(self.shortcuts)
        clean = self.shortcut_store.save(mapping)
        self._install_shortcuts(clean)
        self.refresh_shortcut_labels(previous)
        self.status.set('快捷键已保存并应用')

    def _shortcut_handlers(self):
        return {
            'switch_pane': self.switch_pane_shortcut,
            'rename': self.rename_shortcut,
            'toggle_mode': lambda event: self.mode_button_action(),
            'pin_tab': self.new_directory_tab, 'close_tab': self.close_current_tab,
            'next_tab': self.next_tab, 'drive': self.focus_drives,
            'copy': lambda event: self.operate_active('copy', require_list=True),
            'move': lambda event: self.operate_active('move', require_list=True),
            'context': self.keyboard_context_menu,
            'compare_first': lambda event: self.compare_choose(),
            'compare_second': lambda event: self.compare_second(),
            'compare_clear': lambda event: self.compare_clear(),
            'refresh': lambda event: self.refresh_pane(self.active),
            'plugin': lambda event: self.run_plugin(), 'filter': self.filter_shortcut,
            'theme': self.focus_theme_selector, 'search': self.focus_search,
            'html': self.toggle_html,
            'zoom_in': lambda event: self.zoom_controller.change(1),
            'zoom_out': lambda event: self.zoom_controller.change(-1),
            'zoom_reset': lambda event: self.zoom_controller.reset(),
        }

    def _install_shortcuts(self, mapping):
        for sequence in self._html_fixed_bindings:
            self.root.unbind(sequence)
        self._html_fixed_bindings = []
        for sequence in self._shortcut_bindings:
            self.root.unbind(sequence)
        for widget in self._shortcut_widgets:
            try:
                for sequence in getattr(widget, '_managed_html_shortcuts', ()):
                    widget.unbind(sequence)
            except tk.TclError:
                pass
        for widget in self._readonly_shortcut_widgets:
            try:
                for sequence in getattr(widget, '_managed_next_tab_shortcuts', ()):
                    widget.unbind(sequence)
            except tk.TclError:
                pass
        self._shortcut_bindings = []
        self.shortcuts = dict(mapping)
        self.root._shortcut_values = self.shortcuts
        handlers = self._shortcut_handlers()
        self._next_tab_handler = handlers['next_tab']
        for action, callback in handlers.items():
            for sequence in tk_sequences(self.shortcuts[action]):
                def invoke(event, handler=callback):
                    handler(event)
                    return 'break'
                self.root.bind(sequence, invoke)
                self._shortcut_bindings.append(sequence)
        # Offer F4 as a pane-switch alias unless the user assigned it elsewhere.
        # F2 is reserved for rename and must not keep the old switch-pane fallback.
        if 'F4' not in self.shortcuts.values():
            def invoke_switch(event):
                handlers['switch_pane'](event)
                return 'break'
            self.root.bind('<F4>', invoke_switch)
            self._html_fixed_bindings.append('<F4>')
        if 'F2' not in self.shortcuts.values():
            def invoke_rename(event):
                handlers['rename'](event)
                return 'break'
            self.root.bind('<F2>', invoke_rename)
            self._html_fixed_bindings.append('<F2>')
        for key, sequence in (('F3', '<F3>'), ('Ctrl+M', '<Control-m>')):
            if key not in self.shortcuts.values():
                def invoke_mode(event):
                    handlers['toggle_mode'](event)
                    return 'break'
                self.root.bind(sequence, invoke_mode)
                self._html_fixed_bindings.append(sequence)
        # These navigation aliases are optional. Existing saved assignments
        # remain authoritative and the on-disk shortcut schema stays unchanged.
        self.navigation_keys = {}
        for key, label, action in (('Ctrl+L', '编辑路径', self.focus_path),
                                   ('Alt+V', '清单 / 浮览', self.switch_view),
                                   ('Alt+T', '展开 / 收起标签', self.toggle_directory_tabs)):
            if key in self.shortcuts.values():
                continue
            self.navigation_keys[key] = label
            for sequence in tk_sequences(key):
                self.root.bind(sequence, action)
                self._html_fixed_bindings.append(sequence)
        for action, value, sequences in (
                ('close_all_tabs', 'Ctrl+Shift+W', ('<Control-Shift-w>', '<Control-Shift-W>')),
                ('copy_opposite_tab', 'Ctrl+Shift+Y', ('<Control-Shift-y>', '<Control-Shift-Y>')),
                ('browser_network', 'Alt+N', ('<Alt-n>',)),
                ('browser_back', 'Alt+Left', ('<Alt-Left>',)),
                ('browser_forward', 'Alt+Right', ('<Alt-Right>',)),
                ('browser_refresh', 'Ctrl+Shift+R', ('<Control-Shift-r>', '<Control-Shift-R>'))):
            if value in self.shortcuts.values(): continue
            for sequence in sequences:
                self.root.bind(sequence, lambda event, a=action: self.copy_opposite_shortcut(event) if a == 'copy_opposite_tab' else self.close_all_shortcut(event) if a == 'close_all_tabs' else self.html_fixed_shortcut(a, event))
                self._html_fixed_bindings.append(sequence)
        self._shortcut_widgets = [widget for widget in self._shortcut_widgets if widget.winfo_exists()]
        for widget in self._shortcut_widgets:
            self.register_html_shortcuts(widget)
        self._readonly_shortcut_widgets = [widget for widget in self._readonly_shortcut_widgets if widget.winfo_exists()]
        for widget in self._readonly_shortcut_widgets:
            self.register_readonly_shortcuts(widget)
        for widget in [getattr(self, 'preview', None), *self._reading_text_widgets()]:
            host = getattr(widget, '_html_host', None) if widget is not None else None
            if host is not None:
                host.set_shortcuts(self.html_browser_shortcuts())
        self.refresh_html_fixed_hints()

    def register_html_shortcuts(self, widget):
        # Text class bindings can swallow modified key events before the root.
        if widget not in self._shortcut_widgets: self._shortcut_widgets.append(widget)
        sequences = tk_sequences(self.shortcuts['html'])
        for sequence in sequences:
            widget.bind(sequence, lambda event: (self.toggle_html(event), 'break')[1])
        widget._managed_html_shortcuts = sequences

    def register_readonly_shortcuts(self, widget):
        # Tk Text's class-level Ctrl+Tab binding runs before the root binding.
        # Only register read-only viewing surfaces, never editable inputs.
        if isinstance(widget, tk.Text):
            install_readonly_selection(widget, self.palette)
        if widget not in self._readonly_shortcut_widgets:
            self._readonly_shortcut_widgets.append(widget)
        sequences = tk_sequences(self.shortcuts['next_tab'])
        for sequence in sequences:
            widget.bind(sequence, lambda event: (self._next_tab_handler(event), 'break')[1])
        widget._managed_next_tab_shortcuts = sequences

    def refresh_shortcut_labels(self, previous=None):
        previous = previous or DEFAULTS
        def visit(widget):
            try:
                if widget.winfo_class() in ('Button', 'Label', 'TButton', 'TLabel'):
                    if not widget.cget('textvariable'):
                        text = str(widget.cget('text'))
                        updated = relabel_shortcuts(text, previous, self.shortcuts)
                        if updated != text: widget.configure(text=updated)
            except tk.TclError:
                pass
            for child in widget.winfo_children(): visit(child)
            if isinstance(widget, FlowRow): widget._schedule_layout()
        visit(self.root)
        self.refresh_html_fixed_hints()
        actions = (('单栏 / 双栏', 'toggle_mode'), ('切换栏', 'switch_pane'),
                   ('重命名', 'rename'),
                   ('切换标签', 'next_tab'), ('右键菜单', 'context'),
                   ('复制到另一栏', 'copy'), ('移动到另一栏', 'move'), ('刷新', 'refresh'),
                   ('取消比较', 'compare_clear'))
        self.key_help._hint = '\n'.join(f'{label}    {self.shortcuts[key]}' for label, key in actions)
        for key, label in self.navigation_keys.items():
            self.key_help._hint += f'\n{label}    {key}'
        for button in self.views.buttons:
            button._hint = button.cget('text') + ('  (Alt+V)' if 'Alt+V' in self.navigation_keys else '')
        for pane in (self.left, self.right):
            pane.heading.update_caption()
        self.key_help._hint += '\n\n单击打开快捷键设置'
        if getattr(self.key_help, '_icon', None):
            self.key_help.configure(text=self.key_help._hint)
        self._sync_layout_labels()

    def _sync_layout_labels(self):
        reading = self.reading.winfo_manager() == 'pack'
        label = '返回文件列表' if reading else ('返回双栏' if self.focus_mode else '单栏预览')
        self.mode_button.configure(text=f"{label} ({self.shortcuts['toggle_mode']})")
        keys = [self.shortcuts['switch_pane']]
        if not self.focus_mode and not reading:
            keys.insert(0, 'Tab')
        if 'F4' not in self.shortcuts.values():
            keys.append('F4')
        self.switch_keys = keys
        self.switch_button.configure(text='切换栏 (' + ' / '.join(keys) + ')')
        self.toolbar._schedule_layout()

    def _list_directory(self, path, cancelled):
        if isinstance(self.service, YaziDirectoryService):
            return self.service.list_directory(path, cancelled=cancelled)
        return self.service.list_directory(path)

    def submit_navigation(self, pane, generation, path):
        self._expect_result()
        def cancelled():
            return self.closed or generation != pane.nav_generation
        def work():
            if cancelled(): return
            try:
                result = self._list_directory(path, cancelled)
                if not cancelled():
                    self.results.put((pane, generation, result, None))
            except Exception as exc:
                if not cancelled():
                    self.results.put((pane, generation, None, exc))
        threading.Thread(target=work, daemon=True, name=f'Yazi-{pane.side}-{generation}').start()

    def submit_vcs_status(self, pane, generation, path):
        pane.status_generation += 1
        status_generation = pane.status_generation
        def cancelled():
            return (self.closed or pane.nav_generation != generation
                    or pane.status_generation != status_generation)
        def work():
            try:
                status = scan_directory(path, cancelled)
                if not cancelled(): self.vcs_results.put((pane, generation, path, status, status_generation))
            finally:
                with self._vcs_workers_lock:
                    self._vcs_workers.discard(threading.current_thread())
        worker = threading.Thread(target=work, daemon=True, name=f'vcs-{pane.side}-{generation}')
        with self._vcs_workers_lock:
            self._vcs_workers.add(worker)
        worker.start()

    def sync_directory_watches(self):
        if self.closed:
            return
        paths = []
        for pane in (getattr(self, 'left', None), getattr(self, 'right', None)):
            if pane is not None and pane.current_path is not None and not pane.nav_pending:
                paths.append(pane.current_path)
        if self._directory_watcher is None:
            self._directory_watcher = DirectoryWatcher(self._on_directory_event)
        self._directory_watcher.set_paths(paths)

    def _on_directory_event(self, path, names_changed):
        if not self.closed:
            self.watch_events.put((Path(path), bool(names_changed)))

    def _queue_directory_refresh(self, path, names_changed):
        key = self.left.path_key(path)
        previous = self._watch_dirty.get(key, False)
        self._watch_dirty[key] = previous or names_changed
        # Keep the first timer so continuous writes still flush within 180ms
        # and one busy pane cannot postpone the other pane forever.
        if self._watch_job is None:
            self._watch_job = self.root.after(REFRESH_DEBOUNCE_MS, self._flush_directory_refresh)

    def _flush_directory_refresh(self):
        self._watch_job = None
        dirty, self._watch_dirty = self._watch_dirty, {}
        if self.closed or not dirty:
            return
        for pane in (self.left, self.right):
            if pane.current_path is None or pane.nav_pending:
                continue
            key = pane.path_key(pane.current_path)
            if key not in dirty:
                continue
            self.submit_quiet_refresh(pane, listing=dirty[key])

    def submit_quiet_refresh(self, pane, listing=True):
        if pane.current_path is None or pane.nav_pending or self.closed:
            return
        if listing:
            pane.refresh_need_listing = True
        listing = bool(listing or getattr(pane, 'refresh_need_listing', False))
        if getattr(pane, 'refresh_inflight', False):
            pane.refresh_again = True
            pane.refresh_again_listing = (getattr(pane, 'refresh_again_listing', False)
                                          or listing or getattr(pane, 'refresh_need_listing', False))
            # A status-only follow-up must not cancel an in-flight listing.
            if listing and not getattr(pane, 'refresh_inflight_listing', False):
                pane.refresh_generation += 1
            return
        pane.refresh_inflight = True
        pane.refresh_inflight_listing = listing
        pane.refresh_again = False
        pane.refresh_generation += 1
        generation = pane.refresh_generation
        nav_generation = pane.nav_generation
        path = pane.current_path
        self._expect_result()
        def cancelled():
            return (self.closed or pane.nav_pending or pane.nav_generation != nav_generation
                    or pane.refresh_generation != generation)
        def work():
            result = error = None
            status = None
            try:
                if listing:
                    result = self._list_directory(path, cancelled)
                if not cancelled():
                    status = scan_directory(path, cancelled)
            except Exception as exc:
                error = exc
            self.refresh_results.put((pane, generation, nav_generation, path, listing, result, status, error))
        threading.Thread(target=work, daemon=True, name=f'refresh-{pane.side}-{generation}').start()

    def _expect_result(self):
        # Short polling only during interaction. Never touch Tk from workers.
        now = time.monotonic()
        if self.poll_job is not None and now >= self._quick_poll_until:
            self.root.after_cancel(self.poll_job)
            self.poll_job = self.root.after(8, self.poll_results)
        self._quick_poll_until = now + .35

    def poll_results(self):
        if self.closed:
            return
        self.poll_job = None
        while True:
            try:
                pane, generation, result, error = self.results.get_nowait()
            except queue.Empty:
                break
            if getattr(self, 'local_api', None) is not None and generation == pane.nav_generation:
                self.local_api.record_gui('navigation', 'error' if error is not None else 'ok', error)
            pane.finish_navigation(generation, result, error)
        while True:
            try:
                item = self.vcs_results.get_nowait()
            except queue.Empty:
                break
            pane, generation, path, status = item[:4]
            status_generation = item[4] if len(item) > 4 else pane.status_generation
            if status_generation == pane.status_generation:
                pane.apply_vcs_status(generation, path, status)
        while True:
            try:
                path, names_changed = self.watch_events.get_nowait()
            except queue.Empty:
                break
            self._queue_directory_refresh(path, names_changed)
        while True:
            try:
                pane, generation, nav_generation, path, listing, result, status, error = self.refresh_results.get_nowait()
            except queue.Empty:
                break
            pane.refresh_inflight = False
            pane.refresh_inflight_listing = False
            again = getattr(pane, 'refresh_again', False)
            again_listing = getattr(pane, 'refresh_again_listing', False)
            need_listing = bool(listing or again_listing or getattr(pane, 'refresh_need_listing', False))
            pane.refresh_again = False
            pane.refresh_again_listing = False
            stale = (generation != pane.refresh_generation or nav_generation != pane.nav_generation
                     or pane.nav_pending or pane.current_path != path)
            if stale:
                same_path = (pane.current_path is not None and not pane.nav_pending
                             and pane.path_key(pane.current_path) == pane.path_key(path)
                             and nav_generation == pane.nav_generation)
                if listing and result is not None and error is None and same_path:
                    resolved, entries = result
                    if pane.path_key(resolved) == pane.path_key(path):
                        pane.apply_quiet_listing(entries)
                        pane.refresh_need_listing = False
                        need_listing = bool(again_listing)
                if not pane.nav_pending and pane.current_path is not None:
                    if need_listing or (again and again_listing):
                        self.submit_quiet_refresh(pane, listing=True)
                    elif again:
                        self.submit_quiet_refresh(pane, listing=False)
                continue
            self.watch_refresh_count += 1
            if again:
                self.submit_quiet_refresh(pane, listing=again_listing or pane.refresh_need_listing)
            if error is not None:
                if listing and pane.current_path is not None and not Path(path).exists():
                    parent = Path(path).parent
                    if parent != Path(path):
                        pane.navigate(parent)
                elif listing:
                    pane.refresh_need_listing = True
                continue
            if listing and result is not None:
                resolved, entries = result
                if pane.path_key(resolved) == pane.path_key(path):
                    pane.apply_quiet_listing(entries)
                    pane.refresh_need_listing = False
            elif listing:
                pane.refresh_need_listing = True
            if status is not None:
                pane.status_generation += 1
                pane.apply_vcs_status(pane.nav_generation, path, status)
        while True:
            try:
                pane, generation, matches = self.search_results.get_nowait()
            except queue.Empty:
                break
            pane.finish_search(generation, matches)
        while True:
            try:
                generation, result = self.preview_results.get_nowait()
            except queue.Empty:
                break
            if generation != self.preview_generation or not self.focus_mode:
                continue
            value, segments, spans = result.value, result.segments, result.spans
            self._preview_incomplete = bool(result.refine)
            if getattr(self, 'local_api', None) is not None:
                summary = value.text if isinstance(value, (PreviewResult, DirectoryPreview)) else value
                self.local_api.record_gui('preview', 'error' if isinstance(summary, str) and summary.startswith('无法预览：') else 'ok', summary)
            same_text = value is getattr(self.preview, '_markdown_prefix', None)
            if isinstance(value, PreviewResult):
                self.set_format_preview(value)
            elif spans is not None and same_text:
                # Same text object emitted by this worker. Add colour without
                # replacing the user's selection or moving the scroll position.
                self.preview._code_spans = spans
                if spans:
                    self._apply_preview_colours(generation, spans)
            elif same_text and segments is not None:
                if segments != self.preview._markdown_blocks:
                    self._refine_markdown(value, segments)
            else:
                self.set_preview(value, segments, spans, directory=self._preview_is_directory)
            if result.refine:
                # Parsing a long document immediately competes with Tk for the
                # Python interpreter. Give the first page and new input a turn.
                self.preview_detail_job = self.root.after_idle(self._defer_detail, generation, result.refine)
        while True:
            try:
                target, token, part, payload = self.html_results.get_nowait()
            except queue.Empty:
                break
            widget = self.preview if target is None else target[2]
            if target is None:
                valid = self.focus_mode and token == self.preview_generation
                button = self.html_preview_button
            else:
                key, frame, widget = target
                valid = self.tabs.get(key) is frame and widget.winfo_exists()
                button = getattr(widget, '_html_button', None)
            if not valid: continue
            if part == 'source':
                if target is None:
                    self._preview_incomplete = False
                widget._html_state = {'source':payload[0], 'spans':payload[1], 'path':payload[2],
                                      'error':None, 'mode':'page', 'allow_network':False,
                                      'target':target, 'token':token, 'source_epoch':0}
                if button is not None:
                    button.config(text=self.shortcut_text('显示源码 (Ctrl+Shift+H)')); button.pack(side='right')
                network = self.html_network_button if widget is self.preview else getattr(widget, '_html_network_button', None)
                if network is not None:
                    network.pack(side='right', padx=4)
                if widget is self.preview:
                    self.preview_header_label.config(text='交互页面 · 默认离线 · Tab 切列表')
                    for control in self.html_navigation_buttons: control.pack(side='right', padx=2)
                self.refresh_html_fixed_hints()
            elif part == 'current_source':
                state, epoch, source, spans, truncated = payload
                if (getattr(widget, '_html_state', None) is not state or state['mode'] != 'source'
                        or state.get('source_epoch') != epoch):
                    continue
                state['current_source'] = source
                state['current_spans'] = spans
                state['source_pending'] = False
                state['source_truncated'] = truncated
                self.status.set('显示当前页面 DOM 源码' + ('（过长已截断）' if truncated else ''))
            # A background reading tab must not start an invisible live browser.
            # Source text is safe to update while hidden; page hosts are created
            # only when the corresponding tab is actually selected.
            if (target is None or (self.reading.winfo_manager() == 'pack' and str(frame) == self.notebook.select())
                    or widget._html_state.get('mode') == 'source'):
                self.show_html(widget)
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
                elif spans is not None:
                    self.style_code(widget)
                    apply_highlight(widget, spans, self.code_palette)
                widget.config(state='disabled')
        while True:
            try:
                ok, text, source_pane, source_dir, target_pane, target_dir = self.operation_results.get_nowait()
            except queue.Empty:
                break
            self.operation_running = False
            if getattr(self, 'local_api', None) is not None:
                self.local_api.record_gui('file_operation', 'backup' if ok == 'backup' else ('error' if ok == 'partial' or not ok else 'ok'), text)
            self.status.set(text)
            if ok == 'backup':
                messagebox.showwarning('跨盘移动：源备份已保留', text, parent=self.root)
            elif not ok or ok == 'partial':
                messagebox.showerror('文件操作失败', text, parent=self.root)
            if ok:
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
            if getattr(self, 'local_api', None) is not None:
                self.local_api.record_gui('plugin', 'ok' if ok else 'error', text)
            self.status.set(text)
            if not ok:
                messagebox.showerror('插件执行失败', text, parent=self.root)
        delay = 8 if time.monotonic() < self._quick_poll_until else 30
        if not self.closed:
            self.poll_job = self.root.after(delay, self.poll_results)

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
        if self._focus_job is not None:
            self.root.after_cancel(self._focus_job)
            self._focus_job = None
        if self.local_api is not None:
            self.local_api.close()
            self.local_api = None
        for widget in [getattr(self, 'preview', None), *self._reading_text_widgets()]:
            if widget is not None:
                self.dispose_html(widget)
        if hasattr(self, 'zoom_controller'):
            self.zoom_controller.close()
        if getattr(self, 'folder_search', None) is not None:
            self.folder_search.close()
        self._cancel_preview_jobs()
        if self._watch_job is not None:
            self.root.after_cancel(self._watch_job)
            self._watch_job = None
        if self._directory_watcher is not None:
            self._directory_watcher.close()
            self._directory_watcher = None
        if self.poll_job is not None:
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
        for pane, side in ((self.left, 'left'), (self.right, 'right')):
            pane.tab_switching = True
            while pane.tab_bar.tabs():
                pane.tab_bar.forget(0)
            pane.tab_states = []
            active = data[side]['active']
            active_index = 0
            for old_index, item in enumerate(data[side]['tabs']):
                state = {'id': uuid.uuid4().hex, 'path': Path(item['path']), 'selected': None,
                         'name': item['name'], 'pinned': item['pinned'],
                         'lock_mode': item.get('lock_mode', 'fixed' if item['pinned'] else None),
                         'lock_root': item.get('lock_root', item['path'] if item['pinned'] else None)}
                if old_index == active: active_index = len(pane.tab_states)
                pane.tab_states.append(state)
                pane.tab_bar.add(tk.Frame(pane.tab_bar), text=pane.state_label(state))
            pane.tab_index = active_index
            pane.tab_bar.select(pane.tab_index)
            pane.tab_switching = False
            pane.load_tab(pane.tab_index)

    def session_snapshot(self):
        result = {'version': 2}
        for pane, side in ((self.left, 'left'), (self.right, 'right')):
            result[side] = {'active': pane.tab_index, 'tabs': [
                {'path': str(tab['path']), 'name': tab.get('name'), 'pinned': bool(tab.get('pinned', False)),
                 'lock_mode': (tab.get('lock_mode') or 'fixed') if tab.get('pinned') else None,
                 'lock_root': str(tab.get('lock_root') or tab['path']) if tab.get('pinned') else None}
                for tab in pane.tab_states]}
        return result

    def export_tabs(self, pane, both=False):
        path = filedialog.asksaveasfilename(parent=self.root, title='导出标签', defaultextension='.json', filetypes=[('标签文件', '*.json')])
        if not path: return
        try:
            if self.session_store and os.path.normcase(os.path.realpath(path)) == os.path.normcase(os.path.realpath(self.session_store.path)):
                raise SessionError('不能覆盖当前会话记录，请选择其他文件')
            write_exchange(path, export_data(self.session_snapshot(), None if both else ('left' if pane is self.left else 'right')))
            self.status.set('标签已导出')
        except (SessionError, OSError) as exc:
            messagebox.showerror('导出标签失败', str(exc), parent=self.root)

    def import_tabs(self, pane, replace=False):
        path = filedialog.askopenfilename(parent=self.root, title='导入标签', filetypes=[('标签文件', '*.json'), ('所有文件', '*.*')])
        if not path: return
        try:
            data = read_exchange(path)
            snapshot = merge_import(self.session_snapshot(), data, 'left' if pane is self.left else 'right', replace)
            if replace and not messagebox.askyesno('替换标签', '将替换导入范围内的现有标签（包括固定标签），是否继续？', parent=self.root):
                return
            self.restore_session(snapshot)
            self.schedule_session_save()
            self.status.set('标签已导入')
        except (SessionError, OSError) as exc:
            messagebox.showerror('导入标签失败', str(exc), parent=self.root)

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

    def _paint_divider(self, event=None, *, hover=False):
        bar = self.divider
        x, mid = bar.winfo_width() // 2, bar.winfo_height() // 2
        hot = hover or self._split_offset is not None
        bar.delete('all')
        bar.create_line(x, 0, x, mid * 2, fill=self.palette['accent' if hot else 'border'],
                        width=2 if hot else 1)
        bar.create_line(x, mid - 18, x, mid + 18, fill=self.palette['accent'], width=4, capstyle='round')

    def _size_split(self, event=None):
        # Only the first pane requests a width. The second takes all remaining space.
        available = self.panels.winfo_width() - self.divider.winfo_reqwidth()
        if available < 2: return
        minimum = min(180, available // 2)
        width = round(available * self._split_ratios[self.focus_mode])
        first = self.active if self.focus_mode else self.left
        first.configure(width=max(minimum, min(available - minimum, width)))

    def _begin_split(self, event):
        self._split_offset = event.x
        self._paint_divider()

    def _drag_split(self, event):
        if self._split_offset is None: return
        available = self.panels.winfo_width() - self.divider.winfo_reqwidth()
        if available <= 360: return
        x = event.x_root - self.panels.winfo_rootx() - self._split_offset
        self._split_ratios[self.focus_mode] = max(180, min(available - 180, x)) / available
        self._size_split()

    def _end_split(self, event):
        self._drag_split(event)
        self._split_offset = None
        self._paint_divider()

    def _reset_split(self, event):
        self._split_offset = None
        self._split_ratios[self.focus_mode] = .5
        self._size_split()

    def toggle_focus_mode(self):
        if self.reading.winfo_ismapped():
            self.reading.pack_forget(); self.panels.pack(fill='both', expand=True)
        self.focus_mode = not self.focus_mode
        if self.focus_mode:
            other = self.right if self.active is self.left else self.left
            other.pack_forget()
            self.active.pack_configure(before=self.divider, expand=False)
            self.preview_frame.pack(side='left', fill='both', expand=True)
            self._size_split()
            self.update_preview(self.active)
        else:
            self.preview_generation += 1
            self._cancel_preview_jobs()
            self.preview_heading.set_focused(False)
            self.dispose_tabular_preview()
            self.dispose_html(self.preview)
            self.preview_frame.pack_forget()
            self.left.pack(side='left', fill='both', expand=False, before=self.divider)
            self.right.configure(width=1)
            self.right.pack(side='left', fill='both', expand=True, after=self.divider)
            self._size_split()
        self._sync_layout_labels()
        self.active.list.focus_set()
        return 'break'

    def close_all_shortcut(self, event=None):
        if self.reading.winfo_manager() == 'pack' or (event is not None and self.editable_widget(event.widget)):
            return
        return self.active.close_all_tabs()

    def copy_opposite_shortcut(self, event=None):
        if self.reading.winfo_manager() == 'pack' or (event is not None and self.editable_widget(event.widget)):
            return
        return self.active.transfer_tab(self.active.tab_index, copy=True)

    def next_tab(self, event=None):
        if self.reading.winfo_manager() == 'pack':
            tabs = self.notebook.tabs()
            if tabs:
                self.notebook.select((self.notebook.index(self.notebook.select()) + 1) % len(tabs))
            return 'break'
        pane = self.active
        # The bar reflects every key immediately. The directory switch itself
        # is coalesced until idle, so pane.tab_index may still be one tab behind.
        current = pane.tab_bar.index(pane.tab_bar.select())
        pane.tab_bar.select((current + 1) % len(pane.tab_states))
        pane.list.focus_set()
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

    def reading_back(self, event=None):
        """Leave reading without closing files; preserve the prior panel layout."""
        if self.reading.winfo_manager() != 'pack':
            return None
        if event is not None and self.navigation_modified(event):
            return None
        widget = getattr(event, 'widget', None)
        if widget is not None:
            if isinstance(widget, (tk.Entry, ttk.Entry, ttk.Combobox, tk.Spinbox)):
                return None
            if isinstance(widget, tk.Text) and str(widget.cget('state')) != 'disabled':
                return None
        self.show_panels()
        return 'break'

    @staticmethod
    def navigation_modified(event):
        # Windows Tk uses Mod1 for NumLock and a separate bit for Alt.
        return bool(getattr(event, 'state', 0) & (0x1 | 0x4 | 0x20000 | (0 if os.name == 'nt' else 0x8)))

    @staticmethod
    def editable_widget(widget):
        if isinstance(widget, ttk.Combobox):
            return str(widget.cget('state')) != 'readonly'
        if isinstance(widget, (tk.Entry, ttk.Entry, tk.Spinbox)):
            return True
        return isinstance(widget, tk.Text) and str(widget.cget('state')) != 'disabled'

    def focus_content(self, event=None):
        """Resume the visible file view, or the selected document in the reader."""
        if self.reading.winfo_manager() != 'pack':
            self.active.list.focus_set()  # WorkspaceList also routes to the shelf.
        elif self.notebook.select():
            page = self.notebook.nametowidget(self.notebook.select())
            for child in page.winfo_children():
                if isinstance(child, TabularPreview):
                    child.first.focus_set()
                    break
                if isinstance(child, tk.Text):
                    host = getattr(child, '_html_host', None)
                    if host is not None:
                        host.focus()
                    else:
                        child.focus_set()
                    break
        return 'break'

    def bind_selector_exit(self, combo):
        # The dropdown consumes Escape in Tcl. When it hands focus back,
        # finish the one-shot selection without leaving arrow keys in the box.
        def after_close(event):
            if getattr(combo, '_posted', False):
                combo._posted = False
                self.focus_content()
        combo.configure(postcommand=lambda: setattr(combo, '_posted', True))
        combo.bind('<FocusIn>', after_close, add='+')
        combo.bind('<Escape>', self.focus_content)
        combo.bind('<Return>', self.focus_content)

    def recover_focus(self, event=None):
        """Check once after a focus transition, after Tk has mapped the next view."""
        if self.closed:
            return
        # On Windows restoring the window can replace the last entry with the
        # toplevel before its children are mapped. Remember it across that gap.
        if event is not None and event.type == tk.EventType.Unmap and event.widget is self.root:
            try:
                self._unmapped_focus = self.root.focus_lastfor()
            except (tk.TclError, KeyError):
                self._unmapped_focus = None
        if self._focus_job is not None:
            return
        if event is not None and event.type == tk.EventType.FocusIn and event.widget is not self.root:
            return
        self._focus_job = self.root.after_idle(self._check_focus)

    def _check_focus(self):
        self._focus_job = None
        if self.closed or not self.root.winfo_viewable():
            return
        try:
            current = self.root.focus_get()
            # No Tk focus can mean another application or a native browser.
            if current is None or current.winfo_toplevel() is not self.root or self.root.grab_current():
                return
            previous, self._unmapped_focus = self._unmapped_focus, None
            if (current is self.root and previous is not None and previous is not self.root
                    and previous.winfo_exists() and previous.winfo_manager()):
                previous.focus_set()
                return
            if self.focus_mode:
                in_preview = str(current).startswith(str(self.preview_frame) + '.')
                self.preview_heading.set_focused(in_preview)
            if current is not self.root and current.winfo_viewable():
                return
        except (tk.TclError, KeyError):
            # A combobox popdown belongs to Tcl, not the Python widget tree.
            return
        self.focus_content()

    def workspace_escape(self, event):
        if self.reading.winfo_manager() == 'pack':
            return self.reading_back(event)
        if not self.navigation_modified(event) and not self.editable_widget(event.widget):
            return self.focus_content()

    def resume_navigation(self, event):
        # A toolbar button may retain focus after activation. Consume the
        # first arrow exactly once, without taking it away from editors.
        if (self.reading.winfo_manager() == 'pack' or self.navigation_modified(event)
                or (event.widget is not self.root and not isinstance(event.widget, (tk.Button, ttk.Button)))):
            return
        self.focus_content()
        if self.active.shelf.enabled:
            return self.active.shelf.key(event)
        return self.active.on_list_key(event)

    def workspace_backspace(self, event, pane=None):
        """Navigate from non-editing controls as well as the file list."""
        if self.reading.winfo_manager() == 'pack':
            return self.reading_back(event)
        if self.navigation_modified(event):
            return None
        widget = event.widget
        if self.editable_widget(widget):
            return None
        (pane or self.active).up()
        return 'break'

    def bind_reading_back(self, widget):
        # Read-only Text consumes Backspace in its class binding before root.
        widget._reading_back = self.reading_back
        widget.bind('<BackSpace>', self.reading_back, add='+')
        widget.bind('<Escape>', self.reading_back, add='+')
        if isinstance(widget, tk.Text):
            self.register_readonly_shortcuts(widget)

    def enter_preview_directory(self, event):
        if not self.focus_mode or not self._preview_is_directory or self.navigation_modified(event):
            return
        item = self.active.selected()
        if item and item.is_dir and not self.active.nav_pending:
            return self.active.open_selected(event)
        return 'break'

    def preview_back(self, event=None):
        """Leave a read-only preview without changing the current directory."""
        if self.reading.winfo_manager() == 'pack' or not self.focus_mode:
            return None
        if event is not None and getattr(event, 'keysym', 'BackSpace') not in ('BackSpace', 'Escape', 'Left'):
            return None
        if event is not None and self.navigation_modified(event):
            return None
        self.active.list.focus_set()
        return 'break'

    def focus_file_preview(self):
        if self._tabular_view is not None and self._tabular_view.winfo_exists():
            self._tabular_view.first.focus_set()
        else:
            host = getattr(self.preview, '_html_host', None)
            state = getattr(self.preview, '_html_state', None)
            if host is not None and state and state.get('mode') == 'page': host.focus()
            else: self.preview.focus_set()
        return 'break'

    def focus_search(self, event=None):
        if self.reading.winfo_manager() == 'pack':
            self.show_panels()
        self.active.search.focus_set()
        return 'break'

    def focus_path(self, event=None):
        if self.reading.winfo_manager() == 'pack':
            self.show_panels()
        self.active.trail.edit()
        return 'break'

    def switch_view(self, event=None):
        self.views.select(not self.views.floating)
        return 'break'

    def toggle_directory_tabs(self, event=None):
        if self.reading.winfo_manager() == 'pack':
            self.show_panels()
        self.active.heading.toggle()
        return 'break'

    def focus_drives(self, event=None):
        if self.reading.winfo_manager() == 'pack':
            self.show_panels()
        self.active.drive.focus_set()
        return 'break'

    def set_preview(self, value, segments=None, spans=None, *, directory=False):
        self.cancel_html_source_render(self.preview)
        self.style_code(self.preview, enabled=spans is not None)
        self.invalidate_markdown_render(self.preview)
        self.preview.config(state='normal'); self.preview.delete('1.0', 'end')
        self._preview_image = None
        self._image_preview_source = None
        self._image_preview_scale = 1.0
        # Folder icons need breathing room; reset when switching to text or code.
        self.preview.configure(wrap='word' if segments is not None else 'none',
                               spacing1=3 if directory else 0,
                               spacing3=3 if directory else 0)
        self.preview._directory_icons = {}
        self.preview._directory_view = value if isinstance(value, DirectoryPreview) else None
        if self.preview._directory_view:
            self.preview.configure(wrap='word')
            value.render(self)
            value = value.text
        else:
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
            apply_highlight(self.preview, spans, self.code_palette)
        self.preview.config(state='disabled')

    def _refine_markdown(self, header, segments):
        # The user may already be reading or selecting the first page. Only
        # restore positions that still point to the same text after formatting.
        widget = self.preview
        top = widget.index('@0,0')
        line = widget.get(top, top+' lineend')
        selection = tuple(str(i) for i in widget.tag_ranges('sel'))
        selected = widget.get(*selection) if selection else None
        self.set_preview(header, segments)
        if top != '1.0' and line and widget.get(top, top+' lineend') == line:
            widget.yview(top)
        if selection and selected and widget.get(*selection) == selected:
            widget.tag_add('sel', *selection)

    def set_format_preview(self, result):
        self.set_preview(result.text)
        if result.kind == 'image' and result.image_png:
            try:
                image = tk.PhotoImage(master=self.preview, data=result.image_png, format='png')
                self.preview.configure(state='normal')
                self.preview.image_create('end', image=image)
                self._preview_image = image
                self._image_preview_source = result.image_png
                self._image_preview_scale = 1.0
            except tk.TclError as exc:
                self.preview.insert('end', f'\n图片无法显示：{exc}')
            finally:
                self.preview.configure(state='disabled')

    def preview_image_zoom(self, direction):
        data = getattr(self, '_image_preview_source', None)
        if not data: return None
        try:
            from PIL import Image, ImageTk
            scale = 1.0 if direction == 0 else max(0.25, min(4.0, self._image_preview_scale * (1.25 if direction > 0 else 0.8)))
            with Image.open(io.BytesIO(data)) as source:
                width, height = max(1, round(source.width * scale)), max(1, round(source.height * scale))
                image = ImageTk.PhotoImage(source.resize((width, height), Image.Resampling.LANCZOS), master=self.preview)
            self.preview.configure(state='normal')
            names = self.preview.image_names()
            if names: self.preview.image_configure(names[0], image=image)
            self.preview.configure(state='disabled')
            self._preview_image = image; self._image_preview_scale = scale
            self.status.set(f'图片预览缩放 {round(scale * 100)}% · Ctrl+0 恢复')
        except (ImportError, OSError, ValueError, tk.TclError) as exc:
            self.preview.configure(state='disabled'); self.status.set(f'图片缩放失败：{exc}')
        return 'break'

    def preview_image_wheel(self, event):
        if self.root.focus_get() is self.preview and getattr(self, '_image_preview_source', None):
            return self.preview_image_zoom(1 if event.delta > 0 else -1)
        return None

    def preview_image_drag_start(self, event):
        if self.root.focus_get() is self.preview and getattr(self, '_image_preview_source', None):
            self.preview.scan_mark(event.x, event.y)

    def preview_image_drag(self, event):
        if self.root.focus_get() is self.preview and getattr(self, '_image_preview_source', None):
            self.preview.scan_dragto(event.x, event.y, gain=1)
            return 'break'

    @staticmethod
    def invalidate_markdown_render(widget):
        widget._markdown_render_epoch = getattr(widget, '_markdown_render_epoch', 0) + 1

    def render_markdown_incrementally(self, widget, segments, is_stale=lambda: False):
        epoch = getattr(widget, '_markdown_render_epoch', 0)
        def cancelled():
            return (self.closed or getattr(widget, '_markdown_render_epoch', 0) != epoch
                    or is_stale() or not widget.winfo_exists())
        render_markdown(widget, segments, self.palette, incremental=True, cancelled=cancelled)

    def _cancel_preview_jobs(self):
        for job in (self.preview_job, self.preview_detail_job):
            if job is not None:
                self.root.after_cancel(job)
        self.preview_job = self.preview_detail_job = None

    def _apply_preview_colours(self, generation, spans, start=0):
        self.preview_detail_job = None
        if self.closed or generation != self.preview_generation or not self.focus_mode:
            return
        end = start+500
        apply_highlight(self.preview, spans[start:end], self.code_palette, reset=start == 0)
        if end < len(spans):
            self.preview_detail_job = self.root.after(5, self._apply_preview_colours, generation, spans, end)

    def _warm_visible_excel(self, pane):
        # Load the optional reader once, only when a workbook is in view in
        # preview mode. Do not inspect or open any file before selection.
        if self._excel_warming or 'openpyxl' in sys.modules or not pane.visible_indices:
            return
        first = pane.shelf.target if pane.shelf.enabled else max(0, pane.list.nearest(0)-1)
        end = first+7 if pane.shelf.enabled else pane.list.nearest(pane.list.winfo_height())
        visible = pane.visible_indices[first:end]
        if not any(not pane.entries[i].is_dir and pane.entries[i].name.casefold().endswith(('.xlsx', '.xlsm'))
                   for i in visible):
            return
        self._excel_warming = True
        def warm():
            try:
                import openpyxl
            except Exception:
                pass  # An actual selection still reports reader errors normally.
        threading.Thread(target=warm, daemon=True, name='excel-reader').start()

    def update_preview(self, pane):
        if not self.focus_mode or pane is not self.active or not hasattr(self, 'preview'):
            return
        self.preview_generation += 1
        generation = self.preview_generation
        self.dispose_tabular_preview()
        if getattr(self.preview, '_html_state', None) or getattr(self.preview, '_html_host', None):
            self.dispose_html(self.preview)
            self.preview._html_state = None
            self.html_preview_button.pack_forget()
            self.html_network_button.pack_forget()
            for button in self.html_navigation_buttons: button.pack_forget()
            self.preview_header_label.config(text='预览 · ←/Esc 返回 · Alt+←/→ 选链接 · 图片滚轮缩放、拖动平移')
        pending = self.preview_job is not None
        self._cancel_preview_jobs()
        item = pane.selected()
        self._warm_visible_excel(pane)
        self._preview_incomplete = item is not None
        same_placeholder = pending and item and self._preview_is_directory == item.is_dir
        self._preview_is_directory = bool(item and item.is_dir)
        self.preview_heading.select(item)
        if item is None:
            self.set_preview('选择文件查看预览；目录按 Enter 进入。')
            return
        if not same_placeholder:
            self.set_preview('正在读取目录…' if item.is_dir else '正在读取预览…', directory=item.is_dir)
        # Merge rapid cursor movement into one preview job. Like Yazi's preview
        # scope, every older job is invalidated immediately when selection changes.
        self.preview_job = self.root.after(PREVIEW_DEBOUNCE_MS, lambda: self.start_preview(item, generation))

    def start_preview(self, item, generation):
        self.preview_job = None
        if self.closed or generation != self.preview_generation or not self.focus_mode:
            return
        self._expect_result()
        if not item.is_dir and item.path.suffix.casefold() == '.tab':
            self._preview_incomplete = False
            # Build a lightweight shell on Tk; all file I/O and indexing occur
            # on its cancellable background workers, outside read_preview's 2 MiB cap.
            preview_had_focus = self.root.focus_get() is self.preview
            self.preview.pack_forget()
            for bar in self.preview._html_scrollbars: bar.pack_forget()
            self._tabular_view = TabularPreview(self.preview_frame, item.path,
                                               switch_to_list=lambda: self.active.list.focus_set())
            # Treeview's class bindings may consume keys before the root, just
            # as Text does. The search Entry is deliberately not bound here.
            for table in (self._tabular_view.first, self._tabular_view.rest):
                for key in ('<BackSpace>', '<Escape>', '<Left>'):
                    table.bind(key, self.preview_back)
            self._tabular_view.pack(fill='both', expand=True, padx=8, pady=5)
            if preview_had_focus: self._tabular_view.first.focus_set()
            self.apply_workspace_colors(self._tabular_view)
            if hasattr(self, 'zoom_controller'): self.zoom_controller.refresh()
            return
        self._run_preview(generation, lambda cancelled: self._prepare_preview(item, generation, cancelled))

    def _defer_detail(self, generation, prepare):
        self.preview_detail_job = self.root.after(65, self._run_preview, generation, prepare)

    def _run_preview(self, generation, prepare):
        self.preview_detail_job = None
        def cancelled():
            return self.closed or generation != self.preview_generation or not self.focus_mode
        def work():
            if cancelled(): return
            try:
                result = prepare(cancelled)
            except Exception as exc:
                result = PreviewUpdate(f'无法预览：{exc}')
            if result is not None and not cancelled():
                self.preview_results.put((generation, result))
        if not cancelled():
            threading.Thread(target=work, daemon=True, name=f'preview-{generation}').start()

    def _prepare_preview(self, item, generation, cancelled):
        if item.is_dir:
            if isinstance(self.service, YaziDirectoryService):
                result = self.service.preview_directory(item.path, DirectoryPreview.LIMIT, cancelled)
            else:
                result = self.service.list_directory(item.path)
            if not cancelled():
                return PreviewUpdate(DirectoryPreview(*result))
            return
        registry = getattr(self, '_format_preview_registry', None)
        if registry is None:
            registry = self._format_preview_registry = builtin_registry()
        if registry.supports(item.path):
            return PreviewUpdate(registry.prepare(item.path, cancelled))
        suffix = item.path.suffix.casefold()
        if suffix in ('.html', '.htm'):
            self.prepare_html(None, generation, item.path, html_initial_source(item.path), cancelled)
            return
        markdown = suffix in ('.md', '.markdown')
        text, encoding = read_preview(item.path, limit=MARKDOWN_BYTES) if markdown else read_preview(item.path)
        if cancelled(): return
        header = f'{item.path}  ·  {encoding}  ·  只读\n\n'
        if markdown:
            quick = fast_tables(text, cancelled)
            if quick is not None: return PreviewUpdate(header, quick)
            if len(text) > MAX_MARKDOWN_CHARS:
                notice = f'[文档超过富渲染长度上限 {MAX_MARKDOWN_CHARS} 字符，显示完整原文]\n\n'
                return PreviewUpdate(header, markdown_plain_fallback(text, notice))
            def format_document(cancelled):
                segments = prepare_markdown(text, document_path=item.path,
                                            cancelled=cancelled)
                if cancelled(): return
                if len(segments) > MAX_MARKDOWN_SEGMENTS:
                    notice = '[文档格式较复杂，预览显示原文；阅读区同样可能显示原文]\n\n'
                    segments = markdown_plain_fallback(text, notice)
                return PreviewUpdate(header, segments)
            # Bound the extra parse even when the file contains many tables.
            loading = text_while_loading(text[:MARKDOWN_SKELETON_CHARS])
            if len(text) > MARKDOWN_SKELETON_CHARS:
                loading.append(('\n\n正在排版后续内容…', ()))
            return PreviewUpdate(header, loading, refine=format_document)
        if len(text) > 65536:
            text = text[:65536]
            header += '[预览仅显示前 65536 字符；打开文件可阅读完整内容]\n\n'
        value = header + text
        def highlight(cancelled):
            spans = prepare_highlight(item.path, text, cancelled=cancelled)
            if not cancelled():
                # Store document indices so repaints after a theme change use
                # the same offsets past the path and optional truncation notice.
                offset = header.count('\n')
                def shifted(index):
                    line, col = index.split('.')
                    return f'{int(line) + offset}.{col}'
                return PreviewUpdate(value, spans=[(tag, shifted(start), shifted(end))
                                                    for tag, start, end in spans])
        return PreviewUpdate(value, spans=[], refine=highlight) if suffix in LEXERS else PreviewUpdate(value)

    def dispose_tabular_preview(self):
        view = self._tabular_view
        if view is not None:
            self._tabular_view = None
            if view.winfo_exists(): view.destroy()
            for index, bar in enumerate(self.preview._html_scrollbars):
                if bar.winfo_exists() and not bar.winfo_manager():
                    bar.pack(side='right' if index == 0 else 'bottom', fill='y' if index == 0 else 'x')
            if self.preview.winfo_exists() and not self.preview.winfo_manager():
                self.preview.pack(fill='both', expand=True, padx=INSET, pady=(0, INSET))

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
        self.focus_content()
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

    def style_code(self, widget, enabled=True):
        if hasattr(self, 'zoom_controller'):
            self.zoom_controller.code_view(widget, enabled)
        p = self.code_palette if enabled else self.palette
        widget.configure(background=p['field'], foreground=p['text'], insertbackground=p['text'],
                         selectbackground=p['selected'], selectforeground=p['on_selected'],
                         inactiveselectbackground=p['selected'])
        if enabled:
            for tag, color in p['syntax'].items():
                widget.tag_configure('syntax_' + tag, foreground=color)
            widget.tag_raise('sel')
        if widget is self.preview:
            if enabled and not self.code_picker.winfo_manager():
                self.code_picker.pack(side='right', before=self.preview_heading.title, padx=5)
            elif not enabled:
                self.code_picker.pack_forget()

    def apply_code_theme(self, name, *, background=None):
        if name not in code_theme.NAMES:
            raise ValueError('未知代码主题')
        if background:
            self.code_backgrounds[name] = background
        elif background == '':
            self.code_backgrounds.pop(name, None)
        self.code_name = name
        self.code_label.set(name + ' ▾')
        self.code_palette = code_theme.resolve(name, self.code_backgrounds, self.palette)
        for widget in [self.preview, *self._reading_text_widgets()]:
            if getattr(widget, '_code_spans', None) is not None:
                self.style_code(widget)
        if self.code_path is None:
            self.status.set('代码主题已切换，当前会话无法保存设置')
            return
        try:
            code_theme.save(self.code_path, name, self.code_backgrounds)
            self.status.set(f'代码主题已保存：{name}')
        except OSError as exc:
            self.status.set(f'代码主题已切换，保存失败：{exc}')

    def apply_theme(self, name, persist=False):
        if name not in THEMES:
            raise ValueError('未知配色')
        self.theme_name, self.palette = name, THEMES[name]
        self.code_palette = code_theme.resolve(self.code_name, self.code_backgrounds, self.palette)
        self.root._workspace_palette = self.palette
        self.theme_var.set(name)
        configure_workspace_style(self.root, self.palette)
        self.root.option_add('*TCombobox*Listbox.background', self.palette['field'])
        self.root.option_add('*TCombobox*Listbox.foreground', self.palette['text'])
        self.root.option_add('*TCombobox*Listbox.selectBackground', self.palette['selected'])
        self.root.option_add('*TCombobox*Listbox.selectForeground', self.palette['on_selected'])
        self.apply_workspace_colors(self.root)
        self._paint_divider()
        style_tools(self)
        if hasattr(self, 'zoom_controller'): self.zoom_controller.refresh()
        for pane in (getattr(self, 'left', None), getattr(self, 'right', None)):
            if pane is not None: pane.tab_bar.refresh()
        if hasattr(self, 'active'): self.set_active(self.active, restyle=True)
        if getattr(self, 'folder_search', None) is not None:
            self.folder_search.restyle()
        for widget in [getattr(self, 'preview', None), *self._reading_text_widgets()]:
            if widget is None:
                continue
            if getattr(widget, '_markdown_blocks', None) is None:
                if getattr(widget, '_code_spans', None) is not None:
                    self.style_code(widget)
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

    def _workspace_min_size(self, event=None):
        if event is not None and event.widget is not self.root:
            return
        factor = self._workspace_zoom_factor
        # Narrow windows wrap toolbar actions onto additional lines.
        narrow = self.root.winfo_width() < 1000
        screen_limit = max(500, self.root.winfo_screenheight() - 80)
        minimum_height = min(screen_limit, 540 + max(0, round((factor - 1) * (620 if narrow else 260))))
        if tuple(map(int, self.root.minsize())) != (760, minimum_height):
            self.root.minsize(760, minimum_height)

    def refresh_zoom_images(self, factor):
        self._workspace_zoom_factor = factor
        self.root._art_zoom = factor
        refresh_art(self)
        self._workspace_min_size()
        # A live browser applies zoom in place, without reloading the page.
        for widget in [getattr(self, 'preview', None), *self._reading_text_widgets()]:
            host = getattr(widget, '_html_host', None) if widget is not None else None
            if host is not None:
                host.set_zoom(factor)

    def filter_shortcut(self, event):
        if event.widget in (self.active.file_view, self.active.search):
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
                plugin_dir = Path(config) / 'plugins'
                messagebox.showinfo(
                    '暂无适配插件',
                    '插件运行器已配置，但尚未安装适配图形界面的插件。\n\n'
                    '目前仅支持显式声明 gui-context-v1 的适配插件；普通 Yazi 插件不能直接运行。\n'
                    f'插件安装目录：{plugin_dir}\n\n'
                    '每个插件需放在 <名称>.yazi 文件夹内，并包含 main.lua 和 gui-context.json。',
                    parent=self.root)
                self.status.set('暂无已安装的图形适配插件')
                return 'break'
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
        if self.reading.winfo_manager() == 'pack' or (require_list and self.root.focus_get() is not self.active.file_view):
            self.status.set('请先聚焦文件列表，再执行跨栏操作')
            return 'break'
        pane = self.active
        if len(pane.list.curselection()) > 1:
            messagebox.showinfo('文件操作', '批量文件操作尚未实现；为防止只处理其中一项，请先选择单个文件。', parent=self.root)
            return 'break'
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
        size_label = ('目录未扫描' if kind == 'move' else '目录大小需扫描') if plan.is_directory else f'{plan.size} 字节'
        directory_move_note = ('\n符号链接保留原始目标：相对链接可能指向其他位置或失效；绝对链接仍指向原路径，悬空链接仍可能悬空。连接点及其他重解析点不支持。' if plan.is_directory else '')
        if kind == 'move':
            directory_move_note += '\n跨盘复制目前无法保证保留全部文件流和权限；源将保留为完整备份，空间不会自动释放。'
        else:
            directory_move_note += '\n复制目前无法保证保留备用数据流、权限或其他全部元数据，请保留源文件。'
        if not messagebox.askyesnocancel('确认' + label, f'{label}所选对象？\n\n源：{plan.source}\n目标：{plan.destination}\n大小：{size_label}\n\n不会覆盖已存在的文件。{directory_move_note}\n操作期间请勿通过其他程序重命名或替换源文件及源、目标目录；并发替换保护尚未完成。', parent=self.root, default='no'):
            self.status.set('操作已取消，文件未修改')
            return
        self.status.set(f'正在{label}：{plan.source} → {plan.destination}')
        self.operation_running = True
        def work():
            try:
                result = execute_operation(plan, confirmed=True)
                if isinstance(result, CrossVolumeMoveResult):
                    text = f'目标默认数据与受支持链接已复制并校验：{result.destination}\n目标可能缺失备用数据流、权限或其他元数据；原源已保留为完整备份：{result.backup}\n源盘空间尚未释放。确认所有数据和元数据安全前请勿删除备份。'
                    self.operation_results.put(('backup', text, pane, plan.source.parent, target, target_dir))
                else:
                    self.operation_results.put((True, f'{label}完成：{result}', pane, plan.source.parent, target, target_dir))
            except Exception as exc:
                self.operation_results.put((False, f'{label}失败：{exc}', pane, plan.source.parent, target, target_dir))
        threading.Thread(target=work, daemon=True, name='file-operation').start()

    def open_current_console(self, pane=None):
        pane = pane or self.active
        if pane.current_path is None or pane.nav_pending or pane.path_error:
            self.status.set('请等待当前目录加载完成')
            return
        try:
            open_console(pane.current_path)
        except ExternalToolError as exc:
            messagebox.showerror('无法打开控制台', str(exc), parent=self.root)

    def selected_file_paths(self, pane):
        if pane.search_pending or pane.nav_pending or pane.path_error:
            return ()
        return tuple(pane.entries[pane.visible_indices[row - 1]].path
                     for row in pane.list.curselection()
                     if 0 < row <= len(pane.visible_indices))

    def daily_file_action(self, pane, action, paths=None, target=None):
        paths = tuple(paths if paths is not None else self.selected_file_paths(pane))
        target = Path(target) if target is not None else pane.current_path
        if self.operation_running:
            messagebox.showwarning('文件操作', '请等待当前文件操作完成。', parent=self.root)
            return 'break'
        try:
            if action in ('copy', 'cut'):
                write_clipboard(paths, cut=action == 'cut', hwnd=self.root.winfo_id())
                self.status.set(f'已{"剪切" if action == "cut" else "复制"} {len(paths)} 项到剪贴板')
                return 'break'
            sequence = None
            if action == 'paste':
                paths, cut, sequence = read_clipboard()
                action = 'move' if cut else 'copy'
                if pane.nav_pending or pane.path_error or target is None:
                    raise ShellOperationError('请等待目标目录加载完成。')
            elif action in ('recycle', 'delete'):
                if not paths: raise ShellOperationError('请先选择文件或文件夹。')
                label = '永久删除' if action == 'delete' else '移到回收站'
                sample = '\n'.join(str(p) for p in paths[:8])
                if len(paths) > 8: sample += f'\n……共 {len(paths)} 项'
                if not messagebox.askyesnocancel('确认' + label, f'{label}以下 {len(paths)} 项？\n\n{sample}', parent=self.root, default='yes'):
                    return 'break'
            else:
                raise ShellOperationError('未知文件操作。')
        except (ShellOperationError, OSError) as exc:
            messagebox.showerror('文件操作', str(exc), parent=self.root)
            return 'break'
        self.operation_running = True
        self.status.set('正在执行文件操作…')
        source_dir = paths[0].parent if paths else None
        other = self.right if pane is self.left else self.left
        # Resolve Tk-owned values before entering the worker thread.
        hwnd = self.root.winfo_id()
        current = pane.current_path
        other_current = other.current_path
        def safe_work():
            try:
                perform(action, paths, target if action in ('copy', 'move') else None, hwnd)
                if sequence is not None and action == 'move': clear_if_unchanged(sequence)
                self.operation_results.put((True, '文件操作完成', pane, current, other, other_current))
            except Exception as exc:
                self.operation_results.put(('partial', str(exc), pane, current, other, other_current))
        threading.Thread(target=safe_work, daemon=True, name='windows-file-operation').start()
        return 'break'

    def path_context_menu(self, event):
        pane = event.widget.pane if hasattr(event.widget, 'pane') else None
        if pane is None:
            pane = self.left if event.widget in (self.left.path_entry, self.left.trail) else self.right
        pane.activate()
        self.show_context_menu(pane, None, event, from_path=True)
        return 'break'

    def show_context_menu(self, pane, item, event, *, from_path=False):
        current_dir = pane.current_path
        if item is not None and not from_path:
            target_path = item.path
            is_dir = item.is_dir
            selected = self.selected_file_paths(pane)
            clicked = pane.path_key(item.path)
            if any(pane.path_key(path) == clicked for path in selected):
                paths = selected
            else:
                paths = (item.path,)
            open_dir = item.path if item.is_dir else item.path.parent
            names = paths
        else:
            # Blank list area and the path bar use this pane's directory as
            # context for SVN/Git, compare, paste and open-here. Do not treat
            # leftover selection or the current directory as a rename, cut,
            # move or delete target.
            target_path = current_dir
            is_dir = True
            paths = ()
            open_dir = current_dir
            names = (current_dir,) if current_dir is not None else ()
        background = item is None or from_path
        target = self.right if pane is self.left else self.left
        frozen_target = target.current_path
        callbacks = {
            'open': self.open_file,
            'enter': lambda path: pane.navigate(path),
            'refresh': lambda: self.refresh_pane(pane),
            'console_current': lambda: self.open_current_console(pane),
            'comparison_changed': lambda path: self.comparison_status.set(f'比较第一项：{path}' if path else ''),
            'paste_files': lambda: self.daily_file_action(pane, 'paste', (), current_dir),
            'manage_open_here': self.manage_open_here,
            'copy_paths': self.copy_entry_paths,
        }
        if current_dir is not None:
            callbacks['copy_names'] = lambda selected: self.copy_entry_names(selected or (current_dir,))
        if item is not None and not from_path:
            callbacks['rename'] = lambda path: self.rename_entry(pane, path)
            callbacks['copy_names'] = lambda selected: self.copy_entry_names(selected)
            if paths:
                for name, action in (('copy_files', 'copy'), ('cut_files', 'cut'), ('recycle_files', 'recycle'), ('delete_files', 'delete')):
                    callbacks[name] = lambda a=action: self.daily_file_action(pane, a, paths, current_dir)
            if len(paths) == 1 and frozen_target is not None and not target.nav_pending and not target.path_error:
                callbacks.update(copy=lambda path: self.start_operation('copy', pane, path, frozen_target), move=lambda path: self.start_operation('move', pane, path, frozen_target))
        menu = ContextMenu(self.root, callbacks, self.comparison)
        kwargs = dict(open_dir=open_dir, names=names, custom_tools=tuple(self.open_here_tools),
                      background=background)
        args = (event.x_root, event.y_root, target_path, is_dir)
        if item is not None and not from_path and len(paths) > 1:
            menu.show(*args, multi=True, **kwargs)
        else:
            menu.show(*args, **kwargs)

    def copy_entry_paths(self, paths):
        if not paths:
            return
        try:
            text = '\n'.join(str(Path(path).absolute()) for path in paths)
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
        except (OSError, tk.TclError) as exc:
            messagebox.showerror('复制绝对路径', str(exc), parent=self.root)
            return
        self.status.set('已复制绝对路径')

    def copy_entry_names(self, paths):
        try:
            text = names_text(paths)
        except RenameError as exc:
            messagebox.showerror('复制名称', str(exc), parent=self.root)
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.status.set('已复制名称')

    def rename_shortcut(self, event=None):
        widget = getattr(event, 'widget', None) if event is not None else self.root.focus_get()
        if self._rename_dialog is not None:
            return 'break'
        if widget is not None and self.editable_widget(widget):
            return 'break'
        if self.reading.winfo_manager() == 'pack':
            return 'break'
        pane = self.active
        paths = self.selected_file_paths(pane)
        if len(paths) != 1:
            self.status.set('请选择一个文件或文件夹进行重命名')
            return 'break'
        self.rename_entry(pane, paths[0])
        return 'break'

    def rename_entry(self, pane, path):
        if self._rename_dialog is not None:
            return
        path = Path(path)
        if not path.exists():
            messagebox.showerror('无法重命名', f'对象不存在或不可访问：{path}', parent=self.root)
            return
        is_dir = path.is_dir()
        # RenameDialog waits in its constructor, so mark the dialog open first.
        self._rename_dialog = True
        try:
            dialog = RenameDialog(self.root, path, is_dir)
            new_name = dialog.result
        finally:
            self._rename_dialog = None
        if new_name is None:
            return
        try:
            renamed = rename_path(path, new_name)
        except RenameError as exc:
            messagebox.showerror('无法重命名', str(exc), parent=self.root)
            return
        self._after_rename(pane, path, renamed)

    def _after_rename(self, pane, old, new):
        for current in (self.left, self.right):
            if current.current_path is not None and current.path_key(current.current_path) == current.path_key(old):
                current.navigate(new)
                continue
            if current.current_path is not None and current.path_key(current.current_path) == current.path_key(old.parent):
                if current is pane:
                    current.tab_states[current.tab_index]['selected'] = str(new)
                    current._last_list_selection = (current.path_key(current.current_path), new)
                    # Clear the stale row so listing restore uses the renamed path.
                    current.list.selection_clear(0, 'end')
                current._listing_rename = (old, new)
                self.refresh_pane(current)
        self.status.set(f'已重命名为 {new.name}')

    def manage_open_here(self):
        def save(tools):
            if self.open_here_store is not None and self.open_here_store.writable:
                self.open_here_tools = self.open_here_store.save(tools)
            else:
                self.open_here_tools = list(tools)
            refresh_tools_async(self.open_here_tools)
        OpenHereManager(self.root, self.open_here_tools, save)

    def keyboard_context_menu(self, event=None):
        pane = self.active
        class Position: pass
        pos = Position()
        pos.x_root = pane.list.master.winfo_rootx() + 20
        pos.y_root = pane.list.master.winfo_rooty() + 20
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
        self.comparison_status.set('')
        return 'break'

    def compare_second(self):
        item = self.active.selected()
        try:
            if item is None: raise ExternalToolError('请先选择比较的第二项')
            self.comparison.compare(item.path)
        except ExternalToolError as exc:
            messagebox.showerror('比较', str(exc), parent=self.root)
        return 'break'

    def set_active(self, pane, *, restyle=False):
        if pane is not getattr(self, 'active', None):
            pane.show_location()
        elif not restyle:
            return
        self.active = pane
        for current in (getattr(self, 'left', None), getattr(self, 'right', None)):
            if current:
                active = current is pane
                if restyle or current.cget('highlightthickness'):
                    current.config(highlightthickness=0,highlightbackground=self.palette['surface'])
                style_role(current, active)

    def switch_active_button(self):
        other = self.right if self.active is self.left else self.left
        if self.focus_mode:
            self.active.pack_forget()
            other.pack(side='left', fill='both', expand=False, before=self.divider)
        self.set_active(other)
        if self.focus_mode: self._size_split()
        other.list.focus_set()
        if self.focus_mode: self.update_preview(other)
        return 'break'

    def switch_pane(self, event):
        if self.panels.winfo_manager() != 'pack':
            return
        if self.editable_widget(event.widget):
            return
        if not self.focus_mode:
            return self.switch_active_button()
        widget = event.widget
        while widget is not None:
            if widget is self.preview or widget is self._tabular_view or widget is self.preview_frame:
                self.active.list.focus_set()
                return 'break'
            widget = getattr(widget, 'master', None)
        if event.widget is not None:
            if self._tabular_view is not None and self._tabular_view.winfo_exists():
                self._tabular_view.first.focus_set()
                return 'break'
            host = getattr(self.preview, '_html_host', None)
            state = getattr(self.preview, '_html_state', None)
            if host is not None and state and state.get('mode') == 'page':
                host.focus()
            else:
                self.preview.focus_set()
            return 'break'

    def switch_pane_shortcut(self, event=None):
        if self.panels.winfo_manager() != 'pack':
            self.show_panels()
        return self.switch_active_button()

    def install_table_shortcuts(self, widget):
        widget._table_page_shortcut = self.page_table
        # Override Text's horizontal-scroll class bindings before they run.
        widget.bind('<Control-Prior>', lambda event: self.page_table(event, -1))
        widget.bind('<Control-Next>', lambda event: self.page_table(event, 1))

    def page_table(self, event, delta):
        widget = event.widget
        focused_table = None
        document = None
        while widget is not None:
            if hasattr(widget, '_show_table_page'):
                focused_table = widget
            if widget is self.preview or (isinstance(widget, tk.Text) and hasattr(widget, '_rich_windows')):
                document = widget
                break
            widget = getattr(widget, 'master', None)
        if document is None:
            return
        table = focused_table if focused_table is not None and focused_table._table_page_count > 1 else None
        if table is None and focused_table is None:
            candidates = []
            for candidate in getattr(document, '_rich_windows', ()):
                try:
                    if candidate._table_page_count <= 1 or not candidate.winfo_exists():
                        continue
                    box = document.bbox(document.index(str(candidate)))
                    if box:
                        candidates.append((abs(box[1] + box[3] / 2 - document.winfo_height() / 2), candidate))
                except (AttributeError, tk.TclError):
                    continue
            if candidates:
                table = min(candidates, key=lambda item: item[0])[1]
        if table is None:
            self.status.set('未找到可见的分页表格，请先定位或聚焦表格')
            return 'break'
        current = table._table_page
        target = max(0, min(table._table_page_count - 1, current + delta))
        if target == current:
            self.status.set('表格已在第一页' if delta < 0 else '表格已在最后一页')
        else:
            table._show_table_page(target)
            self.status.set(f'表格第 {target + 1} / {table._table_page_count} 页')
        return 'break'

    def open_file(self, path):
        key = str(path)
        if key in self.tabs:
            self.notebook.select(self.tabs[key]); self.show_reading(); return
        if path.suffix.casefold() in ('.md', '.markdown'):
            self.open_markdown(path, key)
            return
        if path.suffix.casefold() == '.tab':
            frame = tk.Frame(self.notebook, bg=PANEL)
            tk.Label(frame, text=f'{path}   ·   表格 · 只读', bg=PANEL, fg=MUTED, anchor='w').pack(fill='x', padx=8, pady=5)
            view = TabularPreview(frame, path)
            view.pack(fill='both', expand=True, padx=8, pady=5)
            self.bind_reading_back(view.first); self.bind_reading_back(view.rest)
            self.notebook.add(frame, text=path.name); self.tabs[key] = frame; self.notebook.select(frame)
            self.apply_workspace_colors(frame)
            if hasattr(self, 'zoom_controller'): self.zoom_controller.refresh()
            self.status.set(f'只读打开表格：{path}')
            self.show_reading()
            return
        if path.suffix.casefold() in ('.html', '.htm'):
            self.open_html(path, key)
            return
        frame = tk.Frame(self.notebook, bg=PANEL)
        heading = tk.Frame(frame, bg=PANEL)
        heading.pack(fill='x')
        if path.suffix.casefold() in LEXERS:
            code_theme.button(heading, self).pack(side='right', padx=8)
        tk.Label(heading, text=f'{path}   ·   只读', bg=PANEL, fg=MUTED, anchor='w').pack(fill='x', padx=8, pady=5)
        text = tk.Text(frame, wrap='none', bg='#111e2d', fg=FG, insertbackground=FG, relief='flat', font=('Consolas', 11))
        self.bind_reading_back(text)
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
                spans = prepare_highlight(path, content, cancelled=cancelled) if path.suffix.casefold() in LEXERS else None
                if not cancelled(): self.reading_results.put((key, frame, text, content, None, spans))
            except Exception as exc:
                self.reading_results.put((key, frame, text, f'无法阅读 {path.name}：{exc}', False, None))
        threading.Thread(target=work, daemon=True, name='code-reading').start()

    def prepare_html(self, target, token, path, source, cancelled):
        if cancelled(): return
        if source is None:
            # Avoid tokenizing large inline scripts before starting the browser.
            source, spans = large_html_prefix(path), []
        elif len(source) > 65536:
            spans = []
        else:
            spans = prepare_highlight(path, source, cancelled=cancelled)
        if cancelled(): return
        self.html_results.put((target, token, 'source', (source, spans, path)))

    def dispose_html(self, widget):
        """Close a live page without blocking the Tk thread and restore the text surface."""
        self.cancel_html_source_render(widget)
        host = getattr(widget, '_html_host', None)
        if host is not None:
            widget._html_host = None
            host.close()
        holder = getattr(widget, '_html_holder', None)
        if holder is not None and holder.winfo_exists():
            holder.pack_forget()
        for index, bar in enumerate(getattr(widget, '_html_scrollbars', ())):
            if bar.winfo_exists() and not bar.winfo_manager():
                bar.pack(side='right' if index == 0 else 'bottom', fill='y' if index == 0 else 'x')
        if widget.winfo_exists() and not widget.winfo_manager():
            widget.pack(fill='both', expand=True, padx=8 if widget is self.preview else 0,
                        pady=5 if widget is self.preview else 0)

    def html_shortcut(self, widget, action):
        """Forward trusted native-browser keyboard events to the existing workspace actions."""
        if action in ('area_switch', 'area_switch_reverse', 'return', 'return_backspace'):
            if widget is self.preview:
                # Qt owns native focus. Only hand it back on an explicit key
                # from the visible preview, never on a late background event.
                if self.focus_mode and self.panels.winfo_manager() == 'pack':
                    self.active.file_view.focus_force()
            elif action in ('return', 'return_backspace'):
                self.reading_back()
            return
        if action == 'settings':
            self.open_settings(); return
        if action == 'browser_network':
            self.toggle_html_network(); return
        if action in ('browser_back', 'browser_forward', 'browser_refresh'):
            self.html_navigation(action.removeprefix('browser_')); return
        handler = self._shortcut_handlers().get(action)
        if handler is not None:
            class Event: pass
            event = Event(); event.widget = widget
            handler(event)

    def html_browser_shortcuts(self):
        mapping = {**self.shortcuts, 'settings':'F1', 'return':'Esc', 'return_backspace':'Backspace',
                   'area_switch':'Tab', 'area_switch_reverse':'Shift+Tab'}
        for action, value in (('browser_network','Alt+N'), ('browser_back','Alt+Left'),
                              ('browser_forward','Alt+Right'), ('browser_refresh','Ctrl+Shift+R')):
            if value not in self.shortcuts.values(): mapping[action] = value
        return mapping

    def refresh_html_fixed_hints(self):
        network_key = 'Alt+N' not in self.shortcuts.values()
        refresh_key = 'Ctrl+Shift+R' not in self.shortcuts.values()
        for widget in [getattr(self, 'preview', None), *self._reading_text_widgets()]:
            if widget is None: continue
            state = getattr(widget, '_html_state', None)
            network = self.html_network_button if widget is self.preview else getattr(widget, '_html_network_button', None)
            if network is not None:
                text = '联网已开启' if state and state.get('allow_network') else '联网关闭'
                network.config(text=text + (' (Alt+N)' if network_key else '（快捷键被占用）'))
            buttons = self.html_navigation_buttons if widget is self.preview else getattr(widget, '_html_navigation_buttons', ())
            if len(buttons) > 2:
                buttons[2].config(text='刷新 (Ctrl+Shift+R)' if refresh_key else '刷新（快捷键被占用）')

    def html_navigation(self, action):
        widget = self.current_html_widget()
        host = getattr(widget, '_html_host', None) if widget is not None else None
        if host is not None and action in ('back', 'forward', 'refresh'):
            getattr(host, action)()
        elif widget is not None and action == 'refresh':
            state = getattr(widget, '_html_state', None)
            if state and state.get('mode') == 'page':
                state['error'] = None
                self.show_html(widget)
        return 'break'

    def html_fixed_shortcut(self, action, event=None):
        if event is not None and isinstance(event.widget, (tk.Entry, ttk.Entry, ttk.Combobox, tk.Spinbox)):
            return
        widget = self.current_html_widget()
        if widget is not None and getattr(widget, '_html_state', None):
            self.html_shortcut(widget, action)
            return 'break'

    def html_failure(self, widget, message):
        if self.closed or not widget.winfo_exists() or not getattr(widget, '_html_state', None): return
        state = widget._html_state
        state['error'] = message
        self.dispose_html(widget)
        widget.config(state='normal'); widget.delete('1.0', 'end')
        widget.insert('end', f'无法启动交互页面：{message}\n可点击“刷新 (Ctrl+Shift+R)”重试，或点击“显示源码”查看文件。')
        widget.config(state='disabled')

    def toggle_html_network(self):
        widget = self.current_html_widget()
        state = getattr(widget, '_html_state', None) if widget else None
        if not state: return 'break'
        allow = not state.get('allow_network', False)
        if allow and not messagebox.askyesno('允许页面联网',
                '允许当前页面访问网络？页面脚本可能向外发送当前页面能够读取的本地数据。\n切换会重新加载页面。',
                parent=self.root, default='no'):
            return 'break'
        state['allow_network'] = allow
        state['error'] = None
        self.dispose_html(widget)
        button = self.html_network_button if widget is self.preview else getattr(widget, '_html_network_button', None)
        self.refresh_html_fixed_hints()
        self.show_html(widget)
        return 'break'

    def current_html_widget(self):
        if self.reading.winfo_manager() == 'pack':
            selected = self.notebook.select()
            frame = next((frame for frame in self.tabs.values() if str(frame) == selected), None)
            return next((w for w in frame.winfo_children() if isinstance(w, tk.Text)), None) if frame else None
        return self.preview if self.focus_mode else None

    def show_html(self, widget):
        state = getattr(widget, '_html_state', None)
        if state is None: return
        self.cancel_html_source_render(widget)
        self.invalidate_markdown_render(widget)
        widget._markdown_blocks = None; widget._code_spans = None
        self.style_code(widget, enabled=state['mode'] == 'source')
        button = self.html_preview_button if widget is self.preview else getattr(widget, '_html_button', None)
        if state['mode'] == 'source':
            host = getattr(widget, '_html_host', None)
            if host is not None: host.hide()
            holder = getattr(widget, '_html_holder', None)
            if holder is not None: holder.pack_forget()
            for index, bar in enumerate(getattr(widget, '_html_scrollbars', ())):
                if not bar.winfo_manager():
                    bar.pack(side='right' if index == 0 else 'bottom', fill='y' if index == 0 else 'x')
            if not widget.winfo_manager():
                widget.pack(fill='both', expand=True, padx=8 if widget is self.preview else 0,
                            pady=5 if widget is self.preview else 0)
            widget.config(state='normal', wrap='none'); widget.delete('1.0', 'end')
            text = ('正在读取当前页面源码…' if state.get('source_pending')
                    else state.get('current_source', state['source']))
            if widget is self.preview and len(text) > 65536:
                text = text[:65536] + '\n[源码预览仅显示前 65536 字符；打开文件可查看更多]'
            spans = [] if state.get('source_pending') else state.get('current_spans', state['spans'])
            widget._code_spans = spans
            if button is not None: button.config(text=self.shortcut_text('显示页面 (Ctrl+Shift+H)'))
            widget.config(state='disabled')
            self.render_html_source_incrementally(widget, state, text, spans)
        else:
            if button is not None: button.config(text=self.shortcut_text('显示源码 (Ctrl+Shift+H)'))
            if state.get('error'):
                self.html_failure(widget, state['error']); return
            widget.pack_forget()
            for bar in getattr(widget, '_html_scrollbars', ()): bar.pack_forget()
            holder = getattr(widget, '_html_holder', None)
            if holder is None or not holder.winfo_exists():
                holder = tk.Frame(widget.master, bg=self.palette['field'], takefocus=True)
                widget._html_holder = holder
                holder._html_loading = tk.Label(holder, text='正在后台加载网页…', bg=self.palette['field'], fg=self.palette['text'])
                holder._html_loading.pack(anchor='nw', padx=10, pady=10)
                holder.bind('<Configure>', lambda event: getattr(widget, '_html_host', None) and widget._html_host.resize(), add='+')
                holder.bind('<Destroy>', lambda event: self.dispose_html(widget) if event.widget is holder and not self.closed and widget.winfo_exists() else None, add='+')
            if not holder.winfo_manager(): holder.pack(fill='both', expand=True, padx=8 if widget is self.preview else 0, pady=5 if widget is self.preview else 0)
            host = getattr(widget, '_html_host', None)
            if host is None:
                try:
                    if not holder._html_loading.winfo_manager(): holder._html_loading.pack(anchor='nw', padx=10, pady=10)
                    host = InteractiveHtmlHost(holder, state['path'],
                        on_error=lambda message: self.html_failure(widget, message),
                        on_ready=lambda: holder._html_loading.pack_forget() if holder.winfo_exists() else None,
                        on_shortcut=lambda action: self.html_shortcut(widget, action),
                        allow_network=state.get('allow_network', False))
                    widget._html_host = host
                    host.set_shortcuts(self.html_browser_shortcuts())
                    host.set_zoom(getattr(getattr(self, 'zoom_controller', None), 'value', 100) / 100)
                    host.show()
                except Exception as exc:
                    self.html_failure(widget, str(exc)); return
            else:
                host.show()

    @staticmethod
    def cancel_html_source_render(widget):
        widget._html_source_epoch = getattr(widget, '_html_source_epoch', 0) + 1
        job = getattr(widget, '_html_source_job', None)
        if job is not None:
            try: widget.after_cancel(job)
            except (tk.TclError, ValueError): pass
            widget._html_source_job = None
            widget._html_source_incomplete = True

    def render_html_source_incrementally(self, widget, state, text, spans):
        """Insert source without a long Tk operation; never write into a newer view."""
        epoch = getattr(widget, '_html_source_epoch', 0)
        widget._html_source_incomplete = bool(text)
        if not getattr(widget, '_html_source_destroy_bound', False):
            widget.bind('<Destroy>', lambda event: self.cancel_html_source_render(widget)
                        if event.widget is widget else None, add='+')
            widget._html_source_destroy_bound = True
        highlighted = [False]
        def batch(offset=0):
            widget._html_source_job = None
            if (self.closed or not widget.winfo_exists() or getattr(widget, '_html_state', None) is not state
                    or state.get('mode') != 'source' or getattr(widget, '_html_source_epoch', 0) != epoch):
                return
            end = min(offset + 8192, len(text))
            if end > offset:
                widget.config(state='normal')
                try: widget.insert('end', text[offset:end])
                finally: widget.config(state='disabled')
            if not highlighted[0] and (end >= min(65536, len(text))):
                apply_highlight(widget, spans, self.code_palette)
                highlighted[0] = True
            if end < len(text):
                # Let first paint and pending navigation run even on busy
                # Windows displays where the idle queue takes over 1 ms.
                widget._html_source_job = widget.after(16 if offset == 0 else 5, lambda: batch(end))
            else:
                widget._html_source_incomplete = False
        batch()

    def toggle_html(self, event=None):
        widget = self.current_html_widget()
        state = getattr(widget, '_html_state', None) if widget else None
        if state is not None:
            state['source_epoch'] = state.get('source_epoch', 0) + 1
            epoch = state['source_epoch']
            if state['mode'] == 'page':
                state['mode'] = 'source'
                host = getattr(widget, '_html_host', None)
                state['source_pending'] = host is not None
                state['source_waiting'] = host is not None
                state.pop('current_source', None); state.pop('current_spans', None)
                if host is not None:
                    def got_source(record):
                        if (self.closed or not widget.winfo_exists() or getattr(widget, '_html_state', None) is not state
                                or state.get('source_epoch') != epoch or state.get('mode') != 'source'
                                or not state.get('source_waiting')):
                            return
                        state['source_waiting'] = False
                        if not isinstance(record, dict) or not isinstance(record.get('html'), str):
                            state['source_pending'] = False
                            self.status.set('无法读取当前页面源码，显示原文件源码')
                            self.show_html(widget); return
                        source = record['html']; truncated = bool(record.get('truncated'))
                        def work():
                            cancelled = lambda: self.closed or getattr(widget, '_html_state', None) is not state or state.get('source_epoch') != epoch
                            spans = prepare_highlight(state['path'], source, cancelled=cancelled)
                            if not cancelled():
                                self.html_results.put((state['target'], state['token'], 'current_source', (state, epoch, source, spans, truncated)))
                        threading.Thread(target=work, daemon=True, name='html-current-source').start()
                    try:
                        host.request_source(got_source)
                        def source_timeout():
                            if (not self.closed and widget.winfo_exists() and getattr(widget, '_html_state', None) is state
                                    and state.get('source_epoch') == epoch and state.get('mode') == 'source'
                                    and state.get('source_waiting')):
                                state['source_waiting'] = False; state['source_pending'] = False
                                self.status.set('读取当前页面源码超时，显示原文件源码')
                                self.show_html(widget)
                        widget.after(5000, source_timeout)
                    except Exception:
                        state['source_waiting'] = False; state['source_pending'] = False
                        self.status.set('无法读取当前页面源码，显示原文件源码')
            else:
                state['mode'] = 'page'
                state['source_waiting'] = False; state['source_pending'] = False
            self.show_html(widget)
        return 'break'

    def open_html(self, path, key):
        frame = tk.Frame(self.notebook, bg=PANEL)
        header = tk.Frame(frame, bg=PANEL); header.pack(fill='x', padx=8, pady=5)
        tk.Label(header, text=f'{path} · 交互页面（默认离线）', bg=PANEL, fg=MUTED, anchor='w').pack(side='left')
        button = tk.Button(header, text=self.shortcut_text('显示源码 (Ctrl+Shift+H)'), command=self.toggle_html, bg='#263b50', fg=FG, relief='flat'); button.pack(side='right')
        network = tk.Button(header, text='联网关闭 (Alt+N)', command=self.toggle_html_network, bg='#263b50', fg=FG, relief='flat'); network.pack(side='right', padx=4)
        navigation_buttons = []
        for label, action in (('后退 (Alt+←)', 'back'), ('前进 (Alt+→)', 'forward'), ('刷新 (Ctrl+Shift+R)', 'refresh')):
            item = tk.Button(header, text=label, command=lambda a=action: self.html_navigation(a), bg='#263b50', fg=FG, relief='flat')
            item.pack(side='right', padx=2); navigation_buttons.append(item)
        widget = tk.Text(frame, wrap='none', bg='#111e2d', fg=FG, relief='flat')
        def dispose_on_destroy(event):
            if event.widget is widget:
                host = getattr(widget, '_html_host', None)
                widget._html_host = None
                if host is not None: host.close()
        widget.bind('<Destroy>', dispose_on_destroy, add='+')
        self.bind_reading_back(widget)
        self.register_html_shortcuts(widget)
        widget._html_button = button
        widget._html_network_button = network
        widget._html_navigation_buttons = navigation_buttons
        bar = ttk.Scrollbar(frame, orient='vertical', command=widget.yview, style='File.Vertical.TScrollbar')
        horizontal = ttk.Scrollbar(frame, orient='horizontal', command=widget.xview, style='File.Horizontal.TScrollbar')
        widget.configure(yscrollcommand=bar.set, xscrollcommand=horizontal.set); bar.pack(side='right', fill='y'); horizontal.pack(side='bottom', fill='x'); widget.pack(fill='both', expand=True)
        widget._html_scrollbars = (bar, horizontal)
        widget.insert('1.0', '正在读取 HTML…'); widget.config(state='disabled')
        self.notebook.add(frame, text=path.name); self.tabs[key] = frame; self.notebook.select(frame)
        self.refresh_html_fixed_hints()
        self.apply_workspace_colors(frame); self.show_reading()
        def work():
            cancelled = lambda: self.closed or self.tabs.get(key) is not frame
            try:
                source = html_initial_source(path)
                if not cancelled(): self.prepare_html((key, frame, widget), None, path, source, cancelled)
            except Exception as exc:
                if not cancelled(): self.reading_results.put((key, frame, widget, f'无法阅读 {path.name}：{exc}', False, None))
        threading.Thread(target=work, daemon=True, name='html-reading').start()

    def open_markdown(self, path, key):
        frame = tk.Frame(self.notebook, bg=PANEL)
        tk.Label(frame, text=f'{path}   ·   Markdown 只读', bg=PANEL, fg=MUTED, anchor='w').pack(fill='x', padx=8, pady=5)
        widget = tk.Text(frame, wrap='word', bg='#111e2d', fg=FG, relief='flat', font=('Microsoft YaHei UI', 10))
        self.bind_reading_back(widget)
        self.install_table_shortcuts(widget)
        bar = ttk.Scrollbar(frame, orient='vertical', command=widget.yview, style='File.Vertical.TScrollbar')
        widget.configure(yscrollcommand=bar.set); bar.pack(side='right', fill='y'); widget.pack(fill='both', expand=True)
        widget.insert('1.0', '正在读取 Markdown…'); widget.config(state='disabled')
        self.notebook.add(frame, text=path.name); self.tabs[key] = frame; self.notebook.select(frame)
        self.apply_workspace_colors(frame)
        self.show_reading()
        def work():
            try:
                source, encoding = read_preview(path, limit=MARKDOWN_BYTES)
                cancelled = lambda: self.closed or self.tabs.get(key) is not frame
                if cancelled(): return
                quick = fast_tables(source, cancelled)
                if quick is not None:
                    if not cancelled(): self.reading_results.put((key, frame, widget, '', quick, None))
                    return
                notice = '[文档较长或格式复杂，为保持流畅显示完整原文；富内容未渲染]\n\n'
                if len(source) > MAX_MARKDOWN_CHARS:
                    self.reading_results.put((key, frame, widget, '', markdown_plain_fallback(source, notice), None)); return
                if len(source) <= MARKDOWN_SKELETON_CHARS:
                    loading = text_while_loading(source)
                    if cancelled(): return
                    if len(loading) <= MAX_MARKDOWN_SEGMENTS:
                        self.reading_results.put((key, frame, widget, '', loading, None))
                blocks = prepare_markdown(source, document_path=path,
                                          cancelled=cancelled)
                if cancelled(): return
                if len(blocks) > MAX_MARKDOWN_SEGMENTS:
                    self.reading_results.put((key, frame, widget, '', markdown_plain_fallback(source, notice), None)); return
                self.reading_results.put((key, frame, widget, '', blocks, None))
            except Exception as exc:
                self.reading_results.put((key, frame, widget, f'无法阅读 {path.name}：{exc}', None, None))
        threading.Thread(target=work, daemon=True, name='markdown-reading').start()

    def show_reading(self):
        if self.panels.winfo_manager() == 'pack':
            if self.preview_detail_job or getattr(self.preview, '_body_render_job', None):
                self._preview_incomplete = True
            self.preview_generation += 1
            self._cancel_preview_jobs()
            self.dispose_tabular_preview()
        if getattr(self.preview, '_html_host', None) is not None:
            self.dispose_html(self.preview)
        self.panels.pack_forget(); self.reading.pack(fill='both', expand=True)
        self._sync_layout_labels()
        self.html_tab_changed()
        self.focus_content()

    def show_panels(self):
        for widget in self._reading_text_widgets():
            if getattr(widget, '_html_state', None) is not None:
                self.dispose_html(widget)
        self.reading.pack_forget(); self.panels.pack(fill='both', expand=True)
        self._sync_layout_labels()
        state = getattr(self.preview, '_html_state', None)
        if self.focus_mode and (self._preview_incomplete or (state and state.get('mode') == 'page')):
            # Entering reading invalidates the preview generation. Recreate it
            # for the selected file so delayed page-source results stay valid.
            self.update_preview(self.active)
        elif self.focus_mode:
            selected = self.active.selected()
            if selected is not None and not selected.is_dir and selected.path.suffix.casefold() == '.tab':
                self.update_preview(self.active)
        self.active.list.focus_set()

    def html_tab_changed(self, event=None):
        if self.closed or self.reading.winfo_manager() != 'pack': return
        selected = self.notebook.select()
        if event is not None:
            self.recover_focus()
        for frame in self.tabs.values():
            for widget in frame.winfo_children():
                if not isinstance(widget, tk.Text): continue
                if str(frame) != selected and getattr(widget, '_html_state', None) is not None:
                    self.dispose_html(widget)
                elif str(frame) == selected:
                    state = getattr(widget, '_html_state', None)
                    if state and state.get('mode') == 'page' and getattr(widget, '_html_host', None) is None:
                        self.show_html(widget)
                    elif state and state.get('mode') == 'source' and getattr(widget, '_html_source_incomplete', False):
                        self.show_html(widget)

if __name__ == '__main__':
    session_path = os.environ.get('YAZI_GUI_SESSION')
    probe = None
    if session_path:
        probe = SessionStore(session_path)
        try:
            probe.acquire()
        except SessionLocked:
            probe = None
            from instance_router import route_existing
            if route_existing(session_path):
                sys.exit(0)
        except SessionError:
            # App will explain the actual storage error without overwriting data.
            probe = None
    start = Path.cwd()
    left = Path(sys.argv[1]) if len(sys.argv) > 1 else start
    right = Path(sys.argv[2]) if len(sys.argv) > 2 else start
    set_windows_app_identity()
    root = tk.Tk(); App(root, left, right, session_store=probe)
    apply_windows_window_identity(root)
    root.mainloop()
