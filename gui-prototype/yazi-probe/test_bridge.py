"""Read-only bridge integration test; fixtures live under PROBE_TEST_ROOT."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

EXE = os.environ['PROBE_EXE']
ROOT = os.environ['PROBE_TEST_ROOT']

class BridgeTests(unittest.TestCase):
    def test_multiple_requests_and_recovery(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            path = Path(tmp) / '中文 空格'; path.mkdir()
            (path / '目录').mkdir()
            (path / '文件.txt').write_text('content', encoding='utf-8')
            requests = [
                {'id': 1, 'op': 'list', 'path': str(path)},
                {'id': 2, 'op': 'list', 'path': str(path / '不存在')},
                {'id': 3, 'op': 'list', 'path': str(path / '目录')},
                {'id': 4, 'op': 'write', 'path': str(path)},
                {'id': 5, 'op': 'list', 'path': 'relative'},
            ]
            wire = '\n'.join(json.dumps(x, ensure_ascii=False) for x in requests) + '\ninvalid-json\n'
            run = subprocess.run([EXE], input=wire.encode('utf-8'), capture_output=True, timeout=20)
            self.assertEqual(run.returncode, 0, run.stderr)
            responses = [json.loads(line) for line in run.stdout.decode('utf-8').splitlines()]
            self.assertEqual(len(responses), 6)
            self.assertEqual([r['id'] for r in responses], [1, 2, 3, 4, 5, None])
            self.assertTrue(responses[0]['ok'])
            self.assertEqual({e['name']: e['is_dir'] for e in responses[0]['entries']}, {'目录': True, '文件.txt': False})
            self.assertFalse(responses[1]['ok'])
            self.assertEqual(responses[2]['entries'], [])
            self.assertTrue(all(not r['ok'] for r in responses[3:]))
            self.assertEqual((path / '文件.txt').read_text(encoding='utf-8'), 'content')

if __name__ == '__main__':
    unittest.main(verbosity=2)
