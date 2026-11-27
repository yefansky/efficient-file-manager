import io, os, sys, unittest, tkinter as tk
from pathlib import Path
from markdown_it import MarkdownIt
sys.path.insert(0,str(Path(__file__).resolve().parent))
from markdown_math_table import extract_table, insert_table, render_formulas_png, RichMarkdownError

class Tables(unittest.TestCase):
 def test_markdown_table_cells_and_escaped_pipe(self):
  tokens=MarkdownIt('commonmark').enable('table').parse('| 名称 | 数值 | 说明 |\n|---|---:|---|\n| 中文 | 12 | a\\|b |\n| 第二 | 3 | `x` |\n')
  idx=next(i for i,t in enumerate(tokens) if t.type=='table_open')
  rows,end=extract_table(tokens,idx)
  self.assertEqual(rows,[['名称','数值','说明'],['中文','12','a|b'],['第二','3','x']]);self.assertEqual(tokens[end-1].type,'table_close')
 def test_tk_wide_table_has_scrollbar(self):
  root=tk.Tk();root.withdraw()
  try:
   text=tk.Text(root); text.pack(); rows=[['表头一','表头二','表头三']]+[['长中文内容'*12,'x'*80,'值'] for _ in range(4)]
   frame=insert_table(text,rows,max_width=320);root.update_idletasks()
   self.assertEqual(len(text.window_names()),1)
   canvas=next(w for w in frame.winfo_children() if isinstance(w,tk.Canvas))
   extent=[int(float(x)) for x in canvas.cget('scrollregion').split()]
   self.assertGreater(extent[2],320)
  finally:root.destroy()
 def test_real_katex_batch_cache_and_invalid_formula(self):
  import time
  expressions=[('x^2+1',False),(r'\frac{a}{b}',True),(r'\notARealCommand{x}',False)]
  start=time.monotonic(); results=render_formulas_png(expressions, timeout=45)
  self.assertTrue(results[0][0].startswith(b'\x89PNG')); self.assertTrue(results[1][0].startswith(b'\x89PNG'))
  self.assertIsNone(results[2][0]); self.assertTrue(results[2][1])
  second=time.monotonic(); again=render_formulas_png(expressions,timeout=45)
  self.assertEqual(results,again); self.assertLess(time.monotonic()-second,1)
  self.assertLess(time.monotonic()-start,50)
 def test_cancel_while_waiting_for_renderer_lock(self):
  import threading, time
  from unittest.mock import patch
  import markdown_math_table as module
  stopped=threading.Event(); timer=threading.Timer(.2, stopped.set)
  with module._FORMULA_RENDER_LOCK:
   timer.start(); start=time.monotonic()
   with patch('subprocess.Popen') as process:
    result=render_formulas_png([('uncached-wait-formula-91',False)],timeout=5,cancelled=stopped.is_set)
    process.assert_not_called()
   self.assertLess(time.monotonic()-start,2); self.assertIn('取消',result[0][1])
  timer.join()
 def test_cancel_active_worker_tree_only(self):
  import subprocess
  from unittest.mock import patch
  from types import SimpleNamespace
  calls=[]
  class Worker:
   pid=123456; returncode=None
   def __init__(self):self.killed=False;self.iterations=0
   def communicate(self,*args,**kwargs):
    if self.killed:return b'',b''
    self.iterations+=1;raise subprocess.TimeoutExpired('worker',.15)
   def poll(self):return 1 if self.killed else None
   def kill(self):self.killed=True
  worker=Worker()
  def taskkill(args,**kwargs):calls.append(args);worker.killed=True;return SimpleNamespace(returncode=0)
  def cancelled():return worker.iterations >= 2
  with patch('subprocess.Popen',return_value=worker), patch('subprocess.run',side_effect=taskkill):
   result=render_formulas_png([('uncached-active-formula-92',False)],timeout=5,cancelled=cancelled)
  self.assertTrue(worker.killed);self.assertIn('取消',result[0][1])
  if os.name=='nt':self.assertEqual(calls,[['taskkill','/PID',str(worker.pid),'/T','/F']])
 def test_formula_cache_byte_limit(self):
  import markdown_math_table as module
  self.assertEqual(module._FORMULA_CACHE_MAX_BYTES,16*1024*1024)
  self.assertLessEqual(sum(len(value[0] or b'')+len((value[1] or '').encode('utf-8')) for value in module._FORMULA_CACHE.values()),module._FORMULA_CACHE_MAX_BYTES)
 def test_formula_cache_evicts_old_images_before_limit(self):
  import base64, json
  from unittest.mock import patch
  import markdown_math_table as module
  png=b'\x89PNG\r\n\x1a\n'+b'x'*24
  body=json.dumps([{'png':base64.b64encode(png).decode('ascii'),'error':None} for _ in range(3)]).encode()
  class Worker:
   returncode=0
   def communicate(self,*args,**kwargs):return body,b''
  with module._FORMULA_CACHE_LOCK:
   old=module._FORMULA_CACHE.copy();module._FORMULA_CACHE.clear()
  try:
   with patch.object(module,'_FORMULA_CACHE_MAX_BYTES',64), patch('subprocess.Popen',return_value=Worker()):
    result=render_formulas_png([('cache-one-93',False),('cache-two-93',False),('cache-three-93',False)])
    self.assertTrue(all(value[0]==png for value in result))
    self.assertEqual(len(module._FORMULA_CACHE),2)
    self.assertLessEqual(sum(len(value[0] or b'') for value in module._FORMULA_CACHE.values()),64)
  finally:
   with module._FORMULA_CACHE_LOCK:
    module._FORMULA_CACHE.clear();module._FORMULA_CACHE.update(old)
 def test_formula_and_table_limits(self):
  with self.assertRaises(RichMarkdownError):render_formulas_png([('x',False)]*33)
  root=tk.Tk();root.withdraw()
  try:
   text=tk.Text(root)
   # Long tables are paginated; the safety bound is 20,000 cells, not 400.
   self.assertIsNotNone(insert_table(text,[['x']*10 for _ in range(41)]))
   with self.assertRaises(RichMarkdownError):insert_table(text,[['x']*10 for _ in range(2001)])
  finally:root.destroy()
 def test_explicit_limits(self):
  root=tk.Tk();root.withdraw()
  try:
   text=tk.Text(root)
   with self.assertRaises(RichMarkdownError):insert_table(text,[['x']*31])
  finally:root.destroy()
if __name__=='__main__': unittest.main(verbosity=2)
