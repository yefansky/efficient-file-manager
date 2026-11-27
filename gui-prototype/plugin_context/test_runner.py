import json,os,tempfile,unittest
from pathlib import Path
from contract import PluginContext
from runner import PluginRunner,PluginError
BASE=Path(os.environ['M11_VFS_ROOT'])
EXE=BASE/'target/debug/plugin_runner.exe'
class RunnerTests(unittest.TestCase):
 def test_explicit_discovery_and_real_execution(self):
  with tempfile.TemporaryDirectory(dir=BASE/'tmp') as tmp:
   root=Path(tmp);cfg=root/'config';plugins=cfg/'plugins';plugins.mkdir(parents=True);run=root/'run';run.mkdir()
   p=plugins/'sample-test.yazi';p.mkdir();(p/'gui-context.json').write_text('{"api":"gui-context-v1"}',encoding='utf-8')
   (p/'main.lua').write_text("return { entry = function(self, job) local a=job.args; assert(a.active_side == 'left' and a.mode == 'focus' and a.active_tab_id == 'one' and a.selected_paths == '[\\\"G:\\\\\\\\a\\\\\\\\b.txt\\\"]') end }",encoding='utf-8')
   (plugins/'unsupported.yazi').mkdir();runner=PluginRunner(EXE,cfg,run)
   self.assertEqual(runner.discover(),['sample-test'])
   data={'active_side':'left','source_dir':r'G:\a','target_dir':r'G:\b','selected_paths':[r'G:\a\b.txt'],'active_tab_id':'one','target_tab_id':'two','mode':'focus'}
   ctx=PluginContext.from_snapshot(data)
   self.assertIn('plugin_completed=true',runner.run('sample-test',ctx))
   with self.assertRaises(PluginError):runner.run('unsupported',ctx)
   with self.assertRaises(PluginError):runner.run('../evil',ctx)
   (p/'main.lua').write_text("return { entry = function(self, job) error('intentional failure') end }",encoding='utf-8')
   with self.assertRaisesRegex(PluginError,'intentional failure'):runner.run('sample-test',ctx)
if __name__=='__main__':unittest.main(verbosity=2)
