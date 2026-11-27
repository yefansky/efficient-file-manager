"""Independent directory move checks on task-local temporary data."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from file_operations import ConflictError, OperationError, execute_operation, plan_operation


@unittest.skipUnless(os.name == 'nt', 'Windows directory rename')
class DirectoryMoveSafetyQA(unittest.TestCase):
    def test_refuse_conflict_and_failed_cross_volume_publish_preserves_source(self):
        with tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT']) as temp:
            root = Path(temp); source = root / 'source'; target = root / 'target'
            source.mkdir(); target.mkdir(); (source / 'payload').write_bytes(b'data')
            plan = plan_operation('move', source, target)
            plan.destination.mkdir(); (plan.destination / 'existing').write_bytes(b'keep')
            with self.assertRaises(ConflictError): execute_operation(plan, confirmed=True)
            self.assertEqual((source / 'payload').read_bytes(), b'data')
            self.assertEqual((plan.destination / 'existing').read_bytes(), b'keep')
            other = root / 'other'; other.mkdir(); plan = plan_operation('move', source, other)
            # Both initial cross-volume rename and staging publication fail.
            # A failed fallback must never remove the original tree.
            with patch('file_operations.os.rename', side_effect=OSError(18, 'injected rename failure')):
                with self.assertRaises(OperationError): execute_operation(plan, confirmed=True)
            self.assertTrue((source / 'payload').is_file())
            self.assertFalse(plan.destination.exists())

    def test_nested_directory_link_is_preserved_without_traversal(self):
        with tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT']) as temp:
            root = Path(temp); source = root / 'source'; target = root / 'target'; outside = root / 'outside'
            source.mkdir(); target.mkdir(); outside.mkdir(); (outside / 'payload').write_bytes(b'data')
            link = source / 'relative-link'
            try:
                os.symlink('../outside', link, target_is_directory=True)
            except OSError as exc:
                self.skipTest(f'Windows symbolic link privilege unavailable: {exc}')
            with self.assertRaises(OperationError): plan_operation('move', link, target)
            destination = execute_operation(plan_operation('move', source, target), confirmed=True)
            self.assertTrue((destination / 'relative-link').is_symlink())
            self.assertEqual(os.readlink(destination / 'relative-link'), '../outside')
            self.assertEqual((outside / 'payload').read_bytes(), b'data')


if __name__ == '__main__': unittest.main(verbosity=2)
