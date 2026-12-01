import io
from unittest.mock import patch
from starlette.testclient import TestClient
from python_mcp import full_page_extractor as ex
from python_mcp.server import app
import openai

HTML='<html><head><title>Extraction test</title></head><body><nav>Menu menu</nav><article><h1>Reliable extraction</h1>'+''.join('<p>This is a distinct paragraph about public web content, extraction quality, source provenance and reliable research. More content keeps article extraction useful.</p>' for i in range(8))+'</article></body></html>'
class Headers(dict):
 def get_content_charset(self):return 'utf-8'
class Response(io.BytesIO):
 def __init__(self):
  super().__init__(HTML.encode()); self.headers=Headers({'content-type':'text/html'});self.status=200;self.url='https://example.com/'
class Opener:
 def open(self,*args,**kwargs):return Response()

def test_trafilatura_extracts_article():
 with patch.object(ex,'allowed',lambda u:u),patch.object(ex.urllib.request,'build_opener',return_value=Opener()):
  r=ex.fetch('https://example.com/')
 assert r['status']=='extracted' and r['extractor']=='trafilatura'
 assert 'public web content' in r['text'] and 'Menu menu' not in r['text']

def test_selectolax_fallback():
 with patch.object(ex,'allowed',lambda u:u),patch.object(ex.urllib.request,'build_opener',return_value=Opener()),patch.object(ex.trafilatura,'extract',return_value=None):
  r=ex.fetch('https://example.com/',max_chars=100)
 assert r['extractor']=='selectolax' and r['truncated'] and len(r['text'])==100

def test_service_auth_batch_and_packages(monkeypatch):
 monkeypatch.setenv('ENHANCED_SCRAPER_TOKEN','unit-secret')
 with TestClient(app) as client:
  health=client.get('/health').json()
  assert all(health['packages'].values())
  assert client.post('/extract',json={'url':'https://example.com'}).status_code==401
  with patch('python_mcp.server.python_fetch',return_value={'url':'https://example.com/','status':'extracted','text':'x'*100}):
   r=client.post('/extract',headers={'Authorization':'Bearer unit-secret'},json={'urls':['https://example.com/','https://example.com/#x']})
  assert r.status_code==200 and r.json()['attempted']==1 and r.json()['extracted']==1
  assert client.post('/extract',headers={'Authorization':'Bearer unit-secret'},json={'urls':['x']*21}).status_code==400

def test_private_address_rejected():
 with patch.object(ex.socket,'getaddrinfo',return_value=[(None,None,None,None,('127.0.0.1',443))]):
  r=ex.fetch('https://local-address.example/')
 assert r['status']=='failed' and 'Non-public' in r['error']
