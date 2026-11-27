"""Real two-volume checks for retained metadata and manual recovery."""
import ctypes
import os
from pathlib import Path
import tempfile
import unittest

import file_operations as ops


@unittest.skipUnless(os.environ.get('CROSS_QA_SOURCE') and os.environ.get('CROSS_QA_TARGET'), 'requires isolated roots')
class RecoveryQA(unittest.TestCase):
    def setUp(self):
        self.src = Path(tempfile.mkdtemp(prefix='metadata-', dir=os.environ['CROSS_QA_SOURCE']))
        self.dst = Path(tempfile.mkdtemp(prefix='metadata-', dir=os.environ['CROSS_QA_TARGET']))

    def test_source_backup_retains_ntfs_alternate_stream(self):
        source = self.src / 'ads.txt'
        source.write_bytes(b'main')
        try:
            with open(str(source) + ':hidden', 'wb') as out:
                out.write(b'unique ADS')
        except OSError as exc:
            self.skipTest(f'NTFS alternate streams unavailable: {exc}')
        result = ops.execute_operation(ops.plan_operation('move', source, self.dst), confirmed=True)
        self.assertEqual(result.destination.read_bytes(), b'main')
        with open(str(result.backup) + ':hidden', 'rb') as data:
            self.assertEqual(data.read(), b'unique ADS')
        with open(str(result.destination) + ':hidden', 'rb') as data:
            self.assertEqual(data.read(), b'unique ADS')

    def test_source_backup_retains_windows_hidden_attribute(self):
        source = self.src / 'hidden.txt'
        source.write_bytes(b'hidden data')
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        if not kernel.SetFileAttributesW(str(source), 2):
            self.skipTest('Windows hidden attribute unavailable')
        result = ops.execute_operation(ops.plan_operation('move', source, self.dst), confirmed=True)
        self.assertTrue(result.backup.stat().st_file_attributes & 2)
        self.assertTrue(result.destination.stat().st_file_attributes & 2)
        self.assertEqual(result.backup.read_bytes(), b'hidden data')

    def test_nested_file_retains_alternate_stream_and_hidden_attribute(self):
        source = self.src / 'folder'
        source.mkdir()
        nested = source / 'nested.txt'
        nested.write_bytes(b'nested')
        with open(str(nested) + ':hidden', 'wb') as stream:
            stream.write(b'nested stream')
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        if not kernel.SetFileAttributesW(str(nested), 2):
            self.skipTest('Windows hidden attribute unavailable')
        result = ops.execute_operation(ops.plan_operation('move', source, self.dst), confirmed=True)
        for root in (result.backup, result.destination):
            entry = root / 'nested.txt'
            self.assertTrue(entry.stat().st_file_attributes & 2)
            with open(str(entry) + ':hidden', 'rb') as stream:
                self.assertEqual(stream.read(), b'nested stream')

    def test_user_can_restore_complete_directory_backup_by_rename(self):
        source = self.src / '目录'
        (source / '子目录').mkdir(parents=True)
        (source / '子目录' / '内容.txt').write_bytes(b'restore data')
        result = ops.execute_operation(ops.plan_operation('move', source, self.dst), confirmed=True)
        self.assertFalse(source.exists())
        os.rename(result.backup, source)
        self.assertEqual((source / '子目录' / '内容.txt').read_bytes(), b'restore data')
        self.assertEqual((result.destination / '子目录' / '内容.txt').read_bytes(), b'restore data')


if __name__ == '__main__':
    unittest.main()
