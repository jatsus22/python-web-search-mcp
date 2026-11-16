import io
import json
import os
import unittest
from unittest.mock import patch

import httpx

from python_mcp import server


class FakeResponse:
    def __init__(self, payload):
        self.body = io.BytesIO(json.dumps(payload).encode())

    def read(self, n=-1):
        return self.body.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.body.close()


class PythonMCPTests(unittest.TestCase):
    def test_google_api_uses_configured_engine_and_returns_sources(self):
        def fake_open(request, timeout):
            self.assertIn('cx=871edc6cb49394af9', request.full_url)
            return FakeResponse({'items': [{'title': 'Example', 'link': 'https://example.com', 'snippet': 'Discovery only'}]})

        with patch.object(server, 'GOOGLE_API_KEY', 'example-test-key'), \
             patch.object(server.urllib.request, 'urlopen', side_effect=fake_open):
            result = server.google_search('example', num=1)
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['results'][0]['evidence_type'], 'search_snippet')
        self.assertNotIn('example-test-key', json.dumps(result))

    def test_python_scrape_is_the_only_extractor(self):
        expected = {'url': 'https://example.com', 'provider': 'native_python', 'status': 'extracted', 'text': 'Test content'}
        with patch.object(server, 'python_fetch', return_value=expected) as fetch:
            result = server.scrape_page('https://example.com')
        self.assertEqual(result, expected)
        fetch.assert_called_once()

    def test_batch_limits(self):
        with self.assertRaisesRegex(ValueError, '1 to 20'):
            server.scrape_pages(['https://example.com'] * 21)

    def test_status_does_not_expose_key(self):
        with patch.object(server, 'GOOGLE_API_KEY', 'example-test-key'):
            status = server.connection_status()
        self.assertEqual(status['backend'], 'python_mcp')
        self.assertNotIn('example-test-key', json.dumps(status))


class PythonMCPHttpSecurityTests(unittest.IsolatedAsyncioTestCase):
    async def test_extract_rejects_requests_without_configured_bearer_secret(self):
        """A generic ASGI deployment must not expose unprotected extraction."""
        with patch.dict(os.environ, {'SCRAPER_SERVICE_TOKEN': ''}), \
             patch.object(server, 'python_fetch', return_value={
                 'url': 'https://example.com', 'status': 'extracted', 'text': 'secret result'
             }):
            transport = httpx.ASGITransport(app=server.app)
            async with httpx.AsyncClient(transport=transport, base_url='http://testserver') as client:
                response = await client.post('/extract', json={'url': 'https://example.com'})
        self.assertEqual(response.status_code, 503)
        self.assertNotIn('secret result', response.text)


if __name__ == '__main__':
    unittest.main()
