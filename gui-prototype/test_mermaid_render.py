"""Offline Mermaid tests; never drives a visible browser or user input."""
import io
import os
from concurrent.futures import ThreadPoolExecutor
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
from PIL import Image
from mermaid_render import (MermaidCancelled, MermaidError, locate_mermaid_js,
                            render_mermaid, _is_trusted_mermaid_js)

ROOT = Path(os.environ['PROTOTYPE_TEST_ROOT']).resolve()

class MermaidTests(unittest.TestCase):
    def test_locate_installed_preview_enhanced_bundle(self):
        path = locate_mermaid_js()
        self.assertTrue(path.is_file())
        self.assertEqual(path.name, 'mermaid.min.js')
        self.assertTrue(_is_trusted_mermaid_js(path))
        self.assertGreater(path.stat().st_size, 100_000)

    def test_locate_prefers_newest_trusted_bundle_and_rejects_outsiders(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as folder:
            base = Path(folder)
            older = base / 'vscode' / 'shd101wyy.markdown-preview-enhanced-0.8.40' / 'crossnote' / 'dependencies' / 'mermaid'
            newer = base / 'cursor' / 'shd101wyy.markdown-preview-enhanced-0.8.44-universal' / 'crossnote' / 'dependencies' / 'mermaid'
            outsider = base / 'other' / 'mermaid.min.js'
            for directory in (older, newer, outsider.parent):
                directory.mkdir(parents=True)
            for directory in (older, newer):
                (directory / 'mermaid.min.js').write_bytes(b'mermaid' + b'x' * 100_000)
            outsider.write_bytes(b'mermaid-outsider')
            os.utime(older / 'mermaid.min.js', (1_700_000_000, 1_700_000_000))
            os.utime(newer / 'mermaid.min.js', (1_800_000_000, 1_800_000_000))
            chosen = locate_mermaid_js([base / 'vscode', base / 'cursor'])
            self.assertEqual(chosen, newer / 'mermaid.min.js')
            self.assertFalse(_is_trusted_mermaid_js(outsider, [base / 'vscode', base / 'cursor']))
            with self.assertRaises(MermaidError):
                locate_mermaid_js([base / 'missing'])

    def test_real_flowchart_and_sequence(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as folder:
            for src in ('flowchart LR\n A[开始] --> B[完成]',
                        'sequenceDiagram\n participant A as 叶帆\n participant B as kk\n A->>B: 你好'):
                with self.subTest(src=src):
                    data = render_mermaid(src, temp_root=folder)
                    image = Image.open(io.BytesIO(data))
                    self.assertEqual(image.format, 'PNG')
                    self.assertGreater(image.width, 20); self.assertGreater(image.height, 20)
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_unsafe_directives_rejected_without_process(self):
        bad = ["%%{init: {'securityLevel':'loose'}}%%\nflowchart LR\n A-->B",
               '---\nconfig:\n securityLevel: loose\n---\nflowchart LR\n A-->B',
               'flowchart LR\n A-->B\n click A call evil()',
               'flowchart LR\n A["<img src=https://example.com/x>"]',
               'flowchart LR\n A["javascript:alert(1)"]']
        with patch('mermaid_render.subprocess.Popen') as launch:
            for item in bad:
                with self.subTest(item=item), self.assertRaises(MermaidError):
                    render_mermaid(item, temp_root=ROOT)
            launch.assert_not_called()

    def test_invalid_and_limits(self):
        with self.assertRaises(MermaidError): render_mermaid('', temp_root=ROOT)
        with self.assertRaises(MermaidError): render_mermaid('x' * 20001, temp_root=ROOT)
        with self.assertRaises(MermaidError): render_mermaid('flowchart LR\n@@@@', temp_root=ROOT)

    @unittest.skipUnless(os.name == 'nt', 'Windows process-tree cleanup')
    def test_timeout_kills_only_launched_tree(self):
        class Child:
            pid = 234567
            killed = False
            def poll(self): return 0 if self.killed else None
            def kill(self): self.killed = True
            def communicate(self, *args, **kwargs):
                if self.killed: return b'', b''
                time.sleep(.02)
                raise subprocess.TimeoutExpired('worker', .01)
        child = Child()
        with patch('mermaid_render.subprocess.Popen', return_value=child), patch('mermaid_render.subprocess.run') as kill:
            with self.assertRaisesRegex(MermaidError, '超时'):
                render_mermaid('flowchart LR\nA-->B', temp_root=ROOT, timeout=.01)
            self.assertEqual(kill.call_args.args[0], ['taskkill','/PID','234567','/T','/F'])
            self.assertTrue(child.killed)

    def test_cancel_before_start_never_launches(self):
        with patch('mermaid_render.subprocess.Popen') as launch:
            with self.assertRaises(MermaidCancelled):
                render_mermaid('flowchart LR\nA-->B', temp_root=ROOT, cancelled=lambda: True)
            launch.assert_not_called()

    @unittest.skipUnless(os.name == 'nt', 'Windows real process cancellation')
    def test_cancel_running_process_cleans_temp(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as folder:
            cancel = threading.Event()
            timer = threading.Timer(.4, cancel.set); timer.start()
            started = time.monotonic()
            try:
                with self.assertRaises(MermaidCancelled):
                    render_mermaid('flowchart LR\nA-->B', temp_root=folder, cancelled=cancel.is_set)
            finally:
                timer.cancel()
            self.assertLess(time.monotonic() - started, 8)
            self.assertEqual(list(Path(folder).iterdir()), [])

    @unittest.skipUnless(os.name == 'nt', 'Windows process-tree isolation')
    def test_cancel_one_render_does_not_stop_another(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as folder:
            cancel = threading.Event()
            with ThreadPoolExecutor(max_workers=2) as pool:
                abandoned = pool.submit(render_mermaid, 'flowchart LR\nA-->B', temp_root=folder, cancelled=cancel.is_set)
                wanted = pool.submit(render_mermaid, 'sequenceDiagram\nA->>B: ok', temp_root=folder)
                time.sleep(.5); cancel.set()
                with self.assertRaises(MermaidCancelled): abandoned.result(timeout=15)
                self.assertTrue(wanted.result(timeout=30).startswith(b'\x89PNG'))
            self.assertEqual(list(Path(folder).iterdir()), [])

if __name__ == '__main__': unittest.main(verbosity=2)
