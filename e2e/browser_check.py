"""Real-browser check. Starts sitechat and a separate pretend customer site, then drives both with Chrome.
Needs: pip install playwright. Set CHROME_PATH to use an installed Chrome instead of the Playwright download.
Screenshots land in e2e/out/."""
import os,subprocess,time,sys,re,http.server,threading,functools,json,urllib.request
from playwright.sync_api import sync_playwright
HERE=os.path.dirname(os.path.abspath(__file__)); ROOT=os.path.dirname(HERE)
P=os.path.join(HERE,'out')+'/'; os.makedirs(P,exist_ok=True)
KEY_PLACEHOLDER='__KEY__'
for f in ('sc.db','sc.db-wal','sc.db-shm','sc.db.secret','sc.db.token','key.txt'):
    if os.path.exists(P+f): os.remove(P+f)
env={**os.environ,'DATABASE_PATH':P+'sc.db','PORT':'8095','ALLOW_PRIVATE_URLS':'1','PYTHONPATH':ROOT}
srv=subprocess.Popen([sys.executable,'-m','sitechat'],env=env,stdout=open(P+'srv.log','w'),stderr=subprocess.STDOUT,cwd=ROOT)
time.sleep(2.5)
B='http://127.0.0.1:8095'
site_html=open(os.path.join(HERE,'site.tpl')).read()
class H(http.server.SimpleHTTPRequestHandler):
    def log_message(self,*a): pass
    def do_GET(self):
        key=open(P+'key.txt').read().strip() if os.path.exists(P+'key.txt') else 'none'
        body=site_html.replace(KEY_PLACEHOLDER,key).encode()
        self.send_response(200); self.send_header('Content-Type','text/html'); self.send_header('Content-Length',str(len(body))); self.end_headers(); self.wfile.write(body)
