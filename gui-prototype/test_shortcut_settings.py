import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from unittest.mock import Mock
import re
import tkinter as tk

from shortcut_settings import ACTIONS, DEFAULTS, ShortcutError, ShortcutStore, normalize, tk_sequences, validate


class ShortcutSettingsTests(unittest.TestCase):
    def test_defaults_validate_and_aliases(self):
        self.assertEqual(validate(DEFAULTS), DEFAULTS)
        self.assertEqual(DEFAULTS['rename'], 'F2')
        self.assertEqual(DEFAULTS['switch_pane'], 'F4')
        self.assertEqual(normalize('shift + ctrl + m'), 'Ctrl+Shift+M')
        self.assertIn('<Control-equal>', tk_sequences('Ctrl+Plus'))
        self.assertIn('<Control-Shift-exclam>', tk_sequences('Ctrl+Shift+1'))
        for item in ('A', 'Ctrl+C', 'Alt+F4', 'Ctrl+PageDown', 'Tab', 'Ctrl++'):
            with self.subTest(item=item), self.assertRaises(ShortcutError): normalize(item)

    def test_conflict_protected_keys(self):
        candidate = dict(DEFAULTS); candidate['refresh'] = candidate['search']
        with self.assertRaises(ShortcutError): validate(candidate)

    def test_legacy_html_key_conflicts_preserve_user_settings(self):
        from app import App
        from core import list_directory
        class Service:
            def list_directory(self, path): return list_directory(path)
            def close(self): pass
        with tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT']) as temp:
            base = Path(temp); left = base / 'left'; right = base / 'right'
            left.mkdir(); right.mkdir(); session = base / 'session.json'
            saved = dict(DEFAULTS); saved['refresh'] = 'Alt+N'; saved['plugin'] = 'Ctrl+Shift+R'
            store = ShortcutStore(session.with_name('shortcuts.json'), writable=True)
            store.load(); store.save(saved)
            original = store.path.read_bytes()
            with patch.dict(os.environ, {'YAZI_GUI_SESSION': str(session)}):
                root = tk.Tk(); root.withdraw(); app = App(root, left, right, Service())
                try:
                    self.assertEqual(app.shortcuts, saved)
                    self.assertIsNone(app.shortcut_error)
                    self.assertTrue(root.bind('<Alt-n>'))
                    self.assertTrue(root.bind('<Control-Shift-r>'))
                    self.assertNotIn('browser_network', app.html_browser_shortcuts())
                    self.assertNotIn('browser_refresh', app.html_browser_shortcuts())
                    self.assertIn('快捷键被占用', app.html_network_button.cget('text'))
                    self.assertIn('快捷键被占用', app.html_navigation_buttons[2].cget('text'))
                    self.assertEqual(store.path.read_bytes(), original)
                    app.save_shortcuts(DEFAULTS)
                    self.assertIn('Alt+N', app.html_network_button.cget('text'))
                    self.assertIn('Ctrl+Shift+R', app.html_navigation_buttons[2].cget('text'))
                    self.assertEqual(app.html_browser_shortcuts()['browser_network'], 'Alt+N')
                finally: app.close()

    def test_atomic_persistence_conflict_and_corruption(self):
        with tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT']) as temp:
            path = Path(temp) / 'shortcuts.json'; store = ShortcutStore(path, writable=True)
            self.assertEqual(store.load(), DEFAULTS)
            changed = dict(DEFAULTS); changed['refresh'] = 'Ctrl+G'
            store.save(changed)
            again = ShortcutStore(path, writable=True); self.assertEqual(again.load(), changed)
            path.write_text('external', encoding='utf-8')
            with self.assertRaises(ShortcutError): again.save(DEFAULTS)
            self.assertEqual(path.read_text(encoding='utf-8'), 'external')
            invalid = ShortcutStore(path, writable=True)
            with self.assertRaises(ShortcutError): invalid.load()
            with self.assertRaises(ShortcutError): invalid.save(DEFAULTS)
            locked = ShortcutStore(path, writable=False)
            path.unlink(); self.assertEqual(locked.load(), DEFAULTS)
            with self.assertRaises(ShortcutError): locked.save(changed)

    def test_app_rebinding_replaces_keys_and_updates_buttons(self):
        from app import App
        from core import list_directory
        class Service:
            def list_directory(self, path): return list_directory(path)
            def close(self): pass
        with tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT']) as temp:
            base = Path(temp); left = base / 'left'; right = base / 'right'
            left.mkdir(); right.mkdir()
            session = base / 'session.json'
            with patch.dict(os.environ, {'YAZI_GUI_SESSION': str(session)}):
                root = tk.Tk(); root.withdraw()
                app = App(root, left, right, Service())
                try:
                    self.assertTrue(root.bind('<Control-r>'))
                    changed = dict(DEFAULTS); changed['refresh'] = 'Ctrl+G'; changed['html'] = 'Ctrl+Shift+J'; changed['toggle_mode'] = 'Ctrl+U'
                    app.save_shortcuts(changed)
                    self.assertFalse(root.bind('<Control-r>'))
                    self.assertTrue(root.bind('<Control-g>'))
                    # Invoke Tkinter's registered Tcl event callback with the
                    # normal 19 substitution fields; hidden windows cannot
                    # receive an OS keyboard focus without disturbing the user.
                    app.refresh_pane = Mock()
                    script = root.bind('<Control-g>')
                    command = re.search(r'\[(\S+)', script).group(1)
                    args = ['0'] * 19; args[12] = 'g'; args[14] = root._w; args[15] = '2'
                    root.tk.call(command, *args)
                    app.refresh_pane.assert_called_once_with(app.active)
                    self.assertFalse(app.preview.bind('<Control-Shift-H>'))
                    self.assertTrue(app.preview.bind('<Control-Shift-J>'))
                    self.assertIn('Ctrl+U', app.mode_button.cget('text'))
                    self.assertNotIn('Ctrl+M', app.mode_button.cget('text'))
                    self.assertEqual(ShortcutStore(session.with_name('shortcuts.json'), writable=False).load(), changed)
                    app.toggle_focus_mode()
                    self.assertIn('Ctrl+U', app.mode_button.cget('text'))
                    self.assertEqual(root.title(), '高效文件管理器')
                    app.open_settings()
                    dialogs = [w for w in root.winfo_children() if isinstance(w, tk.Toplevel)]
                    self.assertTrue(dialogs)
                    self.assertIn('高效文件管理器', dialogs[-1].title())
                    dialogs[-1].destroy()
                finally:
                    app.close()


if __name__ == '__main__': unittest.main(verbosity=2)
