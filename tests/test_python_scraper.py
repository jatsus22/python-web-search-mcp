import io
from email.message import Message
import unittest
from unittest.mock import patch
import urllib.error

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

    def test_6sense_403_falls_back_to_accessible_official_docs(self):
        original = 'https://6sense.com/platform/revvyai'
        alternative = 'https://support.6sense.com/docs/revvyai-in-sales-intelligence'
        html = '<title>RevvyAI in Sales Intelligence</title><main>' + 'Official product documentation. ' * 12 + '</main>'
        requested = []

        class FakeOpener:
            def open(self, request, **_kwargs):
                requested.append(request.full_url)
                if request.full_url == original:
                    raise urllib.error.HTTPError(original, 403, 'Forbidden', {}, None)
                if request.full_url == alternative:
                    return FakeResponse(html)
                raise AssertionError('Unexpected fallback destination')

        with patch.object(extractor, 'allowed', side_effect=lambda u: u), \
             patch.object(extractor.urllib.request, 'build_opener', return_value=FakeOpener()):
            result = extractor.fetch(original)

        self.assertEqual(requested, [original, alternative])
        self.assertEqual(result['status'], 'extracted')
        self.assertEqual(result['http_status'], 200)
        self.assertEqual(result['original_http_status'], 403)
        self.assertEqual(result['original_url'], original)
        self.assertEqual(result['fallback_source_url'], alternative)
        self.assertEqual(result['source_type'], 'official_documentation_fallback')
        self.assertIn('Official product documentation.', result['text'])

    def test_other_publishers_403_stays_restricted(self):
        original = 'https://example.com/private'
        requested = []

        class FakeOpener:
            def open(self, request, **_kwargs):
                requested.append(request.full_url)
                raise urllib.error.HTTPError(original, 403, 'Forbidden', {}, None)

        with patch.object(extractor, 'allowed', side_effect=lambda u: u), \
             patch.object(extractor.urllib.request, 'build_opener', return_value=FakeOpener()):
            result = extractor.fetch(original)

        self.assertEqual(requested, [original])
        self.assertEqual(result['status'], 'restricted')
        self.assertEqual(result['http_status'], 403)
        self.assertNotIn('fallback_source_url', result)

    def test_failed_official_fallback_preserves_original_403(self):
        original = 'https://6sense.com/platform/revvyai'
        alternative = 'https://support.6sense.com/docs/revvyai-in-sales-intelligence'

        class FakeOpener:
            def open(self, request, **_kwargs):
                raise urllib.error.HTTPError(request.full_url, 403, 'Forbidden', {}, None)

        with patch.object(extractor, 'allowed', side_effect=lambda u: u), \
             patch.object(extractor.urllib.request, 'build_opener', return_value=FakeOpener()):
            result = extractor.fetch(original)

        self.assertEqual(result['status'], 'restricted')
        self.assertEqual(result['http_status'], 403)
        self.assertEqual(result['fallback_attempted_url'], alternative)
        self.assertEqual(result['fallback_status'], 'restricted')


if __name__ == '__main__':
    unittest.main()
