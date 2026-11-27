"""Controlled fixture: GUI adapter snapshot through real Yazi scheduler/Lua."""
import json,os,subprocess,unittest,uuid
from pathlib import Path
from contract import PluginContext
BASE=Path(os.environ['M11_VFS_ROOT'])
EXE=BASE/'target/debug/m11-context-adapter.exe'

def call(payload, expected):
    node=BASE
    while node != node.parent:
        if os.path.isjunction(node) or node.is_symlink(): raise RuntimeError('任务目录祖先含链接')
        node=node.parent
    root=BASE/('adapter-'+uuid.uuid4().hex)
    env=os.environ.copy()
    env.update(PROBE_ISOLATED_ROOT=str(root),YAZI_CONFIG_HOME=str(root/'config'),YAZI_STATE_HOME=str(root/'state'),YAZI_ASSET_HOME=str(root/'asset'),XDG_RUNTIME_DIR=str(root),TEMP=str(BASE/'tmp'),TMP=str(BASE/'tmp'))
    return subprocess.run([str(EXE)],input=json.dumps({'payload':payload,'expected':expected},ensure_ascii=False).encode('utf-8'),env=env,capture_output=True,timeout=20,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
class AdapterTests(unittest.TestCase):
    def test_two_modes_and_negative(self):
        for side,mode,src,dst in [('left','dual',r'G:\左',r'G:\右'),('right','focus',r'G:\右',r'G:\左')]:
            data={'active_side':side,'source_dir':src,'target_dir':dst,'selected_paths':[src+r'\中文.txt',src+r'\二.txt'],'active_tab_id':'源标签','target_tab_id':'目标标签','mode':mode}
            payload=PluginContext.from_snapshot(data).as_payload(); r=call(payload,payload)
            self.assertEqual(r.returncode,0,r.stderr);self.assertIn(b'adapter_lua_assertions=true',r.stdout)
            wrong=dict(payload,mode='focus' if mode=='dual' else 'dual');r=call(payload,wrong)
            self.assertNotEqual(r.returncode,0)
if __name__=='__main__':unittest.main(verbosity=2)
