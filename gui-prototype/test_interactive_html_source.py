"""Current DOM source is asynchronous, bounded and cancelled on shutdown."""
import os
from pathlib import Path
import tempfile
import time
import tkinter as tk
import unittest
from unittest.mock import patch

from interactive_html import InteractiveHtmlHost


def pump(root, predicate, timeout=20):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        root.update()
        if predicate(): return
        time.sleep(.01)
    raise AssertionError('browser response timeout')


class CurrentSourceTests(unittest.TestCase):
    def test_current_dom_not_original_and_close_cancels_pending(self):
        with tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT']) as temp:
            path = Path(temp) / '中文 page.html'
            path.write_text('<html><body><p id="value">before</p></body></html>', encoding='utf-8')
            root = tk.Tk(); root.withdraw()
            frame = tk.Frame(root, width=500, height=300); frame.pack(); root.update()
            ready, errors = [], []
            host = InteractiveHtmlHost(frame, path, on_ready=lambda: ready.append(True),
                                       on_error=errors.append, testing=True)
            try:
                host.show(); pump(root, lambda: ready or errors)
                self.assertFalse(errors, errors)
                changed = []
                host.evaluate_for_test("document.querySelector('#value').textContent='after';true", changed.append)
                pump(root, lambda: changed)
                result = []
                host.request_source(result.append)
                pump(root, lambda: result)
                self.assertIn('after', result[0]['html'])
                self.assertNotIn('before', result[0]['html'])
                self.assertFalse(result[0]['truncated'])
                pending = []
                # Simulate a renderer that never replies and verify close frees
                # the callback rather than leaving the source view waiting.
                original_send = host._send
                with patch.object(host, '_send', side_effect=lambda obj: None if obj['op']=='source' else original_send(obj)):
                    host.request_source(pending.append)
                    host.close()
                self.assertIn('关闭', pending[0]['error'])
            finally:
                host.close(); root.destroy()
                if host.process: host.process.wait(timeout=8)

    def test_timeout_is_reported(self):
        root = tk.Tk(); root.withdraw(); frame = tk.Frame(root); frame.pack()
        host = InteractiveHtmlHost(frame, Path('ignored.html'))
        class Running:
            def poll(self): return None
        host.process = Running()
        result = []
        try:
            with patch.object(host, '_send'):
                host.request_source(result.append, timeout_ms=10)
                pump(root, lambda: result, timeout=2)
            self.assertIn('超时', result[0]['error'])
        finally:
            host.process = None; host.close(); root.destroy()


if __name__ == '__main__': unittest.main(verbosity=2)
