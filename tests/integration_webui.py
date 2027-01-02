"""Real browser regression tests with an isolated app, fake sessions and no workers."""
import base64,os,re,sys,tempfile,threading,time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from playwright.sync_api import sync_playwright,expect
from server import Desk,Server,Handler,digest
import platforms
import maintenance
import notifications

ARTIFACTS=Path('test-artifacts')
SCREENSHOT_DIR=ARTIFACTS/os.getenv('ZEDAIR_SCREENSHOT_DIR',time.strftime('ui_screenshots_%H-%M-%S_%d_%m_%y'))
def screenshot(page,name,keep_toast=False):
    if os.getenv('ZEDAIR_REQUIRE_BROWSER')!='1':return
    out=SCREENSHOT_DIR/(name+'.jpg')
    out.parent.mkdir(parents=True,exist_ok=True)
    if not keep_toast:page.evaluate('() => hideToast()')
    raw=page.screenshot(path=str(out),type='jpeg',quality=55,full_page=False,animations='disabled')
    if os.getenv('ZEDAIR_SCREENSHOT_LOGS')=='1':print('ZEDSCREEN '+name+' '+base64.b64encode(raw).decode(),flush=True)
def no_overflow(page):
    assert page.evaluate('() => document.documentElement.scrollWidth <= innerWidth'), 'Horizontal page overflow'

def original_theme(page,dark=False):
    expected={'--blue':'#425eac','--paper':'#17181b' if dark else '#f3f4f6',
              '--surface':'#202125' if dark else '#fff','--soft':'#292b30' if dark else '#eaecf0',
              '--line':'#383b43' if dark else '#dadde3','--ink':'#f2f3f5' if dark else '#16201e',
              '--muted':'#a5a9b4' if dark else '#6c726c'}
    actual=page.evaluate('(keys) => Object.fromEntries(keys.map(k => [k,getComputedStyle(document.body).getPropertyValue(k).trim().toLowerCase()]))',list(expected))
    assert actual==expected,(actual,expected)

def centered_settings(page):
    geometry=page.evaluate("""() => {
        const area=document.querySelector('.workspace').getBoundingClientRect();
        const panel=document.querySelector('#settingsPage').getBoundingClientRect();
        return {center:Math.abs((area.left+area.right)-(panel.left+panel.right)),
            panels:[...document.querySelectorAll('[data-settings-panel]:not([hidden])')].map(el=>{
                const r=el.getBoundingClientRect();return Math.abs((r.left+r.right)-(panel.left+panel.right));})};
    }""")
    assert geometry['center']<2 and all(n<2 for n in geometry['panels']),geometry

