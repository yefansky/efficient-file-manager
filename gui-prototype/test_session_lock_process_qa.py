"""Real cross-process lock checks; every artifact stays in the test root."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from session_store import SessionLocked, SessionStore


class SessionLockProcessTests(unittest.TestCase):
    @unittest.skipUnless(os.name == 'nt', 'Windows routing')
    def test_router_rejects_ambiguous_and_unverifiable_openers(self):
        import instance_router
        path = Path(os.environ['PROTOTYPE_TEST_ROOT']) / 'isolated-tabs.json'
        for pids in (set(), {1, 2}):
            with self.subTest(pids=pids), mock.patch.object(instance_router, '_openers', return_value=pids):
                self.assertFalse(instance_router.route_existing(path))
        with mock.patch.object(instance_router, '_openers', return_value={12345}), mock.patch.dict(sys.modules, {'psutil': None}):
            self.assertFalse(instance_router.route_existing(path))
        with mock.patch.object(instance_router, '_openers', side_effect=OSError('unavailable')):
            self.assertFalse(instance_router.route_existing(path))

    def test_competing_writer_and_process_exit_release(self):
        root = os.environ['PROTOTYPE_TEST_ROOT']
        with tempfile.TemporaryDirectory(dir=root) as temp:
            path = Path(temp) / 'tabs.json'
            source = (
                'import sys\n'
                'from session_store import SessionStore\n'
                'store=SessionStore(sys.argv[1]); store.acquire(); store.load()\n'
                'print("LOCKED", flush=True)\n'
                'sys.stdin.readline()\n'
                'store.close()\n'
            )
            child = subprocess.Popen(
                [sys.executable, '-u', '-c', source, str(path)],
                cwd=Path(__file__).parent, stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
            try:
                self.assertEqual(child.stdout.readline().strip(), 'LOCKED')
                if os.name == 'nt':
                    import instance_router
                    self.assertEqual(instance_router._openers(str(path) + '.lock'), {child.pid})
                    # A foreign process holding the file must never be activated.
                    self.assertFalse(instance_router.route_existing(path))
                other = SessionStore(path)
                with self.assertRaises(SessionLocked):
                    other.acquire()
                self.assertFalse(path.exists(), 'lock acquisition must not write tabs')
                child.stdin.write('\n'); child.stdin.flush()
                _, errors = child.communicate(timeout=10)
                self.assertEqual(child.returncode, 0, errors)
                other.acquire()
                try:
                    self.assertIsNone(other.load())
                finally:
                    other.close()
            finally:
                if child.poll() is None:
                    child.kill(); child.communicate(timeout=10)

    def test_abrupt_owner_exit_releases_kernel_lock(self):
        root = os.environ['PROTOTYPE_TEST_ROOT']
        with tempfile.TemporaryDirectory(dir=root) as temp:
            path = Path(temp) / 'tabs.json'
            source = (
                'import sys,time\n'
                'from session_store import SessionStore\n'
                'store=SessionStore(sys.argv[1]); store.acquire(); store.load()\n'
                'print("LOCKED", flush=True); time.sleep(60)\n'
            )
            child = subprocess.Popen(
                [sys.executable, '-u', '-c', source, str(path)],
                cwd=Path(__file__).parent, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
            try:
                self.assertEqual(child.stdout.readline().strip(), 'LOCKED')
                child.kill(); child.communicate(timeout=10)
                store = SessionStore(path)
                store.acquire()
                try:
                    self.assertIsNone(store.load())
                finally:
                    store.close()
                self.assertTrue(Path(str(path) + '.lock').exists())
            finally:
                if child.poll() is None:
                    child.kill(); child.communicate(timeout=10)


if __name__ == '__main__':
    unittest.main(verbosity=2)
