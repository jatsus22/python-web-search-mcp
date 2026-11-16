import io
from email.message import Message
import unittest
from unittest.mock import patch

from python_mcp import full_page_extractor as extractor


class FakeResponse:
    def __init__(self, html):
        self.status = 200
        self.url = 'https://example.com/'
        self.headers = Message()
        self.headers['content-type'] = 'text/html; charset=utf-8'
        self.stream = io.BytesIO(html.encode())

    def read(self, n):
        return self.stream.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.stream.close()


class PythonScraperTests(unittest.TestCase):
    def test_blocks_private_ip(self):
        with self.assertRaisesRegex(ValueError, 'Non-public destination'):
            extractor.allowed('https://127.0.0.1/private')

    def test_extracts_main_and_omits_navigation(self):
        html = '<title>Example Title</title><nav>Navigation</nav><main><p>' + 'Real public page text. ' * 15 + '</p></main>'
        class FakeOpener:
            def open(self, *_args, **_kwargs):
                return FakeResponse(html)

        with patch.object(extractor, 'allowed', return_value='https://example.com/'), \
             patch.object(extractor.urllib.request, 'build_opener', return_value=FakeOpener()):
            result = extractor.fetch('https://example.com/')
        self.assertEqual(result['status'], 'extracted')
        self.assertEqual(result['provider'], 'native_python')
        self.assertEqual(result['title'], 'Example Title')
        self.assertNotIn('Navigation', result['text'])

    def test_bounded_content(self):
        html = '<main>' + 'a' * 2000 + '</main>'
        class FakeOpener:
            def open(self, *_args, **_kwargs):
                return FakeResponse(html)

        with patch.object(extractor, 'allowed', return_value='https://example.com/'), \
             patch.object(extractor.urllib.request, 'build_opener', return_value=FakeOpener()):
            result = extractor.fetch('https://example.com/', max_chars=100)
        self.assertEqual(result['text_chars'], 100)
        self.assertTrue(result['truncated'])


if __name__ == '__main__':
    unittest.main()
