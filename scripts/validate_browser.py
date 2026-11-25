"""Headless real-browser checks against an isolated, explicitly synthetic database."""
import argparse
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import logging
import re
import io
from PIL import Image, ImageDraw
import time
from urllib.request import urlopen

from playwright.sync_api import sync_playwright

ROOT=Path(__file__).resolve().parents[1]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-directory',type=Path,default=ROOT/'tmp/browser-validation')
    args=parser.parse_args();output=args.output_directory.resolve();output.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='isolated-browser-',dir=output) as temporary:
        private=Path(temporary).resolve()
        if not private.is_relative_to(output):raise ValueError('Invalid temporary workspace')
        password=secrets.token_urlsafe(20)
        env={**os.environ,'ENVIRONMENT':'development','AUTH_SECRET':secrets.token_hex(32),
            'DATABASE_URL':'sqlite+pysqlite:///'+(private/'browser.db').as_posix(),
            'SECURE_UPLOAD_DIR':str(private/'uploads'),'UPLOAD_STORAGE_BACKEND':'local',
            'MALWARE_SCAN_REQUIRED':'false','CLAMAV_HOST':'','OIDC_ENABLED':'false',
            'LOCAL_AUTH_ENABLED':'true','DEMO_AUTH_ENABLED':'false','REDIS_URL':'',
            'OTP_EMAIL_BACKEND':'terminal','OTP_SMS_BACKEND':'terminal','RATE_LIMIT_REQUESTS':'10000',
            'PORTAL_SEED_PASSWORD':password}
        with socket.socket() as listener:
            listener.bind(('127.0.0.1',0));port=listener.getsockname()[1]
        base=f'http://127.0.0.1:{port}'
        def command(*parts):
            result=subprocess.run([sys.executable,*parts],cwd=ROOT,env=env,capture_output=True,text=True)
            if result.returncode:raise RuntimeError(result.stderr[-3000:] or result.stdout[-3000:])
        command('-m','scripts.migrate')
        command('-m','scripts.seed_tamil_nadu_fra_demo')
        with (output/'server.log').open('w',encoding='utf-8') as log:
            # A managed thread avoids leaving a child behind the Windows venv launcher.
            os.environ.update(env)
            logging.basicConfig(stream=log,level=logging.INFO,force=True)
            import uvicorn
            server=uvicorn.Server(uvicorn.Config('app.main:app',host='127.0.0.1',port=port,log_config=None))
            thread=threading.Thread(target=server.run,daemon=True);thread.start()
            try:
                for _ in range(60):
                    if not thread.is_alive():raise RuntimeError('Isolated server exited; inspect server.log')
                    try:
                        with urlopen(base+'/health/ready',timeout=1) as response:
                            if response.status==200:break
                    except Exception:time.sleep(.25)
                else:raise RuntimeError('Isolated server did not become ready')
                command('-m','scripts.seed_community_portal','--confirm-synthetic','--base-url',base)
                errors=[];checks=[];navigation_errors=[];network_failures=[]
                with sync_playwright() as playwright:
                    browser=playwright.chromium.launch(headless=True)
                    user=browser.new_context(viewport={'width':1440,'height':1000})
                    staff=browser.new_context(viewport={'width':1440,'height':1000})
                    for context in [user,staff]:
                        # Keep font-provider availability out of application correctness checks.
                        context.route('https://fonts.googleapis.com/**',lambda route:route.abort())
                        context.route('https://fonts.gstatic.com/**',lambda route:route.abort())
                    def page_for(context):
                        page=context.new_page();page.on('pageerror',lambda error:errors.append(str(error)))
                        page.on('dialog',lambda dialog:dialog.accept())
                        page.on('console',lambda message:errors.append(page.url+' '+message.text) if message.text.startswith('ARANYASETU_UI_ERROR:') else navigation_errors.append(message.text) if message.text.startswith('ARANYASETU_NAVIGATION_ERROR:') else None)
                        page.on('requestfailed',lambda request:network_failures.append({'path':request.url.removeprefix(base),'error':request.failure}) if request.url.startswith(base+'/api/') else None)
                        page.add_init_script('''(() => {
                          window.__pendingApiRequests=0;
                          let leaving=false;
                          window.addEventListener('beforeunload',()=>{leaving=true;});
                          const originalFetch=window.fetch.bind(window);
                          window.fetch=async (...args) => {
                            window.__pendingApiRequests++;
                            try{return await originalFetch(...args);}finally{window.__pendingApiRequests--;}
                          };
                          const seen=new Set();
                          new MutationObserver(() => {
                            for(const node of document.querySelectorAll('[data-error="true"]')){
                              if(node.getClientRects().length && node.textContent.trim() && !seen.has(node.textContent)){
                                seen.add(node.textContent);console.warn((leaving?'ARANYASETU_NAVIGATION_ERROR: ':'ARANYASETU_UI_ERROR: ')+node.textContent);
                              }
                            }
                          }).observe(document,{subtree:true,childList:true,characterData:true,attributes:true,attributeFilter:['data-error']});
                        })();''')
                        return page
                    def settled(page):
                        page.wait_for_function('window.__pendingApiRequests === 0')
                        page.wait_for_timeout(100)
                        visible=page.locator('[data-error="true"]:visible')
                        if visible.count():raise AssertionError('Visible application error: '+visible.first.inner_text())
                    def login(page,username):
                        page.goto(base+'/login',wait_until='domcontentloaded')
                        page.locator('#username').fill(username);page.locator('#password').fill(password)
                        page.locator('#loginButton').click();page.wait_for_url('**/'+('fra' if username.endswith('reviewer') else 'my-plots'))
                    page=page_for(user)
                    page.goto(base+'/login',wait_until='domcontentloaded')
                    page.get_by_role('button',name='Create account',exact=True).click()
                    page.locator('#displayName').fill('Synthetic Signup Check')
                    page.locator('#username').fill('synthetic-signup-check')
                    page.locator('#password').fill('short')
                    if page.locator('#password').evaluate('(input) => input.checkValidity()'):
                        raise AssertionError('Signup accepted a short password')
                    page.locator('#password').fill(password)
                    page.locator('#loginButton').click();page.wait_for_url('**/my-plots')
                    page.locator('#dashboardMetrics').wait_for()
                    checks.append('new signup creates a database account and authenticated dashboard')
                    # Exercise the new-account empty state from the user's screenshot.
                    for width,height in [(1440,1000),(390,844)]:
                        page.set_viewport_size({'width':width,'height':height})
                        for section in ['saved','dashboard','atlas','profile','schemes','tickets','documents','map']:
                            page.goto(base+'/my-plots#'+section,wait_until='domcontentloaded')
                            settled(page)
                        checks.append(f'empty-account community sections render without visible errors at {width}px')
                    page.set_viewport_size({'width':1440,'height':1000})
                    # Reproduce a previously cached shell paired with the current script.
                    def older_shell(route):
                        response=route.fetch();body=response.text()
                        body=body.replace('<section class="portal-card"><h2>My satellite analyses</h2><div id="dashboardAnalyses"></div></section>','')
                        body=re.sub(r'<section id="atlasAnalysisControls"[^>]*></section>','',body)
                        route.fulfill(response=response,body=body)
                    old_shell_url=re.compile(r'.*/my-plots\?compatibility-test=1$')
                    page.route(old_shell_url,older_shell)
                    page.goto(base+'/my-plots?compatibility-test=1#saved',wait_until='domcontentloaded')
                    page.locator('#dashboardAnalyses').wait_for(state='attached')
                    page.locator('#atlasAnalysisControls').wait_for(state='attached')
                    settled(page);page.screenshot(path=output/'empty-saved-plots.png',full_page=True)
                    page.goto(base+'/my-plots?compatibility-test=1#atlas',wait_until='domcontentloaded');settled(page)
                    page.unroute(old_shell_url)
                    checks.append('older cached workspace markup restores new widgets without null-element errors')
                    page.goto(base+'/my-plots#profile',wait_until='domcontentloaded')
                    settled(page)
                    page.locator('#profileForm input[name="village"]').fill('Synthetic browser village')
                    page.locator('#profileForm input[name="livelihood"]').fill('Synthetic farming')
                    page.locator('#profileForm button').click()
                    page.locator('#status').filter(has_text='Profile saved.').wait_for();settled(page)
                    saved_profile=page.request.get(base+'/api/user/profile').json()
                    if saved_profile['village']!='Synthetic browser village':raise AssertionError('Profile was not persisted')
                    checks.append('community profile saves and persists through the real form')
                    page.goto(base+'/my-plots#tickets',wait_until='domcontentloaded');settled(page)
                    page.locator('#ticketForm input[name="subject"]').fill('Synthetic browser help request')
                    page.locator('#ticketForm textarea[name="message"]').fill('TEST DATA: Please explain this workflow.')
                    page.locator('#ticketForm button').click()
                    page.locator('#ticketTitle').filter(has_text='Synthetic browser help request').wait_for()
                    owner_tickets=page.request.get(base+'/api/user/tickets').json()['items']
                    help_ticket=next(t for t in owner_tickets if t['subject']=='Synthetic browser help request')
                    officer=page_for(staff);login(officer,'synthetic-portal-reviewer')
                    officer.goto(base+f"/staff-services?ticket={help_ticket['id']}",wait_until='domcontentloaded')
                    officer.locator('#staffTicketTitle').filter(has_text=help_ticket['subject']).wait_for()
                    officer.locator('#staffReplyForm textarea').fill('TEST DATA: Staff reply through the browser.')
                    officer.locator('#staffReplyForm select').select_option('awaiting_user')
                    officer.locator('#staffReplyForm button').click()
                    officer.locator('#staffMessages').get_by_text('TEST DATA: Staff reply through the browser.',exact=True).wait_for()
                    page.reload(wait_until='domcontentloaded')
                    page.locator('#ticketList button').filter(has_text=help_ticket['subject']).click()
                    page.locator('#ticketMessages').get_by_text('TEST DATA: Staff reply through the browser.',exact=True).wait_for()
                    checks.append('private help ticket and staff reply persist across independent browser sessions')
                    page.goto(base+'/my-plots#documents',wait_until='domcontentloaded')
                    page.locator('#plotDocumentForm input[name="subject"]').fill('Synthetic browser document mapping')
                    page.locator('#plotDocumentForm textarea').fill('TEST DATA: Synthetic village, not an authoritative land record.')
                    image=Image.new('RGB',(400,150),'white');ImageDraw.Draw(image).text((15,30),'SYNTHETIC TEST DOCUMENT',(0,0,0))
                    image_bytes=io.BytesIO();image.save(image_bytes,format='PNG')
                    page.locator('#plotDocumentForm input[type="file"]').set_input_files({'name':'SYNTHETIC-mapping.png','mimeType':'image/png','buffer':image_bytes.getvalue()})
                    page.locator('#plotDocumentForm button').click()
                    page.locator('#ticketTitle').filter(has_text='Synthetic browser document mapping').wait_for()
                    mapping_ticket=next(t for t in page.request.get(base+'/api/user/tickets').json()['items'] if t['category']=='plot_mapping')
                    officer.goto(base+f"/staff-services?ticket={mapping_ticket['id']}",wait_until='domcontentloaded')
                    officer.locator('#staffMappingSection').wait_for()
                    officer.locator('#staffMapLocate input[name="lat"]').fill('11.66')
                    officer.locator('#staffMapLocate input[name="lon"]').fill('78.16')
                    officer.locator('#staffMapLocate button').click();officer.wait_for_timeout(300)
                    officer.locator('#staffDrawMap').scroll_into_view_if_needed()
                    rectangle=officer.locator('#staffDrawMap').bounding_box()
                    for x,y in [(0.4,0.4),(0.6,0.4),(0.6,0.6),(0.4,0.6)]:
                        officer.mouse.click(rectangle['x']+rectangle['width']*x,rectangle['y']+rectangle['height']*y)
                    officer.locator('#staffCloseBoundary').click()
                    officer.locator('#staffMapForm input[name="village"]').fill('Synthetic browser village')
                    officer.locator('#staffSaveMappedPlot').click()
                    officer.locator('#staffMappingSection').wait_for(state='hidden')
                    page.goto(base+'/my-plots#saved',wait_until='domcontentloaded')
                    page.locator('#plotWorkflowList').get_by_text('Synthetic browser document mapping',exact=True).wait_for();settled(page)
                    checks.append('document upload and staff-drawn mapping create a private plot owned by the requester')
                    page.goto(base+'/login',wait_until='domcontentloaded')
                    page.get_by_role('button',name='Create account',exact=True).click()
                    page.locator('#displayName').fill('Synthetic Duplicate')
                    page.locator('#username').fill('synthetic-signup-check')
                    page.locator('#password').fill(password)
                    page.locator('#loginButton').click()
                    page.get_by_text('This username is unavailable. Choose another or sign in.').wait_for()
                    page.screenshot(path=output/'signup-validation.png',full_page=True)
                    checks.append('signup rejects short passwords and explains duplicate usernames')
                    login(page,'synthetic-portal-alice')
                    page.locator('#dashboardMetrics').wait_for();page.wait_for_function("document.querySelector('#dashboardMetrics').children.length > 0")
                    page.screenshot(path=output/'user-dashboard.png',full_page=True);checks.append('real browser account login and database-backed dashboard')
                    page.goto(base+'/my-plots#map',wait_until='domcontentloaded')
                    page.wait_for_function('window.UserPlotMap && typeof L !== "undefined"')
                    page.locator('#latitude').fill('11.66');page.locator('#longitude').fill('78.14');page.locator('#coordinateSearch button').click()
                    page.wait_for_timeout(400)
                    rectangle=page.locator('#plotMap').bounding_box()
                    for x,y in [(0.4,0.4),(0.6,0.4),(0.6,0.6),(0.4,0.6)]:
                        page.mouse.click(rectangle['x']+rectangle['width']*x,rectangle['y']+rectangle['height']*y)
                    page.locator('#closeBoundary').click();page.locator('#plotName').fill('Synthetic browser plot');page.locator('#plotVillage').fill('Synthetic locality')
                    page.locator('#savePlotForm button[type=submit]').click()
                    page.wait_for_function('window.UserPlotMap.getDraft().saved !== null')
                    page.locator('#submitPlot').click();page.wait_for_function("document.querySelector('#submissionState').textContent.includes('submitted')")
                    checks.append('draw, close, save and submit a boundary through browser controls')
                    login(officer,'synthetic-portal-reviewer')
                    officer.goto(base+'/staff-services',wait_until='domcontentloaded')
                    officer.locator('#reviewList button').filter(has_text='Synthetic browser plot').click()
                    officer.locator('#reviewForm select').select_option('approved')
                    officer.locator('#reviewForm textarea').fill('SYNTHETIC browser test: reviewed the submitted boundary.')
                    officer.locator('#reviewForm button').click()
                    officer.wait_for_function("document.querySelector('#reviewMeta').textContent.includes('approved')")
                    officer.screenshot(path=output/'staff-review.png',full_page=True)
                    checks.append('independent staff session reviews the submitted boundary')
                    page.goto(base+'/my-plots#saved',wait_until='domcontentloaded')
                    card=page.locator('#plotWorkflowList article').filter(has_text='Synthetic browser plot')
                    card.get_by_role('button',name='Satellite land cover').click()
                    page.locator('.land-cover-dialog h3').filter(has_text='queued').wait_for()
                    listing=page.request.get(base+'/api/user/plots').json()['items']
                    browser_plot=next(p for p in listing if p['name']=='Synthetic browser plot')
                    analyses=page.request.get(base+f"/api/user/plots/{browser_plot['id']}/land-cover").json()['items']
                    if len(analyses)!=1:raise AssertionError('Approval must queue exactly one analysis')
                    page.screenshot(path=output/'satellite-dialog.png',full_page=True)
                    page.locator('.land-cover-dialog').get_by_role('button',name='Close',exact=True).click()
                    checks.append('approval automatically queues exactly one analysis, visible to its owner')
                    page.goto(base+'/my-plots#dashboard',wait_until='domcontentloaded')
                    page.locator('#dashboardAnalyses').get_by_text('Synthetic browser plot',exact=True).wait_for()
                    checks.append('owner dashboard shows automatic analysis progress')
                    # Explicit browser-only fixture tests the overlay controls.
                    # It is never persisted or presented as real satellite inference.
                    atlas=page.request.get(base+'/api/user/atlas').json()
                    feature=next(f for f in atlas['features'] if f['properties']['plot_id']==browser_plot['id'])
                    feature['properties']['analysis']={
                        'id':'synthetic-overlay-fixture','state':'completed','review_state':'unverified',
                        'summary':{'valid_fraction':1,'classes':[{'class_name':'water','pixels':9,'estimated_area_sqm':900,'color':'#419bdf'}]},
                        'features':{'type':'FeatureCollection','features':[{'type':'Feature','geometry':feature['geometry'],'properties':{'class_name':'water','color':'#419bdf'}}]},
                        'provenance':{'synthetic':True,'acquired_at':'2026-01-01T00:00:00Z'},
                    }
                    page.route('**/api/user/atlas',lambda route:route.fulfill(json=atlas))
                    page.goto(base+'/my-plots#atlas',wait_until='domcontentloaded')
                    checkbox=page.locator('#atlasAnalysisControls').get_by_role('checkbox')
                    checkbox.wait_for();checkbox.uncheck();checkbox.check()
                    page.screenshot(path=output/'synthetic-atlas-overlay.png',full_page=True)
                    page.unroute('**/api/user/atlas')
                    checks.append('explicit synthetic browser fixture renders and toggles the private class overlay')
                    officer.goto(base+'/fra#dashboard',wait_until='domcontentloaded')
                    officer.locator('#staffActionQueue').get_by_role('combobox').wait_for()
                    officer.locator('#staffActionQueue').get_by_role('combobox').select_option('plot_reviews')
                    officer.locator('#staffActionQueue p[role="status"]').filter(has_text='pending actions').wait_for()
                    pending=officer.request.get(base+'/api/fra/dashboard/actions?category=plot_reviews&limit=1').json()['items']
                    if not pending:raise AssertionError('Synthetic fixture should contain a pending plot review')
                    officer.goto(base+pending[0]['workspace'],wait_until='domcontentloaded')
                    officer.locator('#reviewTitle').filter(has_text=pending[0]['reference']).wait_for()
                    checks.append('staff dashboard exposes complete paginated action queues')
                    for section in ['atlas','assets','planner','reports']:
                        officer.goto(base+'/fra#'+section,wait_until='domcontentloaded')
                        officer.locator('#'+section+'Panel').wait_for()
                        officer.wait_for_timeout(400)
                        if officer.locator('#'+section+'Panel').get_by_text('Under development',exact=True).count():raise AssertionError('Workspace is still hidden')
                        officer.screenshot(path=output/(section+'.png'),full_page=True)
                        checks.append('rendered '+section+' workspace')
                    page.set_viewport_size({'width':390,'height':844});page.goto(base+'/my-plots#dashboard',wait_until='domcontentloaded')
                    page.evaluate('window.scrollTo(0,0)')
                    page.locator('#dashboardMetrics').wait_for();page.screenshot(path=output/'user-mobile.png',full_page=True)
                    checks.append('mobile dashboard rendered')
                    browser.close()
                report={'synthetic':True,'scope':'isolated browser execution, not a model benchmark',
                    'checks':checks,'javascript_errors':errors,'passed':not errors,
                    'navigation_errors':navigation_errors,'api_network_failures':network_failures,
                    'font_provider_requests':'blocked; system fallback fonts used'}
                (output/'validation.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
                if errors:raise RuntimeError('Browser JavaScript errors: '+str(errors))
                print(json.dumps(report,indent=2))
            finally:
                server.should_exit=True;thread.join(timeout=20)
                if thread.is_alive():raise RuntimeError('Isolated HTTP server did not stop cleanly.')
                from app.db.session import get_engine
                get_engine().dispose()


if __name__=='__main__':main()
