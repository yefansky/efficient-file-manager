"""Tab appearance and one visible return path, checked without foreground input."""
import os,tempfile,time,unittest
from pathlib import Path
import tkinter as tk
from tkinter import ttk, font as tkfont
from app import App
from core import list_directory
class Service:
    def list_directory(self,path): return list_directory(path)
    def close(self): pass
class WorkspaceStyleTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT']); base=Path(self.tmp.name)
        self.left=base/'左'; self.right=base/'右'; self.left.mkdir(); self.right.mkdir()
        self.root=tk.Tk(); self.root.withdraw(); self.app=App(self.root,self.left,self.right,Service())
        end=time.monotonic()+5
        while time.monotonic()<end:
            self.root.update()
            if self.app.left.current_path and self.app.right.current_path: break
            time.sleep(.01)
    def tearDown(self): self.app.close(); self.tmp.cleanup()
    def test_tabs_are_visually_distinct_and_share_style(self):
        style=ttk.Style(self.root)
        selected=style.lookup('File.TNotebook.Tab','background',('selected',))
        normal=style.lookup('File.TNotebook.Tab','background',('!selected',))
        self.assertNotEqual(selected,normal)
        self.assertEqual(self.app.left.tab_bar.cget('style'),'File.TNotebook')
        self.assertEqual(self.app.notebook.cget('style'),'File.TNotebook')
        selected_font = style.lookup('File.TNotebook.Tab','font',('selected',))
        self.assertEqual(tkfont.Font(root=self.root, font=selected_font).actual('weight'), 'bold')
    def test_one_mode_button_returns_from_reading(self):
        self.app.show_reading()
        self.assertEqual(self.app.reading.winfo_manager(),'pack')
        self.assertIn('返回文件列表',self.app.mode_button.cget('text'))
        self.app.mode_button_action()
        self.assertNotEqual(self.app.reading.winfo_manager(),'pack')
        self.assertFalse(self.app.focus_mode)
        self.assertIn('单栏预览',self.app.mode_button.cget('text'))
        self.app.mode_button_action(); self.assertTrue(self.app.focus_mode)
        self.app.show_reading(); self.app.mode_button_action()
        self.assertTrue(self.app.focus_mode)
        self.assertEqual(self.app.panels.winfo_manager(),'pack')
        self.assertEqual(self.app.preview_frame.winfo_manager(),'pack')
        self.assertIn('返回双栏',self.app.mode_button.cget('text'))
if __name__=='__main__': unittest.main(verbosity=2)
