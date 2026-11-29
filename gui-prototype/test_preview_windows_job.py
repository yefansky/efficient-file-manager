import os
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

from preview_windows_job import start_limited


@unittest.skipUnless(os.name == 'nt', 'Windows Job Object required')
class PreviewJobTests(unittest.TestCase):
    def test_allocation_beyond_job_limit_is_not_allowed(self):
        code = ("import sys\nsys.stdin.buffer.read(1)\ntry:\n"
                " x=bytearray(256*1024*1024)\n print('allocated')\n"
                "except MemoryError:\n print('blocked')\n")
        child, job = start_limited([sys.executable, '-c', code], env=os.environ.copy(), memory_limit=96*1024*1024)
        try:
            out, _ = child.communicate(timeout=15)
            self.assertNotIn(b'allocated', out)
            self.assertTrue(b'blocked' in out or child.returncode != 0)
        finally:
            job.close()

    def test_closing_job_terminates_waiting_worker(self):
        code = "import sys,time; sys.stdin.buffer.read(1); time.sleep(60); print('completed')"
        child, job = start_limited([sys.executable, '-c', code], env=os.environ.copy())
        job.close()
        out, _ = child.communicate(timeout=10)
        self.assertNotIn(b'completed', out)

    def test_worker_cannot_start_descendants(self):
        code = ("import sys,subprocess\nsys.stdin.buffer.read(1)\ntry:\n"
                " subprocess.Popen([sys.executable,'-c','pass'])\n print('spawned')\n"
                "except OSError:\n print('blocked')\n")
        child, job = start_limited([sys.executable, '-c', code], env=os.environ.copy())
        try:
            out, _ = child.communicate(timeout=15)
            self.assertIn(b'blocked', out)
            self.assertNotIn(b'spawned', out)
        finally:
            job.close()

    def test_failure_to_create_job_never_starts_worker(self):
        with patch('preview_windows_job.ctypes.WinDLL', side_effect=OSError('blocked')), \
             patch('preview_windows_job.subprocess.Popen') as launch:
            with self.assertRaises(OSError):
                start_limited([sys.executable, '-c', 'pass'], env=os.environ.copy())
            launch.assert_not_called()

    def test_worker_exits_during_handshake_still_reaps_and_closes_job(self):
        kernel = Mock()
        kernel.CreateJobObjectW.return_value = 42
        kernel.SetInformationJobObject.return_value = 1
        kernel.AssignProcessToJobObject.return_value = 1
        kernel.CloseHandle.return_value = 1
        child = Mock()
        child._handle = 99
        child.stdin.closed = False
        child.stdin.write.side_effect = BrokenPipeError('already exited')
        child.kill.side_effect = OSError('process already exited')
        with patch('preview_windows_job.ctypes.WinDLL', return_value=kernel), \
             patch('preview_windows_job.subprocess.Popen', return_value=child):
            with self.assertRaises(BrokenPipeError):
                start_limited([sys.executable], env=os.environ.copy())
        child.kill.assert_called_once()
        child.communicate.assert_called_once_with(timeout=5)
        kernel.CloseHandle.assert_called_once_with(42)
