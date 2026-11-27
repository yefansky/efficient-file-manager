"""Complex Markdown reading keeps the entire source and stays responsive."""
import os
import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path

from app import App
from core import list_directory


class Service:
    def list_directory(self, path):
        return list_directory(path)

    def close(self):
        pass


def pump(root, predicate, timeout=6):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        root.update()
        if predicate():
            return
        time.sleep(.01)
    raise AssertionError('reading did not complete')


class ReadingFallbackTests(unittest.TestCase):
    def test_complex_and_long_documents_preserve_all_source(self):
        with tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT']) as temp:
            base = Path(temp)
            left, right = base / 'left', base / 'right'
            left.mkdir(); right.mkdir()
            sources = {
                'dense.md': '# Dense\n\n' + '**bold** plain ' * 3000 + '\nTHE_END_DENSE',
                'long.md': '# Long\n\n' + 'plain line\n' * 7000 + 'THE_END_LONG',
            }
            for name, source in sources.items():
                (left / name).write_bytes(source.encode('utf-8'))
            root = tk.Tk(); root.withdraw()
            app = App(root, left, right, Service())
            try:
                pump(root, lambda: app.left.current_path == left and app.right.current_path == right)
                for name, source in sources.items():
                    with self.subTest(name=name):
                        path = left / name
                        app.open_file(path)
                        frame = app.tabs[str(path)]
                        widget = next(child for child in frame.winfo_children() if isinstance(child, tk.Text))
                        ticks = []
                        root.after(20, lambda: ticks.append(time.monotonic()))
                        pump(root, lambda: source[-12:] in widget.get('1.0', 'end'))
                        pump(root, lambda: bool(ticks), timeout=1)
                        visible = widget.get('1.0', 'end-1c')
                        self.assertTrue(visible.startswith('[文档较长或格式复杂'))
                        self.assertIn('富内容未渲染', visible)
                        self.assertEqual(visible.split('\n\n', 1)[1], source)
                        self.assertIsNone(widget._markdown_blocks)
            finally:
                app.close()


if __name__ == '__main__':
    unittest.main(verbosity=2)
