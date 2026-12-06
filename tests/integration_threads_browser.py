"""Real sandboxed browser with a fully intercepted Threads 429 (no live requests)."""
import http.cookiejar
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from playwright.sync_api import sync_playwright, BrowserContext
import browser_capture

try:
    with sync_playwright() as pw:
        browser=pw.chromium.launch(headless=True,chromium_sandbox=True,timeout=15000);browser.close()
except Exception as exc:
    print('UNAVAILABLE: sandboxed Chromium: '+str(exc)[:1000])
    raise SystemExit(1 if os.getenv('ZEDAIR_REQUIRE_BROWSER')=='1' else 77)

original=BrowserContext.route
seen=[]
def route_fixture(context,pattern,handler,**kwargs):
    def respond(route):
        seen.append(route.request.all_headers())
        route.fulfill(status=429,headers={'Retry-After':'0','Content-Type':'text/html'},body='Too many requests')
    return original(context,pattern,respond,**kwargs)
jar=http.cookiejar.MozillaCookieJar()
jar.set_cookie(http.cookiejar.Cookie(0,'sessionid','fixture',None,False,'.threads.com',True,True,'/',True,True,None,True,None,None,{},False))
with tempfile.TemporaryDirectory() as state,patch.object(BrowserContext,'route',route_fixture),patch('browser_capture.validate_url',side_effect=lambda u:u),patch('browser_capture.available_memory',return_value=1024**3):
    try:browser_capture.capture('https://www.threads.com/share/fixture',jar,state,settings={'browser_timeout':20})
    except ValueError as exc:assert '429' in str(exc) and 'Retry-After: 0' in str(exc),str(exc)
    else:raise AssertionError('A rate-limited page must not produce fake media')
assert seen and len(seen)<=2,seen
assert 'Chrome/' in seen[0]['user-agent'] and 'HeadlessChrome/' not in seen[0]['user-agent']
assert 'sessionid=fixture' in seen[0].get('cookie','')
print('PASS: Threads uses authenticated browser-compatible identity; 429 stops discovery without repeated requests or fake media.')
