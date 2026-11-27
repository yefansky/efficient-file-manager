"""A deliberately read-only Windows file manager vertical slice."""
import os
import sys
import queue
import threading
import tkinter as tk
from tkinter import ttk
from pathlib import Path
from core import locate, read_preview
from yazi_service import YaziDirectoryService

BG = '#101a2a'
PANEL = '#18273a'
FG = '#e6edf7'
MUTED = '#9bacbf'
ACCENT = '#50c9bb'

class Pane(tk.Frame):
    def __init__(self, app, parent, side, start):
        super().__init__(parent, bg=PANEL, highlightthickness=2, highlightbackground=PANEL)
        self.app, self.side = app, side
        self.entries, self.matches, self.match_index = [], [], 0
        self.current_path = None
        self.path_error = None
        self.nav_generation = 0
        self.nav_pending = False
        header = tk.Frame(self, bg=PANEL); header.pack(fill='x', padx=12, pady=(10, 4))
        self.title = tk.Label(header, text=side + '  文件面板', bg=PANEL, fg=ACCENT, font=('Microsoft YaHei UI', 10, 'bold')); self.title.pack(side='left')
        tk.Button(header, text='↑ 上一级', command=self.up, relief='flat', bg='#263b50', fg=FG).pack(side='right')
        self.path = tk.StringVar(value=str(start))
        self.path_entry = tk.Entry(self, textvariable=self.path, bg='#0d1928', fg=FG, insertbackground=FG, relief='flat', font=('Microsoft YaHei UI', 10))
        self.path_entry.pack(fill='x', padx=12, ipady=6); self.path_entry.bind('<Return>', lambda e: self.navigate(self.path.get()))
        self.path_entry.bind('<FocusIn>', self.activate)
        self.error_text = tk.StringVar(value='')
        tk.Label(self, textvariable=self.error_text, bg=PANEL, fg='#ffb4a9', anchor='w', wraplength=400).pack(fill='x', padx=12)
        tk.Label(self, text='名称                                    类型', bg=PANEL, fg=MUTED, anchor='w').pack(fill='x', padx=14, pady=(10,3))
        area = tk.Frame(self, bg=PANEL); area.pack(fill='both', expand=True, padx=12)
        self.list = tk.Listbox(area, bg='#111e2d', fg=FG, selectbackground='#24596a', selectforeground='white', activestyle='none', relief='flat', font=('Microsoft YaHei UI', 10), exportselection=False)
        bar = ttk.Scrollbar(area, orient='vertical', command=self.list.yview); self.list.configure(yscrollcommand=bar.set); bar.pack(side='right', fill='y'); self.list.pack(fill='both', expand=True)
        self.list.bind('<FocusIn>', self.activate); self.list.bind('<Button-1>', self.activate)
        self.list.bind('<Double-Button-1>', self.open_selected); self.list.bind('<Return>', self.open_selected)
        self.list.bind('<KeyPress>', self.on_list_key)
        bottom = tk.Frame(self, bg=PANEL); bottom.pack(fill='x', padx=12, pady=10)
        tk.Label(bottom, text='定位', bg=PANEL, fg=MUTED).pack(side='left')
        self.query = tk.StringVar(); self.query.trace_add('write', self.on_query)
        self.search = tk.Entry(bottom, textvariable=self.query, bg='#0d1928', fg=FG, insertbackground=FG, relief='flat')
        self.search.pack(side='left', fill='x', expand=True, padx=7, ipady=4)
        self.search.bind('<FocusIn>', self.activate)
        self.search.bind('<Escape>', self.clear_search); self.search.bind('<Return>', self.open_selected)
        self.search.bind('<Down>', lambda e: self.move_match(1)); self.search.bind('<Up>', lambda e: self.move_match(-1))
        self.count = tk.Label(bottom, text='', fg=MUTED, bg=PANEL, width=12); self.count.pack(side='right')
        self.navigate(start)

    def activate(self, event=None):
        self.app.set_active(self)

    def navigate(self, path):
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
        self.path_error = None
        self.error_text.set('')
        self.current_path = resolved; self.path.set(str(resolved)); self.entries = entries; self.list.delete(0, 'end')
        for item in entries:
            self.list.insert('end', ('▸  ' if item.is_dir else '    ') + item.name)
        self.query.set(''); self.app.status.set(f'{self.side}侧：{resolved} · {len(entries)} 项（Yazi）')

    def up(self):
        self.navigate(self.current_path.parent if self.current_path else Path(self.path.get()).parent)

    def selected(self):
        selection = self.list.curselection()
        return self.entries[selection[0]] if selection and selection[0] < len(self.entries) else None

    def open_selected(self, event=None):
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
        if event.char and event.char.isprintable() and not (event.state & 0x4):
            # Transfer ordinary typing to a real text input; Tk owns text input/IME.
            self.search.focus_set(); self.search.insert('end', event.char)
            return 'break'

    def on_query(self, *_):
        self.matches = locate(self.entries, self.query.get()); self.match_index = 0
        self.highlight_match()

    def highlight_match(self):
        query = self.query.get()
        if not query:
            self.count.config(text=''); return
        self.count.config(text=(f'{self.match_index + 1}/{len(self.matches)}' if self.matches else '无匹配'))
        self.list.selection_clear(0, 'end')
        if self.matches:
            index = self.matches[self.match_index]
            self.list.selection_set(index); self.list.activate(index); self.list.see(index)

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
        self.closed = False
        self.root = root; root.title('私有文件管理器 · 图形原型'); root.geometry('1200x760'); root.minsize(760, 500); root.configure(bg=BG)
        self.status = tk.StringVar(value='只读原型')
        root.protocol('WM_DELETE_WINDOW', self.close)
        self.poll_job = root.after(30, self.poll_results)
        top = tk.Frame(root, bg=BG); top.pack(fill='x', padx=18, pady=(16, 8))
        tk.Label(top, text='文件工作台', bg=BG, fg=FG, font=('Microsoft YaHei UI', 17, 'bold')).pack(side='left')
        tk.Label(top, text='图形原型  /  只读', bg=BG, fg=MUTED, font=('Microsoft YaHei UI', 10)).pack(side='left', padx=14)
        tk.Button(top, text='返回双栏', command=self.show_panels, bg='#263b50', fg=FG, relief='flat', padx=12, pady=5).pack(side='right')
        self.body = tk.Frame(root, bg=BG); self.body.pack(fill='both', expand=True, padx=18, pady=8)
        self.panels = tk.Frame(self.body, bg=BG); self.panels.pack(fill='both', expand=True)
        self.left = Pane(self, self.panels, '左', left); self.right = Pane(self, self.panels, '右', right)
        startup_errors = [pane.path_error for pane in (self.left, self.right) if pane.path_error]
        if startup_errors:
            self.status.set('；'.join(startup_errors))
        self.left.pack(side='left', fill='both', expand=True, padx=(0,5)); self.right.pack(side='left', fill='both', expand=True, padx=(5,0))
        self.reading = tk.Frame(self.body, bg=PANEL)
        tk.Label(self.reading, text='阅读工作区  ·  只读，不保存', bg=PANEL, fg=ACCENT, font=('Microsoft YaHei UI', 12, 'bold')).pack(anchor='w', padx=14, pady=12)
        self.notebook = ttk.Notebook(self.reading); self.notebook.pack(fill='both', expand=True, padx=12, pady=(0,12))
        self.tabs = {}
        tk.Label(root, textvariable=self.status, anchor='w', bg='#0a1421', fg=MUTED, padx=18, pady=7).pack(fill='x', side='bottom')
        self.set_active(self.left); self.left.list.focus_set()
        root.bind('<Tab>', self.switch_pane)

    def submit_navigation(self, pane, generation, path):
        def work():
            try:
                result = self.service.list_directory(path)
                self.results.put((pane, generation, result, None))
            except Exception as exc:
                self.results.put((pane, generation, None, exc))
        threading.Thread(target=work, daemon=True, name=f'Yazi-{pane.side}-{generation}').start()

    def poll_results(self):
        if self.closed:
            return
        while True:
            try:
                pane, generation, result, error = self.results.get_nowait()
            except queue.Empty:
                break
            pane.finish_navigation(generation, result, error)
        self.poll_job = self.root.after(30, self.poll_results)

    def close(self):
        self.closed = True
        self.root.after_cancel(self.poll_job)
        self.service.close()
        self.root.destroy()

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

    def set_active(self, pane):
        self.active = pane
        for current in (getattr(self, 'left', None), getattr(self, 'right', None)):
            if current: current.config(highlightbackground=ACCENT if current is pane else PANEL)

    def switch_pane(self, event):
        if self.panels.winfo_ismapped() and event.widget in (self.left.list, self.right.list):
            other = self.right if self.active is self.left else self.left
            other.list.focus_set(); self.set_active(other); return 'break'

    def open_file(self, path):
        key = str(path)
        if key in self.tabs:
            self.notebook.select(self.tabs[key]); self.show_reading(); return
        try:
            content, encoding = read_preview(path)
        except (OSError, ValueError) as exc:
            self.status.set(f'无法阅读 {path.name}：{exc}'); return
        frame = tk.Frame(self.notebook, bg=PANEL)
        tk.Label(frame, text=f'{path}   ·   {encoding}   ·   只读', bg=PANEL, fg=MUTED, anchor='w').pack(fill='x', padx=8, pady=5)
        text = tk.Text(frame, wrap='none', bg='#111e2d', fg=FG, insertbackground=FG, relief='flat', font=('Consolas', 11))
        bar = ttk.Scrollbar(frame, orient='vertical', command=text.yview); text.configure(yscrollcommand=bar.set); bar.pack(side='right', fill='y'); text.pack(fill='both', expand=True)
        text.insert('1.0', content); text.configure(state='disabled')
        self.notebook.add(frame, text=path.name); self.tabs[key] = frame; self.notebook.select(frame)
        self.status.set(f'只读打开：{path}'); self.show_reading()

    def show_reading(self):
        self.panels.pack_forget(); self.reading.pack(fill='both', expand=True)

    def show_panels(self):
        self.reading.pack_forget(); self.panels.pack(fill='both', expand=True); self.active.list.focus_set()

if __name__ == '__main__':
    start = Path.cwd()
    left = Path(sys.argv[1]) if len(sys.argv) > 1 else start
    right = Path(sys.argv[2]) if len(sys.argv) > 2 else start
    root = tk.Tk(); App(root, left, right); root.mainloop()
