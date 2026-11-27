import os
import errno
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import file_operations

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
    @unittest.skipUnless(os.name == 'nt', 'Windows no-replace rename fallback')
    def test_filesystem_without_hardlinks_uses_no_replace_rename(self):
        plan = plan_operation('copy', self.source, self.right)
        with patch('file_operations.os.link', side_effect=OSError(errno.ENOTSUP, 'unsupported')):
            execute_operation(plan, confirmed=True)
        self.assertEqual(plan.destination.read_bytes(), b'original bytes')
        self.assertEqual(self.source.read_bytes(), b'original bytes')
        self.assertEqual(len(list(self.right.iterdir())), 1)
    @unittest.skipUnless(os.name == 'nt', 'Windows no-replace rename fallback')
    def test_filesystem_without_hardlinks_race_does_not_overwrite(self):
        plan = plan_operation('copy', self.source, self.right)
        real_rename = os.rename
        def race(src, dst):
            Path(dst).write_bytes(b'other process')
            return real_rename(src, dst)
        with patch('file_operations.os.link', side_effect=OSError(errno.ENOTSUP, 'unsupported')), patch('file_operations.os.rename', side_effect=race):
            with self.assertRaises(ConflictError):
                execute_operation(plan, confirmed=True)
        self.assertEqual(plan.destination.read_bytes(), b'other process')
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
        with self.assertRaises(OperationError): plan_operation('move', self.left, self.left)
        with self.assertRaises(OperationError): plan_operation('copy', self.source, self.left)

    @unittest.skipUnless(os.name == 'nt', 'Windows no-replace rename')
    def test_directory_move_atomic_and_nested_content(self):
        (self.left/'nested').mkdir(); (self.left/'nested'/'inner.txt').write_bytes(b'inner')
        plan = plan_operation('move', self.left, self.right)
        with self.assertRaises(OperationError): execute_operation(plan)
        self.assertTrue(self.left.exists()); self.assertFalse(plan.destination.exists())
        execute_operation(plan, confirmed=True)
        self.assertFalse(self.left.exists())
        self.assertEqual((plan.destination/'nested'/'inner.txt').read_bytes(), b'inner')

    @unittest.skipUnless(os.name == 'nt', 'Windows no-replace rename')
    def test_directory_move_race_and_cross_volume_leave_source(self):
        plan = plan_operation('move', self.left, self.right)
        def race(src, dst):
            Path(dst).mkdir()
            (Path(dst)/'untouched.txt').write_bytes(b'keep')
            raise FileExistsError('target created by another process')
        with patch('file_operations.os.rename', side_effect=race):
            with self.assertRaises(ConflictError): execute_operation(plan, confirmed=True)
        self.assertEqual((plan.destination/'untouched.txt').read_bytes(), b'keep')
        self.assertEqual(self.source.read_bytes(), b'original bytes')

        other = self.base/'other'; other.mkdir()
        plan = plan_operation('move', self.left, other)
        real_rename = os.rename
        def cross_once(src, dst):
            if Path(src) == plan.source and Path(dst) == plan.destination:
                raise OSError(18, 'cross volume')
            return real_rename(src, dst)
        with patch('file_operations.os.rename', side_effect=cross_once):
            result = execute_operation(plan, confirmed=True)
        self.assertEqual((result.backup / self.source.name).read_bytes(), b'original bytes')
        self.assertEqual((plan.destination / self.source.name).read_bytes(), b'original bytes')
        self.assertFalse(plan.source.exists())

    @unittest.skipUnless(os.name == 'nt', 'Windows no-replace directory rename')
    def test_directory_copy_nested_empty_and_source_untouched(self):
        (self.left/'nested').mkdir(); (self.left/'nested'/'inner.txt').write_bytes(b'inner')
        (self.left/'empty').mkdir()
        plan = plan_operation('copy', self.left, self.right)
        execute_operation(plan, confirmed=True)
        self.assertEqual((plan.destination/'nested'/'inner.txt').read_bytes(), b'inner')
        self.assertTrue((plan.destination/'empty').is_dir())
        self.assertEqual(self.source.read_bytes(), b'original bytes')

    def test_directory_recursion_and_conflicts_refused(self):
        child = self.left/'child'; child.mkdir()
        with self.assertRaisesRegex(OperationError, '自身或其子目录'):
            plan_operation('copy', self.left, child)
        (self.right/self.left.name).mkdir()
        with self.assertRaises(ConflictError): plan_operation('copy', self.left, self.right)

    def test_directory_link_is_copied_without_following(self):
        try:
            os.symlink(self.right, self.left/'link', target_is_directory=True)
        except OSError as exc:
            self.skipTest(f'无法创建隔离符号链接：{exc}')
        plan = plan_operation('copy', self.left, self.right)
        execute_operation(plan, confirmed=True)
        self.assertTrue((plan.destination / 'link').is_symlink())
        self.assertEqual(os.readlink(plan.destination / 'link'), os.readlink(self.left / 'link'))

    @unittest.skipUnless(os.name == 'nt', 'Windows no-replace directory rename')
    def test_directory_publish_conflict_preserves_existing_and_staging(self):
        plan = plan_operation('copy', self.left, self.right)
        rename = os.rename
        def race(src, dst):
            Path(dst).mkdir(); (Path(dst)/'keep.txt').write_bytes(b'keep')
            return rename(src, dst)
        with patch('file_operations.os.rename', side_effect=race):
            with self.assertRaisesRegex(OperationError, '暂存目录保留'):
                execute_operation(plan, confirmed=True)
        self.assertEqual((plan.destination/'keep.txt').read_bytes(), b'keep')
        self.assertEqual(self.source.read_bytes(), b'original bytes')
        self.assertEqual(len(list(self.right.glob('.private-file-manager-dir-*'))), 1)

    @unittest.skipUnless(os.name == 'nt', 'Windows no-replace directory rename')
    def test_directory_midcopy_cancel_keeps_source_and_staging(self):
        plan=plan_operation('copy',self.left,self.right)
        class Cancel:
            calls=0
            def is_set(self):
                self.calls+=1
                return self.calls>=6
        with self.assertRaises(OperationError): execute_operation(plan,confirmed=True,cancel_event=Cancel())
        self.assertFalse(plan.destination.exists())
        self.assertEqual(self.source.read_bytes(), b'original bytes')
        self.assertEqual(len(list(self.right.glob('.private-file-manager-dir-*'))), 1)

    @unittest.skipUnless(os.name == 'nt', 'Windows no-replace directory rename')
    def test_directory_change_during_copy_prevents_publish(self):
        plan = plan_operation('copy', self.left, self.right)
        original = file_operations._manifest
        calls = []
        def change_before_second_scan(root, event):
            calls.append(1)
            if len(calls) == 2:
                (self.left/'new.txt').write_bytes(b'new')
            return original(root, event)
        with patch('file_operations._manifest', side_effect=change_before_second_scan):
            with self.assertRaisesRegex(OperationError, '源目录内容发生变化'):
                execute_operation(plan, confirmed=True)
        self.assertFalse(plan.destination.exists())
        self.assertEqual(self.source.read_bytes(), b'original bytes')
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
