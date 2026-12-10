from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from test_gui_session import GuiSessionTests, pump
from session_store import validate, SessionError
from tab_exchange import export_data, validate_exchange, merge_import

class MenuCompletionTests(GuiSessionTests):
    def test_double_click_closes_target_and_confirms_locked(self):
        app=self.start(); pane=app.left
        pump(self.root, lambda: pane.current_path is not None and app.right.current_path is not None)
        child=self.left/'双击目录'; child.mkdir()
        pane.new_tab(child); pump(self.root, lambda: pane.current_path == child)
        event=SimpleNamespace(x=1,y=1)
        with patch.object(pane.tab_bar, 'index', return_value=0), patch('app.messagebox.askyesno') as confirm:
            pane._tab_drag=('pending',0,0)
            pane.tab_double_click(event)
            confirm.assert_not_called(); self.assertIsNone(pane._tab_drag)
            self.assertEqual(len(pane.tab_states),1)
        pane.new_tab(self.left); pump(self.root, lambda: pane.current_path == self.left)
        for mode in ('fixed','changeable'):
            pane.set_tab_lock(0,mode)
            with patch.object(pane.tab_bar,'index',return_value=0), patch('app.messagebox.askyesno',return_value=False) as confirm:
                pane.tab_double_click(event); confirm.assert_called_once(); self.assertEqual(len(pane.tab_states),2)
        with patch.object(pane.tab_bar,'index',return_value=0), patch('app.messagebox.askyesno',return_value=True) as confirm:
            pane.tab_double_click(event); confirm.assert_called_once(); self.assertEqual(len(pane.tab_states),1)
        with patch.object(pane.tab_bar,'index',return_value=0), patch('app.messagebox.askyesno') as confirm:
            pane.tab_double_click(event); self.assertEqual(len(pane.tab_states),1); confirm.assert_not_called()

    def test_lock_modes_and_old_session(self):
        app=self.start(); pane=app.left
        pump(self.root, lambda: pane.current_path is not None and app.right.current_path is not None)
        child=self.left/'子目录'; child.mkdir()
        pane.set_tab_lock(0, 'changeable')
        pane.navigate(child); pump(self.root, lambda: pane.current_path == child)
        self.assertEqual(Path(pane.tab_states[0]['lock_root']), self.left)
        app.save_session(); app.close(); app=self.start(); pane=app.left
        pump(self.root, lambda: pane.current_path == child)
        self.assertEqual(pane.tab_states[0]['lock_mode'], 'changeable')
        pane.new_tab(self.right); pump(self.root, lambda: pane.current_path == self.right)
        pane.tab_bar.select(0); pump(self.root, lambda: pane.current_path == self.left)
        pane.set_tab_lock(0, 'fixed'); pane.navigate(child)
        pump(self.root, lambda: pane.current_path == child)
        self.assertEqual(len(pane.tab_states), 3)
        self.assertEqual(pane.tab_states[0]['path'], self.left)
        old={'version':1,'left':{'active':0,'tabs':[{'path':str(self.left),'name':None,'pinned':True}]},'right':{'active':0,'tabs':[{'path':str(self.right),'name':None,'pinned':False}]}}
        validate(old); app.restore_session(old)
        self.assertEqual(app.left.tab_states[0]['lock_mode'], 'fixed')

    def test_menu_and_exchange_compatibility(self):
        app=self.start(); pane=app.left
        pump(self.root, lambda: pane.current_path is not None and app.right.current_path is not None)
        with patch.object(pane.tab_bar,'index', return_value=0), patch.object(pane.tab_menu,'tk_popup'), patch.object(pane.tab_menu,'grab_release'):
            pane.tab_context_menu(SimpleNamespace(x=0,y=0,x_root=0,y_root=0))
        labels=[pane.tab_menu.entrycget(i,'label') for i in range(pane.tab_menu.index('end')+1) if pane.tab_menu.type(i) == 'command']
        self.assertEqual(len(labels),12)
        self.assertTrue(any('关闭此标签' in x for x in labels))
        pane.set_tab_lock(0,'changeable')
        snapshot=app.session_snapshot(); exchange=export_data(snapshot,'left')
        imported=validate_exchange(exchange)
        restored=merge_import(snapshot,imported,'right',True)
        self.assertEqual(restored['right']['tabs'][0]['lock_mode'],'changeable')
        self.assertEqual(restored['right']['tabs'][0]['lock_root'],str(self.left))

    def test_menu_import_export_and_cancel(self):
        app=self.start(); pane=app.left
        pump(self.root, lambda: pane.current_path is not None and app.right.current_path is not None)
        file=self.base / '导出.json'
        pane.set_tab_lock(0, 'changeable')
        with patch('app.filedialog.asksaveasfilename', return_value=str(file)):
            app.export_tabs(pane)
        self.assertTrue(file.exists())
        before=app.session_snapshot()
        with patch('app.filedialog.askopenfilename', return_value=str(file)), patch('app.messagebox.askyesno', return_value=False):
            app.import_tabs(app.right, replace=True)
        self.assertEqual(app.session_snapshot(), before)
        with patch('app.filedialog.askopenfilename', return_value=str(file)):
            app.import_tabs(app.right)
        self.assertEqual(app.right.tab_states[-1]['lock_mode'], 'changeable')
        self.assertEqual(Path(app.right.tab_states[-1]['lock_root']), self.left)
        invalid=self.base / 'bad.json'; invalid.write_text('bad', encoding='utf-8')
        before=app.session_snapshot()
        with patch('app.filedialog.askopenfilename', return_value=str(invalid)), patch('app.messagebox.showerror') as error:
            app.import_tabs(app.right, replace=True)
        error.assert_called_once()
        self.assertEqual(app.session_snapshot(), before)
