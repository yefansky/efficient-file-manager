"""SVN metadata watches, close/cancel safety, and path-switch responsiveness."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
import unittest

from fs_watch import DirectoryWatcher

HERE = Path(__file__).resolve().parent
TEST_ROOT = os.environ.get('PROTOTYPE_TEST_ROOT') or str(HERE)
CREATE_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def wait_until(predicate, timeout=6.0, interval=0.02):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


class NotifyLog:
    def __init__(self):
        self._lock = threading.Lock()
        self.events = []

    def __call__(self, path, names_changed):
        with self._lock:
            self.events.append((Path(path), bool(names_changed), time.monotonic()))

    def snapshot(self):
        with self._lock:
            return list(self.events)

    def for_path(self, path):
        key = os.path.normcase(os.path.normpath(str(path)))
        return [item for item in self.snapshot()
                if os.path.normcase(os.path.normpath(str(item[0]))) == key]

    def clear(self):
        with self._lock:
            self.events.clear()


class WatcherTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=TEST_ROOT)
        self.base = Path(self.tmp.name)
        self.log = NotifyLog()
        self.watcher = DirectoryWatcher(self.log)

    def tearDown(self):
        watcher = getattr(self, 'watcher', None)
        if watcher is not None:
            watcher.close()
        tmp = getattr(self, 'tmp', None)
        if tmp is not None:
            tmp.cleanup()

    def watch(self, *paths):
        self.watcher.set_paths(paths)
        for pane in paths:
            pane = Path(pane)
            probe = pane / f'.watch-ready-{time.time_ns()}'
            deadline = time.monotonic() + 6.0
            armed = False
            while time.monotonic() < deadline:
                probe.write_text(str(time.monotonic()), encoding='utf-8')
                if wait_until(lambda p=pane: bool(self.log.for_path(p)), timeout=0.25):
                    armed = True
                    break
            try:
                probe.unlink()
            except OSError:
                pass
            self.assertTrue(armed, f'watcher did not arm for {pane}: {self.log.snapshot()}')
        time.sleep(0.25)
        self.log.clear()


class DirectoryWatchApiTests(WatcherTestCase):
    def test_name_change_notifies_true_and_content_change_notifies_false(self):
        pane = self.base / 'pane'
        pane.mkdir()
        target = pane / 'note.txt'
        target.write_text('one', encoding='utf-8')
        self.watch(pane)
        self.log.clear()
        target.write_text('two', encoding='utf-8')
        self.assertTrue(wait_until(lambda: any(flag is False for _, flag, _ in self.log.for_path(pane))),
                        self.log.snapshot())
        self.log.clear()
        (pane / 'added.txt').write_text('new', encoding='utf-8')
        self.assertTrue(wait_until(lambda: any(flag is True for _, flag, _ in self.log.for_path(pane))),
                        self.log.snapshot())

    def test_set_paths_observes_change_in_new_directory_immediately(self):
        first = self.base / 'first'
        second = self.base / 'second'
        first.mkdir()
        second.mkdir()
        self.watch(first)
        self.watcher.set_paths([second])
        (second / 'now.txt').write_text('x', encoding='utf-8')
        # Immediate write after set_paths must still be observed.
        self.assertTrue(wait_until(lambda: bool(self.log.for_path(second))),
                        self.log.snapshot())

    def test_missing_directory_does_not_busy_spin_and_close_returns(self):
        missing = self.base / 'missing-pane'
        self.watcher.set_paths([missing])
        start_cpu = time.process_time()
        start_wall = time.monotonic()
        time.sleep(0.8)
        cpu = time.process_time() - start_cpu
        wall = time.monotonic() - start_wall
        self.assertLess(cpu, 0.35, f'busy loop suspected: cpu={cpu:.3f}s wall={wall:.3f}s')
        started = time.monotonic()
        self.watcher.close()
        self.watcher = None
        self.assertLess(time.monotonic() - started, 1.5)

    def test_rapid_switch_and_close_returns_quickly(self):
        dirs = []
        for index in range(6):
            path = self.base / f'switch-{index}'
            path.mkdir()
            dirs.append(path)
        started = time.monotonic()
        for path in dirs:
            self.watcher.set_paths([path])
        self.watcher.close()
        self.watcher = None
        self.assertLess(time.monotonic() - started, 2.0)


class SvnMetadataWatchTests(WatcherTestCase):
    def setUp(self):
        super().setUp()
        self.svn = shutil.which('svn')
        self.admin = shutil.which('svnadmin')
        if not (self.svn and self.admin):
            self.skipTest('svn unavailable')
        self.repo = self.base / 'repo'
        self.wc = self.base / 'wc'
        self.pane = self.wc / 'nested' / 'deep'
        self.env = os.environ.copy()
        self.cmd(self.admin, 'create', self.repo)
        self.cmd(self.svn, 'checkout', '--non-interactive', self.repo.as_uri(), self.wc)
        self.pane.mkdir(parents=True)
        self.tracked = self.pane / 'tracked.txt'
        self.tracked.write_text('one\n', encoding='utf-8')
        self.cmd(self.svn, 'add', '--force', '--', str(self.wc) + '@')
        self.cmd(self.svn, 'commit', '--non-interactive', '-m', 'baseline', '--', str(self.wc) + '@')

    def cmd(self, *args):
        subprocess.run(list(map(str, args)), check=True, env=self.env, stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, creationflags=CREATE_NO_WINDOW)

    def wait_meta(self, pane, timeout=6.0):
        return wait_until(lambda: any(flag is False for _, flag, _ in self.log.for_path(pane)), timeout)

    def test_nested_pane_sees_svn_add_commit_revert_as_metadata(self):
        self.watch(self.pane)
        extra = self.pane / 'fresh.txt'
        extra.write_text('fresh\n', encoding='utf-8')
        self.assertTrue(wait_until(lambda: bool(self.log.for_path(self.pane))), self.log.snapshot())
        time.sleep(0.25)
        self.log.clear()

        self.cmd(self.svn, 'add', '--', str(extra) + '@')
        self.assertTrue(self.wait_meta(self.pane), f'add metadata missed: {self.log.snapshot()}')
        time.sleep(0.25)
        self.log.clear()

        self.cmd(self.svn, 'commit', '--non-interactive', '-m', 'add fresh', '--', str(self.wc) + '@')
        self.assertTrue(self.wait_meta(self.pane), f'commit metadata missed: {self.log.snapshot()}')
        time.sleep(0.25)
        self.log.clear()

        self.tracked.write_text('two\n', encoding='utf-8')
        self.assertTrue(wait_until(lambda: bool(self.log.for_path(self.pane))), self.log.snapshot())
        time.sleep(0.25)
        self.log.clear()
        self.cmd(self.svn, 'revert', '--', str(self.tracked) + '@')
        self.assertTrue(self.wait_meta(self.pane), f'revert metadata missed: {self.log.snapshot()}')

    def test_svn_status_does_not_self_trigger_notify_loop(self):
        self.watch(self.pane)
        time.sleep(0.3)
        self.log.clear()
        for _ in range(8):
            self.cmd(self.svn, 'status', '--', str(self.wc) + '@')
        time.sleep(1.0)
        events = self.log.for_path(self.pane)
        self.assertLessEqual(len(events), 1, f'svn status looped: {events}')

    def test_journal_and_lock_files_do_not_notify(self):
        self.watch(self.pane)
        time.sleep(0.35)
        self.log.clear()
        journal = self.wc / '.svn' / 'wc.db-journal'
        lock = self.wc / '.svn' / 'lock'
        journal.write_bytes(b'journal-noise')
        lock.write_text('lock', encoding='utf-8')
        time.sleep(0.8)
        events = self.log.for_path(self.pane)
        self.assertEqual(events, [], f'journal/lock notified: {events}')

    def test_wc_root_pane_ignores_journal_but_sees_commit_metadata(self):
        self.watch(self.wc)
        time.sleep(0.35)
        self.log.clear()
        journal = self.wc / '.svn' / 'wc.db-journal'
        journal.write_bytes(b'root-journal-noise')
        time.sleep(0.8)
        self.assertEqual(self.log.for_path(self.wc), [], self.log.snapshot())
        self.tracked.write_text('root-two\n', encoding='utf-8')
        visible = self.wc / 'visible-root.txt'
        visible.write_text('root-visible\n', encoding='utf-8')
        self.assertTrue(wait_until(lambda: bool(self.log.for_path(self.wc))), self.log.snapshot())
        time.sleep(0.25)
        self.log.clear()
        self.cmd(self.svn, 'commit', '--non-interactive', '-m', 'root metadata', '--', str(self.wc) + '@')
        self.assertTrue(self.wait_meta(self.wc), f'root commit metadata missed: {self.log.snapshot()}')

    def test_two_panes_in_same_nested_wc_both_receive_metadata(self):
        other = self.wc / 'nested' / 'other'
        other.mkdir()
        (other / 'keep.txt').write_text('k\n', encoding='utf-8')
        self.cmd(self.svn, 'add', '--', str(other) + '@')
        self.cmd(self.svn, 'commit', '--non-interactive', '-m', 'other', '--', str(self.wc) + '@')
        self.watch(self.pane, other)
        time.sleep(0.3)
        self.log.clear()
        extra = self.pane / 'both.txt'
        extra.write_text('b\n', encoding='utf-8')
        wait_until(lambda: bool(self.log.for_path(self.pane)))
        time.sleep(0.2)
        self.log.clear()
        self.cmd(self.svn, 'add', '--', str(extra) + '@')
        self.assertTrue(self.wait_meta(self.pane), self.log.snapshot())
        self.assertTrue(self.wait_meta(other), self.log.snapshot())


if __name__ == '__main__':
    unittest.main(verbosity=2)