with sync_playwright() as pw:
    try:browser=pw.chromium.launch(headless=True,chromium_sandbox=True,timeout=15000)
    except Exception as exc:
        print('UNAVAILABLE: sandboxed UI browser: '+str(exc)[:1200])
        raise SystemExit(1 if os.getenv('ZEDAIR_REQUIRE_BROWSER')=='1' else 77)
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp);(root/'ssd/Zedair/Travel photos').mkdir(parents=True)
        desk=Desk({'state':str(root/'state'),'mount':str(root/'ssd'),'require_mount':False,'setup_key_hash':digest('fixture-setup')})
        desk.rpc.call=lambda *a,**k:{'torrents':[]}
        # Fixed metadata avoids external release checks in this UI fixture.
        desk.release_cache={'checked_at':time.time(),'packages':{'yt-dlp':{'latest_version':'2099.01.01'},'gallery-dl':{'latest_version':'1.32.19'},'playwright':{'latest_version':'1.65.1'}}};desk.release_checking=False
        platforms.save_cookies(desk.state,'instagram',{'fields':{'sessionid':'fixture-not-a-login'}})
        site=Server(('127.0.0.1',0),Handler);site.desk=desk
        thread=threading.Thread(target=site.serve_forever,daemon=True);thread.start()
        try:
            # Failed scripts leave the ordinary application layout, without a splash.
            recovery=browser.new_page()
            recovery.route('**/app.js*',lambda route:route.abort())
            recovery.route('**/extras.js*',lambda route:route.abort())
            recovery.route('**/queue_ux.js*',lambda route:route.abort())
            recovery.goto(f'http://127.0.0.1:{site.server_port}')
            expect(recovery.locator('#startup')).to_have_count(0)
            expect(recovery.locator('#shell')).to_be_visible()
            assert recovery.locator('#shell').evaluate('(el)=>el.inert')
            recovery.close()
            # A hung initial auth read times out and reconnects without a reload.
            recovery=browser.new_page();hung=[]
            recovery.route('**/api/auth',lambda route:hung.append(route))
            recovery.goto(f'http://127.0.0.1:{site.server_port}')
            expect(recovery.locator('#toast')).to_contain_text('15 seconds',timeout=18000)
            recovery.unroute('**/api/auth')
            expect(recovery.locator('#auth')).to_be_visible(timeout=12000)
            expect(recovery.locator('#startup')).to_have_count(0)
            recovery.close()
            page=browser.new_page(viewport={'width':1360,'height':940});errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
            icon_requests=[];failed_icons=set()
            def favicon(route):
                icon_requests.append(route.request.url)
                if route.request.url.split('id=')[-1] in failed_icons:
                    route.fulfill(status=404,body='');return
                route.fulfill(content_type='image/png',body=base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aA9sAAAAASUVORK5CYII='))
            page.route('**/api/favicon?*',favicon)
            page.goto(f'http://127.0.0.1:{site.server_port}')
            page.locator('#authForm [name=setup_key]').fill('fixture-setup')
            page.locator('#authForm [name=username]').fill('fixture')
            page.locator('#authForm [name=password]').fill('fixture-password-long')
            initial_states=[]
            def initial_state(route):
                initial_states.append(True)
                if len(initial_states)==1:route.fulfill(status=503,body='Busy')
                else:route.continue_()
            page.route('**/api/state',initial_state)
            page.locator('#authSubmit').click();expect(page.locator('#shell')).to_be_visible(timeout=12000)
            expect(page.locator('#startup')).to_have_count(0)
            page.unroute('**/api/state',initial_state)
            expect(page.locator('#appVersion')).to_have_text('v'+desk.snapshot()['version'])
            page.locator('[data-queue-lane=base]').click()
            original_theme(page)
            # Toasts stay at the top and above nested modal backdrops, without stealing focus.
            for width,dark in [(1360,False),(1360,True),(390,False),(390,True)]:
                page.set_viewport_size({'width':width,'height':940 if width>760 else 844})
                page.evaluate('(dark) => document.body.classList.toggle("dark",dark)',dark)
                page.evaluate('() => openDialog("downloadDialog")')
                field=page.locator('#downloadForm [name=urls]');field.focus()
                page.evaluate('() => action(async()=>{throw Error("Fixture download failed")})')
                notice=page.locator('#toast')
                expect(notice).to_have_attribute('data-type','error');expect(notice).to_have_attribute('role','alert')
                expect(field).to_be_focused()
                def top_notice():
                    expect(notice).to_be_visible()
                    geometry=notice.evaluate("""el => {const r=el.getBoundingClientRect(),s=getComputedStyle(el);return {
                        x:r.x,y:r.y,right:r.right,z:s.zIndex,
                        above:el.contains(document.elementFromPoint(r.x+12,r.y+12)),
                        layer:el.matches(':popover-open'),fg:s.color,bg:s.backgroundColor};}""")
                    assert 0<=geometry['y']<=20 and geometry['x']>=0 and geometry['right']<=width,geometry
                    assert geometry['z']=='2147483647' and geometry['above'] and geometry['layer'],geometry
                    assert geometry['fg']!=geometry['bg']
                    return geometry['bg']
                top_notice()
                screenshot(page,f'features/toast-{width}-{"dark" if dark else "light"}',keep_toast=True)
                page.evaluate('() => openDialog("messageDialog")');top_notice()
                assert notice.evaluate('(el)=>el.parentElement.id')=='messageDialog'
                page.evaluate('() => closeDialog(document.querySelector("#messageDialog"))');top_notice()
                assert notice.evaluate('(el)=>el.parentElement.id')=='downloadDialog'
                colours=[]
                for kind in ['success','error','warning','info']:
                    page.evaluate('(kind)=>toast("A notification that remains readable over this dialog",kind)',kind)
                    colours.append(top_notice())
                    expect(page.locator('#toastLabel')).to_have_text(kind.title())
                assert len(set(colours))==4
                page.locator('#toastClose').click();expect(notice).not_to_be_visible()
                expect(page.locator('#downloadDialog')).to_be_visible()
                page.locator('#downloadNext').click()
                expect(notice).to_have_attribute('data-type','warning');top_notice()
                page.evaluate('() => closeDialog(document.querySelector("#downloadDialog"))');top_notice()
                assert notice.evaluate('(el)=>el.parentElement===document.body')
                page.evaluate('() => hideToast()')
            page.set_viewport_size({'width':1360,'height':940})
            page.evaluate('() => {document.body.classList.remove("dark");scrollTo(0,0)}')
            page.locator('[data-open=downloadDialog]').first.click()
            expect(page.locator('#downloadForm [data-download-step]')).to_have_count(2)
            expect(page.locator('#remoteDownloadForm [data-download-panel]')).to_have_count(0)
            expect(page.locator('#downloadForm [name=container]')).to_have_value('mp4')
            page.locator('#downloadForm [name=urls]').fill('https://files.example.com/photo.jpg\nhttps://example.net/master.m3u8')
            expect(page.locator('#linkCount')).to_have_text('2 links')
            page.locator('#downloadForm [name=urls]').fill('https://files.example.com/photo.jpg')
            expect(page.locator('#linkCount')).to_have_text('1 link')
            expect(page.locator('#downloadForm [name=folder]')).to_have_value('Example')
            page.locator('#downloadNext').click()
            page.locator('#downloadForm [name=filename]').fill('My photo.jpg')
            screenshot(page,'features/download-desktop')
            page.locator('#downloadForm button[type=submit]').click()
            expect(page.locator('#downloadDialog')).not_to_be_visible()
            jobs=desk.rows('SELECT * FROM jobs');assert len(jobs)==1 and jobs[0]['quality']=='best' and jobs[0]['container']=='mp4' and not jobs[0]['remote']
            expect(page.locator('.source-icon')).to_have_class(__import__('re').compile('favicon-loaded'))
            expect(page.locator('.source-fallback')).to_be_hidden()
            page.evaluate('() => { window.fixtureIcon=document.querySelector(".queue-favicon"); }')
            count=len(icon_requests)
            page.evaluate('() => refresh()');page.evaluate('() => refresh()')
            assert page.evaluate('() => window.fixtureIcon === document.querySelector(".queue-favicon")')
            assert len(icon_requests)==count,'Polling refetched favicon'
            desk.update_job(jobs[0]['id'],name='Mountain photographs · original resolution')
            with __import__('unittest.mock').mock.patch('server.validate_url'):
                ids=desk.add_jobs({'urls':['https://video.example.org/watch/42','https://gallery.example.org/post/2'],'quality':'best'})['ids']
            desk.update_job(ids[0],name='Weekend trail · 1080p video',status='running',progress=62)
            failed_icons.add(ids[1])
            desk.update_job(ids[1],name='Architecture collection',status='error',detail='HTTP 403: the website rejected the saved session.')
            desk.live[ids[0]]={'speed':2457600,'eta':32,'progress':62}
            desk.record_usage(jobs[0]['id'],83*1024**2);desk.record_usage(ids[0],914*1024**2)
            page.evaluate('() => refresh()')
            expect(page.locator('#aggregateSpeed')).to_be_visible()
            expect(page.locator('#aggregateSpeed')).to_contain_text('2.3 MiB/s')
            expect(page.locator('#aggregateSpeed')).not_to_contain_text('active')
            expect(page.locator('#stats')).to_contain_text('External Storage')
            expect(page.locator('[data-progress-job="'+ids[1]+'"] .source-fallback')).to_be_visible()
            desk.update_job(jobs[0]['id'],status='running',progress=24)
            desk.live[jobs[0]['id']]={'speed':524288,'eta':60,'progress':24}
            page.evaluate('() => refresh()')
            expect(page.locator('#aggregateSpeed')).to_be_visible()
            expect(page.locator('#aggregateSpeed')).to_contain_text('2.8 MiB/s')
            expect(page.locator('#aggregateSpeed')).not_to_contain_text('active')
            assert page.locator('#aggregateSpeed').evaluate('(el)=>parseFloat(getComputedStyle(el).borderTopLeftRadius)')<=8
            assert page.locator('#aggregateSpeed').evaluate('(el)=>getComputedStyle(el).color')=='rgb(31, 122, 76)'
            # Full state and fast polling must show the same byte/rate ETA.
            import io,json
            jid=ids[0];saved=dict(desk.live[jid])
            desk.consume(io.BytesIO(('ZEDPROG '+json.dumps({'downloaded_bytes':40*1024**2,'total_bytes':100*1024**2,'speed':1024**2,'eta':9000,'filename':'fixture.mp4'})+'\n').encode()),jid)
            page.evaluate('() => refresh()')
            expect(page.locator('[data-progress-job="'+jid+'"] .job-speed')).to_contain_text('1.0 MiB/s · ETA 1m 0s · current file')
            fast=page.evaluate('() => api("progress")')
            row=next(j for j in fast['jobs'] if j['id']==jid)
            assert row['eta']==60 and row['speed']==1024**2
            desk.live[jid]['progress_at']-=11
            fast=page.evaluate('() => api("progress")')
            row=next(j for j in fast['jobs'] if j['id']==jid)
            assert row['eta'] is None and row['speed']==0 and row['transfer_state']=='waiting'
            page.evaluate('(j)=>{Object.assign(state.jobs.find(x=>x.id===j.id),j);renderJobs(true);}',row)
            expect(page.locator('[data-progress-job="'+jid+'"] .job-speed')).to_have_text('Waiting for data · ETA —')
            desk.consume(io.BytesIO(b'ZEDPROG {"downloaded_bytes":104857600,"total_bytes":104857600,"speed":999999,"eta":999,"status":"finished"}\n'),jid)
            page.evaluate('() => refresh()')
            expect(page.locator('[data-progress-job="'+jid+'"] .job-speed')).to_have_text('Merging / finishing · ETA —')
            assert page.evaluate('() => [eta(0),eta(61),eta(3661),eta(90000),eta(null),eta(Infinity)]')==['0s','1m 1s','1h 1m','1d 1h','—','—']
            desk.live[jid]=saved;page.evaluate('() => refresh()')
            no_overflow(page);screenshot(page,'features/queue-desktop')
            # Verify universal click busy/spinner state + faded background + clean restore
            page.evaluate("""() => {
                const orig = window.fetch;
                window.__origFetch = orig;
                window.fetch = (url, init) => {
                    if (String(url).includes('/api/hold')) {
                        return new Promise(r => setTimeout(() => r(orig(url, init)), 400));
                    }
                    return orig(url, init);
                };
            }""")
            hold_btn = page.locator('#holdToggle')
            hold_btn.click()
            expect(hold_btn).to_be_disabled()
            expect(hold_btn).to_have_attribute('aria-busy', 'true')
            expect(hold_btn).to_have_css('cursor', 'progress')
            assert hold_btn.evaluate('(el) => getComputedStyle(el, "::before").animationName') == 'zdl-spin'
            page.wait_for_function("() => parseFloat(getComputedStyle(document.querySelector('#holdToggle')).opacity) < 0.85", timeout=2000)
            expect(hold_btn).to_be_enabled(timeout=5000)
            expect(hold_btn).not_to_have_attribute('aria-busy', 'true')
            page.evaluate('() => { if (window.__origFetch) { window.fetch = window.__origFetch; delete window.__origFetch; } }')
            hold_btn.click()
            expect(hold_btn).to_have_text('Pause Queue', timeout=5000)
            page.locator('[data-page=settings]').click()
            slider=page.locator('#settingsForm [name=simultaneous_downloads]')
            expect(slider).to_have_attribute('min','1');expect(slider).to_have_attribute('max','50');expect(slider).to_have_attribute('step','1')
            slider.focus();slider.press('Home');slider.press('ArrowRight');slider.press('ArrowRight')
            expect(page.locator('#settingsSaveStatus')).to_have_text('Saved automatically')
            assert desk.get_setting('simultaneous_downloads')==3
            assert slider.evaluate('(el) => getComputedStyle(el).outlineStyle')=='none'
            for key,maximum in [('torrent_peers_global',1000),('torrent_peers_per_torrent',150)]:
                peer=page.locator('#settingsForm [name='+key+']')
                expect(peer).to_have_attribute('min','10');expect(peer).to_have_attribute('max',str(maximum));expect(peer).to_have_attribute('step','1')
                peer.focus();peer.press('End')
                expect(page.locator('#settingsSaveStatus')).to_have_text('Saved automatically')
                assert desk.get_setting(key)==maximum and desk.torrent_settings_dirty
                expect(page.locator('#value-'+key)).to_have_text(str(maximum)+' peers')
            # Pointer use must not add the old input-focus rectangle either.
            slider.click();expect(page.locator('#settingsSaveStatus')).to_have_text('Saved automatically')
            assert slider.evaluate('(el) => getComputedStyle(el).outlineStyle')=='none'
            slider.press('Home');slider.press('ArrowRight');slider.press('ArrowRight')
            expect(page.locator('#settingsSaveStatus')).to_have_text('Saved automatically')
            page.set_viewport_size({'width':1680,'height':1000});centered_settings(page)
            screenshot(page,'features/settings-desktop-light')
            page.locator('#themeBtn').click();original_theme(page,True)
            assert page.locator('#value-simultaneous_downloads').evaluate('(el) => getComputedStyle(el).color')=='rgb(242, 243, 245)'
            assert page.locator('[data-settings-tab=general]').evaluate('(el) => getComputedStyle(el).color')=='rgb(255, 255, 255)'
            assert page.locator('[data-settings-tab=general]').evaluate('(el) => getComputedStyle(el).backgroundColor')!='rgb(242, 243, 245)'
            screenshot(page,'features/settings-desktop-dark')
            page.locator('#themeBtn').click()
            # Show the normal layout while waiting for initial state, then enable controls.
            pending=[];page.route('**/api/state',lambda route:pending.append(route))
            with page.expect_request('**/api/state'):
                page.reload()
            expect(page.locator('#startup')).to_have_count(0)
            expect(page.locator('#shell')).to_be_visible()
            assert page.locator('#shell').evaluate('(el)=>el.inert')
            assert pending, 'Initial status request was not intercepted'
            pending[-1].fulfill(json=desk.snapshot());page.unroute('**/api/state')
            expect(page.locator('#shell')).to_be_visible()
            # Failed initial /api/state must unlock navigation instead of trapping #shell inert.
            fail_initial_state = True
            def route_failed_state(route):
                if fail_initial_state:
                    route.fulfill(status=503, body='Busy')
                else:
                    route.continue_()
            page.route('**/api/state', route_failed_state)
            page.reload()
            expect(page.locator('#connectionBanner')).to_be_visible(timeout=12000)
            assert not page.locator('#shell').evaluate('(el)=>el.inert')
            page.locator('[data-page=settings]').click()
            expect(page.locator('#settingsPage')).to_be_visible()
            fail_initial_state = False
            page.unroute('**/api/state', route_failed_state)
            page.locator('#retryConnectionBtn').click()
            expect(page.locator('#connectionBanner')).to_be_hidden(timeout=12000)
            expect(page.locator('#connection')).to_have_text('Connected')
            page.locator('[data-page=settings]').click()
            expect(page.locator('#settingsForm [name=simultaneous_downloads]')).to_have_value('3')
            expect(page.locator('#settingsForm [name=torrent_peers_global]')).to_have_value('1000')
            expect(page.locator('#settingsForm [name=torrent_peers_per_torrent]')).to_have_value('150')
            page.get_by_text('Telegram connection & diagnostics',exact=True).click()
            page.locator('#settingsForm [name=telegram_bot_token]').fill('123:fixture')
            page.locator('#settingsForm button.primary').click()
            expect(page.locator('#toast')).to_contain_text('Connection settings saved')
            assert desk.get_setting('telegram_bot_token')=='123:fixture'
            expect(page.locator('#settingsForm [name=telegram_bot_token]')).to_have_value('')
            # Test uses the fields currently visible, even without a separate Save click.
            page.locator('#settingsForm [name=telegram_bot_token]').fill('456:new_fixture')
            page.locator('#settingsForm [name=telegram_chat_id]').fill('-1001234')
            page.locator('#telegramTest').click()
            expect(page.locator('#toast')).to_contain_text('Connection saved; test queued')
            assert desk.get_setting('telegram_bot_token')=='456:new_fixture'
            assert desk.get_setting('telegram_chat_id')=='-1001234'
            assert not desk.get_setting('telegram_errors') and not desk.get_setting('telegram_snapshots')
            assert desk.notices.get_nowait()==(notifications.format_test_message(),None)
            assert desk.critical_notices.empty(), 'General test must not send to admin'
            page.locator('[data-settings-tab=engines]').click()
            expect(page.locator('#packageInventory')).to_contain_text('yt-dlp')
            expect(page.locator('#packageInventory')).to_contain_text('New release available')
            expect(page.locator('[data-update-package]')).to_have_count(0)
            expect(page.locator('.engine-command')).to_have_count(1)
            expect(page.locator('.engine-command code')).to_contain_text("'yt-dlp[default]'")
            expect(page.locator('.engine-command summary')).to_have_text('Update commands')
            engine_posts=[]
            page.on('request',lambda request:engine_posts.append(request.url) if request.method=='POST' and '/api/engines' in request.url else None)
            page.locator('.engine-command summary').click()
            page.evaluate('() => { window.__copied = []; Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText: async (v) => { window.__copied.push(v); } } }); document.execCommand = () => { const el = document.activeElement; window.__copied.push(el && el.value); return true; }; }')
            page.locator('[data-copy-engine]').click()
            expect(page.locator('#toast')).to_contain_text('copied')
            page.locator('.engine-command pre.copyable').click()
            assert len(page.evaluate('() => window.__copied'))>=2 and 'yt-dlp' in (page.evaluate('() => window.__copied[0]') or '')
            assert not engine_posts
            no_overflow(page)
            page.locator('.engine-command summary').click()
            expect(page.locator('#packageInventory')).not_to_contain_text('Not installed · Latest 1.32.19')
            centered_settings(page)
            expect(page.locator('.engine-table tbody tr')).to_have_count(3)
            assert all(row.bounding_box()['height']<90 for row in page.locator('.engine-table tbody tr').all())
            screenshot(page,'features/engines-desktop-light')
            page.locator('#themeBtn').click();original_theme(page,True);screenshot(page,'features/engines-desktop-dark')
            page.locator('#themeBtn').click()
            page.locator('[data-settings-tab=general]').click()
            page.locator('#globalTimezone').select_option('Europe/London')
            page.wait_for_function("() => state.settings.timezone === 'Europe/London'")
            assert desk.get_setting('timezone')=='Europe/London'
            page.locator('#globalTimezone').select_option('Asia/Kolkata')
            page.wait_for_function("() => state.settings.timezone === 'Asia/Kolkata'")
            page.locator('[data-settings-tab=platforms]').click()
            for platform in ('instagram','youtube','facebook','reddit','x','threads','other'):
                page.locator('[data-platform='+platform+']').click()
                with page.expect_response(lambda r: '/api/platforms' in r.url and r.request.method=='POST') as saved:
                    page.locator('#platformForm button[type=submit]').click()
                assert saved.value.ok,platform
                expect(page.locator('#toast')).to_contain_text('Platform defaults saved')
            assert desk.platform_settings()['instagram']['videos']=='dash'
            page.locator('[data-platform=instagram]').click()
            desk.set_setting('instagram_review_required',True)
            page.locator('#sessionForm [name=sessionid]').fill('replacement-fixture')
            with page.expect_response(lambda r: '/api/cookies' in r.url and r.request.method=='POST') as saved:
                page.locator('#sessionForm button[type=submit]').click()
            assert saved.value.ok
            assert not desk.get_setting('instagram_review_required')
            page.locator('[data-settings-tab=usage]').click()
            expect(page.locator('#usageReport svg')).to_be_visible()
            expect(page.locator('#usageReport')).to_contain_text('files.example.com')
            page.locator('#usagePeriod').select_option('yesterday')
            expect(page.locator('#usageReport svg')).to_be_visible()
            page.locator('#usagePeriod').select_option('custom')
            expect(page.locator('#usageRange')).to_be_visible()
            page.locator('#usageStart').fill('2025-01-01')
            page.locator('#usageEnd').fill('2025-01-02')
            page.locator('#usageRange button').click()
            expect(page.locator('#usageReport')).to_contain_text('2025-01-01 – 2025-01-02')
            expect(page.locator('#usageReport')).to_contain_text('Asia/Kolkata')
            page.locator('#usagePeriod').select_option('day')
            expect(page.locator('#usageRange')).to_be_hidden()
            expect(page.locator('#usageReport')).to_contain_text('files.example.com')
            screenshot(page,'features/usage-desktop')
            page.locator('[data-page=tools]').click()
            page.locator('#storiesForm [name=profile]').fill('https://www.instagram.com/s/aGlnaGxpZ2h0OjE3OTY1ODUwMDI4MTY4NjAx/')
            page.locator('#storiesForm [name=mode]').select_option('highlights')
            page.locator('#storiesForm button[type=submit]').click()
            expect(page.locator('#toast')).to_contain_text('Collection queued')
            stories=desk.rows("SELECT * FROM jobs WHERE profile_mode='highlights'")
            assert len(stories)==1 and stories[0]['url'].endswith('/stories/highlights/17965850028168601/')
            page.locator('[data-page=queue]').click()
            # Local downloads must not depend on rclone or expose cloud controls.
            remote_requests=[]
            page.route('**/api/remotes',lambda route:(remote_requests.append(route.request.url),route.fulfill(json={'remotes':[]})))
            page.locator('[data-open=downloadDialog]').first.click()
            expect(page.locator('#downloadDialog')).to_be_visible()
            expect(page.locator('#downloadForm [name=remote]')).to_have_count(0)
            expect(page.locator('#downloadForm [name=remote_path]')).to_have_count(0)
            page.mouse.click(5,5)
            expect(page.locator('#downloadDialog')).not_to_be_visible()
            assert not remote_requests, 'Local download modal fetched cloud destinations'
            page.unroute('**/api/remotes')
            # Backdrop click closes; clicking inside does not.
            page.locator('[data-open=downloadDialog]').first.click()
            page.locator('#downloadForm [data-download-step="0"]').click();expect(page.locator('#downloadDialog')).to_be_visible()
            page.mouse.click(5,5);expect(page.locator('#downloadDialog')).not_to_be_visible()
            page.locator('#themeBtn').click()
            page.set_viewport_size({'width':390,'height':844});page.evaluate('() => scrollTo(0,0)')
            no_overflow(page);screenshot(page,'features/queue-mobile-dark')
            topbar_box=page.locator('.topbar').bounding_box();sidebar_box=page.locator('.sidebar').bounding_box()
            assert topbar_box['y']<sidebar_box['y'] and sidebar_box['height']<=72, (topbar_box,sidebar_box)
            expect(page.locator('.top-brand')).to_be_visible();expect(page.locator('.sidebar .brand-row')).to_be_hidden()
            expect(page.locator('[data-queue-lane=base]')).to_have_text('General')
            lane_widths=page.locator('.lane-tabs button').evaluate_all('(els)=>els.map(e=>e.getBoundingClientRect().width)')
            assert len(lane_widths)==3 and max(lane_widths)-min(lane_widths)<=2, lane_widths
            assert page.locator('#jobs [data-select-job]').first.evaluate('(el)=>getComputedStyle(el).backgroundColor')!='rgb(255, 255, 255)'
            assert page.locator('[data-filter=all]').evaluate('(el)=>parseFloat(getComputedStyle(el).borderTopLeftRadius)')<=8
            assert page.locator('.stats strong').first.evaluate('(el)=>parseFloat(getComputedStyle(el).fontSize)')>=25
            assert page.locator('#queuePage .page-heading>button').bounding_box()['width']>=350
            assert page.locator('[data-filter=all]').evaluate('(el)=>parseFloat(getComputedStyle(el).fontSize)')>=12
            assert page.locator('#pauseAll').bounding_box()['height']<=36
            assert page.locator('#pauseAll').evaluate('(el)=>getComputedStyle(el).color')=='rgb(255, 255, 255)'
            page.locator('[data-open=downloadDialog]').first.click()
            expect(page.locator('#downloadDialog')).to_be_visible()
            expect(page.locator('#downloadForm h2')).to_have_count(0)
            step_boxes=page.locator('#downloadForm [data-download-step]').evaluate_all('(els)=>els.map(e=>{const r=e.getBoundingClientRect();return {x:r.x,y:r.y,w:r.width}})')
            assert len(step_boxes)==2 and abs(step_boxes[0]['y']-step_boxes[1]['y'])<2 and step_boxes[1]['x']>step_boxes[0]['x'], step_boxes
            screenshot(page,'features/download-mobile-dark')
            no_overflow(page);page.mouse.click(2,2);expect(page.locator('#downloadDialog')).not_to_be_visible()
            page.locator('[data-page=settings]').click();page.locator('[data-settings-tab=general]').click()
            page.evaluate('() => scrollTo(0,0)');no_overflow(page);centered_settings(page);original_theme(page,True)
            range_rights=page.locator('#generalSettingGroups .range-head .row-actions').evaluate_all('(els)=>els.map(e=>Math.round(e.getBoundingClientRect().right))')
            assert len(range_rights)>=5 and max(range_rights)-min(range_rights)<=4, range_rights
            screenshot(page,'features/settings-mobile-dark')
            page.locator('[data-settings-tab=engines]').click()
            expect(page.locator('.engine-table tbody tr')).to_have_count(3)
            page.evaluate('() => scrollTo(0,0)');no_overflow(page);centered_settings(page);screenshot(page,'features/engines-mobile-dark')
            page.locator('.engine-command summary').click();no_overflow(page)
            # Polling can replace rows between separate locator measurements.
            # Capture every cell in one browser task so detached nodes cannot race.
            cells=page.locator('.engine-table tbody tr').evaluate_all(
                "rows => rows.map(row => ['Installed','Latest'].map(label => {const r=row.querySelector('[data-label='+label+']').getBoundingClientRect();return {x:r.x,width:r.width}}))")
            for installed,latest in cells:
                assert installed['width']>=80 and latest['width']>=80
                assert installed['x']+installed['width']<=latest['x'], 'Installed/latest labels overlap on mobile'
            screenshot(page,'features/engine-commands-mobile-dark')
            page.locator('.engine-command summary').click()
            # Missing Playwright is repairable; combined commands require all updates.
            inventory_response=page.request.get(f'http://127.0.0.1:{site.server_port}/api/engines').json()
            missing={**inventory_response,'packages':[dict(p,version='Not installed',has_update=False,command=maintenance.engine_command('playwright')) if p['name']=='playwright' else p for p in inventory_response['packages']],'all_command':''}
            page.route('**/api/engines?check=1',lambda route:route.fulfill(json=missing))
            page.locator('#loadPackages').click()
            expect(page.locator('.engine-command summary').filter(has_text='Install commands')).to_have_count(1)
            expect(page.locator('#packageInventory')).to_contain_text('install-browser.sh --installed')
            assert not engine_posts
            all_updates={**inventory_response,'packages':[dict(p,has_update=True,command=maintenance.engine_command(p['name'])) if p['name'] in maintenance.UPDATES else p for p in inventory_response['packages']],'all_command':maintenance.engine_command('all')}
            page.unroute('**/api/engines?check=1');page.route('**/api/engines?check=1',lambda route:route.fulfill(json=all_updates))
            page.locator('#loadPackages').click()
            expect(page.locator('.engine-command summary').filter(has_text='Update all three')).to_have_count(1)
            assert not engine_posts
            page.unroute('**/api/engines?check=1')

            page.route('**/api/system',lambda r:r.fulfill(json={'cpu_percent':95,'cores':4,'memory':{'total':2147483648,'used':1610612736,'available':536870912,'free':104857600,'buffers_cache':900000000,'percent':75},'swap':{'total':0,'used':0,'percent':0},'system_disk':{'total':32000000000,'used':6400000000,'percent':20},'ssd':None,'temperature_c':83,'uptime_seconds':3600,'load':[1,1,1],'sampled_at':time.time()}))
            page.locator('[data-settings-tab=system]').click()
            assert page.locator('.system-panel').bounding_box()['y']<page.locator('#rebootForm').bounding_box()['y']
            expect(page.locator('#systemGauges')).to_contain_text('used /')
            expect(page.locator('#systemGauges')).to_contain_text('free')
            expect(page.locator('#systemGauges')).not_to_contain_text('reclaimable')
            expect(page.locator('#systemGauges')).not_to_contain_text('claimable')
            expect(page.locator('#systemGauges .ring-value')).to_have_text(['95%','75%','20%','83°C'])
            expect(page.locator('.usage-ring[data-level=critical]')).to_have_count(1)
            expect(page.locator('.usage-ring[data-level=warning]')).to_have_count(1)
            gauge_boxes=page.locator('#systemGauges .gauge-card').evaluate_all('(els)=>els.slice(0,2).map(e=>{const r=e.getBoundingClientRect();return {x:r.x,y:r.y,w:r.width};})')
            assert len(gauge_boxes)==2 and abs(gauge_boxes[0]['y']-gauge_boxes[1]['y'])<=4 and gauge_boxes[1]['x']>gauge_boxes[0]['x'], gauge_boxes
            page.evaluate('() => scrollTo(0,0)');no_overflow(page);screenshot(page,'features/system-mobile-dark')
            # Actual file toolbar and destructive dialog, desktop/mobile and light/dark.
            for width,dark in [(1360,False),(1360,True),(390,False),(390,True)]:
                page.set_viewport_size({'width':width,'height':940 if width>760 else 844})
                if page.locator('body').evaluate('(el)=>el.classList.contains("dark")')!=dark:
                    if width>760:page.locator('#themeBtn').click()
                    else:
                        page.locator('[data-page=settings]').click()
                        page.locator('[data-settings-tab=account]').click()
                        page.locator('[data-theme]').click()
                page.locator('[data-page=files]').click()
                page.locator('[data-file-view=list]').click()
                folder=page.locator('#fileList [data-file-folder="Travel photos"]')
                expect(folder).to_be_visible()
                muted='rgb(165, 169, 180)' if dark else 'rgb(108, 114, 108)'
                assert folder.locator('span').first.evaluate('(el)=>getComputedStyle(el).color')==muted
                page.locator('#fileSort').select_option('name-asc')
                for selector in ['#fileSort','#filePageSize']:
                    select=page.locator(selector)
                    style=select.evaluate('(el)=>{const s=getComputedStyle(el);return [s.appearance,s.textAlign,s.paddingLeft,s.paddingRight,s.textIndent];}')
                    assert style==['none','left','10px','30px','0px'],style
                page.locator('[data-file-view=grid]').click()
                expect(page.locator('.file-thumb.placeholder>span')).to_have_count(1)
                assert page.locator('.file-thumb.placeholder>span').evaluate('(el)=>getComputedStyle(el).color')==muted
                no_overflow(page);page.evaluate('() => scrollTo(0,0)')
                screenshot(page,f'features/files-{width}-{"dark" if dark else "light"}')
                page.locator('#fileList [data-file-folder="Travel photos"]').click()
                page.locator('#deleteFolder').click();expect(page.locator('#messageDialog')).to_be_visible()
                button=page.locator('#messageAccept')
                expect(button).to_have_class(__import__('re').compile('danger'))
                assert button.evaluate('(el)=>getComputedStyle(el).color')=='rgb(255, 255, 255)'
                assert button.evaluate('(el)=>getComputedStyle(el).backgroundColor')=='rgb(181, 61, 69)'
                button.hover();page.wait_for_timeout(200)
                assert button.evaluate('(el)=>getComputedStyle(el).color')=='rgb(255, 255, 255)'
                screenshot(page,f'features/confirm-{width}-{"dark" if dark else "light"}')
                page.locator('#messageCancel').click();page.locator('#filesUp').click()
            page.locator('[data-page=settings]').click()
            page.route('**/api/state',lambda r:r.abort())
            page.evaluate('async () => { await refresh(); await refresh(); }');expect(page.locator('#connection')).to_have_class(__import__('re').compile('offline'))
            assert page.locator('#connection').evaluate('(el) => getComputedStyle(el).color')=='rgb(255, 148, 117)'
            page.unroute('**/api/state');page.evaluate('() => refresh()')
            expect(page.locator('#connection')).not_to_have_class(__import__('re').compile('offline'))
            assert page.locator('#connection').evaluate('(el) => getComputedStyle(el).color')=='rgb(105, 215, 165)'
            # New controls keep the existing palette and work in the real DOM.
            page.locator('[data-settings-tab=system]').click()
            page.locator('#showProcesses').check()
            expect(page.locator('#processList table')).to_be_visible()
            assert page.locator('#processList [data-stop-task]').count()==0
            import io,job_logs
            diagnostic_id=desk.add_jobs({'urls':['https://example.com/diagnostic.mp4']})['ids'][0]
            desk.consume(io.BytesIO(b'[debug] ffmpeg command line: ffmpeg -i input output.mp4\nERROR: Invalid argument\n'+b'traceback frame\n'*100),diagnostic_id)
            desk.update_job(diagnostic_id,status='error',last_error='ERROR: Invalid argument',detail='Needs attention')
            diagnostic_response=page.request.get(f'http://127.0.0.1:{site.server_port}/api/job/log?id='+diagnostic_id)
            assert diagnostic_response.status==200
            assert 'ffmpeg command line' in diagnostic_response.text()
            import urllib.request,urllib.error
            try:urllib.request.urlopen(f'http://127.0.0.1:{site.server_port}/api/job/log?id='+diagnostic_id)
            except urllib.error.HTTPError as exc:assert exc.code==401
            else:raise AssertionError('Diagnostic log accessible without login')
            page.locator('[data-settings-tab=activity]').click()
            expect(page.locator('#activityList .activity-entry').first).to_be_visible()
            assert page.locator('#activityList .activity-title').first.evaluate('(e)=>getComputedStyle(e).fontWeight')=='500'
            page.locator('#activityQuery').fill('no-such-fixture-event')
            page.locator('#activitySearch button[type=submit]').click()
            expect(page.locator('#activityList')).to_contain_text('No matching activity')
            page.locator('#activityQuery').fill('')
            page.locator('#refreshActivity').click()
            expect(page.locator('#activityList .activity-entry').first).to_be_visible()
            page.locator('#activityList summary').first.click()
            expect(page.locator('#activityList .activity-entry[open] pre')).to_be_visible()
            expect(page.locator('#activityList .activity-entry[open]')).to_contain_text('Invalid argument')
            expect(page.locator('#activityList .activity-entry[open] a[download]')).to_be_visible()
            no_overflow(page);screenshot(page,'features/activity')
            original_viewport=page.viewport_size
            for width in (390,1280):
                page.set_viewport_size({'width':width,'height':850})
                page.evaluate('(id)=>showDetail(id)',diagnostic_id)
                expect(page.locator('#detailDialog .diagnostic-log-link')).to_be_visible()
                geometry=page.locator('#detailDialog').evaluate('''(dialog)=>{
                    const link=dialog.querySelector('.diagnostic-log-link').getBoundingClientRect();
                    const log=dialog.querySelector('pre.log').getBoundingClientRect();
                    const title=dialog.querySelector('.diagnostic-log-link').previousElementSibling.getBoundingClientRect();
                    return {linkBottom:link.bottom,logTop:log.top,titleBottom:title.bottom,linkTop:link.top,scroll:dialog.scrollWidth,client:dialog.clientWidth};
                }''')
                assert geometry['linkBottom']<=geometry['logTop'] and geometry['titleBottom']<=geometry['linkTop'] and geometry['scroll']<=geometry['client'],geometry
                page.locator('#detailDialog [data-close]').click()
            page.set_viewport_size(original_viewport)
            pending_cloud=[]
            page.route('**/api/remotes',lambda route:pending_cloud.append(route))
            with page.expect_request('**/api/remotes'):
                page.locator('[data-settings-tab=backup]').click()
            page.locator('[data-cloud-tab=downloads]').click()
            expect(page.locator('#remoteDownloadForm')).to_be_visible()
            expect(page.locator('#remoteDownloadForm button[type=submit]')).to_be_disabled()
            expect(page.locator('#remoteDownloadEmpty')).to_be_visible()
            page.route('**/api/remotes',lambda route:route.fulfill(json={'remotes':['fixture-drive'],'pending':[]}))
            page.locator('[data-cloud-tab=remotes]').click()
            page.locator('#refreshRemotes').click()
            page.locator('[data-cloud-tab=downloads]').click()
            expect(page.locator('#remoteDownloadForm [name=remote]')).to_have_value('fixture-drive')
            assert len(pending_cloud)==1
            with page.expect_response('**/api/remotes') as old_cloud_response:
                pending_cloud[0].fulfill(json={'remotes':[],'pending':[]})
            old_cloud_response.value.finished()
            page.evaluate('() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))')
            expect(page.locator('#remoteDownloadForm [name=remote]')).to_have_value('fixture-drive')
            expect(page.locator('#remoteDownloadForm button[type=submit]')).to_be_enabled()
            page.route('**/api/remotes/browse?*',lambda route:route.fulfill(json={'remote':'fixture-drive','path':'Videos' if 'path=Videos' in route.request.url else '', 'folders':[] if 'path=Videos' in route.request.url else ['Videos']}))
            page.locator('#remoteDownloadBrowse').click()
            expect(page.locator('#remoteMkdir')).to_be_visible()
            page.locator('[data-remote-folder="Videos"]').click()
            expect(page.locator('#remoteLocation')).to_have_text('fixture-drive:/Videos')
            page.locator('#remoteChoose').click()
            expect(page.locator('#remoteDownloadForm [name=remote_path]')).to_have_value('Videos')
            cloud_submissions=[]
            def cloud_submit(route):
                cloud_submissions.append(route.request.post_data_json)
                route.fulfill(json={'ids':['cloud-fixture'],'skipped':0})
            page.route('**/api/jobs',cloud_submit)
            page.locator('#remoteDownloadForm [name=urls]').fill('notes https://example.com/video https://example.com/video')
            expect(page.locator('#remoteLinkCount')).to_have_text('1 link')
            page.locator('#remoteDownloadForm button[type=submit]').click()
            expect(page.locator('#remoteDownloadResult')).to_contain_text('1 cloud download(s) queued')
            assert len(cloud_submissions)==1
            assert cloud_submissions[0]['remote']=='fixture-drive' and cloud_submissions[0]['remote_path']=='Videos'
            assert cloud_submissions[0]['urls']==['https://example.com/video']
            assert cloud_submissions[0]['quality']=='best' and cloud_submissions[0]['container']=='mp4'
            page.unroute('**/api/jobs');page.unroute('**/api/remotes/browse?*');page.unroute('**/api/remotes')
            # Import and browse a real isolated remote; verify copy/stream form payloads
            # without starting storage workers before the thumbnail regressions below.
            cloud_root=root/'cloud-ui';cloud_root.mkdir();(cloud_root/'Movie.mp4').write_bytes(b'fixture movie')
            config=('[ui-drive]\ntype = alias\nremote = '+str(cloud_root)+'\n').encode()
            page.locator('[data-cloud-tab=remotes]').click()
            page.locator('#importRemote').click()
            page.locator('#remoteImportForm [name=config]').set_input_files({'name':'rclone.conf','mimeType':'text/plain','buffer':config})
            page.locator('#remoteImportForm button[type=submit]').click()
            expect(page.locator('#remoteImportDialog')).not_to_be_visible()
            expect(page.locator('#remoteList')).to_contain_text('ui-drive')
            page.locator('[data-cloud-tab=files]').click()
            expect(page.locator('#cloudFiles')).to_contain_text('Movie.mp4')
            page.locator('#cloudMkdir').click();page.locator('#messageInput').fill('Copies');page.locator('#messageAccept').click()
            expect(page.locator('#cloudFiles')).to_contain_text('Copies')
            page.locator('#cloudSearch').fill('absent');expect(page.locator('#cloudFiles')).to_contain_text('No matching')
            page.locator('#cloudSearch').fill('Movie')
            page.locator('[data-cloud-copy]').click()
            expect(page.locator('#cloudCopySource')).to_have_text('ui-drive:Movie.mp4')
            page.locator('#cloudCopyBrowse').click();page.locator('[data-remote-folder="Copies"]').click();page.locator('#remoteChoose').click()
            copies=[]
            def copy_submit(route):
                copies.append(route.request.post_data_json);route.fulfill(json={'id':'copy-fixture'})
            page.route('**/api/remotes/copy',copy_submit)
            page.locator('#cloudCopyForm button[type=submit]').click()
            expect(page.locator('#cloudCopyDialog')).not_to_be_visible()
            assert copies==[{'remote':'ui-drive','path':'Movie.mp4','directory':False,'target_remote':'ui-drive','target_path':'Copies/Movie.mp4'}]
            page.unroute('**/api/remotes/copy')
            streaming={'running':False,'readers':0,'error':'','urls':{},'addresses':['0.0.0.0','127.0.0.1'],'settings':{'remote':'ui-drive','path':'','address':'127.0.0.1','http_port':8090,'webdav_port':8091,'buffer_mib':64,'username':'viewer'}}
            stream_submissions=[]
            def stream_route(route):
                if route.request.method=='POST':
                    data=route.request.post_data_json;stream_submissions.append(data)
                    streaming['running']=data.get('action')!='stop'
                    if streaming['running']:
                        streaming['settings'].update({k:v for k,v in data.items() if k!='password'})
                        streaming['urls']={'http':'http://192.168.1.7:8090/','webdav':'http://192.168.1.7:8091/','ftp':'ftp://192.168.1.7:2121/'}
                    else:streaming['urls']={}
                route.fulfill(json=streaming)
            page.route('**/api/remotes/serve',stream_route)
            page.locator('[data-cloud-tab=streaming]').click()
            expect(page.locator('#streamForm [name=username]')).to_have_value('viewer')
            expect(page.locator('#streamForm [name=address]')).to_have_value('0.0.0.0')
            expect(page.locator('#streamForm [name=protocol]')).to_have_value('both')
            page.locator('#streamForm [name=protocol]').select_option('ftp')
            expect(page.locator('#streamForm [name=http_port]')).to_be_disabled()
            expect(page.locator('#streamForm [name=ftp_port]')).to_be_visible()
            page.locator('#streamForm [name=protocol]').select_option('http')
            expect(page.locator('#streamForm [name=ftp_port]')).to_be_disabled()
            page.locator('#streamForm [name=protocol]').select_option('webdav')
            expect(page.locator('#streamForm [name=webdav_port]')).to_be_visible()
            page.locator('#streamForm [name=protocol]').select_option('all')
            page.locator('#streamForm [name=password]').fill('fixture-password-123')
            page.locator('#streamForm [name=buffer_mib]').focus();page.keyboard.press('ArrowRight')
            expect(page.locator('#streamBufferLabel')).to_have_text('72 MiB')
            page.locator('#startRemoteServer').click()
            expect(page.locator('#streamStatus')).to_contain_text('Running')
            expect(page.locator('#streamStatus')).to_contain_text('viewer')
            expect(page.locator('#streamStatus')).to_contain_text('WebDAV 8091')
            expect(page.locator('#streamStatus')).to_contain_text('FTP 2121')
            expect(page.locator('#streamStatus')).to_contain_text('8110–8129')
            assert stream_submissions[0]['protocol']=='all'
            expect(page.locator('#streamStatus')).to_contain_text('VLC')
            expect(page.locator('#streamForm [name=password]')).to_have_value('')
            assert stream_submissions[0]['buffer_mib']==72 and stream_submissions[0]['remote']=='ui-drive'
            page.locator('[data-cloud-tab=files]').click()
            expect(page.locator('#cloudFiles a')).to_have_attribute('href','http://192.168.1.7:8090/Movie.mp4')
            no_overflow(page);screenshot(page,'features/cloud-browse-mobile-dark')
            page.locator('[data-cloud-tab=streaming]').click();page.locator('#stopRemoteServer').click()
            expect(page.locator('#streamStatus')).to_contain_text('Stopped')
            assert stream_submissions[-1]=={'action':'stop'}
            page.unroute('**/api/remotes/serve')
            page.locator('[data-cloud-tab=backups]').click()
            expect(page.locator('#backupForm')).to_be_visible()
            expect(page.locator('#backupMode')).to_have_value('once')
            expect(page.locator('#backupSchedule')).to_be_hidden()
            page.locator('#backupForm [name=archive_format]').select_option('7z')
            expect(page.locator('#backupPasswordFields')).to_be_visible()
            page.locator('#backupForm [name=archive_format]').select_option('tar.gz')
            expect(page.locator('#backupPasswordFields')).to_be_hidden()
            page.locator('#backupMode').select_option('scheduled')
            page.locator('#backupForm [name=repeat]').select_option('weekly')
            expect(page.locator('#backupForm [name=weekday]')).to_be_visible()
            no_overflow(page);screenshot(page,'features/cloud-mobile-dark')
            backup_requests=[]
            page.route('**/api/backups/start',lambda route:(backup_requests.append(route.request.post_data_json),route.fulfill(json={'id':'fixture-backup'})))
            page.locator('#backupMode').select_option('once')
            page.locator('#backupForm [name=archive_format]').select_option('7z')
            page.locator('#backupForm [name=archive_password]').fill('fixture-backup-password')
            page.locator('#backupForm [name=archive_password_confirm]').fill('fixture-backup-password')
            page.locator('#backupNow').click()
            expect(page.locator('#backupForm [name=archive_password]')).to_have_value('')
            assert backup_requests[0]['archive_format']=='7z' and backup_requests[0]['password']=='fixture-backup-password'
            page.unroute('**/api/backups/start')
            page.route('**/api/tasks',lambda route:route.fulfill(json={'tasks':[{'id':'fixture','kind':'backup','status':'running','detail':'Uploading archive','bytes':1048576,'speed':524288,'progress':42,'phase':'Uploading'}]}))
            page.evaluate('()=>pollTasks()')
            expect(page.locator('#backupTasks [role=progressbar]')).to_have_attribute('aria-valuenow','42')
            expect(page.locator('#backupTasks strong')).to_have_text('Backup · Running')
            no_overflow(page);screenshot(page,'features/backup-progress-mobile')
            page.unroute('**/api/tasks')
            page.locator('[data-cloud-tab=remotes]').click()
            page.locator('#newCryptRemote').click()
            expect(page.locator('#remoteConfigDialog')).to_be_visible()
            expect(page.locator('#remoteConfigForm [name=provider]')).to_have_value('crypt')
            expect(page.locator('#remoteWizardTitle')).to_have_text('Add encrypted remote')
            no_overflow(page);screenshot(page,'features/encrypted-remote-wizard')
            page.locator('#remoteConfigDialog [data-close]').first.click()
            page.locator('[data-page=queue]').click()
            page.locator('[data-open=downloadDialog]').first.click()
            page.locator('#downloadForm [name=urls]').fill('noise https://example.com/a https://example.com/a and text https://example.com/b.')
            expect(page.locator('#linkCount')).to_have_text('2 links')
            page.locator('#downloadDialog [data-close]').click()
            page.locator('[data-page=files]').click()
            # Rename folders without changing covers/files; explorer history and search.
            explorer=desk.root/'Explorer fixture';explorer.mkdir();(explorer/'kept.txt').write_bytes(b'kept')
            page.locator('#refreshFiles').click()
            page.locator('[data-rename-folder="Explorer fixture"]').click()
            page.locator('#organizeForm [name=name]').fill('Renamed fixture')
            page.locator('#organizeSubmit').click();expect(page.locator('#organizeDialog')).not_to_be_visible()
            assert (desk.root/'Renamed fixture/kept.txt').read_bytes()==b'kept'
            page.locator('#fileList [data-file-folder="Renamed fixture"]').click()
            expect(page.locator('#filePath')).to_contain_text('Renamed fixture')
            expect(page.locator('#fileList')).to_contain_text('kept.txt')
            page.locator('#filesBack').click();expect(page.locator('#fileList [data-file-folder="Renamed fixture"]')).to_be_visible()
            page.locator('#filesForward').click();expect(page.locator('#fileList')).to_contain_text('kept.txt')
            page.locator('#filePath [data-file-folder=""]').click()
            page.locator('#fileSearch').fill('Renamed fixture')
            expect(page.locator('#filesCount')).to_have_text('1 items')
            page.locator('#fileSearch').fill('');expect(page.locator('#fileList [data-file-folder="Travel photos"]')).to_be_visible()
            folder_boxes=page.locator('#fileList .file-card').evaluate_all('(els)=>els.slice(0,2).map(el=>{const r=el.getBoundingClientRect();return {x:r.x,y:r.y,w:r.width}})')
            assert len(folder_boxes)==2 and abs(folder_boxes[0]['y']-folder_boxes[1]['y'])<2 and folder_boxes[1]['x']>folder_boxes[0]['x'], folder_boxes
            no_overflow(page);screenshot(page,'features/explorer-mobile-dark')
            # Pagination and sort state preserved across Back, Forward, Up, Breadcrumb, and browser Back.
            paged=desk.root/'Paged parent';paged.mkdir()
            for i in range(1,27):
                sub=paged/f'Dir-{i:02d}';sub.mkdir();f=sub/f'file-{i:02d}.txt';f.write_bytes(b'x'*i)
                os.utime(sub,(1700000000+i*10,1700000000+i*10))
            page.locator('#refreshFiles').click()
            page.locator('#fileList [data-file-folder="Paged parent"]').click()
            expect(page.locator('#filesPageInfo')).to_have_text('Page 1 of 2')
            for sort_val in ('date-desc','name-asc','size-desc'):
                page.locator('#fileSort').select_option(sort_val)
                expect(page.locator('#filesPageInfo')).to_have_text('Page 1 of 2')
                page.locator('#filesNext').click()
                expect(page.locator('#filesPageInfo')).to_have_text('Page 2 of 2')
                first_sub=page.locator('#fileList [data-file-folder]').first
                sub_rel=first_sub.get_attribute('data-file-folder')
                first_sub.click()
                expect(page.locator('#filePath')).to_contain_text(sub_rel.split('/')[-1])
                page.locator('#filesBack').click()
                expect(page.locator('#filesPageInfo')).to_have_text('Page 2 of 2')
                expect(page.locator('#fileSort')).to_have_value(sort_val)
                page.locator('#filesForward').click()
                expect(page.locator('#filePath')).to_contain_text(sub_rel.split('/')[-1])
                page.locator('#filesUp').click()
                expect(page.locator('#filesPageInfo')).to_have_text('Page 2 of 2')
                page.locator('#fileList [data-file-folder]').first.click()
                expect(page.locator('#filePath')).to_contain_text(sub_rel.split('/')[-1])
                page.locator('#filePath [data-file-folder="Paged parent"]').click()
                expect(page.locator('#filesPageInfo')).to_have_text('Page 2 of 2')
                page.locator('#fileList [data-file-folder]').first.click()
                expect(page.locator('#filePath')).to_contain_text(sub_rel.split('/')[-1])
                page.go_back()
                expect(page.locator('#filesPageInfo')).to_have_text('Page 2 of 2')
                expect(page.locator('#fileSort')).to_have_value(sort_val)
            # Changing sort inside child folder still restores parent page and prior sort via Back.
            page.locator('#fileSort').select_option('name-asc')
            expect(page.locator('#filesPageInfo')).to_have_text('Page 1 of 2')
            page.locator('#filesNext').click()
            expect(page.locator('#filesPageInfo')).to_have_text('Page 2 of 2')
            page.locator('#fileList [data-file-folder]').first.click()
            page.locator('#fileSort').select_option('size-desc')
            page.locator('#filesBack').click()
            expect(page.locator('#filesPageInfo')).to_have_text('Page 2 of 2')
            expect(page.locator('#fileSort')).to_have_value('name-asc')
            page.locator('#fileSort').select_option('date-desc')
            page.locator('#filePath [data-file-folder=""]').click()
            expect(page.locator('#fileList [data-file-folder="Travel photos"]')).to_be_visible()
            upload_chunks=[]
            def capture_upload(request):
                if request.url.endswith('/api/files/upload') and request.headers.get('content-type')=='application/octet-stream':
                    upload_chunks.append((int(request.headers['x-zedair-offset']),len(request.post_data_buffer)))
            page.on('request',capture_upload)
            binary=bytes(range(256))*(4*1024*1024//256)+b'final chunk'
            page.locator('#uploadFiles').set_input_files([
                {'name':'fixture.txt','mimeType':'text/plain','buffer':b'uploaded bytes'},
                {'name':'binary.bin','mimeType':'application/octet-stream','buffer':binary},
                {'name':'empty.txt','mimeType':'text/plain','buffer':b''}])
            expect(page.locator('#uploadProgress .upload-row span')).to_have_text([re.compile(r'^Uploaded · .+/s average$'),re.compile(r'^Uploaded · .+/s average$'),'Uploaded'])
            expect(page.locator('#uploadFiles')).to_be_enabled()
            assert (desk.root/'fixture.txt').read_bytes()==b'uploaded bytes'
            assert (desk.root/'binary.bin').read_bytes()==binary and (desk.root/'empty.txt').stat().st_size==0
            assert upload_chunks==[(0,14),(0,4*1024*1024),(4*1024*1024,11)],upload_chunks
            page.remove_listener('request',capture_upload)
            page.locator('[data-select-file="fixture.txt"]').check()
            page.locator('#deleteSelected').click();page.locator('#messageAccept').click()
            expect(page.locator('[data-select-file="fixture.txt"]')).to_have_count(0)
            assert not (desk.root/'fixture.txt').exists()
            # Visible videos acquire real thumbnails without a folder reload, in both views.
            import subprocess
            video=desk.root/'preview.mp4'
            subprocess.run(['ffmpeg','-nostdin','-v','error','-f','lavfi','-i','color=blue:size=96x64:duration=1','-c:v','libx264','-threads','1',str(video)],check=True)
            original_video=video.read_bytes()
            page.locator('[data-file-view=list]').click();page.locator('#refreshFiles').click()
            tile=page.locator('[data-preview-file="preview.mp4"]')
            expect(tile).to_be_visible();expect(tile.locator('img')).to_have_count(0)
            maintenance_thread=threading.Thread(target=desk.tasks.loop,daemon=True)
            desk.threads.append(maintenance_thread);maintenance_thread.start()
            expect(tile.locator('img')).to_be_visible(timeout=15000)
            page.wait_for_function("() => document.querySelector('[data-preview-file=\"preview.mp4\"] img')?.naturalWidth > 0")
            assert video.read_bytes()==original_video
            page.locator('[data-file-view=grid]').click()
            expect(tile.locator('img')).to_be_visible()
            no_overflow(page);screenshot(page,'features/video-preview-mobile-dark')
            # Duplicate detection & cleanup run inside Settings -> Cleaner cleanly off-thread.
            for name in ('duplicate-a.bin','duplicate-b.bin'):(desk.root/name).write_bytes(b'identical fixture bytes')
            page.locator('[data-page=settings]').click();page.locator('[data-settings-tab=storage]').click()
            expect(page.locator('#thumbnailTasks')).not_to_be_visible()
            page.locator('#thumbnailQueueLabel').click();expect(page.locator('#thumbnailTasks')).to_be_visible()
            page.evaluate('() => pollTasks()');expect(page.locator('#thumbnailTasks')).to_be_visible()
            page.locator('#thumbnailQueueLabel').click()
            page.locator('[data-settings-tab=cleaner]').click()
            page.locator('#cleanerScan').click()
            expect(page.locator('#cleanerStatus')).to_contain_text('matches',timeout=15000)
            page.locator('#cleanerKeepOldest').click()
            expect(page.locator('#cleanerDelete')).to_be_enabled()
            page.locator('#cleanerDelete').click();page.locator('#messageAccept').click()
            expect(page.locator('#toast')).to_contain_text('Deleted',timeout=15000)
            page.wait_for_function('() => true')
            assert len(list(desk.root.glob('duplicate-*.bin')))==1
            page.locator('[data-cleaner-mode=cache]').click()
            expect(page.locator('#cleanerCachePanel')).to_contain_text('Safe Caches')
            page.locator('[data-cleaner-mode=duplicates]').click()
            page.locator('[data-settings-tab=about]').click()
            expect(page.locator('#aboutGrid')).to_contain_text('v'+desk.snapshot()['version'])
            # One selection of 20 files: sequential additions, skip/fresh-copy prompts and error continuation.
            submitted=[];torrent_rows={};removals=[]
            old_folder=desk.root/'Torrents';old_folder.mkdir(exist_ok=True);(old_folder/'preserved.bin').write_bytes(b'old torrent data')
            def batch_rpc(method,args=None):
                args=args or {}
                if method=='torrent-add':
                    number=int(base64.b64decode(args['metainfo'])[1:-1])
                    if not removals or number!=2:submitted.append(number)
                    if number==3:raise ValueError('Broken torrent fixture')
                    key=f'{0 if number in (1,2) else number:040x}'
                    if key in torrent_rows:return {'torrent-duplicate':dict(torrent_rows[key])}
                    torrent_rows[key]={'id':number+1,'hashString':key,'name':'Fixture '+str(number),'downloadDir':args['download-dir']}
                    return {'torrent-added':dict(torrent_rows[key])}
                if method=='torrent-get':return {'torrents':[dict(v) for k,v in torrent_rows.items() if not args.get('ids') or k in args['ids']]}
                if method=='torrent-remove':
                    removals.append(args);torrent_rows.pop(args['ids'][0],None)
                return {}
            original_rpc=desk.rpc.call;desk.rpc.call=batch_rpc
            try:
                page.evaluate('() => hideToast()');page.locator('[data-page=torrents]').click()
                page.locator('[data-open=torrentDialog]').first.click()
                picker=page.locator('#torrentForm [name=torrent]');expect(picker).to_have_attribute('multiple','')
                files=[{'name':f'item-{i}.torrent','mimeType':'application/x-bittorrent','buffer':b'd'+str(i).encode()+b'e'} for i in range(21)]
                picker.set_input_files(files);page.locator('#torrentForm button[type=submit]').click()
                expect(page.locator('#toast')).to_contain_text('up to 20');assert not submitted
                page.evaluate('() => hideToast()');picker.set_input_files(files[:20])
                expect(page.locator('#torrentFileCount')).to_contain_text('20 files selected')
                page.locator('#torrentForm button[type=submit]').click()
                expect(page.locator('#messageDialog')).to_be_visible();expect(picker).to_be_disabled()
                assert submitted==[0,1],submitted
                page.locator('#messageCancel').click()
                expect(page.locator('#torrent-batch-1')).to_contain_text('Skipped')
                expect(page.locator('#messageDialog')).to_be_visible()
                expect(page.locator('#messageText')).to_contain_text('kept untouched')
                assert submitted==[0,1,2],submitted
                page.locator('#messageAccept').click()
                expect(page.locator('#torrent-batch-19')).to_contain_text('Added to download queue')
                expect(picker).to_be_enabled()
                assert submitted==list(range(20)),submitted
                expect(page.locator('.torrent-batch-row[data-status=done]')).to_have_count(18)
                expect(page.locator('#torrent-batch-3')).to_contain_text('Broken torrent fixture')
                assert len(removals)==1 and removals[0]['delete-local-data'] is False
                assert (old_folder/'preserved.bin').read_bytes()==b'old torrent data'
                no_overflow(page);screenshot(page,'features/torrent-batch-mobile-dark')
                page.locator('#torrentDialog [data-close]').click()
                torrent_rows.clear()
                complete={'hashString':'a'*40,'name':'Complete','downloadDir':str(old_folder),
                          'status':0,'percentDone':1,'metadataPercentComplete':1,'totalSize':16,
                          'haveValid':16,'leftUntilDone':0,'error':0}
                torrent_rows['a'*40]=complete
                torrent_rows['b'*40]=dict(complete,hashString='b'*40,status=6)
                page.evaluate('() => hideToast()')
                page.locator('#removeCompletedTorrents').click()
                expect(page.locator('#messageText')).to_contain_text('downloaded files stay')
                page.locator('#messageCancel').click()
                assert len(torrent_rows)==2
                page.locator('#removeCompletedTorrents').click()
                page.locator('#messageAccept').click()
                expect(page.locator('#toast')).to_contain_text('Removed 1 completed')
                assert set(torrent_rows)=={'b'*40}
                assert removals[-1]=={'ids':['a'*40],'delete-local-data':False}
                assert (old_folder/'preserved.bin').read_bytes()==b'old torrent data'
                expect(page.locator('#removeCompletedTorrents')).to_be_enabled()
                no_overflow(page)
            finally:desk.rpc.call=original_rpc
            assert not errors,errors
            # Torrent details stay aligned with long file/tracker names on mobile and desktop.
            page.route('**/api/torrent?id=layout-fixture',lambda r:r.fulfill(json={
                'name':'A long torrent title '+('example ' * 20),'files':[{'name':'nested/'+('long-folder/'*15)+'video.mp4','length':1000,'bytesCompleted':500}],
                'folder':'Torrents','fileStats':[{'wanted':True}],'trackerStats':[{'host':'tracker.'+('long-name-'*15)+'example.org','seederCount':12,'leecherCount':3,'lastAnnounceResult':'Success'}]}))
            page.evaluate("() => showTorrentFiles('layout-fixture')")
            for width in (1360,390):
                page.set_viewport_size({'width':width,'height':940})
                expect(page.locator('#torrentFilesForm input[type=checkbox]')).to_be_visible()
                assert page.locator('#detailDialog').evaluate('(el)=>el.scrollWidth<=el.clientWidth'), 'Torrent modal overflows'
                assert page.locator('#torrentFilesForm input').bounding_box()['width']>=18
                no_overflow(page)
                expect(page.locator('.torrent-folder-link')).to_be_visible()
                page.locator('[data-torrent-tab=trackers]').click()
                expect(page.locator('.torrent-trackers')).to_be_visible()
                assert page.locator('#detailDialog').evaluate('(el)=>el.scrollWidth<=el.clientWidth')
                screenshot(page,f'features/torrent-trackers-{width}')
                page.locator('[data-torrent-tab=files]').click()
                for button in page.locator('.torrent-detail .dialog-footer button,.torrent-detail .dialog-actions button').all():
                    if button.is_visible():assert button.bounding_box()['height']<80, 'Torrent action is stretched vertically'
                screenshot(page,f'features/torrent-details-{width}')
            page.locator('#detailDialog [data-close]').click()
            page.set_viewport_size({'width':1360,'height':940})
            # One click retries all failed pages even with an active search.
            failed_ids=desk.add_jobs({'urls':[f'https://example.com/retry-fixture-{i}' for i in range(12)]})['ids']
            for jid in failed_ids:desk.update_job(jid,status='error',attempts=3,last_error='fixture failure')
            desk.set_setting('hold',True)
            page.locator('[data-page=queue]').click()
            page.locator('[data-filter=error]').click()
            page.locator('#searchJobs').fill('retry-fixture-0')
            expect(page.locator('#retryAll')).to_be_visible()
            assert page.locator('#retryAll').evaluate('(el)=>!!el.closest(".board-toolbar")')
            with page.expect_response('**/api/jobs/retry-all') as retried:
                page.locator('#retryAll').click()
            result=retried.value.json();assert result['retried']>=12 and result['skipped']==0,result
            assert all(desk.job(jid)['status']=='queued' and desk.job(jid)['attempts']==3 and desk.job(jid)['restart_pending']==1 for jid in failed_ids)
            assert desk.get_setting('hold') is True
            expect(page.locator('#retryAll')).to_be_enabled()
            page.locator('#searchJobs').fill('')
            desk.update_job(failed_ids[0],status='running')
            page.evaluate('() => refresh()')
            page.locator('[data-filter=active]').click()
            expect(page.locator('#pauseAll')).to_be_visible()
            expect(page.locator('#retryAll')).to_be_hidden()
            expect(page.locator('#clearWaiting')).to_be_hidden()
            page.locator('#pauseAll').click()
            expect(page.locator('#toast')).to_contain_text('pausing')
            assert desk.job(failed_ids[0])['status']=='paused'
            page.locator('[data-filter=paused]').click()
            expect(page.locator('#pauseAll')).to_be_hidden()
            expect(page.locator('#startAll')).to_be_visible()
            page.locator('#startAll').click()
            expect(page.locator('#toast')).to_contain_text('queued to resume')
            assert desk.job(failed_ids[0])['status']=='queued'
            assert desk.job(failed_ids[0])['attempts']==3
            assert desk.get_setting('hold') is True
            page.locator("[data-filter=all]").click()
            page.locator("#searchJobs").fill("retry-fixture")
            page.locator("#queuePageSize").select_option("10")
            # Selection survives refresh/page changes, but actions appear only for 2+ items.
            expect(page.locator('#selectedQueueActions')).to_be_hidden()
            expect(page.locator('[data-select-job="'+failed_ids[0]+'"]')).to_be_visible()
            assert page.locator('[data-select-job="'+failed_ids[0]+'"]').bounding_box()['height']==16
            page.locator('[data-select-job="'+failed_ids[0]+'"]').check()
            expect(page.locator('#selectedQueueActions')).to_be_hidden()
            page.locator('[data-select-job="'+failed_ids[1]+'"]').check()
            expect(page.locator('#selectedQueueActions')).to_be_visible()
            page.evaluate('() => refresh()')
            expect(page.locator('[data-select-job="'+failed_ids[0]+'"]')).to_be_checked()
            page.locator('#queueNext').click()
            expect(page.locator('#queueSelectionCount')).to_have_text('2 selected')
            page.locator('[data-queue-bulk=pause]').click()
            expect(page.locator('#toast')).to_contain_text('2 queue item(s) updated')
            assert all(desk.job(jid)['status']=='paused' for jid in failed_ids[:2])
            assert desk.job(failed_ids[2])['status']=='queued'
            page.locator('#queuePrev').click()
            for jid in failed_ids[:2]:page.locator('[data-select-job="'+jid+'"]').check()
            page.locator('[data-queue-bulk=start]').click()
            expect(page.locator('#toast')).to_contain_text('Queue is held')
            assert all(desk.job(jid)['status']=='queued' for jid in failed_ids[:2])
            for jid in failed_ids[:2]:page.locator('[data-select-job="'+jid+'"]').check()
            page.locator('[data-queue-bulk=remove]').click()
            expect(page.locator('#messageText')).to_contain_text('2 selected')
            page.locator('#messageCancel').click()
            expect(page.locator('#queueSelectionCount')).to_have_text('2 selected')
            page.locator('#searchJobs').fill('retry-fixture')
            expect(page.locator('#selectedQueueActions')).to_be_hidden()
            page.locator('#selectQueuePage').check()
            expect(page.locator('#selectedQueueActions')).to_be_visible()
            page.locator('[data-filter=retrying]').click()
            expect(page.locator('#selectedQueueActions')).to_be_hidden()
            page.locator('[data-filter=waiting]').click()
            page.locator('#searchJobs').fill('')
            page.locator('[data-queue-lane=base]').click()
            guard=desk.add_jobs({'urls':['https://instagram.com/p/lane_guard/']})['ids'][0]
            desk.update_job(failed_ids[0],status='paused')
            fresh=desk.add_jobs({'urls':['https://example.com/fresh-waiting']})['ids'][0]
            page.evaluate('() => refresh()')
            expect(page.locator('#pauseWaiting')).to_be_visible()
            page.locator('#clearWaiting').click()
            expect(page.locator('#messageText')).to_contain_text('Files stay')
            page.locator('#messageCancel').click()
            assert desk.job(failed_ids[0])['status']=='paused'
            page.locator('#clearWaiting').click();page.locator('#messageAccept').click()
            expect(page.locator('#toast')).to_contain_text('Files kept')
            assert not desk.rows("SELECT id FROM jobs WHERE status IN ('queued','blocked') AND attempts=0 AND remove_requested=0 AND queue_lane='base'")
            assert desk.job(guard)['status']=='queued'
            assert desk.job(failed_ids[0])['status']=='paused'
            page.locator('[data-filter=all]').click()
            expect(page.locator('#pauseAll')).to_be_visible();expect(page.locator('#clearWaiting')).to_be_hidden();expect(page.locator('#retryAll')).to_be_hidden()
            no_overflow(page);assert not errors,errors
            expect(page.locator('[data-queue-lane]')).to_have_count(3)
            expect(page.locator('#batchPanel')).to_have_count(0)
            page.locator('[data-page=settings]').click();page.locator('[data-settings-tab=general]').click()
            expect(page.locator('[name=instagram_cooldown_hours]')).to_have_count(0)
            cooldown=page.locator('[name=instagram_cooldown_minutes]')
            expect(cooldown).to_have_attribute('min','1')
            expect(cooldown).to_have_attribute('max','360')
            expect(cooldown).to_have_value('15')
            expect(page.locator('[name=download_reserve_mib]')).to_have_count(0)
            expect(page.locator('[name=download_worker_mib]')).to_have_count(0)
            assert page.locator('#globalTimezone').bounding_box()['y']>page.locator('#settingsForm').bounding_box()['y']
            # A touch scroll/change on an unarmed slider cannot modify the setting.
            slider=page.locator('#settingsForm [name=simultaneous_downloads]')
            original=slider.input_value()
            slider.dispatch_event('pointerdown',{'pointerType':'touch'})
            slider.evaluate("el=>{el.value='9';el.dispatchEvent(new Event('input',{bubbles:true}));el.dispatchEvent(new Event('change',{bubbles:true}));}")
            expect(slider).to_have_value(original)
            assert desk.get_setting('simultaneous_downloads')==int(original)
            slider.dispatch_event('pointerdown',{'pointerType':'mouse'})
            # Active torrent dot must not displace icon/title/actions on mobile.
            desk.torrents=[{'hashString':'layout-active','name':'Visible active torrent with a long title.mp4','status':4,'totalSize':1000,'percentDone':.5,'rateDownload':100,'rateUpload':0,'uploadRatio':0}]
            page.locator('[data-page=torrents]').click()
            page.evaluate('() => refresh()')
            for width in (390,1360):
                page.set_viewport_size({'width':width,'height':940})
                row=page.locator('.torrent-job').first
                expect(row.locator('.job-title')).to_be_visible()
                icon=row.locator('.source-icon').bounding_box();title=row.locator('.torrent-info').bounding_box();controls=row.locator('.job-controls').bounding_box()
                assert icon['x']+icon['width']<=title['x'] and title['x']+title['width']<=controls['x']+1
                assert abs(icon['y']-title['y'])<20
                no_overflow(page);screenshot(page,f'features/active-torrent-{width}')
            desk.torrents=[]
            # Cleaner is paged, thumbnail-led, and scanned off the request thread.
            import cleaner
            for name in ('cleaner-one.jpg','cleaner-two.jpg'):
                (desk.root/name).write_bytes(b'cleaner duplicate fixture')
            page.locator('[data-page=settings]').click();page.locator('[data-settings-tab=cleaner]').click()
            page.locator('#cleanerScan').click()
            # A tiny scan may finish before the first status response; await its result.
            expect(page.locator('#cleanerStatus')).to_contain_text('matches',timeout=15000)
            expect(page.locator('#cleanerResults .cleaner-item').first).to_be_visible()
            for width in (390,1360):
                page.set_viewport_size({'width':width,'height':940})
                for view in ('list','grid'):
                    page.locator('[data-cleaner-view='+view+']').click()
                    no_overflow(page);screenshot(page,f'features/cleaner-{view}-{width}')
            page.locator('[data-cleaner-select]').first.check()
            expect(page.locator('#cleanerDelete')).to_be_enabled()
            page.locator('#cleanerDelete').click();expect(page.locator('#messageDialog')).to_be_visible();page.locator('#messageCancel').click()
            assert (desk.root/'cleaner-one.jpg').exists() and (desk.root/'cleaner-two.jpg').exists()
            page.locator('[data-cleaner-mode=large]').click()
            expect(page.locator('#cleanerThreshold')).to_be_visible()
            assert page.locator('#cleanerThreshold option').all_text_contents()==['100 MB','200 MB','300 MB','400 MB','500 MB','1 GB']
            # Ordinary pacing is silent; actionable platform errors remain visible.
            page.locator('[data-page=queue]').click()
            page.evaluate("() => {queueLane='instagram';state.instagram_policy={next_start:Date.now()/1000+600};state.threads_policy={next_start:Date.now()/1000+600};renderQueuePolicies();}")
            expect(page.locator('#instagramQueueNotice')).to_be_hidden()
            expect(page.locator('#threadsQueueNotice')).to_be_hidden()
            page.evaluate("() => {state.instagram_policy.review=true;renderQueuePolicies();}")
            expect(page.locator('#instagramQueueNotice')).to_contain_text('account verification required')
            page.evaluate('() => refresh()')
            # Finished downloads remain visible in their own platform history.
            finished=desk.add_jobs({'urls':['https://instagram.com/p/finish_fixture/','https://example.org/finish-fixture']})['ids']
            for jid in finished:desk.update_job(jid,status='done',progress=100)
            page.locator('[data-page=queue]').click();page.evaluate('() => refresh()')
            page.locator('#searchJobs').fill('finish')
            page.locator('[data-filter=done]').click()
            for jid,lane in zip(finished,['instagram','base']):
                page.locator('[data-queue-lane='+lane+']').click()
                expect(page.locator('[data-select-job="'+jid+'"]')).to_be_visible()
            for width in (390,1360):
                page.set_viewport_size({'width':width,'height':940});no_overflow(page);screenshot(page,f'features/finished-history-{width}')
            page.locator('#searchJobs').fill('')
            # New social lanes remain separate; lane actions never touch another platform.
            social=desk.add_jobs({'urls':['https://instagram.com/p/queue_fixture/','https://threads.com/@fixture/post/queue_fixture']})['ids']
            page.locator('[data-page=queue]').click()
            page.evaluate('() => refresh()')
            page.locator('[data-filter=waiting]').click()
            page.locator('[data-queue-lane=threads]').click()
            expect(page.locator('#jobs [data-select-job="'+social[1]+'"]')).to_be_visible()
            expect(page.locator('#jobs [data-select-job="'+social[0]+'"]')).to_have_count(0)
            page.locator('#pauseWaiting').click()
            expect(page.locator('[data-filter=paused]')).to_contain_text('1')
            assert desk.job(social[1])['status']=='paused' and desk.job(social[0])['status']=='queued'
            for width in (390,1360):
                page.set_viewport_size({'width':width,'height':940})
                page.locator('[data-queue-lane=instagram]').click()
                no_overflow(page);screenshot(page,f'features/social-queues-{width}')
            page.locator('[data-page=settings]').click();page.locator('[data-settings-tab=engines]').click()
            page.locator('[data-engine-tab=plugins]').click()
            expect(page.locator('#pluginComposerCard')).to_be_visible()
            page.locator('#pluginFile').set_input_files({'name':'fixture.py','mimeType':'text/x-python','buffer':b'raise RuntimeError("never run in web server")'})
            page.locator('#pluginDomains').fill('example.org')
            page.locator('#uploadPlugin').click()
            expect(page.locator('#pluginList')).to_contain_text('fixture.py')
            expect(page.locator('#pluginList')).to_contain_text('Disabled')
            page.locator('[data-plugin-enabled=true]').click()
            expect(page.locator('#messageDialog')).to_be_visible();page.locator('#messageAccept').click()
            expect(page.locator('#pluginList')).to_contain_text('Enabled')
            page.locator('[data-plugin-domains]').click()
            page.locator('#messageInput').fill('');page.locator('#messageAccept').click()
            expect(page.locator('#pluginList')).to_contain_text('All domains')
            page.locator('[data-plugin-inspect]').click()
            expect(page.locator('#pluginCodeDialog')).to_be_visible()
            expect(page.locator('#pluginCodeBody')).to_contain_text('never run in web server')
            page.locator('#pluginCodeDialog [data-close]').click()
            page.locator('#pluginTestUrl').fill('https://example.org/watch/1')
            page.locator('#pluginTestBtn').click()
            expect(page.locator('#pluginTestResult')).to_contain_text('fixture.py')
            for width in (390,1360):
                page.set_viewport_size({'width':width,'height':940});no_overflow(page)
                if width==390:
                    p_boxes=page.locator('#pluginList .plugin-item .plugin-actions .icon-btn').evaluate_all('(els)=>els.map(e=>{const r=e.getBoundingClientRect();return {x:r.x,y:r.y,r:r.right};})')
                    assert len(p_boxes)==4 and max(b['y'] for b in p_boxes)-min(b['y'] for b in p_boxes)<=4 and p_boxes[-1]['r']>=300, p_boxes
                screenshot(page,f'features/plugins-{width}')
            page.locator('[data-engine-tab=engines]').click()
            # Predefined Domain Folder Presets & Smart Step-1 Direct Queue without Step-2 unless opted in.
            page.set_viewport_size({'width':1360,'height':940})
            page.locator('[data-settings-tab=platforms]').click()
            page.locator('#ruleDomains').fill('clips.example.org, media.example.net')
            page.locator('#ruleFolder').fill('Shared/Clips')
            page.locator('#ruleName').fill('Clips Bundle')
            page.locator('#ruleSaveBtn').click()
            expect(page.locator('#domainRulesList')).to_contain_text('Shared/Clips')
            expect(page.locator('#domainRulesList')).to_contain_text('clips.example.org')
            expect(page.locator('#domainRulesList')).to_contain_text('media.example.net')
            page.locator('#ruleTestUrl').fill('https://sub.clips.example.org/v/1')
            page.locator('#ruleTestBtn').click()
            expect(page.locator('#ruleTestResult')).to_contain_text('Shared/Clips')
            for width,height,dev in [(1360,940,'desktop'),(390,844,'mobile')]:
                page.set_viewport_size({'width':width,'height':height})
                page.evaluate('()=>document.querySelector("#domainRulesCard").scrollIntoView({block:"start"})')
                no_overflow(page);screenshot(page,f'features/domain-rules-{dev}')
            page.set_viewport_size({'width':1360,'height':940})
            page.locator('[data-page=queue]').click()
            page.locator('[data-open=downloadDialog]').first.click()
            expect(page.locator('#downloadDialog')).to_be_visible()
            page.locator('#downloadForm [name=urls]').fill('https://clips.example.org/video/10\nhttps://media.example.net/clip/20')
            expect(page.locator('#downloadForm [data-download-step="0"]')).to_have_class(__import__('re').compile('selected'))
            expect(page.locator('#dlRoutingBanner')).to_contain_text('Shared/Clips')
            expect(page.locator('#downloadSubmit')).to_be_visible()
            for width,height,dev in [(1360,940,'desktop'),(390,844,'mobile')]:
                page.set_viewport_size({'width':width,'height':height})
                no_overflow(page);screenshot(page,f'features/download-preset-{dev}')
            page.set_viewport_size({'width':1360,'height':940})
            # Submitting directly on Step 1 queues immediately WITHOUT moving to Step 2
            page.locator('#downloadSubmit').click()
            expect(page.locator('#downloadDialog')).not_to_be_visible()
            preset_jobs=[j for j in desk.rows('SELECT * FROM jobs') if 'clips.example.org' in j['url'] or 'media.example.net' in j['url']]
            assert len(preset_jobs)==2 and all((j['folder'] or j['subdir'])=='Shared/Clips' for j in preset_jobs),preset_jobs
            # User can still opt into Step 2 when a preset matches
            page.locator('[data-open=downloadDialog]').first.click()
            page.locator('#downloadForm [name=urls]').fill('https://clips.example.org/video/99')
            expect(page.locator('#downloadSubmit')).to_be_visible()
            page.locator('#dlOptInBtn').click()
            expect(page.locator('#downloadForm [data-download-panel="1"]')).to_be_visible()
            expect(page.locator('#downloadForm [name=folder]')).to_have_value('Shared/Clips')
            page.locator('#downloadDialog [data-close]').click()
            # Capture screenshots of every page and tab in desktop and mobile for both light and dark modes.
            for width,height,dev in [(1360,940,'desktop'),(390,844,'mobile')]:
                page.set_viewport_size({'width':width,'height':height})
                for dark,mode in [(False,'light'),(True,'dark')]:
                    page.evaluate('(d)=>applyTheme(d)',dark)
                    for pg in ('queue','torrents','files','speed','tools'):
                        page.locator(f'[data-page={pg}]').click()
                        if pg=='speed':
                            expect(page.locator('#speedLivePanel .speed-duo')).to_be_visible()
                            expect(page.locator('#speedSummaryStats .speed-summary-cell')).to_have_count(4)
                        elif pg=='tools':
                            expect(page.locator('#toolsPage')).to_contain_text('Profile Scraper')
                            expect(page.locator('#toolsPage')).to_contain_text('Recent Profile Scrapes')
                        page.evaluate('()=>scrollTo(0,0)');no_overflow(page)
                        screenshot(page,f'{dev}-{mode}/{pg}')
                    page.locator('[data-page=settings]').click()
                    for tab in ('general','platforms','engines','storage','cleaner','backup','usage','system','vpn','activity','account','about'):
                        if tab=='system':
                            with page.expect_response('**/api/system'):
                                page.locator('[data-settings-tab=system]').click()
                            expect(page.locator('#systemGauges .gauge-info strong').first).to_be_visible()
                            if dark:
                                gauge_rgb=page.locator('#systemGauges .gauge-info strong').first.evaluate('(e)=>getComputedStyle(e).color')
                                assert gauge_rgb=='rgb(242, 243, 245)', gauge_rgb
                                tab_rgb=page.locator('[data-settings-tab=platforms]').evaluate('(e)=>getComputedStyle(e).color')
                                assert tab_rgb!='rgb(22, 32, 30)', tab_rgb
                                expect(page.locator('#rapidProvider')).not_to_have_value('[object Object]')
                        else:
                            page.locator(f'[data-settings-tab={tab}]').click()
                            if not dark and tab=='platforms':
                                bg=page.locator('[data-settings-tab=platforms]').evaluate('(e)=>getComputedStyle(e).backgroundColor')
                                fg=page.locator('[data-settings-tab=platforms]').evaluate('(e)=>getComputedStyle(e).color')
                                assert bg=='rgb(22, 32, 30)' and fg=='rgb(255, 255, 255)', (bg,fg)
                            if tab=='usage':
                                expect(page.locator('#usageReport .usage-metrics .usage-metric-cell')).to_have_count(3)
                        if tab=='backup':
                            for ctab in ('backups','remotes','files','downloads','streaming'):
                                page.locator(f'[data-cloud-tab={ctab}]').click()
                                page.evaluate('()=>scrollTo(0,0)');no_overflow(page)
                                screenshot(page,f'{dev}-{mode}/settings-{tab}-{ctab}')
                        elif tab=='engines':
                            for etab,ename in [('engines','engines'),('plugins','plugins')]:
                                page.locator(f'[data-engine-tab={etab}]').click()
                                page.evaluate('()=>scrollTo(0,0)');no_overflow(page)
                                screenshot(page,f'{dev}-{mode}/settings-{ename}')
                            page.locator('[data-engine-tab=engines]').click()
                        else:
                            page.evaluate('()=>scrollTo(0,0)');no_overflow(page)
                            screenshot(page,f'{dev}-{mode}/settings-{tab}')
            # Standalone Reels (/reels and /reels/settings): recursive subfolders, scroll next/prev, lookahead & mobile/desktop screenshots.
            png_1x1=base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aA9sAAAAASUVORK5CYII=')
            for rel in ('ReelsRoot/SubOne/Deep/slide1.png','ReelsRoot/SubOne/slide2.png','ReelsOther/ignored.png'):
                p=desk.root/rel;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(png_1x1)
            page.set_viewport_size({'width':1360,'height':940})
            page.evaluate('()=>applyTheme(false)')
            expect(page.locator('#openReelsSide')).to_be_visible()
            page.locator('#openReelsSide').click()
            expect(page.locator('#playerView')).to_be_visible(timeout=10000)
            page.locator('#openSettingsBtn').click()
            expect(page.locator('#settingsView')).to_be_visible()
            page.locator('[data-scope-mode=selected]').click()
            page.locator('[data-inc-folder="ReelsRoot"]').check()
            for width,height,dev in [(1360,940,'desktop'),(390,844,'mobile')]:
                page.set_viewport_size({'width':width,'height':height})
                for dark,mode in [(False,'light'),(True,'dark')]:
                    if dark:
                        page.locator('#settingsThemeBtn').click()
                    no_overflow(page)
                    screenshot(page,f'{dev}-{mode}/reels-settings')
                    if dark:
                        page.locator('#settingsThemeBtn').click()
            page.locator('#saveAndWatchBtn').click()
            expect(page.locator('#playerView')).to_be_visible()
            expect(page.locator('#hudCounter')).to_have_text('1 / 2')
            expect(page.locator('.reel-slot')).to_have_count(2)
            # Bottom info overlay stays hidden by default and toggles via #infoBtn on the right rail.
            expect(page.locator('#hudTitle')).to_have_count(0)
            expect(page.locator('#hudBottomLeft')).to_be_hidden()
            expect(page.locator('#infoBtn')).to_be_visible()
            first_file=page.locator('#downloadBtn').get_attribute('download')
            assert first_file in ('slide1.png','slide2.png'),first_file
            slot_paths=page.locator('.reel-slot').evaluate_all('(els)=>els.map(e=>e.dataset.path)')
            assert all(p.startswith('ReelsRoot/') for p in slot_paths),slot_paths
            page.set_viewport_size({'width':1360,'height':940})
            page.locator('#nextSlideBtn').click()
            expect(page.locator('#hudCounter')).to_have_text('2 / 2')
            second_file=page.locator('#downloadBtn').get_attribute('download')
            assert second_file!=first_file and second_file in ('slide1.png','slide2.png'),second_file
            no_overflow(page);screenshot(page,'desktop-light/reels-player')
            page.locator('#infoBtn').click()
            expect(page.locator('#hudBottomLeft')).to_be_visible()
            expect(page.locator('#hudFolder')).to_contain_text('ReelsRoot')
            page.locator('#infoBtn').click()
            expect(page.locator('#hudBottomLeft')).to_be_hidden()
            page.locator('#prevSlideBtn').click()
            expect(page.locator('#hudCounter')).to_have_text('1 / 2')
            assert page.locator('#downloadBtn').get_attribute('download')==first_file
            page.set_viewport_size({'width':390,'height':844})
            no_overflow(page);screenshot(page,'mobile-light/reels-player')
            # Multi-drive UI verification & screenshots (2 drives: primary + drive-2).
            (root/'ssd2/Zedair/TwoFolder').mkdir(parents=True)
            (root/'ssd2/Zedair/two-file.png').write_bytes(png_1x1)
            (root/'ssd/Zedair/one-move.png').write_bytes(png_1x1)
            md_desk=Desk({
                'state':str(root/'md-state'),
                'mount':str(root/'ssd'),
                'require_mount':False,
                'setup_key_hash':digest('fixture-md'),
                'drives':[
                    {'id':'primary','label':'Primary Drive','mount':str(root/'ssd'),'require_mount':False},
                    {'id':'drive-2','label':'Archive 2TB','mount':str(root/'ssd2'),'require_mount':False},
                ],
            })
            md_desk.rpc.call=lambda *a,**k:{'torrents':[]}
            md_site=Server(('127.0.0.1',0),Handler);md_site.desk=md_desk
            md_thread=threading.Thread(target=md_site.serve_forever,daemon=True);md_thread.start()
            md_page=browser.new_page(viewport={'width':1360,'height':940})
            md_page.on('pageerror',lambda e:errors.append('multidrive: '+str(e)))
            try:
                md_page.goto(f'http://127.0.0.1:{md_site.server_port}')
                md_page.locator('#authForm [name=setup_key]').fill('fixture-md')
                md_page.locator('#authForm [name=username]').fill('fixture')
                md_page.locator('#authForm [name=password]').fill('fixture-password-long')
                md_page.locator('#authSubmit').click()
                expect(md_page.locator('#shell')).to_be_visible(timeout=12000)
                expect(md_page.locator('#appVersion')).to_have_text('v3.4.1')
                # Download & Torrent modals show drive selector when 2+ drives configured
                for width,height,dev in [(1360,940,'desktop'),(390,844,'mobile')]:
                    md_page.set_viewport_size({'width':width,'height':height})
                    md_page.locator('[data-page=queue]').click()
                    md_page.locator('[data-open=downloadDialog]').first.click()
                    md_page.locator('#downloadForm [name=urls]').fill('https://files.example.org/test.mp4')
                    md_page.locator('#downloadNext').click()
                    expect(md_page.locator('#dlDriveWrap')).to_be_visible()
                    expect(md_page.locator('#dlDrive option')).to_have_count(3)
                    no_overflow(md_page);screenshot(md_page,f'multidrive/{dev}/download')
                    md_page.locator('#downloadDialog [data-close]').click()
                    md_page.locator('[data-page=torrents]').click()
                    md_page.locator('[data-open=torrentDialog]').click()
                    expect(md_page.locator('#torrentDriveWrap')).to_be_visible()
                    no_overflow(md_page);screenshot(md_page,f'multidrive/{dev}/torrent')
                    md_page.locator('#torrentDialog [data-close]').click()
                # Files page shows drive switcher tabs and supports cross-drive move
                md_page.locator('[data-page=files]').click()
                expect(md_page.locator('#fileDriveBar')).to_be_visible()
                expect(md_page.locator('[data-file-drive]')).to_have_count(2)
                for width,height,dev in [(1360,940,'desktop'),(390,844,'mobile')]:
                    md_page.set_viewport_size({'width':width,'height':height})
                    no_overflow(md_page);screenshot(md_page,f'multidrive/{dev}/files')
                md_page.set_viewport_size({'width':1360,'height':940})
                md_page.locator('[data-select-file="one-move.png"]').check()
                md_page.locator('#moveSelected').click()
                expect(md_page.locator('#organizeDriveWrap')).to_be_visible()
                for width,height,dev in [(1360,940,'desktop'),(390,844,'mobile')]:
                    md_page.set_viewport_size({'width':width,'height':height})
                    no_overflow(md_page);screenshot(md_page,f'multidrive/{dev}/organize')
                md_page.locator('#organizeDrive').select_option('drive-2')
                md_page.locator('#organizeSubmit').click()
                expect(md_page.locator('#organizeDialog')).not_to_be_visible()
                md_page.locator('[data-file-drive=drive-2]').click()
                expect(md_page.locator('#fileList')).to_contain_text('two-file.png')
                expect(md_page.locator('#fileList')).to_contain_text('one-move.png')
                # Settings -> Storage multi-drive panel + Set Default
                md_page.locator('[data-page=settings]').click()
                md_page.locator('[data-settings-tab=storage]').click()
                expect(md_page.locator('[data-drive-card]')).to_have_count(2)
                md_page.locator('[data-drive-default=drive-2]').click()
                expect(md_page.locator('#defaultDriveSelect')).to_have_value('drive-2')
                assert md_desk.get_setting('default_drive')=='drive-2'
                for width,height,dev in [(1360,940,'desktop'),(390,844,'mobile')]:
                    md_page.set_viewport_size({'width':width,'height':height})
                    for dark,mode in [(False,'light'),(True,'dark')]:
                        md_page.evaluate('(d)=>applyTheme(d)',dark)
                        md_page.evaluate('()=>scrollTo(0,0)');no_overflow(md_page)
                        screenshot(md_page,f'multidrive/{dev}-{mode}/storage')
                # Settings -> System renders per-drive gauges cleanly
                md_page.evaluate('()=>applyTheme(false)')
                with md_page.expect_response('**/api/system'):
                    md_page.locator('[data-settings-tab=system]').click()
                expect(md_page.locator('#systemGauges')).to_contain_text('Archive 2TB')
                for width,height,dev in [(1360,940,'desktop'),(390,844,'mobile')]:
                    md_page.set_viewport_size({'width':width,'height':height})
                    md_page.evaluate('()=>scrollTo(0,0)');no_overflow(md_page)
                    screenshot(md_page,f'multidrive/{dev}/system')
                # Settings -> Cleaner & Backup multi-drive UI
                for ctab_name in ('cleaner','backup'):
                    md_page.locator(f'[data-settings-tab={ctab_name}]').click()
                    for width,height,dev in [(1360,940,'desktop'),(390,844,'mobile')]:
                        md_page.set_viewport_size({'width':width,'height':height})
                        md_page.evaluate('()=>scrollTo(0,0)');no_overflow(md_page)
                        screenshot(md_page,f'multidrive/{dev}/{ctab_name}')
            finally:
                md_page.close();md_site.shutdown();md_site.server_close();md_thread.join();md_desk.close()

            # VPN Manager UI verification & screenshots (v3.3.0: WireGuard, OpenVPN, Location, Speed Check).
            import base64 as _b64, vpn as vpn_mod
            vpn_status_file=root/'vpn-status.json'
            fake_wg_priv=_b64.b64encode(b'a'*32).decode()
            fake_wg_pub=_b64.b64encode(b'b'*32).decode()
            valid_wg_conf=f'[Interface]\nPrivateKey = {fake_wg_priv}\nAddress = 10.66.0.2/32\nDNS = 10.64.0.1\n\n[Peer]\nPublicKey = {fake_wg_pub}\nEndpoint = nl.vpn.example:51820\nAllowedIPs = 0.0.0.0/0, ::/0\nPersistentKeepalive = 25\n'
            fake_speed_bin=root/'fake-vpn-speedtest'
            fake_speed_bin.write_text('#!/bin/sh\necho \'{"type":"result","download":{"bandwidth":17812500,"bytes":50000000,"elapsed":2800},"upload":{"bandwidth":6250000,"bytes":20000000,"elapsed":3200},"ping":{"latency":24.5,"jitter":3.1},"server":{"name":"Amsterdam VPN Server","location":"Amsterdam, NL","id":"321"},"isp":"Datacenter ISP"}\'\n')
            fake_speed_bin.chmod(0o755)
            vpn_desk=Desk({'state':str(root/'vpn-state'),'mount':str(root/'ssd'),'require_mount':False,'setup_key_hash':digest('fixture-vpn'),'vpn_status_file':str(vpn_status_file)})
            vpn_desk.rpc.call=lambda *a,**k:{'torrents':[]}
            vpn_desk.speedtest.binary=str(fake_speed_bin)
            vpn_desk.set_setting('speed_history',[{'id':'direct-base','status':'done','engine':'ookla','finished':1000,'download_mbps':200.0,'upload_mbps':100.0,'ping_ms':10.0,'server':'Direct WAN','vpn_active':False}])
            def vpn_hook():
                desired=vpn_desk.get_setting('vpn_desired',{})
                rows=vpn_desk.rows('SELECT * FROM vpn_profiles WHERE id=?',(desired.get('profile_id',''),))
                prof=rows[0] if rows else {}
                if desired.get('enabled'):
                    payload={'state':'connected','enabled':True,'protocol':prof.get('protocol','wireguard'),'profile_id':prof.get('id',''),'profile_name':prof.get('name',''),'interface':'zedair-wg0','virtual_ips':['10.66.0.2/32'],'endpoint':prof.get('endpoint',''),'dns':['10.64.0.1'],'lan_preserved':True,'connected_at':time.time()-12,'handshake_at':time.time()-3,'error':'','log':'wg-quick up ok'}
                else:
                    payload={'state':'disconnected','enabled':False,'interface':'','virtual_ips':[],'endpoint':'','dns':[],'lan_preserved':True,'error':'','log':'disconnected'}
                vpn_status_file.write_text(json.dumps(payload))
            vpn_desk._vpn_apply_hook=vpn_hook
            vpn_site=Server(('127.0.0.1',0),Handler);vpn_site.desk=vpn_desk
            vpn_thread=threading.Thread(target=vpn_site.serve_forever,daemon=True);vpn_thread.start()
            vpn_page=browser.new_page(viewport={'width':1360,'height':940})
            vpn_page.on('pageerror',lambda e:errors.append('vpn: '+str(e)))
            try:
                from unittest.mock import patch as _mock_patch
                geo_fixture={'success':True,'ip':'185.199.10.20','city':'Amsterdam','region':'North Holland','country':'Netherlands','country_code':'NL','connection':{'isp':'31173 Services AB','asn':39351},'timezone':{'id':'Europe/Amsterdam'}}
                with _mock_patch('vpn._http_json',return_value=geo_fixture):
                    vpn_page.goto(f'http://127.0.0.1:{vpn_site.server_port}')
                    vpn_page.locator('#authForm [name=setup_key]').fill('fixture-vpn')
                    vpn_page.locator('#authForm [name=username]').fill('fixture')
                    vpn_page.locator('#authForm [name=password]').fill('fixture-password-long')
                    vpn_page.locator('#authSubmit').click()
                    expect(vpn_page.locator('#shell')).to_be_visible(timeout=12000)
                    expect(vpn_page.locator('#appVersion')).to_have_text('v3.4.1')
                    vpn_page.locator('[data-page=settings]').click()
                    vpn_page.locator('[data-settings-tab=vpn]').click()
                    expect(vpn_page.locator('#vpnStateBadge')).to_have_text('Disconnected')
                    expect(vpn_page.locator('#vpnSpeedCard')).to_be_hidden()
                    for width,height,dev in [(1360,940,'desktop'),(390,844,'mobile')]:
                        vpn_page.set_viewport_size({'width':width,'height':height})
                        vpn_page.evaluate('()=>scrollTo(0,0)');no_overflow(vpn_page)
                        screenshot(vpn_page,f'vpn/{dev}/disconnected')
                    # Save a WireGuard profile via Paste Config mode
                    vpn_page.set_viewport_size({'width':1360,'height':940})
                    vpn_page.locator('#vpnProfileName').fill('Amsterdam WG')
                    vpn_page.locator('[data-vpn-input=paste]').click()
                    vpn_page.locator('#vpnConfigText').fill(valid_wg_conf)
                    vpn_page.locator('#vpnSaveBtn').click()
                    expect(vpn_page.locator('#vpnProfilesList')).to_contain_text('Amsterdam WG')
                    expect(vpn_page.locator('#vpnProfilesList')).to_contain_text('Endpoint:')
                    expect(vpn_page.locator('#vpnProfilesList')).not_to_contain_text('LAN Preserved')
                    expect(vpn_page.locator('#vpnProfilesList')).not_to_contain_text('VPN DNS')
                    expect(vpn_page.locator('#vpnProfilesList')).not_to_contain_text('Host DNS')
                    expect(vpn_page.locator('#vpnProfilesList')).not_to_contain_text('Credentials Saved')
                    expect(vpn_page.locator('#vpnProfilesList .vpn-prof-actions .icon-btn')).to_have_count(2)
                    for width,height,dev in [(1360,940,'desktop'),(390,844,'mobile')]:
                        vpn_page.set_viewport_size({'width':width,'height':height})
                        no_overflow(vpn_page);screenshot(vpn_page,f'vpn/{dev}/config')
                    # Enable VPN via switch -> location, ISP, IP mask/reveal, and VPN speed card appear
                    vpn_page.set_viewport_size({'width':1360,'height':940})
                    vpn_page.locator('label.vpn-switch').click()
                    expect(vpn_page.locator('#vpnStateBadge')).to_have_text('Connected',timeout=10000)
                    expect(vpn_page.locator('#vpnLivePanel')).to_contain_text('Amsterdam, North Holland, Netherlands')
                    expect(vpn_page.locator('#vpnLivePanel')).to_contain_text('AS39351 · 31173 Services AB')
                    expect(vpn_page.locator('#vpnExitIpVal')).to_have_text('185.199.•••.•••')
                    vpn_page.locator('#vpnToggleIpMask').click()
                    expect(vpn_page.locator('#vpnExitIpVal')).to_have_text('185.199.10.20')
                    expect(vpn_page.locator('#vpnSpeedCard')).to_be_visible()
                    expect(vpn_page.locator('#sideVpnBadge')).to_be_visible()
                    for width,height,dev in [(1360,940,'desktop'),(390,844,'mobile')]:
                        vpn_page.set_viewport_size({'width':width,'height':height})
                        for dark,mode in [(False,'light'),(True,'dark')]:
                            vpn_page.evaluate('(d)=>applyTheme(d)',dark)
                            vpn_page.evaluate('()=>scrollTo(0,0)');no_overflow(vpn_page)
                            screenshot(vpn_page,f'vpn/{dev}-{mode}/connected')
                    # Run inline Connection Speed Check over enabled VPN
                    vpn_page.evaluate('()=>applyTheme(false)')
                    vpn_page.set_viewport_size({'width':1360,'height':940})
                    vpn_page.locator('#vpnSpeedConsentCheck').check()
                    vpn_page.locator('#vpnSpeedStartBtn').click()
                    expect(vpn_page.locator('#vpnSpeedBody')).to_contain_text('142.5 Mbps',timeout=10000)
                    expect(vpn_page.locator('#vpnSpeedComparison')).to_contain_text('200.0 Mbps')
                    for width,height,dev in [(1360,940,'desktop'),(390,844,'mobile')]:
                        vpn_page.set_viewport_size({'width':width,'height':height})
                        vpn_page.evaluate('()=>scrollTo(0,0)');no_overflow(vpn_page)
                        screenshot(vpn_page,f'vpn/{dev}/speed')
                    # Disable VPN via switch -> live panel and VPN speed card hide cleanly
                    vpn_page.set_viewport_size({'width':1360,'height':940})
                    vpn_page.locator('label.vpn-switch').click()
                    expect(vpn_page.locator('#vpnStateBadge')).to_have_text('Disconnected',timeout=10000)
                    expect(vpn_page.locator('#vpnSpeedCard')).to_be_hidden()
            finally:
                vpn_page.close();vpn_site.shutdown();vpn_site.server_close();vpn_thread.join();vpn_desk.close()
            assert not errors,errors
            print('PASS: original blue/neutral light and dark palettes, centered settings, border-free slider tracks and compact engine rows verified; real UI verified default MP4, live link count, stable single favicon, range autosave 1–20 step 1, masked token, release-aware engine cards, usage chart, exact highlight share, backdrop dismissal and mobile/dark layouts without overflow.')
        finally:
            browser.close();site.shutdown();site.server_close();thread.join();desk.close()
