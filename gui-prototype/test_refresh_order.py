"""Same-directory refresh order: surviving items stay, new folders go last."""
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
import tkinter as tk

from app import App
from core import list_directory


class Service:
    def list_directory(self, path):
        return list_directory(path)

    def close(self):
        pass


def pump(root, predicate, timeout=8):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        root.update()
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError('GUI state did not converge')


def names(pane):
    return [entry.name for entry in pane.entries]


def visible_names(pane):
    return [pane.entries[index].name for index in pane.visible_indices]


class RefreshOrderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ['TEMP'])
        self.base = Path(self.tmp.name)
        self.left = self.base / 'left'
        self.right = self.base / 'right'
        self.left.mkdir()
        self.right.mkdir()
        (self.left / 'alpha').mkdir()
        (self.left / 'zeta').mkdir()
        (self.left / 'a.txt').write_text('a', encoding='utf-8')
        (self.left / 'm.txt').write_text('m', encoding='utf-8')
        (self.right / 'other-dir').mkdir()
        (self.right / 'z-last').mkdir()
        (self.right / 'b.txt').write_text('b', encoding='utf-8')
        self.root = tk.Tk()
        self.root.withdraw()
        self.scan = patch('app.scan_directory', return_value={})
        self.scan.start()
        self.app = App(self.root, self.left, self.right, Service())
        pump(self.root, lambda: self.app.left.current_path == self.left
             and self.app.right.current_path == self.right
             and not self.app.left.nav_pending
             and not self.app.right.nav_pending)
        self.pane = self.app.left
        self.app.set_active(self.pane)

    def tearDown(self):
        app = getattr(self, 'app', None)
        if app is not None:
            app.close()
        scan = getattr(self, 'scan', None)
        if scan is not None:
            scan.stop()
        tmp = getattr(self, 'tmp', None)
        if tmp is not None:
            tmp.cleanup()

    def select(self, name):
        row = next(i for i, entry in enumerate(self.pane.entries, 1) if entry.name == name)
        self.pane.list.selection_clear(0, 'end')
        self.pane.list.selection_set(row)
        self.pane.list.activate(row)
        self.pane.selection_changed()

    def wait_names(self, expected):
        pump(self.root, lambda: names(self.pane) == expected and not self.pane.nav_pending)

    def test_initial_listing_keeps_folders_then_names(self):
        self.assertEqual(names(self.pane), ['alpha', 'zeta', 'a.txt', 'm.txt'])
        self.assertEqual(names(self.app.right), ['other-dir', 'z-last', 'b.txt'])

    def test_manual_refresh_appends_new_folder_after_files(self):
        self.select('m.txt')
        (self.left / 'beta').mkdir()
        self.app.refresh_pane(self.pane)
        self.wait_names(['alpha', 'zeta', 'a.txt', 'm.txt', 'beta'])
        self.assertEqual(self.pane.selected().name, 'm.txt')
        self.app.refresh_pane(self.pane)
        self.wait_names(['alpha', 'zeta', 'a.txt', 'm.txt', 'beta'])
        self.assertEqual(self.pane.selected().name, 'm.txt')

    def test_auto_refresh_appends_new_folder_and_stays_stable(self):
        self.select('a.txt')
        (self.left / 'beta').mkdir()
        pump(self.root, lambda: 'beta' in names(self.pane) and not self.pane.nav_pending)
        self.assertEqual(names(self.pane), ['alpha', 'zeta', 'a.txt', 'm.txt', 'beta'])
        self.assertEqual(self.pane.selected().name, 'a.txt')
        (self.left / 'omega').mkdir()
        pump(self.root, lambda: 'omega' in names(self.pane) and not self.pane.nav_pending)
        self.assertEqual(names(self.pane), ['alpha', 'zeta', 'a.txt', 'm.txt', 'beta', 'omega'])
        self.app.refresh_pane(self.pane)
        self.wait_names(['alpha', 'zeta', 'a.txt', 'm.txt', 'beta', 'omega'])

    def test_new_file_stays_before_refresh_folders(self):
        (self.left / 'beta').mkdir()
        self.app.refresh_pane(self.pane)
        self.wait_names(['alpha', 'zeta', 'a.txt', 'm.txt', 'beta'])
        (self.left / 'b.txt').write_text('b', encoding='utf-8')
        self.app.refresh_pane(self.pane)
        pump(self.root, lambda: 'b.txt' in names(self.pane) and not self.pane.nav_pending)
        order = names(self.pane)
        self.assertEqual(order[-1], 'beta')
        self.assertLess(order.index('b.txt'), order.index('beta'))
        self.assertEqual([name for name in order if name in ('alpha', 'zeta', 'a.txt', 'm.txt')],
                         ['alpha', 'zeta', 'a.txt', 'm.txt'])

    def test_filter_survives_refresh_with_new_folder(self):
        self.pane.query.set('txt')
        self.pane.on_query()
        pump(self.root, lambda: not self.pane.search_pending and self.pane.matches)
        self.pane.toggle_filter()
        self.assertTrue(self.pane.filter_active)
        self.assertEqual(visible_names(self.pane), ['a.txt', 'm.txt'])
        (self.left / 'beta').mkdir()
        self.app.refresh_pane(self.pane)
        pump(self.root, lambda: 'beta' in names(self.pane) and not self.pane.nav_pending
             and not self.pane.search_pending)
        self.assertTrue(self.pane.filter_active)
        self.assertEqual(self.pane.query.get(), 'txt')
        self.assertEqual(visible_names(self.pane), ['a.txt', 'm.txt'])
        self.assertEqual(names(self.pane), ['alpha', 'zeta', 'a.txt', 'm.txt', 'beta'])

    def test_other_directory_keeps_initial_sort(self):
        (self.left / 'beta').mkdir()
        self.app.refresh_pane(self.pane)
        self.wait_names(['alpha', 'zeta', 'a.txt', 'm.txt', 'beta'])
        self.pane.navigate(self.left / 'alpha')
        pump(self.root, lambda: self.pane.current_path == self.left / 'alpha' and not self.pane.nav_pending)
        (self.left / 'alpha' / 'nested-z').mkdir()
        (self.left / 'alpha' / 'nested-a').mkdir()
        (self.left / 'alpha' / 'n.txt').write_text('n', encoding='utf-8')
        self.pane.navigate(self.left / 'alpha')
        pump(self.root, lambda: names(self.pane) == ['nested-a', 'nested-z', 'n.txt']
             and not self.pane.nav_pending)
        self.pane.navigate(self.left)
        pump(self.root, lambda: self.pane.current_path == self.left and not self.pane.nav_pending)
        self.assertEqual(names(self.pane), ['alpha', 'beta', 'zeta', 'a.txt', 'm.txt'])

    def test_rename_keeps_selection_and_surviving_order(self):
        self.select('zeta')
        dialog = Mock()
        dialog.result = 'aaa'
        with patch('app.RenameDialog', return_value=dialog):
            self.assertEqual(self.app.rename_shortcut(SimpleNamespace(widget=self.pane.list)), 'break')
        pump(self.root, lambda: (self.left / 'aaa').is_dir() and not self.pane.nav_pending
             and self.pane.selected() is not None and self.pane.selected().name == 'aaa')
        self.assertEqual(self.pane.selected().name, 'aaa')
        self.assertEqual([name for name in names(self.pane) if name != 'aaa'],
                         ['alpha', 'a.txt', 'm.txt'])
        (self.left / 'beta').mkdir()
        self.app.refresh_pane(self.pane)
        self.wait_names_contains_tail('beta')
        self.assertEqual(self.pane.selected().name, 'aaa')
        self.assertEqual(names(self.pane)[-1], 'beta')

    def wait_names_contains_tail(self, name):
        pump(self.root, lambda: name in names(self.pane) and not self.pane.nav_pending)


if __name__ == '__main__':
    unittest.main(verbosity=2)
