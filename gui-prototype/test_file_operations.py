import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from file_operations import (plan_operation, execute_operation, ConflictError,
                             OperationCancelled, OperationError, PublishedCleanupError)


class OperationsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT'])
        self.base = Path(self.tmp.name)
        self.left = self.base / '左 目录'; self.right = self.base / '右 目录'
        self.left.mkdir(); self.right.mkdir()
        self.source = self.left / '中文 空格.txt'; self.source.write_bytes(b'original bytes')
    def tearDown(self):
        self.tmp.cleanup()
    def test_copy_confirm_and_source_kept(self):
        plan = plan_operation('copy', self.source, self.right)
        with self.assertRaises(OperationError): execute_operation(plan)
        self.assertFalse(plan.destination.exists())
        self.assertEqual(execute_operation(plan, confirmed=True), plan.destination)
        self.assertEqual(self.source.read_bytes(), b'original bytes')
        self.assertEqual(plan.destination.read_bytes(), b'original bytes')
        self.assertEqual(len(list(self.right.iterdir())), 1)
    def test_conflict_and_confirmation_race_never_overwrite(self):
        plan = plan_operation('copy', self.source, self.right)
        plan.destination.write_bytes(b'keep')
        with self.assertRaises(ConflictError): execute_operation(plan, confirmed=True)
        self.assertEqual(plan.destination.read_bytes(), b'keep')
        with self.assertRaises(ConflictError): plan_operation('copy', self.source, self.right)
    def test_conflict_created_at_publication_is_preserved(self):
        plan = plan_operation('copy', self.source, self.right)
        real_link = os.link
        def race(src, dst):
            Path(dst).write_bytes(b'other process')
            return real_link(src, dst)
        with patch('file_operations.os.link', side_effect=race):
            with self.assertRaises(ConflictError): execute_operation(plan, confirmed=True)
        self.assertEqual(plan.destination.read_bytes(), b'other process')
        self.assertEqual([x.name for x in self.right.iterdir()], [plan.destination.name])
    def test_published_target_and_cleanup_failure_report_truth(self):
        plan = plan_operation('copy', self.source, self.right)
        with patch('file_operations.os.unlink', side_effect=PermissionError('cleanup denied')):
            with self.assertRaises(PublishedCleanupError) as captured:
                execute_operation(plan, confirmed=True)
        self.assertIn('目标已复制完成', str(captured.exception))
        self.assertIn('请勿盲目重试', str(captured.exception))
        self.assertEqual(plan.destination.read_bytes(), b'original bytes')
        self.assertTrue(self.source.exists())
    def test_unsupported_hardlink_reports_error_without_target(self):
        plan = plan_operation('copy', self.source, self.right)
        with patch('file_operations.os.link', side_effect=OSError('not supported')):
            with self.assertRaisesRegex(OperationError, '硬链接'): execute_operation(plan, confirmed=True)
        self.assertEqual(list(self.right.iterdir()), [])
        self.assertEqual(self.source.read_bytes(), b'original bytes')
    def test_source_change_and_missing_refuse(self):
        plan = plan_operation('copy', self.source, self.right)
        self.source.write_bytes(b'changed after user confirmation')
        with self.assertRaises(OperationError): execute_operation(plan, confirmed=True)
        self.assertFalse(plan.destination.exists())
        with self.assertRaises(OperationError): plan_operation('copy', self.left/'missing', self.right)
    def test_cancel_cleans_private_staging(self):
        plan = plan_operation('copy', self.source, self.right)
        class Cancel:
            calls = 0
            def is_set(self):
                self.calls += 1
                return self.calls >= 2
        with self.assertRaises(OperationCancelled): execute_operation(plan, confirmed=True, cancel_event=Cancel())
        self.assertEqual(list(self.right.iterdir()), [])
        self.assertEqual(self.source.read_bytes(), b'original bytes')
    def test_invalid_directories_and_same_target(self):
        with self.assertRaises(OperationError): plan_operation('copy', self.left, self.right)
        with self.assertRaises(OperationError): plan_operation('copy', self.source, self.left)
    @unittest.skipUnless(os.name == 'nt', 'Windows-specific non-overwriting move')
    def test_move_and_collision(self):
        plan = plan_operation('move', self.source, self.right)
        execute_operation(plan, confirmed=True)
        self.assertFalse(self.source.exists()); self.assertEqual(plan.destination.read_bytes(), b'original bytes')
        next_plan = plan_operation('move', plan.destination, self.left)
        next_plan.destination.write_bytes(b'do not overwrite')
        with self.assertRaises(ConflictError): execute_operation(next_plan, confirmed=True)
        self.assertEqual(plan.destination.read_bytes(), b'original bytes')
        self.assertEqual(next_plan.destination.read_bytes(), b'do not overwrite')


if __name__ == '__main__': unittest.main(verbosity=2)
