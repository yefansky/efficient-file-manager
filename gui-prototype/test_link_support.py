import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from link_support import UnsupportedLinkError, copy_link, inspect_link, verify_link
from file_operations import execute_operation, plan_operation


@unittest.skipUnless(os.name == 'nt', 'Windows link semantics')
class LinkSupportTest(unittest.TestCase):
    def test_links_preserve_literal_targets_and_never_copy_external_content(self):
        root = Path(os.environ['PROTOTYPE_TEST_ROOT'])
        root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=root) as temp:
            base = Path(temp)
            outside = base / 'outside'
            outside.mkdir()
            (outside / 'protected.txt').write_text('untouched', encoding='utf-8')
            for directory, target in ((False, '../missing.txt'), (True, '../outside')):
                source = base / ('source-dir' if directory else 'source-file')
                dest = base / ('dest-dir' if directory else 'dest-file')
                try:
                    os.symlink(target, source, target_is_directory=directory)
                except OSError as exc:
                    self.skipTest(f'symlink creation unavailable: {exc}')
                info = inspect_link(source)
                self.assertEqual(info.target, target)
                self.assertEqual(info.is_directory, directory)
                copy_link(source, dest, info)
                self.assertTrue(verify_link(dest, info))
                self.assertEqual(os.readlink(dest), target)
            self.assertEqual((outside / 'protected.txt').read_text(encoding='utf-8'), 'untouched')

            absolute = base / 'absolute'
            os.symlink(str(outside / 'protected.txt'), absolute)
            absolute_info = inspect_link(absolute)
            copy_link(absolute, base / 'absolute-copy', absolute_info)
            # Windows may expose an absolute target with an extended-path prefix.
            self.assertEqual(os.readlink(base / 'absolute-copy'), absolute_info.target)

    def test_junction_is_rejected_without_following_target(self):
        root = Path(os.environ['PROTOTYPE_TEST_ROOT'])
        root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=root) as temp:
            base = Path(temp)
            target = base / 'target'
            target.mkdir()
            (target / 'protected.txt').write_text('safe', encoding='utf-8')
            junction = base / 'junction'
            result = subprocess.run(['cmd', '/c', 'mklink', '/J', str(junction), str(target)],
                                    capture_output=True, check=False)
            if result.returncode:
                self.skipTest('junction creation unavailable')
            with self.assertRaises(UnsupportedLinkError):
                inspect_link(junction)
            self.assertEqual((target / 'protected.txt').read_text(encoding='utf-8'), 'safe')

    def test_mismatch_rejected_before_destination_creation(self):
        root = Path(os.environ['PROTOTYPE_TEST_ROOT'])
        root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=root) as temp:
            base = Path(temp)
            source, dest = base / 'source', base / 'destination'
            try:
                os.symlink('first', source)
            except OSError as exc:
                self.skipTest(f'symlink creation unavailable: {exc}')
            info = inspect_link(source)
            source.unlink()
            os.symlink('second', source)
            with self.assertRaises(UnsupportedLinkError):
                copy_link(source, dest, info)
            self.assertFalse(os.path.lexists(dest))

    def test_regular_file_is_not_a_supported_link(self):
        root = Path(os.environ['PROTOTYPE_TEST_ROOT'])
        root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=root) as temp:
            file = Path(temp) / 'regular'
            file.write_text('data', encoding='utf-8')
            with self.assertRaises(UnsupportedLinkError):
                inspect_link(file)

    def test_cross_volume_directory_move_preserves_links_and_external_data(self):
        target_root = os.environ.get('LINK_TEST_DEST_ROOT')
        if not target_root:
            self.skipTest('LINK_TEST_DEST_ROOT must name an isolated second volume')
        root = Path(os.environ['PROTOTYPE_TEST_ROOT'])
        root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=root) as src_temp, tempfile.TemporaryDirectory(dir=target_root) as dst_temp:
            src, dest = Path(src_temp), Path(dst_temp)
            external = src / 'outside'
            external.mkdir()
            (external / 'protected').write_text('untouched', encoding='utf-8')
            folder = src / 'folder'
            folder.mkdir()
            try:
                os.symlink('../outside', folder / 'external-dir', target_is_directory=True)
                os.symlink('missing.txt', folder / 'dangling-file')
            except OSError as exc:
                self.skipTest(f'symlink creation unavailable: {exc}')
            execute_operation(plan_operation('move', folder, dest), confirmed=True)
            self.assertFalse(folder.exists())
            self.assertEqual(os.readlink(dest / 'folder' / 'external-dir'), '../outside')
            self.assertEqual(os.readlink(dest / 'folder' / 'dangling-file'), 'missing.txt')
            self.assertEqual((external / 'protected').read_text(encoding='utf-8'), 'untouched')


if __name__ == '__main__':
    unittest.main()
