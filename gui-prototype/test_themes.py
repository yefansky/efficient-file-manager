"""Theme, keyboard, reading and state preservation checks in hidden windows."""
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
import tkinter as tk
from tkinter import ttk
from PIL import Image
from app import App, entry_icon
from core import Entry, list_directory
from markdown_preview import render_markdown
from themes import THEMES, load_preference

class Service:
    def list_directory(self, path): return list_directory(path)
    def close(self): pass

def pump(root, pred, timeout=6):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        root.update()
        if pred(): return
        time.sleep(.01)
    raise AssertionError('state did not settle')

def ratio(a,b):
    def light(h):
        values=[int(h[i:i+2],16)/255 for i in (1,3,5)]
        v=[x/12.92 if x<=0.04045 else ((x+0.055)/1.055)**2.4 for x in values]
        return .2126*v[0]+.7152*v[1]+.0722*v[2]
    x,y=sorted((light(a),light(b)));return (y+.05)/(x+.05)

class ThemeTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT']); self.base=Path(self.tmp.name)
        self.left=self.base/'左';self.right=self.base/'右';self.left.mkdir();self.right.mkdir()
        (self.left/'一个.txt').write_text('内容',encoding='utf-8');(self.left/'另一个.txt').write_text('内容2',encoding='utf-8')
        self.root=tk.Tk();self.root.withdraw();self.app=App(self.root,self.left,self.right,Service())
        pump(self.root,lambda:self.app.left.current_path is not None and self.app.right.current_path is not None)
    def tearDown(self):self.app.close();self.tmp.cleanup()
    def test_all_palettes_contrast_and_runtime_state(self):
        pane=self.app.left;self.app.set_active(pane);pane.list.selection_set(1)
        before=(pane.current_path,self.app.right.current_path,pane.selected().path,pane.tab_index,self.app.active)
        for name,p in THEMES.items():
            for fg,bg in [('text','surface'),('text','field'),('muted','surface'),('on_selected','selected'),('text','control'),('muted','status'),('accent','status'),('code','field'),('link','field'),('error','surface'),('tab_text','tab')]:
                self.assertGreaterEqual(ratio(p[fg],p[bg]),4.5,(name,fg,bg))
            self.app.apply_theme(name)
            self.assertEqual(self.app.theme_var.get(),name)
            self.assertEqual(pane.list.cget('background').lower(),p['field'])
            self.assertEqual(pane.list.cget('selectbackground').lower(),p['selected'])
            self.assertEqual(pane.list.cget('selectforeground').lower(),p['on_selected'])
            self.assertEqual(ttk.Style(self.root).lookup('File.TNotebook.Tab','background',('selected',)).lower(),p['surface'])
            self.assertEqual((pane.current_path,self.app.right.current_path,pane.selected().path,pane.tab_index,self.app.active),before)
        self.assertTrue(self.root.bind('<Alt-h>')); self.assertTrue(self.root.bind('<F4>')); self.assertTrue(self.root.bind('<Control-f>'))
        self.app.theme_selector.set('纸白'); self.app.on_theme_chosen()
        self.assertEqual(self.app.theme_name,'纸白')
        self.app.switch_pane_shortcut();self.assertIs(self.app.active,self.app.right)
        self.assertEqual(self.app.left.current_path,self.left)
    def test_new_reading_tabs_inherit_theme_and_shortcuts(self):
        self.app.apply_theme('纸白')
        self.app.open_file(self.left/'一个.txt'); self.app.open_file(self.left/'另一个.txt')
        self.assertEqual(len(self.app.notebook.tabs()),2)
        for frame in self.app.tabs.values():
            widget=next(x for x in frame.winfo_children() if isinstance(x,tk.Text))
            self.assertEqual(widget.cget('background').lower(),THEMES['纸白']['field'])
        active=self.app.notebook.select();self.app.next_tab();self.assertNotEqual(self.app.notebook.select(),active)
        left_count=len(self.app.left.tab_states);self.app.close_current_tab()
        self.assertEqual(len(self.app.notebook.tabs()),1);self.assertEqual(len(self.app.left.tab_states),left_count)
        self.app.close_current_tab();self.assertEqual(self.app.panels.winfo_manager(),'pack')
    def test_type_icons_are_distinct_and_static(self):
        names=['a.py','a.txt','a.png','a.zip','a.pdf','a.mp3','a.unknown']
        icons={entry_icon(Entry(n,self.left/n,False)) for n in names}
        self.assertEqual(len(icons),len(names));self.assertNotIn(entry_icon(Entry('dir',self.left/'dir',True)),icons)
    def test_markdown_formula_and_table_follow_palette(self):
        widget=tk.Text(self.root, bg=THEMES['纸白']['field'])
        source=Image.new('RGB',(8,8),'#18273a')
        for x in range(3,6):
            for y in range(2,6): source.putpixel((x,y),(230,237,247))
        blocks=[('标题',('h1',)), {'kind':'image','role':'formula','image':source,'block':False},
                {'kind':'table','rows':[['名称','数量'],['苹果','2']]}]
        render_markdown(widget,blocks,THEMES['纸白']); self.root.update_idletasks()
        self.assertEqual(widget.tag_cget('h1','foreground'),THEMES['纸白']['text'])
        self.assertTrue(widget.image_names());self.assertTrue(widget.window_names())
        pixel=widget.tk.call(str(widget._rich_images[0]), 'get', 0, 0)
        self.assertGreater(min(pixel),200,'浅色主题下公式背景不应是深色方块')
        widget.destroy()

class ThemePersistenceTests(unittest.TestCase):
    def test_theme_restores_and_bad_preference_is_not_overwritten(self):
        with tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT']) as tmp:
            base=Path(tmp);left=base/'left';right=base/'right';left.mkdir();right.mkdir()
            path=base/'state'/'tabs.json'
            with patch.dict(os.environ,{'YAZI_GUI_SESSION':str(path)}):
                root=tk.Tk();root.withdraw();app=App(root,left,right,Service())
                app.apply_theme('暖纸',persist=True);app.close()
                self.assertEqual(load_preference(path.with_name('appearance.json')),'暖纸')
                root=tk.Tk();root.withdraw();app=App(root,left,right,Service());self.assertEqual(app.theme_name,'暖纸');app.close()
                bad=path.with_name('appearance.json');bad.write_text('{bad',encoding='utf-8');old=bad.read_bytes()
                root=tk.Tk();root.withdraw();app=App(root,left,right,Service());app.apply_theme('纸白',persist=True)
                self.assertEqual(bad.read_bytes(),old);self.assertIn('未覆盖',app.status.get());app.close()
if __name__=='__main__':unittest.main(verbosity=2)
