"""External directory changes, VCS status refresh, debounce and stale results."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
import tkinter as tk
import unittest
from unittest.mock import patch

from app import App
from core import list_directory
from vcs_status import STATUS_ICONS, scan_directory


class Service:
    def __init__(self):
        self.calls = []
        self.delay = 0
        self.block = None
        self.started = threading.Event()

    def list_directory(self, path):
        path = Path(path)
        self.calls.append(path)
        self.started.set()
        if self.block is not None:
            self.block.wait(3)
        if self.delay:
            time.sleep(self.delay)
        return list_directory(path)

    def close(self):
        pass


def pump(root, predicate, timeout=6):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        root.update()
        if predicate():
            return
        time.sleep(.01)
    raise AssertionError('UI did not converge')


def names(pane):
    return [entry.name for entry in pane.entries]


class DirectoryWatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT'])
        self.base = Path(self.tmp.name)
        self.left = self.base / 'left'
        self.right = self.base / 'right'
        self.left.mkdir()
        self.right.mkdir()
        for name in ('keep.txt', 'gone.txt', 'stay.txt'):
            (self.left / name).write_text(name, encoding='utf-8')
        (self.left / 'folder').mkdir()
        (self.left / 'folder' / 'nested.txt').write_text('nested', encoding='utf-8')
        self.service = Service()
        self.root = tk.Tk()
        self.root.geometry('1100x720+10000+10000')
        with patch('app.scan_directory', return_value={}):
            self.app = App(self.root, self.left, self.right, self.service)
            pump(self.root, lambda: self.app.left.current_path == self.left
                 and self.app.right.current_path == self.right
                 and 'gone.txt' in names(self.app.left))

    def tearDown(self):
        if getattr(self, 'app', None) is not None:
            self.app.close()
        self.tmp.cleanup()

    def select(self, name):
        pane = self.app.left
        row = next(i for i, entry in enumerate(pane.entries, 1) if entry.name == name)
        pane.list.selection_clear(0, 'end')
        pane.list.selection_set(row)
        pane.list.activate(row)
        pane.selection_changed()
        return row

    def test_external_delete_updates_list_and_keeps_selection_scroll(self):
        pane = self.app.left
        for index in range(40):
            (self.left / f'row-{index:02d}.txt').write_text('x', encoding='utf-8')
        pane.navigate(self.left)
        pump(self.root, lambda: not pane.nav_pending and len(pane.entries) >= 44)
        self.select('stay.txt')
        pane.list.yview_moveto(0.35)
        self.root.update()
        scroll = pane.list.yview()[0]
        (self.left / 'gone.txt').unlink()
        pump(self.root, lambda: 'gone.txt' not in names(pane) and 'stay.txt' in names(pane))
        self.assertEqual(pane.selected().name, 'stay.txt')
        self.assertAlmostEqual(pane.list.yview()[0], scroll, delta=0.08)
        self.assertFalse(pane.nav_pending)

    def test_external_add_rename_and_nested_file_are_observed(self):
        pane = self.app.left
        (self.left / 'added.txt').write_text('new', encoding='utf-8')
        pump(self.root, lambda: 'added.txt' in names(pane))
        (self.left / 'added.txt').rename(self.left / 'renamed.txt')
        pump(self.root, lambda: 'renamed.txt' in names(pane) and 'added.txt' not in names(pane))
        (self.left / 'folder' / 'nested.txt').unlink()
        (self.left / 'folder' / 'child-added.txt').write_text('child', encoding='utf-8')
        (self.left / 'fresh-dir').mkdir()
        pump(self.root, lambda: 'fresh-dir' in names(pane))
        (self.left / 'fresh-dir').rmdir()
        pump(self.root, lambda: 'fresh-dir' not in names(pane) and 'folder' in names(pane))

    def test_burst_changes_are_debounced_into_few_listings(self):
        pane = self.app.left
        pump(self.root, lambda: not pane.nav_pending)
        before = len(self.service.calls)
        for index in range(30):
            (self.left / f'burst-{index:02d}.txt').write_text('b', encoding='utf-8')
        pump(self.root, lambda: sum(name.startswith('burst-') for name in names(pane)) == 30)
        extra = len(self.service.calls) - before
        self.assertLessEqual(extra, 4, f'burst caused {extra} listings: {self.service.calls[before:]}')
        ticks = []
        self.root.after(20, lambda: ticks.append(1))
        pump(self.root, lambda: bool(ticks), timeout=1)

    def test_continuous_writes_still_refresh_within_debounce(self):
        pane = self.app.left
        pump(self.root, lambda: not pane.nav_pending)
        stop = threading.Event()

        def writer():
            index = 0
            while not stop.is_set():
                (self.left / f'stream-{index:03d}.txt').write_text('s', encoding='utf-8')
                index += 1
                time.sleep(0.04)

        worker = threading.Thread(target=writer, daemon=True)
        worker.start()
        try:
            pump(self.root, lambda: any(name.startswith('stream-') for name in names(pane)), timeout=2)
        finally:
            stop.set()
            worker.join(timeout=1)

    def test_busy_left_pane_does_not_block_right_refresh(self):
        left, right = self.app.left, self.app.right
        pump(self.root, lambda: not left.nav_pending and not right.nav_pending)
        stop = threading.Event()

        def writer():
            index = 0
            while not stop.is_set():
                (self.left / f'left-stream-{index:03d}.txt').write_text('s', encoding='utf-8')
                index += 1
                time.sleep(0.04)

        worker = threading.Thread(target=writer, daemon=True)
        worker.start()
        try:
            (self.right / 'right-added.txt').write_text('r', encoding='utf-8')
            pump(self.root, lambda: 'right-added.txt' in names(right), timeout=2)
        finally:
            stop.set()
            worker.join(timeout=1)

    def test_status_refresh_does_not_drop_pending_listing(self):
        pane = self.app.left
        pump(self.root, lambda: not pane.nav_pending)
        self.service.delay = 0.35
        (self.left / 'during-status.txt').write_text('new', encoding='utf-8')
        pump(self.root, lambda: pane.refresh_inflight, timeout=2)
        (self.left / 'keep.txt').write_text('changed', encoding='utf-8')
        pump(self.root, lambda: 'during-status.txt' in names(pane), timeout=3)
        self.service.delay = 0

    def test_stale_refresh_does_not_replace_newer_directory(self):
        pane = self.app.left
        other = self.base / 'other'
        other.mkdir()
        (other / 'only-other.txt').write_text('o', encoding='utf-8')
        self.service.block = threading.Event()
        self.service.started.clear()
        (self.left / 'late.txt').write_text('late', encoding='utf-8')
        pump(self.root, self.service.started.is_set, timeout=4)
        pane.navigate(other)
        self.service.block.set()
        pump(self.root, lambda: pane.current_path == other and 'only-other.txt' in names(pane))
        time.sleep(.25)
        self.root.update()
        self.assertEqual(pane.current_path, other)
        self.assertNotIn('late.txt', names(pane))
        self.assertNotIn('keep.txt', names(pane))


class SvnWatchTests(unittest.TestCase):
    def test_svn_status_change_updates_icons_without_manual_refresh(self):
        svn, admin = shutil.which('svn'), shutil.which('svnadmin')
        if not (svn and admin):
            self.skipTest('svn unavailable')
        tmp = tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT'])
        base = Path(tmp.name)
        repo, left, right = base / 'repo', base / 'wc', base / 'right'
        right.mkdir()
        env = os.environ.copy()
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)

        def cmd(*args):
            subprocess.run(list(map(str, args)), check=True, env=env, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, creationflags=flags)

        cmd(admin, 'create', repo)
        cmd(svn, 'checkout', '--non-interactive', repo.as_uri(), left)
        (left / 'tracked.txt').write_text('one\n', encoding='utf-8')
        cmd(svn, 'add', '--force', '--', str(left) + '@')
        cmd(svn, 'commit', '--non-interactive', '-m', 'baseline', '--', str(left) + '@')
        root = tk.Tk()
        root.geometry('1100x720+10000+10000')
        app = App(root, left, right, Service())
        try:
            pump(root, lambda: app.left.current_path == left and STATUS_ICONS['clean'] in ''.join(
                app.left.list.get(0, 'end')))
            (left / 'tracked.txt').write_text('two\n', encoding='utf-8')
            pump(root, lambda: STATUS_ICONS['modified'] in ''.join(app.left.list.get(0, 'end')))
            (left / 'fresh.txt').write_text('new\n', encoding='utf-8')
            pump(root, lambda: 'fresh.txt' in names(app.left)
                 and STATUS_ICONS['untracked'] in ''.join(app.left.list.get(0, 'end')))
            statuses = scan_directory(left)
            self.assertEqual(statuses.get('tracked.txt'), 'modified', statuses)
        finally:
            app.close()
            tmp.cleanup()


if __name__ == '__main__':
    unittest.main(verbosity=2)
