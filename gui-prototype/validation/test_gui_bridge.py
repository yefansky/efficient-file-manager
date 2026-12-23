"""Headless integration checks for the actual GUI/Yazi directory bridge."""
import os, sys, tempfile, time, unittest, threading, subprocess
from pathlib import Path
from unittest.mock import patch
import tkinter as tk
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app import App
from core import Entry
from yazi_service import YaziDirectoryService, YaziServiceError

EXE = Path(os.environ['YAZI_GUI_BRIDGE'])
BASE = Path(os.environ['PROTOTYPE_TEST_ROOT'])

def pump(root, predicate, timeout=8):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        root.update()
        if predicate(): return
        time.sleep(.01)
    raise AssertionError('asynchronous state did not converge')

class GuiBridgeTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=BASE)
        self.base=Path(self.temp.name)
        self.left=self.base/'中文 左'; self.right=self.base/'右 目录'; self.left.mkdir(); self.right.mkdir()
        (self.left/'中文 测试.txt').write_text('left',encoding='utf-8')
        (self.right/'另一个.txt').write_text('right',encoding='utf-8')
    def tearDown(self): self.temp.cleanup()
    def test_bounded_preview_matches_real_sorted_bridge_results(self):
        service = YaziDirectoryService(EXE)
        self.addCleanup(service.close)
        for i in reversed(range(235)):
            (self.left/f'报告-{i:03d}.txt').touch()
        for name in ('资料', 'Alpha', 'folder 2'):
            (self.left/name).mkdir()
        folder, entries = service.list_directory(self.left)
        shown, rows, count = service.preview_directory(self.left, 200, lambda: False)
        self.assertEqual((shown, count), (folder, len(entries)))
        self.assertEqual(rows, entries[:200])
        self.assertTrue(all(entry.is_dir for entry in rows[:3]))
        for path in (self.left/'missing', self.left/'中文 测试.txt'):
            with self.assertRaises(YaziServiceError):
                service.preview_directory(path, 200, lambda: False)

    def test_real_yazi_dual_pane_and_error(self):
        root=tk.Tk(); root.withdraw(); app=App(root,self.left,self.right,YaziDirectoryService(EXE))
        try:
            pump(root,lambda: app.left.current_path is not None and app.right.current_path is not None)
            self.assertEqual(app.left.current_path,self.left); self.assertEqual(app.right.current_path,self.right)
            self.assertEqual([e.name for e in app.left.entries],['中文 测试.txt'])
            self.assertEqual([e.name for e in app.right.entries],['另一个.txt'])
            app.left.navigate(self.right); pump(root,lambda: app.left.current_path==self.right)
            app.right.navigate(self.left); pump(root,lambda: app.right.current_path==self.left)
            app.left.navigate(self.base/'不存在'); pump(root,lambda:bool(app.left.path_error))
            self.assertEqual(app.left.current_path,self.right); self.assertEqual(app.right.current_path,self.left)
            self.assertIn('无法打开',app.left.error_text.get())
        finally: app.close()
    def test_late_result_does_not_replace_latest(self):
        class Controlled:
            def __init__(self): self.release=threading.Event()
            def list_directory(s,p):
                p=Path(p)
                if p.name=='slow': s.release.wait(3)
                return p,[Entry(p.name,p,False)]
            def close(s): s.release.set()
        svc=Controlled(); root=tk.Tk(); root.withdraw(); app=App(root,self.left,self.right,svc)
        try:
            pump(root,lambda:app.left.current_path is not None and app.right.current_path is not None)
            app.left.navigate(self.base/'slow'); app.left.navigate(self.base/'latest')
            pump(root,lambda:app.left.current_path == self.base/'latest')
            svc.release.set(); time.sleep(.1)
            for _ in range(20): root.update(); time.sleep(.01)
            self.assertEqual(app.left.current_path,self.base/'latest')
            self.assertEqual(app.left.entries[0].name,'latest')
            self.assertEqual(app.right.current_path,self.right)
        finally: app.close()
    def test_timeout_kills_subprocess(self):
        class FakeChild:
            returncode=None
            def __init__(self): self.killed=False; self.calls=0
            def communicate(self,*a,**kw):
                self.calls+=1
                if self.calls==1: raise subprocess.TimeoutExpired('bridge',.01)
                return b'',b''
            def kill(self): self.killed=True
        fake=FakeChild(); service=YaziDirectoryService(EXE,timeout=.01)
        with patch('yazi_service.subprocess.Popen',return_value=fake):
            with self.assertRaisesRegex(YaziServiceError,'超时'): service.list_directory(self.left)
        self.assertTrue(fake.killed); service.close()

if __name__=='__main__': unittest.main(verbosity=2)
