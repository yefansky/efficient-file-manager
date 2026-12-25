"""Pinyin, filtered mapping and safe rendered Markdown preview."""
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import tkinter as tk
from app import App
from core import Entry, list_directory, locate
from markdown_preview import markdown_segments, render_markdown

class Service:
    def list_directory(self, path): return list_directory(path)
    def close(self): pass

def pump(root, predicate, timeout=8):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        root.update()
        if predicate(): return
        time.sleep(.01)
    raise AssertionError('state did not converge')

class SearchPreviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT'])
        self.base = Path(self.tmp.name); self.left = self.base/'左'; self.right = self.base/'右'
        self.left.mkdir(); self.right.mkdir()
        for name in ('中文报告.txt', '资料文档.md', 'alpha.txt'):
            (self.left/name).write_text('# 标题\n\n**重要** 与 `代码`\n\n- 列表\n\n```python\nprint(1)\n```', encoding='utf-8')
        self.root=tk.Tk(); self.root.withdraw(); self.app=App(self.root,self.left,self.right,Service())
        pump(self.root, lambda:self.app.left.current_path==self.left and self.app.right.current_path==self.right)
    def tearDown(self): self.app.close(); self.tmp.cleanup()
    def test_pinyin_full_initial_and_direct(self):
        entries = self.app.left.entries
        for query, expected in [('zhongwen','中文报告.txt'),('zwbg','中文报告.txt'),('zlwd','资料文档.md'),('文档','资料文档.md'),('ALPHA','alpha.txt')]:
            with self.subTest(query=query):
                self.assertEqual([entries[i].name for i in locate(entries, query)], [expected])
    def test_filter_preserves_real_target_and_parent(self):
        pane=self.app.left; pane.query.set('zwbg')
        self.assertEqual(pane.selected().name, '中文报告.txt')
        self.assertTrue(self.root.bind('<Control-s>'))
        self.assertEqual(self.app.filter_shortcut(SimpleNamespace(widget=pane.search)), 'break')
        self.assertEqual(pane.list.size(), 2)
        self.assertIn('..',pane.list.get(0)); self.assertEqual(pane.selected().name, '中文报告.txt')
        captured={}
        class FakeMenu:
            def __init__(self,parent,callbacks,comparison): pass
            def show(self,x,y,path,is_dir,**kwargs): captured['path']=path
        with patch('app.ContextMenu',FakeMenu), patch.object(pane.list,'nearest',return_value=1), patch.object(pane.list,'bbox',return_value=(0,0,100,20)):
            pane.context_click(SimpleNamespace(y=5,x_root=0,y_root=0))
        self.assertEqual(captured['path'], self.left/'中文报告.txt')
        pane.query.set('none-absent'); self.assertEqual(pane.list.size(),1); self.assertIsNone(pane.selected())
        self.assertEqual(self.app.filter_shortcut(SimpleNamespace(widget=pane.list)), 'break')
        self.assertEqual(pane.list.size(),4); self.assertIsNone(pane.selected())
        self.assertEqual(self.app.right.current_path,self.right)
    def test_large_search_is_async_and_latest_result_wins(self):
        pane=self.app.left
        pane.entries=[Entry(f'中文报告{i}.txt',self.left/f'中文报告{i}.txt',False) for i in range(1200)]
        pane.visible_indices=list(range(len(pane.entries))); pane.render_entries()
        pane.query.set('zwbg'); pane.query.set('no-such-name')
        self.assertIsNone(pane.selected())
        pump(self.root,lambda:not pane.search_pending)
        self.assertEqual(pane.matches,[])
    def test_markdown_styled_and_no_external_fetch(self):
        sample='# 标题\n\n**粗体**、*斜体*、`代码` [网址](https://example.com)\n\n- 列表\n\n```py\nx = 1\n```\n\n![示例](https://example.com/a.png)'
        segments=markdown_segments(sample)
        text=''.join(part for part,tags in segments)
        self.assertIn('标题', text); self.assertNotIn('**粗体**',text)
        self.assertTrue(any('h1' in tags for _,tags in segments))
        self.assertTrue(any('strong' in tags for _,tags in segments))
        self.assertTrue(any('codeblock' in tags for _,tags in segments))
        self.assertIn('图片：示例',text)
        widget=tk.Text(self.root); render_markdown(widget,segments)
        self.assertIn('标题',widget.get('1.0','end'))
        self.assertTrue(widget.tag_ranges('h1')); widget.destroy()
        pane=self.app.left; index=next(i for i,e in enumerate(pane.entries) if e.name=='资料文档.md')
        pane.list.selection_set(index+1); self.app.set_active(pane); self.app.toggle_focus_mode(); self.app.update_preview(pane)
        pump(self.root,lambda:'标题' in self.app.preview.get('1.0','end'))
        self.assertTrue(self.app.preview.tag_ranges('h1'))

if __name__=='__main__': unittest.main(verbosity=2)
