import json,sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parent))
from contract import PluginContext

class ContractTests(unittest.TestCase):
    def make(self):
        return {'active_side':'left','source_dir':r'G:\左 空格','target_dir':r'G:\右', 'selected_paths':[r'G:\左 空格\中文.txt'], 'active_tab_id':'左1','target_tab_id':'右1','mode':'dual'}
    def test_snapshot_frozen_and_roundtrip(self):
        src=self.make(); ctx=PluginContext.from_snapshot(src); src['selected_paths'].append(r'G:\左 空格\other'); src['active_side']='right'
        self.assertEqual(ctx.active_side,'left'); self.assertEqual(len(ctx.selected_paths),1); self.assertEqual(json.loads(json.dumps(ctx.as_payload(),ensure_ascii=False))['selected_paths'],[r'G:\左 空格\中文.txt'])
    def test_both_sides_empty_focus(self):
        val=self.make(); val.update(active_side='right',source_dir=r'G:\右',target_dir=r'G:\左 空格',selected_paths=[],active_tab_id='右1',target_tab_id='左1',mode='focus'); self.assertEqual(PluginContext.from_snapshot(val).mode,'focus')
    def test_rejections(self):
        for changes in ({'mode':'bogus'},{'active_side':'other'},{'source_dir':'relative'},{'selected_paths':[r'G:\其他\x']},{'active_tab_id':''},{'selected_paths':'bad'}):
            with self.subTest(changes=changes), self.assertRaises(ValueError): PluginContext.from_snapshot(dict(self.make(),**changes))
if __name__=='__main__': unittest.main(verbosity=2)
