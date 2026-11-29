"""Recovery remains available after an interactive browser failure."""
import unittest
from unittest.mock import Mock
from app import App


class HtmlRetryTests(unittest.TestCase):
    def test_error_explains_refresh_and_refresh_retries_page(self):
        app = App.__new__(App)
        app.closed = False
        app.dispose_html = Mock()
        app.show_html = Mock()
        widget = Mock()
        widget.winfo_exists.return_value = True
        widget._html_state = {'mode': 'page', 'error': None}
        widget._html_host = None
        app.current_html_widget = lambda: widget
        app.html_failure(widget, '退出码 42')
        self.assertIn('Ctrl+Shift+R', widget.insert.call_args.args[1])
        self.assertEqual(widget._html_state['error'], '退出码 42')
        app.html_navigation('refresh')
        self.assertIsNone(widget._html_state['error'])
        app.show_html.assert_called_once_with(widget)
