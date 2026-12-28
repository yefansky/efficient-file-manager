import os
from pathlib import Path
import tempfile
import tkinter as tk
import unittest
from unittest.mock import patch

import code_theme
from app import App
from test_themes import Service, pump, ratio
from themes import THEMES


class CodeThemeTests(unittest.TestCase):
    def test_contrast(self):
        for name in code_theme.NAMES:
            for bg in (None, '#ffffef', '#080916', '#797979'):
                p = code_theme.resolve(name, {name: bg} if bg else {}, THEMES['纸白'])
                for color in (p['text'], *p['syntax'].values()):
                    self.assertGreaterEqual(ratio(color, p['field']), 4.5)
                self.assertGreaterEqual(ratio(p['on_selected'], p['selected']), 4.5)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT'])
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.path = self.base / '示例.lua'
        self.path.write_bytes(('-- 中文示例\nlocal function hello() return "好", 2 end\n' * 80).encode('gbk'))
        env = patch.dict(os.environ, YAZI_GUI_SESSION=str(self.base / 'state' / 'tabs.json'))
        env.start()
        self.addCleanup(env.stop)

    def start(self):
        root = tk.Tk()
        root.geometry('1180x750')
        app = App(root, self.base, self.base, Service())
        self.addCleanup(lambda: None if app.closed else app.close())
        pump(root, lambda: app.left.current_path and app.right.current_path, 15)
        return app

    def test_preview_reader_and_menu(self):
        app = self.start()
        root, pane, view = app.root, app.left, app.preview
        app.set_active(pane)
        if not app.focus_mode:
            app.toggle_focus_mode()
        row = next(i for i, x in enumerate(pane.entries, 1) if x.path == self.path)
        pane.list.selection_clear(0, 'end')
        pane.list.selection_set(row)
        pane.list.activate(row)
        app.update_preview(pane)
        pump(root, lambda: view.tag_ranges('syntax_function'), 15)
        self.assertIn('中文示例', view.get('1.0', 'end'))
        self.assertTrue(app.code_picker.winfo_ismapped())
        self.assertEqual(view.cget('background'), '#1f1f1f')
        menu = app.code_picker.nametowidget(app.code_picker.cget('menu'))
        root.tk.call(menu.cget('postcommand'))
        menu.invoke(2)
        self.assertEqual(app.code_name, 'Dracula')
        self.assertEqual(view.tag_cget('syntax_keyword', 'foreground'), '#ff79c6')
        app.open_file(self.path)
        reader = next(w for w in app.tabs[str(self.path)].winfo_children() if isinstance(w, tk.Text))
        pump(root, lambda: reader.tag_ranges('syntax_number'), 15)
        reader.yview_moveto(.4)
        reader.tag_add('sel', '2.1', '2.8')
        before = reader.yview(), reader.tag_ranges('sel'), reader.get('1.0', 'end')
        for name in code_theme.NAMES:
            app.apply_code_theme(name)
            for w in (reader, view):
                self.assertEqual(w.cget('background'), app.code_palette['field'])
                self.assertEqual(w.tag_cget('syntax_string', 'foreground'), app.code_palette['syntax']['string'])
            self.assertEqual((reader.yview(), reader.tag_ranges('sel'), reader.get('1.0', 'end')), before)
        app.apply_code_theme('Tokyo Night')
        with patch('code_theme.colorchooser.askcolor', return_value=(None, '#102030')):
            menu.invoke('自定义底色…')
        app.apply_theme('纸白')
        self.assertEqual(reader.cget('background'), '#102030')
        root.tk.call(menu.cget('postcommand'))
        menu.invoke('恢复主题底色')
        self.assertEqual(view.cget('background'), '#1a1b26')
        app.set_preview('普通文本')
        self.assertEqual(view.cget('background'), THEMES['纸白']['field'])
        self.assertFalse(app.code_picker.winfo_manager())

    def test_persistence_and_protected_record(self):
        app = self.start()
        app.apply_code_theme('One Dark', background='#123456')
        path = app.code_path
        app.close()
        app = self.start()
        self.assertEqual((app.code_name, app.code_palette['field']), ('One Dark', '#123456'))
        app.close()
        path.write_bytes(b'{bad')
        app = self.start()
        app.apply_code_theme('Dracula')
        self.assertEqual(path.read_bytes(), b'{bad')
