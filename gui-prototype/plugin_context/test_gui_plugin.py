"""Hidden-window GUI opt-in and context tests; actual Lua run is tested separately."""
import os, sys, tempfile, time, unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
import tkinter as tk
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import App
from core import list_directory

class Service:
 def list_directory(self,path): return list_directory(path)
 def close(self): pass

def pump(root, pred, timeout=5):
 end=time.monotonic()+timeout
 while time.monotonic()<end:
  root.update()
  if pred(): return
  time.sleep(.01)
 raise AssertionError('state timeout')

class PluginGuiTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT']);base=Path(self.temp.name)
  self.left=base/'左 目录';self.right=base/'右 目录';self.left.mkdir();self.right.mkdir();(self.left/'甲.txt').write_text('a');(self.right/'乙.txt').write_text('b')
  self.root=tk.Tk();self.root.withdraw();self.app=App(self.root,self.left,self.right,Service())
  pump(self.root,lambda:self.app.left.current_path is not None and self.app.right.current_path is not None)
  self.env=patch.dict(os.environ,{'YAZI_GUI_PLUGIN_RUNNER':'dummy.exe','YAZI_GUI_PLUGIN_CONFIG':'dummy-config','YAZI_GUI_PLUGIN_RUNTIME':'dummy-runtime'});self.env.start()
 def tearDown(self):
  self.env.stop();self.app.close();self.temp.cleanup()
 def test_cancel_select_modes_and_errors(self):
  app=self.app; app.set_active(app.left); app.left.list.selection_set(0)
  mock=MagicMock();mock.discover.return_value=['test-plugin'];mock.run.return_value='done'
  with patch('app.PluginRunner',return_value=mock),patch('app.choose_plugin',return_value=None):
   app.run_plugin();self.assertEqual(mock.run.call_count,0)
  with patch('app.PluginRunner',return_value=mock),patch('app.choose_plugin',return_value='test-plugin'):
   app.run_plugin();pump(self.root,lambda:not app.plugin_running)
   ctx=mock.run.call_args.args[1];self.assertEqual(ctx.active_side,'left');self.assertEqual(ctx.mode,'dual')
   self.assertEqual(ctx.active_tab_id,app.left.tab_states[app.left.tab_index]['id']);self.assertEqual(ctx.target_tab_id,app.right.tab_states[app.right.tab_index]['id'])
  app.set_active(app.right);app.right.list.selection_set(0);app.toggle_focus_mode();mock.run.reset_mock()
  with patch('app.PluginRunner',return_value=mock),patch('app.choose_plugin',return_value='test-plugin'):
   app.run_plugin();pump(self.root,lambda:not app.plugin_running)
   ctx=mock.run.call_args.args[1];self.assertEqual(ctx.active_side,'right');self.assertEqual(ctx.mode,'focus')
   self.assertEqual(ctx.source_dir,str(self.right));self.assertEqual(ctx.target_dir,str(self.left));self.assertEqual(ctx.active_tab_id,app.right.tab_states[app.right.tab_index]['id'])
  mock.run.side_effect=RuntimeError('模拟插件异常')
  with patch('app.PluginRunner',return_value=mock),patch('app.choose_plugin',return_value='test-plugin'),patch('app.messagebox.showerror') as error:
   app.run_plugin();pump(self.root,lambda:not app.plugin_running);self.assertIn('模拟插件异常',app.status.get());error.assert_called_once()
  with patch('app.PluginRunner',return_value=mock),patch('app.choose_plugin',return_value='not-found'),patch('app.messagebox.showerror') as error:
   mock.run.reset_mock();app.run_plugin();self.assertEqual(mock.run.call_count,0);error.assert_called_once()
if __name__=='__main__':unittest.main(verbosity=2)
