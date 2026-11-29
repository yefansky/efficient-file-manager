"""Access grants must come from local configuration, never from page text."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from interactive_html import _parent_resource_policy


class ParentResourcePolicyQA(unittest.TestCase):
    def test_exact_document_grant_and_forged_page(self):
        with tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT']) as tmp:
            base = Path(tmp); web = base / 'web'; web.mkdir()
            first = web / 'first.html'; other = web / 'other.html'
            secret = base / 'secret.txt'; permitted = base / 'data.json'
            first.write_text('<script>const p="../secret.txt"</script>', encoding='utf-8')
            other.write_text('<script>const p="../data.json"</script>', encoding='utf-8')
            secret.write_text('private'); permitted.write_text('{}')
            config = base / 'allowed.json'
            with patch.dict(os.environ, {'PBR_GUI_HTML_ACCESS_CONFIG': str(config)}):
                root, allowed = _parent_resource_policy(first)
                self.assertEqual(root, base.resolve()); self.assertEqual(allowed, set())
                config.write_text(json.dumps({'version': 1, 'documents': [
                    {'document': str(first), 'files': [str(permitted)]}]}), encoding='utf-8')
                self.assertEqual(_parent_resource_policy(first)[1], {permitted.resolve()})
                self.assertEqual(_parent_resource_policy(other)[1], set())
                config.write_text('{corrupt', encoding='utf-8')
                self.assertEqual(_parent_resource_policy(first)[1], set())

    @unittest.skipUnless(os.name == 'nt', 'Windows symlink security')
    def test_symlink_target_cannot_be_granted(self):
        with tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT']) as tmp:
            base = Path(tmp); web = base/'web'; web.mkdir()
            page = web/'index.html'; page.write_text('page')
            outside = base/'outside.txt'; outside.write_text('secret')
            link = base/'redirect.txt'
            try:
                link.symlink_to(outside)
            except OSError as exc:
                self.skipTest(f'symlink creation unavailable: {exc}')
            config = base/'allowed.json'
            config.write_text(json.dumps({'version': 1, 'documents': [
                {'document': str(page), 'files': [str(link)]}]}), encoding='utf-8')
            with patch.dict(os.environ, {'PBR_GUI_HTML_ACCESS_CONFIG': str(config)}):
                self.assertEqual(_parent_resource_policy(page)[1], set())


if __name__ == '__main__': unittest.main(verbosity=2)
