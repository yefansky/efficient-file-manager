"""G-drive isolated real working copies and UI responsiveness regression."""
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

from core import Entry
from vcs_status import scan_directory, STATUS_ICONS
from app import App


class IsolatedRepos(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT'])
        self.base = Path(self.tmp.name)
        self.env = os.environ.copy()
        self.env.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull,
                        GIT_TERMINAL_PROMPT='0', GIT_OPTIONAL_LOCKS='0',
                        GIT_AUTHOR_NAME='Test', GIT_AUTHOR_EMAIL='test@example.invalid',
                        GIT_COMMITTER_NAME='Test', GIT_COMMITTER_EMAIL='test@example.invalid')

    def tearDown(self): self.tmp.cleanup()

    def cmd(self, *args):
        return subprocess.run(list(map(str, args)), check=True, env=self.env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))

    def test_git_clean_modified_untracked_and_directory(self):
        git = shutil.which('git')
        if not git: self.skipTest('git unavailable')
        root = self.base/'git 仓库'; root.mkdir()
        self.cmd(git, 'init', '-q', root)
        (root/'正常.py').write_text('one\n', encoding='utf-8')
        (root/'改变 @ file.txt').write_text('one\n', encoding='utf-8')
        (root/'目录').mkdir(); (root/'目录'/'child.txt').write_text('one\n', encoding='utf-8')
        self.cmd(git, '-C', root, 'add', '--', '.')
        self.cmd(git, '-C', root, 'commit', '-qm', 'baseline')
        (root/'改变 @ file.txt').write_text('two\n', encoding='utf-8')
        (root/'目录'/'child.txt').write_text('two\n', encoding='utf-8')
        (root/'新文件.txt').write_text('new\n', encoding='utf-8')
        statuses = scan_directory(root)
        self.assertEqual(statuses.get('正常.py'), 'clean', statuses)
        self.assertEqual(statuses.get('改变 @ file.txt'), 'modified', statuses)
        self.assertEqual(statuses.get('新文件.txt'), 'untracked', statuses)
        self.assertEqual(statuses.get('目录'), 'modified', statuses)

    def test_svn_clean_modified_untracked_and_directory(self):
        svn, admin = shutil.which('svn'), shutil.which('svnadmin')
        if not (svn and admin): self.skipTest('svn unavailable')
        repo, root = self.base/'repo', self.base/'svn 工作副本'
        self.cmd(admin, 'create', repo)
        self.cmd(svn, 'checkout', '--non-interactive', repo.as_uri(), root)
        (root/'正常.txt').write_text('one\n', encoding='utf-8')
        (root/'改变 @ 文件.txt').write_text('one\n', encoding='utf-8')
        (root/'目录').mkdir(); (root/'目录'/'child.txt').write_text('one\n', encoding='utf-8')
        self.cmd(svn, 'add', '--force', '--', str(root)+'@')
        self.cmd(svn, 'commit', '--non-interactive', '-m', 'baseline', '--', str(root)+'@')
        (root/'改变 @ 文件.txt').write_text('two\n', encoding='utf-8')
        (root/'新文件.txt').write_text('new\n', encoding='utf-8')
        statuses = scan_directory(root)
        self.assertEqual(statuses.get('正常.txt'), 'clean', statuses)
        self.assertEqual(statuses.get('改变 @ 文件.txt'), 'modified', statuses)
        self.assertEqual(statuses.get('新文件.txt'), 'untracked', statuses)
        self.assertEqual(statuses.get('目录'), 'clean', statuses)


class SlowService:
    def list_directory(self, path):
        path = Path(path)
        return path, [Entry(f'{i:04d}.txt', path/f'{i:04d}.txt', False) for i in range(1500)]
    def close(self): pass


def pump(root, predicate, timeout=8):
    deadline = time.monotonic()+timeout
    while time.monotonic() < deadline:
        root.update()
        if predicate(): return
        time.sleep(.01)
    raise AssertionError('UI did not converge')


