"""Hidden-window integration checks for tab session persistence."""
import os
from pathlib import Path
import tempfile
import time
import tkinter as tk
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app import App
from core import list_directory
from session_store import SessionError, SessionStore


class LocalService:
    def list_directory(self, path):
        return list_directory(path)

    def close(self):
        pass


def pump(root, predicate, timeout=5):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        root.update()
        if predicate():
            return
        time.sleep(.01)
    raise AssertionError('GUI state did not settle')


class GuiSessionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT'])
        self.base = Path(self.tmp.name)
        self.left = self.base / '左 目录'; self.left.mkdir()
        self.right = self.base / '右 目录'; self.right.mkdir()
        self.session = self.base / 'tabs.json'
        self.env = patch.dict(os.environ, {'YAZI_GUI_SESSION': str(self.session)})
        self.env.start()
        self.warning = patch('app.messagebox.showwarning'); self.warning.start()
        self.root = None; self.app = None

    def tearDown(self):
        if self.app is not None and not self.app.closed:
            with patch('app.messagebox.askyesno', return_value=True):
                self.app.close()
        self.warning.stop(); self.env.stop()
        self.tmp.cleanup()

    def start(self):
        self.root = tk.Tk(); self.root.withdraw()
        self.app = App(self.root, self.left, self.right, LocalService())
        self.root.update_idletasks()
        return self.app

    def test_save_restore_multiple_tabs_and_active(self):
        app = self.start()
        pump(self.root, lambda: app.left.current_path is not None and app.right.current_path is not None)
        new = self.left / '第二标签'; new.mkdir()
        app.left.new_tab(new)
        pump(self.root, lambda: app.left.current_path == new and app.left.tab_index == 1)
        app.left.tab_states[0]['name'] = '固定标签'; app.left.tab_states[0]['pinned'] = True
        app.save_session(); app.close()
        app = self.start()
        pump(self.root, lambda: app.left.current_path == new and app.right.current_path == self.right)
        self.assertEqual(app.left.tab_index, 1)
        self.assertEqual([p['path'] for p in app.left.tab_states], [self.left, new])
        self.assertEqual(app.left.tab_states[0]['name'], '固定标签')
        self.assertTrue(app.left.tab_states[0]['pinned'])
        self.assertIn('★', app.left.tab_bar.tab(0, 'text'))
        self.assertEqual(app.left.tab_bar.winfo_manager(), 'pack')
        self.assertFalse(app.right.tab_bar.winfo_manager())
        app.left.tab_bar.select(0)
        pump(self.root, lambda: app.left.current_path == self.left and app.left.tab_index == 0)
        third = self.left / '第三标签'; third.mkdir()
        app.left.navigate(third)
        pump(self.root, lambda: app.left.current_path == third and app.left.tab_index == 2)
        self.assertEqual(app.left.tab_states[0]['path'], self.left)

    def test_restored_locks_show_both_strips_without_switching_panes(self):
        app = self.start()
        pump(self.root, lambda: app.left.current_path and app.right.current_path)
        app.left.set_tab_lock(0, 'fixed')
        app.right.set_tab_lock(0, 'changeable')
        saved = app.session_snapshot()
        app.save_session()
        app.close()

        app = self.start()
        self.root.deiconify()
        pump(self.root, lambda: app.left.current_path and app.right.current_path)
        self.assertIs(app.active, app.left)
        for pane in (app.left, app.right):
            self.assertTrue(pane.heading.expanded)
            self.assertTrue(pane.tab_bar.winfo_ismapped())
        app.toggle_directory_tabs()
        self.root.update()
        self.assertFalse(app.left.tab_bar.winfo_ismapped())
        self.assertTrue(app.right.tab_bar.winfo_ismapped())
        app.toggle_directory_tabs()
        self.root.update()
        self.assertTrue(app.left.tab_bar.winfo_ismapped())
        self.assertEqual(app.session_snapshot(), saved)

    def test_rename_nonactive_tab_and_restore(self):
        app = self.start()
        pump(self.root, lambda: app.left.current_path is not None and app.right.current_path is not None)
        second = self.left / '第二标签'; second.mkdir()
        app.left.new_tab(second)
        pump(self.root, lambda: app.left.current_path == second and app.left.tab_index == 1)
        with patch('app.simpledialog.askstring', return_value='常用目录'):
            app.left.rename_tab(0)
        self.assertEqual(app.left.tab_states[0]['path'], self.left)
        self.assertEqual(app.left.tab_bar.tab(0, 'text'), '常用目录')
        self.assertEqual(app.left.tab_index, 1)
        self.assertIsNone(app.right.tab_states[0]['name'])
        with patch('app.simpledialog.askstring', return_value=None):
            app.left.rename_tab(0)
        self.assertEqual(app.left.tab_states[0]['name'], '常用目录')
        with patch('app.simpledialog.askstring', return_value='x' * 256), patch('app.messagebox.showerror') as error:
            app.left.rename_tab(0)
            error.assert_called_once()
        self.assertEqual(app.left.tab_states[0]['name'], '常用目录')
        app.save_session(); app.close()
        app = self.start()
        pump(self.root, lambda: app.left.current_path == second and app.right.current_path == self.right)
        self.assertEqual(app.left.tab_bar.tab(0, 'text'), '常用目录')
        with patch('app.simpledialog.askstring', return_value='  '):
            app.left.rename_tab(0)
        self.assertIsNone(app.left.tab_states[0]['name'])
        self.assertEqual(app.left.tab_bar.tab(0, 'text'), self.left.name)

    def test_popup_to_real_dialog_and_restore(self):
        app = self.start()
        pump(self.root, lambda: app.left.current_path is not None and app.right.current_path is not None)
        self.root.deiconify(); self.root.update()
        pane = app.left
        # The daily workspace starts with a collapsed directory tab strip.
        pane.heading.button.invoke()
        self.root.update()
        self.assertTrue(pane.tab_bar.winfo_ismapped())
        x, y, width, height = pane.tab_bar.bbox(0)
        events = []

        def descendants(widget):
            yield widget
            for child in widget.winfo_children():
                yield from descendants(child)

        def fill_dialog():
            dialogs = [w for w in self.root.winfo_children() if isinstance(w, tk.Toplevel)]
            if not dialogs:
                self.root.after(25, fill_dialog)
                return
            widgets = list(descendants(dialogs[-1]))
            entry = next(w for w in widgets if isinstance(w, tk.Entry))
            button = next(w for w in widgets if isinstance(w, tk.Button) and w.cget('text') == 'OK')
            entry.delete(0, 'end'); entry.insert(0, '常用目录')
            events.append('input')
            button.invoke()

        def choose():
            events.append(pane.tab_menu.entrycget(1, 'label'))
            pane.tab_menu.unpost()
            pane.tab_menu.invoke(1)

        self.root.after(50, choose)
        self.root.after(100, fill_dialog)
        pane.tab_context_menu(SimpleNamespace(x=int(x+width/2), y=int(y+height/2),
                                               x_root=200, y_root=200))
        pump(self.root, lambda: pane.tab_states[0]['name'] == '常用目录')
        self.assertEqual(events, ['重命名/锁定此标签…', 'input'])
        self.assertEqual(pane.tab_bar.tab(0, 'text'), '常用目录')
        app.save_session(); app.close()
        app = self.start()
        pump(self.root, lambda: app.left.current_path == self.left)
        self.assertEqual(app.left.tab_bar.tab(0, 'text'), '常用目录')

    def test_unavailable_restored_tab_not_overwritten(self):
        offline = self.base / '不在线'
        original = {'version': 1,
                    'left': {'tabs': [{'path': str(offline), 'name': None, 'pinned': False}], 'active': 0},
                    'right': {'tabs': [{'path': str(self.right), 'name': None, 'pinned': False}], 'active': 0}}
        store = SessionStore(self.session); store.acquire(); store.load(); store.save(original); store.close()
        app = self.start()
        pump(self.root, lambda: app.left.path_error is not None and app.right.current_path is not None)
        app.save_session(); app.close()
        store = SessionStore(self.session); store.acquire()
        try:
            saved = store.load()
            # Saving upgrades v1 to v2. Check the added lock fields and every
            # original path, alias, pin and active position, including the offline tab.
            expected = {'version': 2}
            for side in ('left', 'right'):
                legacy = original[side]
                expected[side] = {'active': legacy['active'], 'tabs': [
                    dict(tab, lock_mode=None, lock_root=None) for tab in legacy['tabs']]}
            self.assertEqual(saved, expected)
        finally:
            store.close()
        # Further loads of the current schema must preserve the entire snapshot.
        app = self.start()
        pump(self.root, lambda: app.left.path_error and app.right.current_path)
        app.save_session(); app.close()
        store = SessionStore(self.session); store.acquire()
        try:
            self.assertEqual(store.load(), saved)
        finally:
            store.close()

    def test_duplicate_restore_keeps_distinct_tabs(self):
        original = {'version': 1,
                    'left': {'tabs': [{'path': str(self.left), 'name': '旧名字', 'pinned': True},
                                      {'path': str(self.left), 'name': '当前名字', 'pinned': False}], 'active': 1},
                    'right': {'tabs': [{'path': str(self.right), 'name': None, 'pinned': False}], 'active': 0}}
        store = SessionStore(self.session); store.acquire(); store.load(); store.save(original); store.close()
        app = self.start()
        pump(self.root, lambda: app.left.current_path == self.left and app.right.current_path == self.right)
        self.assertEqual(len(app.left.tab_states), 2)
        self.assertEqual(app.left.tab_index, 1)
        self.assertEqual(app.left.tab_states[1]['name'], '当前名字')
        self.assertTrue(app.left.tab_states[0]['pinned'])
        app.left.tab_bar.select(0)
        pump(self.root, lambda: app.left.tab_index == 0 and app.left.current_path == self.left)
        app.save_session()
        self.assertEqual(len(app.session_snapshot()['left']['tabs']), 2)

    def test_duplicate_save_and_reload(self):
        original = {'version': 1,
                    'left': {'tabs': [{'path': str(self.left), 'name': None, 'pinned': False}] * 2, 'active': 1},
                    'right': {'tabs': [{'path': str(self.right), 'name': None, 'pinned': False}], 'active': 0}}
        store = SessionStore(self.session); store.acquire(); store.load(); store.save(original); store.close()
        app = self.start()
        pump(self.root, lambda: app.left.current_path == self.left and not app.left.nav_pending)
        self.assertEqual(len(app.left.tab_states), 2)
        self.assertEqual(app.left.tab_index, 1)
        app.save_session()
        app.close()
        app = self.start()
        pump(self.root, lambda: app.left.current_path == self.left and not app.left.nav_pending)
        self.assertEqual(len(app.left.tab_states), 2)
        self.assertEqual(app.left.tab_index, 1)

    def test_damaged_and_locked_record_not_overwritten(self):
        self.session.write_bytes(b'{broken')
        app = self.start()
        self.assertIsNone(app.session_store); self.assertIn('不会覆盖', app.session_error)
        app.close(); self.assertEqual(self.session.read_bytes(), b'{broken')
        self.session.unlink()
        lock = SessionStore(self.session); lock.acquire(); lock.load(); lock.save({'version': 1,
             'left': {'tabs': [{'path': str(self.left), 'name': None, 'pinned': False}], 'active': 0},
             'right': {'tabs': [{'path': str(self.right), 'name': None, 'pinned': False}], 'active': 0}})
        before = self.session.read_bytes()
        try:
            app = self.start()
            self.assertIsNone(app.session_store); self.assertIn('不会覆盖', app.session_error)
            app.close(); self.assertEqual(self.session.read_bytes(), before)
        finally:
            lock.close()

    def test_exit_save_failure_requires_explicit_choice(self):
        app = self.start()
        pump(self.root, lambda: app.left.current_path is not None and app.right.current_path is not None)
        app.save_session(); before = self.session.read_bytes()
        with patch.object(app.session_store, 'save', side_effect=SessionError('simulated')), \
             patch('app.messagebox.askyesno', return_value=False) as ask:
            app.close(); self.assertFalse(app.closed); self.assertTrue(ask.called)
            self.assertEqual(self.session.read_bytes(), before)
            app.close(); self.assertFalse(app.closed); self.assertEqual(ask.call_count, 2)
        with patch.object(app.session_store, 'save', side_effect=SessionError('simulated')), \
             patch('app.messagebox.askyesno', return_value=True):
            app.close(); self.assertTrue(app.closed)
        self.assertEqual(self.session.read_bytes(), before)


if __name__ == '__main__': unittest.main(verbosity=2)
