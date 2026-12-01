"""Direct, bounded Python webpage extraction. Trafilatura main-content extraction with Selectolax fallback."""
import concurrent.futures
import hashlib
import threading
import ipaddress
import json
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
import trafilatura
from selectolax.lexbor import LexborHTMLParser as FastHTMLParser


_DNS_CACHE={}
_DNS_LOCK=threading.RLock()

# Curated, topic-matched publisher-owned alternatives. A 403 is not bypassed:
# the substitute document is fetched independently and labeled as a fallback.
_OFFICIAL_FALLBACKS = {
    ('6sense.com', '/platform/revvyai'):
        'https://support.6sense.com/docs/revvyai-in-sales-intelligence',
    ('www.6sense.com', '/platform/revvyai'):
        'https://support.6sense.com/docs/revvyai-in-sales-intelligence',
}


def _official_fallback_for(url):
    parsed = urllib.parse.urlsplit(url)
    return _OFFICIAL_FALLBACKS.get((parsed.hostname, parsed.path.rstrip('/')))

def allowed(url):
    p=urllib.parse.urlsplit(url)
    if p.scheme!='https' or not p.hostname or p.username or p.password or p.port not in (None,443):
        raise ValueError('Only public HTTPS destinations are allowed')
    with _DNS_LOCK:
        cached=_DNS_CACHE.get(p.hostname)
        if cached and cached[0]>time.monotonic():return url
        try:
            addresses=[x[4][0] for x in socket.getaddrinfo(p.hostname,443,type=socket.SOCK_STREAM)]
        except socket.gaierror:
            addresses=[]
            for kind in ('A','AAAA'):
                endpoint='https://dns.google/resolve?'+urllib.parse.urlencode({'name':p.hostname,'type':kind})
                with urllib.request.urlopen(endpoint,timeout=8) as r:record=json.load(r)
                if record.get('Status')!=0:raise ValueError('DNS verification failed')
                addresses.extend(a['data'] for a in record.get('Answer',[]) if a.get('type') in (1,28))
        if not addresses or any(not ipaddress.ip_address(a).is_global for a in addresses):
            raise ValueError('Non-public destination blocked')
        _DNS_CACHE[p.hostname]=(time.monotonic()+60,True)
    return url


class SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        allowed(newurl)
        return super().redirect_request(req,fp,code,msg,headers,newurl)


class PageParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts=[];self.main=[];self.title=[];self.skip=[];self.scope=0;self.in_title=False
    def handle_starttag(self,tag,attrs):
        if tag in ('script','style','noscript','nav','header','footer','aside','form','svg'):self.skip.append(tag)
        if tag in ('main','article'):self.scope+=1
        if tag=='title':self.in_title=True
    def handle_endtag(self,tag):
        if tag in self.skip:
            self.skip=self.skip[:len(self.skip)-1-self.skip[::-1].index(tag)]
        if tag in ('main','article'):self.scope=max(0,self.scope-1)
        if tag=='title':self.in_title=False
    def handle_data(self,data):
        if self.in_title:self.title.append(data)
        if self.skip or not data.strip():return
        self.parts.append(data.strip())
        if self.scope:self.main.append(data.strip())


def fetch(url, *, max_bytes=3000000,max_chars=75000,timeout=20, _allow_fallback=True):
    if not 1024<=max_bytes<=8000000 or not 100<=max_chars<=100000:raise ValueError('Invalid extraction limits')
    out={'url':url,'provider':'native_python','status':'failed','text':'','javascript_rendered':False}
    start=time.monotonic()
    try:
        allowed(url)
        request=urllib.request.Request(url,headers={'User-Agent':'WebSearchAPI-Python/1.0','Accept':'text/html,application/xhtml+xml,text/plain;q=0.9'})
        with urllib.request.build_opener(SafeRedirect()).open(request,timeout=timeout) as response:
            out.update(http_status=response.status,final_url=response.url)
            kind=response.headers.get('content-type','').lower()
            if not any(t in kind for t in ('text/html','application/xhtml','text/plain')):
                return dict(out,status='unsupported',error='Unsupported content type')
            data=response.read(max_bytes+1);download_truncated=len(data)>max_bytes;data=data[:max_bytes]
            content=data.decode(response.headers.get_content_charset() or 'utf-8',errors='replace')
            parser=PageParser();parser.feed(content)
            title=' '.join(parser.title).strip()
            if title.lower().startswith(('just a moment','access denied','captcha','sign in','attention required')):
                return dict(out,status='restricted',title=title,error='Publisher challenge or login page')
            extractor = 'plain_text'
            if 'text/plain' in kind:
                text = content
            else:
                text = trafilatura.extract(content, url=response.url, include_tables=True, include_links=True, include_comments=False, favor_recall=True) or ''
                extractor = 'trafilatura'
                if len(text.strip()) < 80:
                    tree = FastHTMLParser(content)
                    for node in tree.css('script,style,nav,header,footer,aside,form,noscript,svg'):
                        node.decompose()
                    main = tree.css_first('article') or tree.css_first('main') or tree.body
                    text = main.text(separator=' ', strip=True) if main else ' '.join(parser.main or parser.parts)
                    extractor = 'selectolax'
            out['extractor'] = extractor
            text=' '.join(text.split())
            out.update(status='extracted' if len(text)>=80 else 'insufficient_text',title=title,text=text[:max_chars],text_chars=min(len(text),max_chars),fetched_bytes=len(data),truncated=download_truncated or len(text)>max_chars,text_sha256=hashlib.sha256(text[:max_chars].encode()).hexdigest(),elapsed_ms=round((time.monotonic()-start)*1000))
    except urllib.error.HTTPError as e:
        out.update(http_status=e.code,status='restricted' if e.code in (401,402,403,451) else 'rate_limited' if e.code==429 else 'failed',error='Publisher HTTP '+str(e.code))
        if e.code == 403 and _allow_fallback:
            alternative_url = _official_fallback_for(url)
            if alternative_url:
                substitute = fetch(alternative_url, max_bytes=max_bytes,
                                   max_chars=max_chars, timeout=timeout,
                                   _allow_fallback=False)
                if substitute['status'] == 'extracted':
                    substitute.update(url=url, original_url=url,
                                      original_http_status=403,
                                      fallback_source_url=alternative_url,
                                      source_type='official_documentation_fallback',
                                      fallback_used=True)
                    return substitute
                out.update(fallback_attempted_url=alternative_url,
                           fallback_status=substitute['status'])
    except Exception as e:out['error']=type(e).__name__+': '+str(e)
    return out


def batch(urls,max_chars=15000):
    if not isinstance(urls,list) or not 1<=len(urls)<=20:raise ValueError('Supply 1 to 20 URLs')
    unique=list(dict.fromkeys(urllib.parse.urldefrag(u)[0] for u in urls))
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        return list(pool.map(lambda u:fetch(u,max_chars=max_chars),unique))


if __name__=='__main__':
    request=json.load(sys.stdin)
    if 'urls' in request:
        pages=batch(request['urls'],request.get('max_chars',15000));result={'pages':pages,'attempted':len(pages),'extracted':sum(p['status']=='extracted' for p in pages),'concurrency':4}
    else:result=fetch(request['url'],max_chars=request.get('max_chars',75000),max_bytes=request.get('max_bytes',3000000),timeout=request.get('timeout',20))
    print(json.dumps(result,ensure_ascii=False))