class StatusUI(unittest.TestCase):
    def test_close_waits_for_cancelled_status_worker(self):
        with tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT']) as tmp:
            base = Path(tmp); left = base/'left'; right = base/'right'
            left.mkdir(); right.mkdir()
            started, finished = threading.Event(), threading.Event()
            def scan(path, cancelled=lambda: False):
                started.set()
                while not cancelled(): time.sleep(.01)
                time.sleep(.1)  # model the subprocess releasing its handles
                finished.set()
                return {}
            root = tk.Tk(); root.withdraw()
            with patch('app.scan_directory', side_effect=scan):
                app = App(root, left, right, SlowService())
                pump(root, started.is_set)
                app.close()
                self.assertTrue(finished.is_set(), '关闭窗口前未等待状态子进程释放')

    def test_status_repaint_preserves_selection_and_survives_filter(self):
        tmp = tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT'])
        base = Path(tmp.name); left=base/'left'; right=base/'right'
        left.mkdir(); right.mkdir()
        started, release = threading.Event(), threading.Event()
        def scan(path, cancelled=lambda: False):
            if Path(path) == left:
                started.set(); release.wait(3)
                return {f'{i:04d}.txt':'modified' for i in range(1500)}
            return {}
        root = tk.Tk(); root.withdraw(); app = None
        try:
            with patch('app.scan_directory', side_effect=scan):
                app=App(root, left, right, SlowService())
                pump(root, lambda: started.is_set() and app.left.current_path == left)
                pane=app.left
                pane.list.selection_set(701); pane.list.activate(701)
                release.set()
                pump(root, lambda: STATUS_ICONS['modified'] in pane.list.get(1500))
                self.assertEqual(pane.list.curselection(), (701,))
                self.assertEqual(pane.selected().name, '0700.txt')
                pane.query.set('0700'); pump(root, lambda: not pane.search_pending)
                pane.toggle_filter()
                self.assertEqual(len(pane.visible_indices), 1)
                self.assertIn(STATUS_ICONS['modified'], pane.list.get(1))
                self.assertEqual(pane.selected().name, '0700.txt')
        finally:
            release.set()
            if app: app.close()
            else: root.destroy()
            tmp.cleanup()

    def test_stale_status_does_not_block_or_replace_new_directory(self):
        tmp = tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT'])
        base = Path(tmp.name); first=base/'first'; second=base/'second'; right=base/'right'
        first.mkdir(); second.mkdir(); right.mkdir()
        started, release = threading.Event(), threading.Event()
        calls = []
        def scan(path, cancelled=lambda: False):
            calls.append(Path(path))
            if Path(path) == first:
                started.set(); release.wait(3)
                return {'0000.txt':'conflict'}
            return {'0000.txt':'modified'} if Path(path) == second else {}
        root = tk.Tk(); root.withdraw()
        app = None
        try:
            with patch('app.scan_directory', side_effect=scan):
                app = App(root, first, right, SlowService())
                pump(root, started.is_set)
                ticks=[]; root.after(20, lambda: ticks.append(1))
                app.left.navigate(second)
                pump(root, lambda: bool(ticks) and app.left.current_path == second)
                pump(root, lambda: STATUS_ICONS['modified'] in app.left.list.get(1))
                release.set()
                end=time.monotonic()+.4
                while time.monotonic()<end:
                    root.update(); time.sleep(.01)
                self.assertIn(STATUS_ICONS['modified'], app.left.list.get(1))
                self.assertNotIn(STATUS_ICONS['conflict'], app.left.list.get(1))
                self.assertEqual(calls.count(first), 1)
                self.assertEqual(calls.count(second), 1)
        finally:
            release.set()
            if app: app.close()
            else: root.destroy()
            tmp.cleanup()


if __name__ == '__main__': unittest.main(verbosity=2)
