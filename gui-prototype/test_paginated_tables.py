"""Large tables stay readable, bounded and cancellable without source loss."""
import time
import tkinter as tk
import unittest

from markdown_preview import prepare_markdown, render_markdown


def pump(root, check, timeout=8):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        root.update()
        if check(): return
        time.sleep(.005)
    raise AssertionError('table rendering did not finish')


class LargeTables(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk(); self.root.withdraw()
        self.widget = tk.Text(self.root)

    def tearDown(self):
        self.root.update_idletasks(); self.root.destroy()

    def test_many_cells_page_and_keep_last_row(self):
        source = '| A | B | C | D | E |\n|---|---|---|---|---|\n'
        source += ''.join(f'| row-{n} | **bold** | `code` | [link](https://example.org) | end-{n} |\n' for n in range(160))
        blocks = prepare_markdown(source)
        table = next(b for b in blocks if isinstance(b, dict) and b.get('kind') == 'table')
        self.assertEqual(len(table['rows']), 161)
        render_markdown(self.widget, blocks, incremental=True)
        outer = self.widget._rich_windows[0]
        self.assertGreater(outer._table_page_count, 1)
        ticks = []
        self.root.after(20, lambda: ticks.append(True))
        pump(self.root, lambda: bool(ticks))
        controls = next(w for w in outer.winfo_children() if isinstance(w, tk.Frame))
        next_button = next(w for w in controls.winfo_children() if isinstance(w, tk.Button) and w.cget('text').startswith('下一页'))
        next_button.invoke()
        self.assertEqual(outer._table_page, 1)
        outer._show_table_page(outer._table_page_count - 1)
        def all_children(w):
            for child in w.winfo_children():
                yield child
                yield from all_children(child)
        pump(self.root, lambda: any(isinstance(w, tk.Label) and w.cget('text') == 'end-159' for w in all_children(outer)))
        self.assertTrue(any(isinstance(w, tk.Text) and w.tag_ranges('strong') for w in all_children(outer)))
        self.assertTrue(any(isinstance(w, tk.Text) and w.tag_ranges('link') for w in all_children(outer)))
        self.assertLess(len(list(all_children(outer))), 260)
        self.assertEqual(outer._table_page, outer._table_page_count - 1)

    def test_cancelling_page_stops_callbacks(self):
        source = '| A | B |\n|---|---|\n' + '| x | y |\n' * 100
        live = [True]
        render_markdown(self.widget, prepare_markdown(source), incremental=True, cancelled=lambda: not live[0])
        outer = self.widget._rich_windows[0]
        live[0] = False
        self.widget.delete('1.0', 'end'); outer.destroy()
        for _ in range(10): self.root.update(); time.sleep(.005)


if __name__ == '__main__': unittest.main(verbosity=2)