site=http.server.ThreadingHTTPServer(('127.0.0.1',8096),H); threading.Thread(target=site.serve_forever,daemon=True).start()
out={}
try:
  with sync_playwright() as p:
    br=p.chromium.launch(executable_path=os.environ.get('CHROME_PATH') or None,args=['--no-sandbox'])
    staff=br.new_context(viewport={'width':1280,'height':800},color_scheme='light'); pg=staff.new_page()
    pg.goto(B+'/'); pg.screenshot(path=P+'01_landing.png')
    pg.screenshot(path=P+'01_landing_full.png',full_page=True)
    pg.goto(B+'/dashboard'); assert pg.url.endswith('/setup'),pg.url
    pg.screenshot(path=P+'02_setup.png')
    pg.fill('input[name=business]','Nile Cafe'); pg.fill('input[name=password]','cafe-secret-1'); pg.fill('input[name=password2]','cafe-secret-1'); pg.click('button')
    pg.wait_for_url('**/widget?welcome=1')
    snippet=pg.inner_text('#snip'); key=re.search(r'data-key="(sc_\w+)"',snippet).group(1); open(P+'key.txt','w').write(key)
    out['snippet']=snippet.replace('Copy','').strip()
    # live preview updates
    pg.wait_for_timeout(1200)
    pg.evaluate("document.querySelector('input[name=color]').value='#e8590c'; document.querySelector('input[name=color]').dispatchEvent(new Event('input',{bubbles:true}))")
    pg.wait_for_timeout(1500)
    out['preview_src']=pg.get_attribute('#pv','src')
    out['preview_color']=pg.frame_locator('#pv').locator('script[data-key]').get_attribute('data-color')
    pg.screenshot(path=P+'03_widget_setup.png')
    # teach from the site
    pg.goto(B+'/faq'); pg.fill('input[name=url]','http://127.0.0.1:8096/'); pg.click('text=Read my site'); pg.wait_for_selector('text=answers on your site')
    out['found']=pg.inner_text('h1'); pg.screenshot(path=P+'04_import.png')
    pg.click('text=Save selected answers'); pg.wait_for_selector('text=What the bot can answer')
    for t in ('Tue 14:00','Wed 10:00','Thu 16:30'):
        pg.fill('input[name=label]',t); pg.click('text=Add time')
    out['faq_rows']=pg.locator('table').first.locator('tr').count()
    pg.screenshot(path=P+'05_answers.png')
    # visitor on the customer's own site (different origin, real browser)
    vis=br.new_context(viewport={'width':1280,'height':800}); v=vis.new_page()
    v.goto('http://127.0.0.1:8096/'); v.wait_for_selector('.fab',state='attached'); v.click('.fab')
    v.wait_for_selector('.panel.on'); v.wait_for_timeout(500); v.screenshot(path=P+'06_site_widget_open.png')
    chips=v.locator('.suggest .chip'); out['chips']=chips.all_inner_texts(); chips.first.click(); v.wait_for_selector('.m.u'); v.wait_for_timeout(1800)
    v.fill('.panel input','can I book a call?'); v.keyboard.press('Enter'); v.wait_for_selector('.chips .chip'); v.wait_for_timeout(500)
    v.screenshot(path=P+'07_booking.png')
    v.locator('.chips .chip').nth(1).click(); v.wait_for_timeout(1800)
    out['booked']=[t for t in v.locator('.m.b').all_inner_texts() if 'Booked' in t]
    v.fill('.panel input','I would like to talk to a person, my email is sara@shop.example'); v.keyboard.press('Enter'); v.wait_for_timeout(2000)
    v.screenshot(path=P+'08_handover.png')
    # reload keeps the history
    v.reload(); v.wait_for_selector('.fab',state='attached'); v.click('.fab'); v.wait_for_timeout(500)
    out['history_after_reload']=v.locator('.m').count()
    # staff sees the alert live
    pg.goto(B+'/dashboard'); pg.wait_for_selector('#waiting',state='visible',timeout=10000)
    pg.screenshot(path=P+'09_dashboard_alert.png')
    pg.click('#wlist a'); pg.wait_for_selector('#log'); pg.fill('textarea[name=text]','Hi Sara, Ann here. I can call you today at 10:00.'); pg.click('text=Send'); pg.wait_for_selector('.flash')
    pg.screenshot(path=P+'10_lead.png')
    # visitor gets the person's reply without reloading
    v.wait_for_selector('.m.h',timeout=9000); out['human_seen']=v.locator('.m.h').first.inner_text()
    v.screenshot(path=P+'11_human_reply.png')
    # mobile visitor
    mob=br.new_context(viewport={'width':390,'height':780},is_mobile=True,has_touch=True,color_scheme='dark'); m=mob.new_page()
    m.goto('http://127.0.0.1:8096/'); m.wait_for_selector('.fab',state='attached'); m.click('.fab'); m.wait_for_timeout(600); m.screenshot(path=P+'12_mobile_dark.png')
    pg.goto(B+'/widget'); pg.screenshot(path=P+'13_widget_seen.png'); out['checklist']=pg.locator('.step.done').count()
    pg.goto(B+'/dashboard'); pg.screenshot(path=P+'14_dashboard.png')
    dark=br.new_context(viewport={'width':1280,'height':800},color_scheme='dark',storage_state=staff.storage_state()); d=dark.new_page(); d.goto(B+'/'); d.screenshot(path=P+'15_landing_dark.png'); d.goto(B+'/dashboard'); d.screenshot(path=P+'16_dashboard_dark.png')
    d.goto(B+'/leads'); d.screenshot(path=P+'17_leads_dark.png')
    land=br.new_context(viewport={'width':1280,'height':800}).new_page(); land.goto(B+'/'); land.wait_for_selector('.fab',state='attached'); land.click('.try button >> nth=1'); land.wait_for_selector('.panel.on'); land.wait_for_selector('.panel .m.u'); land.wait_for_selector('.panel .m.b >> nth=1',timeout=8000)
    out['landing_try_button']=land.locator('.panel .m.u').first.inner_text()+' -> '+land.locator('.panel .m.b').nth(1).inner_text()[:60]
    br.close()
finally:
    srv.terminate(); srv.wait()
print(json.dumps(out,indent=1))
print(open(P+'srv.log').read()[-500:])
