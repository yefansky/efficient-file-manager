"""Input and cancellation contracts for asynchronous browsing, without timing races."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import tkinter as tk
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from app import App
from core import Entry, list_directory, locate
from markdown_preview import markdown_segments
from test_preview_responsiveness import Service, pump
from yazi_service import YaziDirectoryService, YaziServiceError, _preview_rows


class BrowseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT'])
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.left = self.base / '工作区'
        self.left.mkdir()
        for name in ('文档', '其他'):
            child = self.left / name
            child.mkdir()
            for f in ('alpha.txt', 'beta.txt', 'gamma.txt'):
                (child / f).touch()
        (self.left / 'latest.txt').write_text('LATEST', encoding='utf-8')
        (self.left / 'code.py').write_text('def action():\n    pass\n', encoding='utf-8')
        (self.left / 'long.md').write_text('# 首屏正文\n\n' + '下一段\n\n'*1500 + '最后一段', encoding='utf-8')
        self.root = tk.Tk()
        self.root.geometry('1150x740+10000+10000')
        with patch('app.scan_directory', return_value={}):
            self.app = App(self.root, self.left, self.base, Service())
            self.addCleanup(self.app.close)
            self.pane = self.app.left
            self.root.geometry('1150x740+10000+10000')
            pump(self.root, lambda: self.pane.current_path and self.app.right.current_path)
        self.root.update()

    def select(self, name):
        p = self.pane
        row = next(i for i, entry in enumerate(p.entries, 1) if entry.name == name)
        p.list.selection_clear(0, 'end')
        p.list.selection_set(row)
        p.list.activate(row)
        p.selection_changed()

    def content(self):
        return self.app.preview.get('1.0', 'end')

    def pending(self):
        target = self.left / '文档'
        with patch.object(self.app, 'submit_navigation'):
            self.pane.navigate(target)
        self.root.update()
        self.assertTrue(self.pane.nav_pending)
        return self.pane.nav_generation, list_directory(target), None

    def test_down_keys_survive_load_and_must_not_open_old_selection(self):
        p = self.pane
        self.select('latest.txt')
        result = self.pending()
        self.assertIn('读取', p.column_count.cget('text'))
        with patch.object(self.app, 'open_file') as launch:
            p.open_selected()
            launch.assert_not_called()
        for _ in range(2):
            p.on_list_key(SimpleNamespace(keysym='Down', state=0, char=''))
        with patch.object(p.list, 'focus_set') as focus:
            p.finish_navigation(*result)
            focus.assert_not_called()
        self.assertEqual(p.selected().name, 'beta.txt')
        self.assertEqual(p.list.index('active'), 2)
        self.assertEqual(p.list.index('anchor'), 2)

    def test_typing_during_load_targets_new_folder_and_preview(self):
        p = self.pane
        self.app.toggle_focus_mode()
        result = self.pending()
        p.search.insert('end', 'gam')
        p.finish_navigation(*result)
        self.assertEqual(p.query.get(), 'gam')
        self.assertEqual(p.selected().name, 'gamma.txt')
        pump(self.root, lambda: 'gamma.txt' in self.content())

    def test_superseded_folder_discards_queued_shelf_steps(self):
        p = self.pane
        self.app.views.select(True)
        first = self.pending()
        p.shelf.key(SimpleNamespace(keysym='Right', state=0))
        second = self.pending()
        p.finish_navigation(*first)
        self.assertTrue(p.nav_pending)
        self.assertFalse(p._nav_moves)
        p.shelf.key(SimpleNamespace(keysym='Right', state=0))
        p.finish_navigation(*second)
        self.assertEqual(p.selected().name, 'beta.txt')
        self.assertEqual(p.shelf.target, 1)

    def test_repeated_ctrl_tab_before_idle_reaches_the_requested_tab(self):
        p = self.pane
        for name in ('文档', '其他'):
            state = dict(p.tab_states[0], id=name, path=self.left/name, selected=None)
            p.tab_states.append(state)
            p.tab_bar.add(tk.Frame(p.tab_bar), text=name)
        p.heading.button.invoke()
        self.root.update()
        with patch.object(self.app.service, 'list_directory', wraps=list_directory) as read:
            self.app.next_tab()
            self.app.next_tab()
            p.on_list_key(SimpleNamespace(keysym='Down', state=0))
            pump(self.root, lambda: p.current_path == self.left/'其他')
            read.assert_called_once_with(self.left/'其他')
        self.assertEqual(p.tab_index, 2)
        self.assertEqual(p.selected().name, 'alpha.txt')

    def large_list(self):
        p = self.pane
        p.entries = [Entry(name, self.left/name, False)
                     for name in (f'工作报告-{i:05d}.txt' for i in range(10000))]
        p.visible_indices = list(range(len(p.entries)))
        p.render_entries()
        self.root.update()

    def test_large_list_uses_real_paths_and_only_repaints_changed_rows(self):
        p = self.pane
        with patch.object(p, 'entry_text', wraps=p.entry_text) as render:
            self.large_list()
            if p.margins.body is not None:
                self.assertLess(render.call_count, 100)
        self.assertEqual(p.list.size(), 10001)
        self.assertIn('工作报告-09999.txt', p.list.get('end'))
        self.assertEqual(p.list.get(9999, 'end'), tuple(p.entry_text(e) for e in p.entries[-2:]))
        p.list.yview(9200)
        p.list.selection_set(9204)
        p.list.activate(9204)
        p.selection_changed()
        self.root.update()
        visible = p.margins.left.find_withtag('row9201')
        self.assertTrue(visible)
        p.on_list_key(SimpleNamespace(keysym='Down', state=0))
        self.root.update()
        self.assertEqual(p.selected(), p.entries[9204])
        self.assertEqual(visible, p.margins.left.find_withtag('row9201'))
        p.apply_vcs_status(p.nav_generation, p.current_path, {p.selected().name: 'modified'})
        self.assertEqual(p.list.get(9205), p.entry_text(p.selected()))
        self.assertEqual(p.list.curselection(), (9205,))
        for first in (300, 800, 1600):
            p.list.yview(first)
            self.root.update_idletasks()
        pump(self.root, lambda: not p.margins._pending_labels)
        self.assertTrue(p.margins.left.find_withtag('row1601'))
        self.assertFalse(p.margins.left.find_withtag('row9201'))
        self.assertEqual(p.selected(), p.entries[9204])

    def test_typing_burst_starts_one_search_and_escape_cancels_next(self):
        p = self.pane
        self.large_list()
        with patch('app.locate', wraps=locate) as scan:
            for text in ('g', 'go', 'gon', 'gongzuo', 'gzbg-09999'):
                p.query.set(text)
            self.assertTrue(p.search_pending)
            pump(self.root, lambda: not p.search_pending)
            self.assertEqual(p.selected(), p.entries[-1])
            self.assertEqual(scan.call_count, 1)
            p.query.set('gzbg')
            self.assertTrue(p.search_pending)
            p.clear_search()
            self.assertIsNone(p.search_job)
            self.assertFalse(p.search_pending)

    def test_markdown_first_page_is_readable_while_formatting_and_after_return(self):
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        def delayed(*args, **kwargs):
            entered.set()
            release.wait(4)
            return [('首屏正文\n\n最后一段', ())]
        self.app.toggle_focus_mode()
        with patch('app.prepare_markdown', side_effect=delayed):
            self.select('long.md')
            pump(self.root, entered.is_set)
            self.assertIn('首屏正文', self.content())
            self.assertNotIn('最后一段', self.content())
            self.app.open_file(self.left/'latest.txt')
            self.app.show_panels()
            release.set()
            pump(self.root, lambda: '最后一段' in self.content())
            self.assertIn('首屏正文', self.content())
            self.assertFalse(self.app._preview_incomplete)

    def test_late_colour_does_not_reset_text_selection(self):
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        def delayed(*args, **kwargs):
            entered.set()
            release.wait(4)
            return [('keyword', '1.0', '1.3')]
        self.app.toggle_focus_mode()
        with patch('app.prepare_highlight', side_effect=delayed):
            self.select('code.py')
            pump(self.root, entered.is_set)
            widget = self.app.preview
            self.assertIn('def action()', self.content())
            widget.tag_add('sel', '3.4', '3.10')
            release.set()
            pump(self.root, lambda: widget.tag_ranges('syntax_keyword'))
            self.assertEqual(widget.get('sel.first', 'sel.last'), 'action')
            self.assertEqual(widget.get('syntax_keyword.first', 'syntax_keyword.last'), 'def')

    def test_switch_cancels_remaining_highlight_batches(self):
        self.app.toggle_focus_mode()
        self.select('code.py')
        pump(self.root, lambda: 'def action' in self.content())
        self.app._cancel_preview_jobs()
        spans = [('keyword', '3.0', '3.3')] * 1200
        self.app._apply_preview_colours(self.app.preview_generation, spans)
        self.assertIsNotNone(self.app.preview_detail_job)
        self.select('latest.txt')
        self.assertIsNone(self.app.preview_detail_job)
        pump(self.root, lambda: 'LATEST' in self.content())
        self.assertFalse(self.app.preview.tag_ranges('syntax_keyword'))


class WorkerTests(unittest.TestCase):
    def test_local_directory_enumeration_cancels_before_building_rows(self):
        with tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT']) as temp:
            folder = Path(temp)
            (folder/'first').touch()
            with self.assertRaisesRegex(YaziServiceError, '取消'):
                _preview_rows(folder, 200, lambda: True)

    def test_pinyin_keeps_context_and_cancels_early(self):
        name = 'ABC重庆报告-2026.txt'
        entries = [Entry(name, Path(name), False)]
        for needle in ('abcchongqing', 'CQBG-2026', '庆报告', 'bc重庆', 'TXT'):
            self.assertEqual(locate(entries, needle), [0], needle)
        cancelled = Mock(side_effect=[False, True])
        self.assertEqual(locate(entries * 500, 'ABC', cancelled=cancelled), [])
        self.assertEqual(cancelled.call_count, 2)

    def test_long_markdown_checkpoints_preserve_links_and_layout(self):
        source = ('[链接][a]\n\n' + ('列表 **强调** 和代码 \x60foo\x60\n\n'*240)
                  + '| A | B |\n| --- | --- |\n|甲|乙|\n\n[a]: ./local.txt')
        self.assertGreater(len(source), 4096)
        self.assertEqual(markdown_segments(source, cancelled=lambda: False), markdown_segments(source))
        cancelled = Mock(return_value=True)
        self.assertEqual(markdown_segments(source, cancelled=cancelled), [])
        self.assertTrue(cancelled.called)

    def test_stale_directory_process_is_reaped(self):
        service = YaziDirectoryService(__file__)
        self.addCleanup(service.close)
        obsolete = threading.Event()
        def wait(*args, **kwargs):
            if not obsolete.is_set():
                obsolete.set()
                raise subprocess.TimeoutExpired('bridge', .075)
            return b'', b''
        child = Mock()
        child.communicate.side_effect = wait
        with patch('yazi_service.subprocess.Popen', return_value=child):
            with self.assertRaisesRegex(YaziServiceError, '取消'):
                service.list_directory(Path.cwd(), cancelled=obsolete.is_set)
        child.kill.assert_called_once_with()
        self.assertEqual(child.communicate.call_count, 2)
        self.assertFalse(service._children)

    def test_slow_current_directory_retries_without_resending_request(self):
        service = YaziDirectoryService(__file__)
        self.addCleanup(service.close)
        payload = {'id': 1, 'ok': True, 'path': str(Path.cwd()), 'entries': []}
        child = Mock(returncode=0)
        child.communicate.side_effect = [
            subprocess.TimeoutExpired('bridge', .075), (json.dumps(payload).encode(), b'')]
        with patch('yazi_service.subprocess.Popen', return_value=child):
            value = service.list_directory(Path.cwd(), cancelled=lambda: False)
        self.assertEqual(value, (Path.cwd(), []))
        self.assertIsNone(child.communicate.call_args_list[1].args[0])
        child.kill.assert_not_called()


if __name__ == '__main__':
    unittest.main()
