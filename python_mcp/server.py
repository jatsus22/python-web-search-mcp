"""Python-only Google search and public-page extraction MCP service.

Run with: python -m python_mcp.server
MCP transport: Streamable HTTP at /mcp (Python MCP SDK 1.29).
"""
from __future__ import annotations

import json
import importlib.metadata
from concurrent.futures import ThreadPoolExecutor
import os
import secrets
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from mcp.server.fastmcp import FastMCP
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.middleware.base import BaseHTTPMiddleware
import anyio
import uvicorn

from .config import GOOGLE_API_KEY, GOOGLE_CX, MAX_BATCH, MAX_CHARS

# The Python scraper is bundled in this independently deployable repository.
from .full_page_extractor import batch as python_batch, fetch as python_fetch


mcp = FastMCP(
    'Web Search API Python',
    host=os.getenv('MCP_HOST', '127.0.0.1'),
    port=int(os.getenv('PORT', '8000')),
    stateless_http=True,
    json_response=True,
)


def _positive_int(value: int, name: str, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ValueError(f'{name} must be an integer from {low} to {high}')
    return value


@mcp.tool()
def connection_status() -> dict[str, Any]:
    """Check Google configuration, Python scraper availability, and backend limits."""
    return {
        'version': '3.1.0',
        'backend': 'python_mcp',
        'google_configured': bool(GOOGLE_API_KEY),
        'engine_id': GOOGLE_CX,
        'scraper': {'provider': 'native_python', 'enabled': True, 'javascript_rendering': False},
        'max_google_results': 10,
        'max_batch': MAX_BATCH,
        'tools': ['connection_status', 'google_search', 'scrape_page', 'scrape_pages', 'search_and_scrape'],
    }


@mcp.tool()
def google_search(q: str, num: int = 5, start: int = 1) -> dict[str, Any]:
    """Discover public URLs through the configured Google Custom Search engine."""
    if not isinstance(q, str) or not q.strip() or len(q) > 2000:
        raise ValueError('q must contain 1 to 2000 characters')
    _positive_int(num, 'num', 1, 10)
    _positive_int(start, 'start', 1, 100)
    if start + num > 101:
        raise ValueError('Google supports a maximum of 100 results per query')
    if not GOOGLE_API_KEY or not GOOGLE_CX:
        return {'status': 'failed', 'error': 'Google is not configured', 'results': []}

    query = urllib.parse.urlencode({'key': GOOGLE_API_KEY, 'cx': GOOGLE_CX, 'q': q.strip(),
                                    'num': num, 'start': start})
    # API key is never returned or written to logs.
    request = urllib.request.Request('https://customsearch.googleapis.com/customsearch/v1?' + query,
                                     headers={'Accept': 'application/json'})
    try:
        with urllib.request.urlopen(request, timeout=18) as response:
            payload = json.load(response)
    except urllib.error.HTTPError as exc:
        return {'status': 'failed', 'error': f'Google HTTP {exc.code}', 'http_status': exc.code,
                'engine_id': GOOGLE_CX, 'results': []}
    except (OSError, ValueError, TimeoutError) as exc:
        return {'status': 'failed', 'error': type(exc).__name__, 'engine_id': GOOGLE_CX, 'results': []}

    results = [{'title': x.get('title', ''), 'url': x.get('link', ''),
                'snippet': x.get('snippet', ''), 'evidence_type': 'search_snippet'}
               for x in payload.get('items', [])]
    next_pages = payload.get('queries', {}).get('nextPage', [])
    return {'status': 'completed', 'query': q.strip(), 'engine_id': GOOGLE_CX,
            'results': results, 'count': len(results),
            'next_start': next_pages[0].get('startIndex') if next_pages else None}


@mcp.tool()
def scrape_page(url: str, max_chars: int = 75000, max_bytes: int = 3000000,
                timeout: int = 20) -> dict[str, Any]:
    """Fetch and parse one publicly accessible HTTPS page with Python only."""
    _positive_int(max_chars, 'max_chars', 100, MAX_CHARS)
    _positive_int(max_bytes, 'max_bytes', 1024, 8000000)
    _positive_int(timeout, 'timeout', 1, 45)
    return python_fetch(url, max_chars=max_chars, max_bytes=max_bytes, timeout=timeout)


@mcp.tool()
def scrape_pages(urls: list[str], max_chars: int = 15000) -> dict[str, Any]:
    """Scrape up to twenty public HTTPS pages with a bounded Python thread pool."""
    _positive_int(max_chars, 'max_chars', 100, 20000)
    if not isinstance(urls, list) or not 1 <= len(urls) <= MAX_BATCH:
        raise ValueError('Supply 1 to 20 URLs')
    pages = python_batch(urls, max_chars=max_chars)
    extracted = sum(p.get('status') == 'extracted' for p in pages)
    return {'provider': 'native_python', 'pages': pages, 'attempted': len(pages),
            'extracted': extracted, 'failed': len(pages) - extracted, 'concurrency': 4}


@mcp.tool()
def search_and_scrape(q: str, num: int = 3, max_chars: int = 15000) -> dict[str, Any]:
    """Discover Google results, then fetch their pages using the Python scraper."""
    _positive_int(num, 'num', 1, 10)
    _positive_int(max_chars, 'max_chars', 100, 20000)
    discovery = google_search(q, num=num)
    if discovery.get('status') != 'completed':
        return {'status': 'failed', 'discovery': discovery, 'pages': [], 'pages_extracted': 0}
    urls = list(dict.fromkeys(x['url'] for x in discovery['results'] if x.get('url', '').startswith('https://')))
    pages = python_batch(urls, max_chars=max_chars) if urls else []
    extracted = sum(p.get('status') == 'extracted' for p in pages)
    return {'status': 'completed' if extracted == len(pages) else 'partial',
            'discovery': discovery, 'pages': pages, 'pages_attempted': len(pages),
            'pages_extracted': extracted, 'pages_failed': len(pages) - extracted,
            'extraction_complete': bool(pages) and extracted == len(pages)}


app = mcp.streamable_http_app()


async def extract_http(request: Request) -> JSONResponse:
    """HTTPS companion contract expected by the existing Web Search API worker."""
    try:
        arguments = await request.json()
        if not isinstance(arguments, dict):
            raise ValueError('Expected a JSON object')
        max_chars = arguments.get('max_chars', arguments.get('maxChars', 75000))
        timeout = arguments.get('timeout', min(25, max(1, int(arguments.get('timeout_ms', 20000) / 1000))))
        max_bytes = arguments.get('max_bytes', 3000000)
        _positive_int(max_chars, 'max_chars', 100, MAX_CHARS)
        _positive_int(timeout, 'timeout', 1, 45)
        _positive_int(max_bytes, 'max_bytes', 1024, 8000000)
        if 'urls' in arguments:
            urls = arguments['urls']
            if not isinstance(urls, list) or not 1 <= len(urls) <= 20 or any(not isinstance(u, str) for u in urls):
                raise ValueError('Supply 1 to 20 URL strings')
            urls = list(dict.fromkeys(urllib.parse.urldefrag(u)[0] for u in urls))
            def do_batch():
                with ThreadPoolExecutor(max_workers=4) as pool:
                    return list(pool.map(lambda u: scrape_page(u, max_chars=max_chars, max_bytes=max_bytes, timeout=timeout), urls))
            pages = await anyio.to_thread.run_sync(do_batch)
            extracted = sum(p.get('status') == 'extracted' for p in pages)
            result = {'provider': 'native_python', 'pages': pages, 'results': pages, 'attempted': len(pages),
                      'extracted': extracted, 'failed': len(pages) - extracted, 'concurrency': 4}
        else:
            if not isinstance(arguments.get('url'), str):
                raise ValueError('url must be a public HTTPS URL')
            result = await anyio.to_thread.run_sync(lambda: scrape_page(arguments['url'], max_chars=max_chars, max_bytes=max_bytes, timeout=timeout))
            result['markdown'] = result.get('text', '')
        return JSONResponse(result)
    except (ValueError, TypeError, KeyError) as exc:
        return JSONResponse({'status': 'failed', 'error': str(exc), 'executed': False}, status_code=400)


async def health_http(_request: Request) -> JSONResponse:
    packages = {}
    for name in ('trafilatura', 'selectolax', 'openai'):
        try:
            packages[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            packages[name] = None
    return JSONResponse({'status': 'ok', 'backend': 'python_mcp', 'version': '3.1.0',
                         'packages': packages, 'javascript_rendered': False,
                         'openai_configured': bool(os.getenv('OPENAI_API_KEY')), 'batch_limit': 20, 'concurrency': 4})


app.routes.extend([
    Route('/extract', extract_http, methods=['POST']),
    Route('/health', health_http, methods=['GET']),
])


async def bearer_auth(request: Request, call_next):
    expected = os.getenv('SCRAPER_SERVICE_TOKEN', '')
    if request.url.path.startswith(('/mcp', '/extract')):
        upgraded = os.getenv('ENHANCED_SCRAPER_TOKEN', '')
        tavily = os.getenv('TAVILY_SCRAPER_TOKEN', '') if request.url.path == '/extract' else ''
        you = os.getenv('YOU_SCRAPER_TOKEN', '') if request.url.path == '/extract' else ''
        serper = os.getenv('SERPER_SCRAPER_TOKEN', '') if request.url.path == '/extract' else ''
        context7 = os.getenv('CONTEXT7_SCRAPER_TOKEN', '') if request.url.path == '/extract' else ''
        yep = os.getenv('YEP_SCRAPER_TOKEN', '') if request.url.path == '/extract' else ''
        spider = os.getenv('SPIDER_SCRAPER_TOKEN', '') if request.url.path == '/extract' else ''
        jina = os.getenv('JINA_SCRAPER_TOKEN', '') if request.url.path == '/extract' else ''
        hasdata = os.getenv('HASDATA_SCRAPER_TOKEN', '') if request.url.path == '/extract' else ''
        ref_tools = os.getenv('REF_SCRAPER_TOKEN', '') if request.url.path == '/extract' else ''
        unply = os.getenv('UNPLY_SCRAPER_TOKEN', '') if request.url.path == '/extract' else ''
        context_dev = os.getenv('CONTEXT_DEV_SCRAPER_TOKEN', '') if request.url.path == '/extract' else ''
        if not expected and not upgraded and not tavily and not you and not serper and not context7 and not yep and not spider and not jina and not hasdata and not context_dev and not unply and not ref_tools:
            return JSONResponse({'error': 'SCRAPER_SERVICE_TOKEN is not configured'}, status_code=503)
        actual = request.headers.get('authorization', '')
        if not any(token and secrets.compare_digest(actual, 'Bearer ' + token) for token in (expected, upgraded, tavily, you, serper, context7, yep, spider, jina, hasdata, context_dev, unply, ref_tools)):
            return JSONResponse({'error': 'Unauthorized'}, status_code=401)
    return await call_next(request)


app.add_middleware(BaseHTTPMiddleware, dispatch=bearer_auth)


if __name__ == '__main__':
    host = os.getenv('MCP_HOST', '127.0.0.1')
    if host not in ('127.0.0.1', 'localhost') and not (os.getenv('SCRAPER_SERVICE_TOKEN') or os.getenv('ENHANCED_SCRAPER_TOKEN')):
        raise SystemExit('SCRAPER_SERVICE_TOKEN must be set when binding a public interface')
    uvicorn.run(app, host=host, port=int(os.getenv('PORT', '8000')), lifespan='on')

