"""Exercise the actual HTML server's unauthorized path handling."""
import unittest
import test_interactive_html_qa as fixtures


class HtmlServerSecurityQA(fixtures.InteractiveHtmlQA):
    def test_encoded_and_literal_parent_file_are_not_authorized(self):
        self.evaluate("""window.__access='pending';
          Promise.all(['../private.txt', '../%70rivate.txt', '..%2fprivate.txt',
                       '../%2570rivate.txt', '..%5cprivate.txt'].map(p =>
            fetch(p).then(r => r.ok ? r.text() : 'blocked').catch(() => 'blocked')))
            .then(x => window.__access = JSON.stringify(x)); true""")
        fixtures.pump(self.root, lambda: self.evaluate('window.__access') != 'pending')
        self.assertNotIn('DO_NOT_EXPOSE', self.evaluate('window.__access'))


if __name__ == '__main__': unittest.main(verbosity=2)
