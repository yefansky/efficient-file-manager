"""Explicitly enabled two-volume safety checks; fixtures remain for inspection."""
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest import mock

import file_operations as ops


@unittest.skipUnless(os.getenv('CROSS_QA_SOURCE') and os.getenv('CROSS_QA_TARGET'), 'set explicit G and other-volume QA roots')
class CrossVolumeSafetyQA(unittest.TestCase):
    def setUp(self):
        self.source = Path(tempfile.mkdtemp(prefix='case-', dir=os.environ['CROSS_QA_SOURCE']))
        self.target = Path(tempfile.mkdtemp(prefix='case-', dir=os.environ['CROSS_QA_TARGET']))

    def test_file_copy_and_cross_volume_move_preserve_payload(self):
        original = self.source / '复制.txt'
        original.write_bytes(b'copy-content')
        ops.execute_operation(ops.plan_operation('copy', original, self.target), confirmed=True)
        self.assertEqual(original.read_bytes(), b'copy-content')
        self.assertEqual((self.target / original.name).read_bytes(), b'copy-content')
        moving = self.source / '移动.txt'
        moving.write_bytes(b'move-content')
        result = ops.execute_operation(ops.plan_operation('move', moving, self.target), confirmed=True)
        self.assertFalse(moving.exists())
        self.assertEqual((self.target / moving.name).read_bytes(), b'move-content')
        self.assertEqual(Path(result.backup).read_bytes(), b'move-content')

    def test_nested_directory_move_preserves_source_backup(self):
        directory = self.source / '源目录'
        (directory / '子目录').mkdir(parents=True)
        (directory / '子目录' / '内容.txt').write_bytes(b'nested')
        result = ops.execute_operation(ops.plan_operation('move', directory, self.target), confirmed=True)
        self.assertFalse(directory.exists())
        self.assertEqual((self.target / directory.name / '子目录' / '内容.txt').read_bytes(), b'nested')
        self.assertEqual((Path(result.backup) / '子目录' / '内容.txt').read_bytes(), b'nested')

    def test_target_conflict_never_overwrites_and_preserves_source(self):
        source = self.source / 'conflict.txt'
        source.write_bytes(b'original')
        plan = ops.plan_operation('move', source, self.target)
        (self.target / source.name).write_bytes(b'existing')
        with self.assertRaises(ops.OperationError):
            ops.execute_operation(plan, confirmed=True)
        self.assertEqual(source.read_bytes(), b'original')
        self.assertEqual((self.target / source.name).read_bytes(), b'existing')

    def test_cancel_and_source_change_leave_original(self):
        source = self.source / 'cancel.txt'
        source.write_bytes(b'original')
        plan = ops.plan_operation('move', source, self.target)
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(ops.OperationError):
            ops.execute_operation(plan, confirmed=True, cancel_event=cancel)
        self.assertEqual(source.read_bytes(), b'original')
        self.assertFalse(plan.destination.exists())
        source.write_bytes(b'changed')
        with self.assertRaises(ops.OperationError):
            ops.execute_operation(plan, confirmed=True)
        self.assertEqual(source.read_bytes(), b'changed')
        self.assertFalse(plan.destination.exists())

    def test_file_publish_error_retains_source(self):
        source = self.source / 'publish.txt'
        source.write_bytes(b'original')
        plan = ops.plan_operation('move', source, self.target)
        with mock.patch.object(ops.os, 'link', side_effect=OSError('injected publish failure')):
            with self.assertRaises(ops.OperationError):
                ops.execute_operation(plan, confirmed=True)
        self.assertEqual(source.read_bytes(), b'original')
        self.assertFalse(plan.destination.exists())

    def test_failed_source_backup_rename_retains_both_complete_copies(self):
        source = self.source / 'backup-rename.txt'
        source.write_bytes(b'original')
        plan = ops.plan_operation('move', source, self.target)
        real_rename = ops.os.rename
        def rename(src, dst):
            if Path(src) == source and Path(dst) != plan.destination:
                raise PermissionError('injected backup rename failure')
            return real_rename(src, dst)
        with mock.patch.object(ops.os, 'rename', side_effect=rename):
            with self.assertRaises(ops.OperationError):
                ops.execute_operation(plan, confirmed=True)
        self.assertEqual(source.read_bytes(), b'original')
        self.assertEqual(plan.destination.read_bytes(), b'original')

    def test_post_publish_checksum_failure_retains_source(self):
        source = self.source / 'checksum.txt'
        source.write_bytes(b'original')
        plan = ops.plan_operation('move', source, self.target)
        with mock.patch.object(ops, '_digest', side_effect=[b'source', b'changed']):
            with self.assertRaises(ops.OperationError):
                ops.execute_operation(plan, confirmed=True)
        self.assertEqual(source.read_bytes(), b'original')
        self.assertEqual(plan.destination.read_bytes(), b'original')

    def test_nested_link_is_preserved_and_external_data_untouched(self):
        folder = self.source / 'links'
        folder.mkdir()
        outside = self.source / 'outside.txt'
        outside.write_bytes(b'external')
        try:
            os.symlink(outside, folder / 'link.txt')
        except OSError as exc:
            self.skipTest(f'Creating symbolic links is unavailable: {exc}')
        original_link_target = os.readlink(folder / 'link.txt')
        plan = ops.plan_operation('move', folder, self.target)
        ops.execute_operation(plan, confirmed=True)
        self.assertFalse(folder.exists())
        self.assertTrue((plan.destination / 'link.txt').is_symlink())
        self.assertEqual(os.readlink(plan.destination / 'link.txt'), original_link_target)
        self.assertEqual(outside.read_bytes(), b'external')


if __name__ == '__main__':
    unittest.main()
