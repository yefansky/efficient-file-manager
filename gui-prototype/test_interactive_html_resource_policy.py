import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from interactive_html import _open_verified_resource, _parent_resource_policy


class ParentResourcePolicyTests(unittest.TestCase):
    @unittest.skipUnless(os.name == 'nt', 'Windows handle verification')
    def test_opened_symlink_target_is_not_the_claimed_path(self):
        with tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT']) as tmp:
            root = Path(tmp); original = root / 'original.txt'; original.write_text('secret')
            link = root / 'claim.txt'
            try: link.symlink_to(original)
            except OSError as exc: self.skipTest(f'symlink creation not available: {exc}')
            with self.assertRaises(ValueError):
                _open_verified_resource(link)

    def test_page_cannot_self_authorize_and_explicit_grant_is_file_and_page_specific(self):
        with tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT']) as tmp:
            root = Path(tmp); page_dir = root / 'visualization'; page_dir.mkdir()
            data_dir = root / 'data'; data_dir.mkdir()
            document = page_dir / 'index.html'; other = page_dir / 'other.html'
            document.write_text("<script>fetch('../data/private.txt')</script>", encoding='utf-8')
            other.write_text(document.read_text(encoding='utf-8'), encoding='utf-8')
            authorized = data_dir / 'public.json'; authorized.write_text('{}', encoding='utf-8')
            private = data_dir / 'private.txt'; private.write_text('secret', encoding='utf-8')
            config = root / 'access.json'
            with patch.dict(os.environ, {'PBR_GUI_HTML_ACCESS_CONFIG': str(config)}):
                self.assertEqual(_parent_resource_policy(document)[1], set())
                config.write_text(json.dumps({'version': 1, 'documents': [
                    {'document': str(document), 'files': [str(authorized)]}]}), encoding='utf-8')
                self.assertEqual(_parent_resource_policy(document)[1], {authorized.resolve()})
                self.assertEqual(_parent_resource_policy(other)[1], set())
                self.assertNotIn(private.resolve(), _parent_resource_policy(document)[1])

    def test_bad_config_and_outside_parent_fail_closed(self):
        with tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT']) as tmp:
            root = Path(tmp); site = root / 'site'; site.mkdir()
            page_dir = site / 'view'; page_dir.mkdir()
            document = page_dir / 'index.html'; document.write_text('', encoding='utf-8')
            outside = root / 'outside.txt'; outside.write_text('secret', encoding='utf-8')
            config = root / 'access.json'
            with patch.dict(os.environ, {'PBR_GUI_HTML_ACCESS_CONFIG': str(config)}):
                config.write_text('{broken', encoding='utf-8')
                self.assertEqual(_parent_resource_policy(document)[1], set())
                config.write_text(json.dumps({'version': 1, 'documents': [
                    {'document': str(document), 'files': [str(outside)]}]}), encoding='utf-8')
                self.assertEqual(_parent_resource_policy(document)[1], set())
