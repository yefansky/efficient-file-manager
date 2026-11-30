import tempfile
import os
import unittest
from pathlib import Path
from unittest.mock import patch

from session_store import SessionError
from tab_exchange import export_data, read_exchange, write_exchange, merge_import


def group(path, name=None, pinned=False):
    return {'active': 0, 'tabs': [{'path': path, 'name': name, 'pinned': pinned}]}


class ExchangeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT'])
        self.path = Path(self.temp.name) / '标签.json'
        self.original = {'version': 1, 'left': group('C:\\左', '重要', True), 'right': group('D:\\右')}

    def tearDown(self): self.temp.cleanup()

    def test_single_and_both_roundtrip(self):
        for side in ('left', None):
            write_exchange(self.path, export_data(self.original, side))
            incoming = read_exchange(self.path)
            result = merge_import(self.original, incoming, 'right', replace=True)
            if side is None: self.assertEqual(result, self.original)
            else:
                self.assertEqual(result['right'], self.original['left'])
                self.assertEqual(result['left'], self.original['left'])

    def test_append_and_replace_leave_input_unchanged(self):
        incoming = read_exchange_after_write(self.path, export_data(self.original, 'left'))
        result = merge_import(self.original, incoming, 'right')
        self.assertEqual(len(result['right']['tabs']), 2)
        self.assertEqual(result['right']['tabs'][1]['name'], '重要')
        self.assertTrue(result['right']['tabs'][1]['pinned'])
        self.assertEqual(len(self.original['right']['tabs']), 1)

    def test_bad_data_never_overwrites_or_partially_merges(self):
        self.path.write_text('original', encoding='utf-8')
        with self.assertRaises(SessionError): write_exchange(self.path, {'bad': 1})
        self.assertEqual(self.path.read_text(encoding='utf-8'), 'original')
        with self.assertRaises(SessionError): read_exchange(self.path)
        with patch('tab_exchange.os.replace', side_effect=OSError('denied')):
            with self.assertRaises(SessionError): write_exchange(self.path, export_data(self.original))
        self.assertEqual(self.path.read_text(encoding='utf-8'), 'original')
        self.assertEqual([p.name for p in self.path.parent.iterdir()], ['标签.json'])

    def test_offline_paths_and_limit(self):
        single = export_data(self.original, 'left')
        single['tabs']['tabs'][0]['path'] = '\\\\offline\\share\\目录'
        incoming = read_exchange_after_write(self.path, single)
        result = merge_import(self.original, incoming, 'right')
        self.assertEqual(result['right']['tabs'][1]['path'], '\\\\offline\\share\\目录')
        full = export_data(self.original, 'left')
        full['tabs']['tabs'] *= 1000
        incoming = read_exchange_after_write(self.path, full)
        with self.assertRaises(SessionError): merge_import(self.original, incoming, 'right')
        self.assertEqual(len(self.original['right']['tabs']), 1)


def read_exchange_after_write(path, value):
    write_exchange(path, value)
    return read_exchange(path)
