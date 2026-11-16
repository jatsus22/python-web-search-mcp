"""Exercise real Streamable HTTP MCP tools and print status without secrets.

Run after starting the service: python -m python_mcp.smoke_test
"""
import asyncio
import json
import os
import httpx

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client


def unpack(result):
    if isinstance(result.structuredContent, dict):
        return result.structuredContent
    for content in result.content:
        if getattr(content, 'type', None) == 'text':
            try:
                return json.loads(content.text)
            except json.JSONDecodeError:
                continue
    return {}


async def main():
    endpoint = os.getenv('MCP_URL', 'http://127.0.0.1:8897/mcp')
    token = os.getenv('SCRAPER_SERVICE_TOKEN', '')
    auth_headers = {'Authorization': 'Bearer ' + token} if token else {}
    local_client = lambda headers=None, timeout=None, auth=None: httpx.AsyncClient(
        headers={**(headers or {}), **auth_headers}, timeout=timeout, auth=auth, trust_env=False,
    )
    async with streamablehttp_client(endpoint, httpx_client_factory=local_client) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tool_list = await session.list_tools()
            names = sorted(t.name for t in tool_list.tools)
            print(json.dumps({'mcp_initialized': True, 'tools': names}))

            connection = unpack(await session.call_tool('connection_status', {}))
            print(json.dumps({'connection': connection}))

            search = unpack(await session.call_tool('google_search', {'q': '6sense RevvyAI', 'num': 2}))
            print(json.dumps({'google_status': search.get('status'), 'google_results': len(search.get('results', [])),
                              'google_http_status': search.get('http_status'), 'google_error': search.get('error')}))

            scrape = unpack(await session.call_tool('scrape_page', {
                'url': 'https://6sense.com/platform/revvyai', 'timeout': 25,
            }))
            print(json.dumps({'scraper_provider': scrape.get('provider'), 'scrape_status': scrape.get('status'),
                              'http_status': scrape.get('http_status'), 'text_chars': len(scrape.get('text', '')),
                              'title': scrape.get('title'), 'error': scrape.get('error'),
                              'javascript_rendered': scrape.get('javascript_rendered')}))

    async with httpx.AsyncClient(trust_env=False, timeout=60) as client:
        response = await client.post(endpoint.rsplit('/', 1)[0] + '/extract', headers=auth_headers, json={
            'url': 'https://6sense.com/platform/revvyai', 'timeout': 25,
        })
        data = response.json()
        print(json.dumps({'companion_http_status': response.status_code,
                          'companion_scrape_status': data.get('status'),
                          'companion_chars': len(data.get('text', '')),
                          'companion_provider': data.get('provider')}))


if __name__ == '__main__':
    asyncio.run(main())
