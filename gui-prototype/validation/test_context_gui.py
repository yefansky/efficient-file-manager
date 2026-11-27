"""Isolated GUI snapshot -> Yazi scheduler -> test Lua plugin contract."""
import os,sys,tempfile,time,unittest,uuid,subprocess
from pathlib import Path
import tkinter as tk
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app import App
from yazi_service import YaziDirectoryService

BASE=Path(os.environ['M11_VFS_ROOT']); EXE=BASE/'target/debug/context.exe'; BRIDGE=Path(os.environ['YAZI_GUI_BRIDGE'])
def pump(root,pred):
    end=time.monotonic()+8
    while time.monotonic()<end:
        root.update()
        if pred():return
        time.sleep(.01)
    raise AssertionError('GUI navigation timed out')
def plugin(snapshot,expected):
    case=BASE/('validation-'+uuid.uuid4().hex); env=os.environ.copy()
    env.update(PROBE_ISOLATED_ROOT=str(case),YAZI_CONFIG_HOME=str(case/'config'),YAZI_STATE_HOME=str(case/'state'),YAZI_ASSET_HOME=str(case/'asset'),XDG_RUNTIME_DIR=str(case),TEMP=str(BASE/'tmp'),TMP=str(BASE/'tmp'))
    def values(item):return [item['active_side'],item['source_dir'],item['target_dir'],item['selected_paths'][0] if item['selected_paths'] else '']
    return subprocess.run([str(EXE),*values(snapshot),*values(expected)],env=env,capture_output=True,timeout=20,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
class ContextProbe(unittest.TestCase):
    def test_frozen_two_panes_to_lua_and_failure(self):
        with tempfile.TemporaryDirectory(dir=BASE) as tmp:
            base=Path(tmp); left=base/'左 目录';right=base/'右 目录'; left.mkdir();right.mkdir()
            (left/'左文件.txt').write_text('left',encoding='utf-8');(right/'右文件.txt').write_text('right',encoding='utf-8')
            root=tk.Tk();root.withdraw();app=App(root,left,right,YaziDirectoryService(BRIDGE))
            try:
                with self.assertRaises(ValueError): app.context_snapshot()
                pump(root,lambda:app.left.current_path is not None and app.right.current_path is not None)
                app.set_active(app.left);app.left.list.selection_set(1); old=app.context_snapshot()
                expected_left={'active_side':'left','source_dir':str(left),'target_dir':str(right),'selected_paths':[str(left/'左文件.txt')]}
                self.assertEqual(old,expected_left)
                result=plugin(old,expected_left);self.assertEqual(result.returncode,0,result.stderr);self.assertIn(b'context_lua_assertions=true',result.stdout)
                app.set_active(app.right);app.right.list.selection_set(1); new=app.context_snapshot()
                expected_right={'active_side':'right','source_dir':str(right),'target_dir':str(left),'selected_paths':[str(right/'右文件.txt')]}
                self.assertEqual(new,expected_right);self.assertEqual(old,expected_left)
                result=plugin(new,expected_right);self.assertEqual(result.returncode,0,result.stderr)
                result=plugin(old,expected_right);self.assertNotEqual(result.returncode,0,'negative Lua assertion unexpectedly passed')
                app.right.list.selection_clear(0,'end');empty=app.context_snapshot();self.assertEqual(empty['selected_paths'],[])
                expected_empty=dict(expected_right,selected_paths=[]);result=plugin(empty,expected_empty);self.assertEqual(result.returncode,0,result.stderr)
                app.left.navigate(base/'不存在');pump(root,lambda:bool(app.left.path_error))
                with self.assertRaises(ValueError):app.context_snapshot()
            finally:app.close()
if __name__=='__main__':unittest.main(verbosity=2)
