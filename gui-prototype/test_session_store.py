import copy
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from session_store import SessionStore, SessionError, SessionLocked, SessionChanged


def fixture():
    return {'version': 1,
            'left': {'tabs': [{'path': r'G:\离线 目录', 'name': '常用', 'pinned': True}], 'active': 0},
            'right': {'tabs': [{'path': r'Z:\暂时不可用', 'name': None, 'pinned': False}], 'active': 0}}


class SessionStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT'])
        self.path = Path(self.tmp.name) / 'tabs.json'
        self.store = SessionStore(self.path)
        self.store.acquire()

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_roundtrip_and_offline_paths_remain(self):
        self.assertIsNone(self.store.load())
        expected = fixture(); self.store.save(expected); self.store.close()
        other = SessionStore(self.path); other.acquire()
        try:
            self.assertEqual(other.load(), expected)
            changed = copy.deepcopy(expected); changed['left']['tabs'][0]['name'] = '新名'
            other.save(changed); self.assertEqual(other.load(), changed)
        finally:
            other.close()

    def test_corrupt_cannot_be_silently_overwritten(self):
        self.path.write_bytes(b'{bad')
        before = self.path.read_bytes()
        with self.assertRaises(SessionError): self.store.load()
        with self.assertRaises(SessionError): self.store.save(fixture())
        self.assertEqual(self.path.read_bytes(), before)

    def test_replace_and_fsync_failures_preserve_original(self):
        self.assertIsNone(self.store.load()); self.store.save(fixture())
        before = self.path.read_bytes(); replacement = copy.deepcopy(fixture())
        replacement['left']['tabs'][0]['name'] = 'changed'
        for target in ('session_store.os.replace', 'session_store.os.fsync'):
            with self.subTest(target=target), patch(target, side_effect=OSError('simulated failure')):
                with self.assertRaises(SessionError): self.store.save(replacement)
                self.assertEqual(self.path.read_bytes(), before)
        self.store.save(replacement)
        self.assertEqual(self.store.load(), replacement)

    def test_external_changes_refused(self):
        self.assertIsNone(self.store.load()); self.store.save(fixture())
        self.path.write_text('external data', encoding='utf-8')
        with self.assertRaises(SessionChanged): self.store.save(fixture())
        self.assertEqual(self.path.read_text(encoding='utf-8'), 'external data')
        with self.assertRaises(SessionError): self.store.save(fixture())

    def test_invalid_state_no_write(self):
        self.assertIsNone(self.store.load())
        bad = fixture(); bad['left']['tabs'][0]['path'] = r'G:relative'
        with self.assertRaises(SessionError): self.store.save(bad)
        self.assertFalse(self.path.exists())

    def test_second_process_cannot_take_lock_then_can_recover(self):
        script = ('from session_store import SessionStore,SessionLocked; import sys; '
                  's=SessionStore(sys.argv[1]); '
                  'exec("try:\\n s.acquire()\\nexcept SessionLocked:\\n sys.exit(7)\\nelse:\\n s.close()")')
        # Use actual subprocess because same-process OS locking differs by platform.
        def attempt():
            return subprocess.run([sys.executable, '-c', script, str(self.path)], cwd=Path(__file__).parent,
                                  capture_output=True, timeout=10, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        first = attempt(); self.assertEqual(first.returncode, 7, first.stderr)
        self.store.close()
        second = attempt(); self.assertEqual(second.returncode, 0, second.stderr)


if __name__ == '__main__': unittest.main(verbosity=2)
