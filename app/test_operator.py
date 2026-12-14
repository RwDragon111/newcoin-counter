"""Offline operator integration. Tests a temporary server, never a real sheet or device.
TLS is verified by a test-only HTTPS client with the ephemeral public CA. Chrome
receives the verified replies via Playwright routing, not an OS trust installation.
"""
import base64
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4
import http.client
import json
import os
from pathlib import Path
import re
import socket
import sqlite3
import ssl
import subprocess as sp
import sys
import tempfile
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright, expect
from local_cert import prepare
from demo import images
from layout_checks import check_layout

ROOT = Path(__file__).resolve().parents[1]
LOCAL = 'http://127.0.0.1:18439'
PHONE = 'https://127.0.0.1:18441'
FAKE = """
def deliver(row):
    time.sleep(.15)
    with open(ROOT/'sent','a') as f:
        f.write(str(row['turn'])+' '+row['house']+'\\n')
    return dict(id=row['id'],status='sent')
ledger=Ledger(dict(event='fake-only',houses=[19,20,22,30,31],third_column='Z'),deliver=deliver)
"""
STREAM = """(()=>{
 window.tracks=[];
 const surface=document.createElement('canvas');
 surface.width=1920;surface.height=1080;
 window.makePortrait=()=>{window.portrait=true;surface.width=1080;surface.height=1920};
 window.makeLandscape=()=>{window.portrait=false;surface.width=1920;surface.height=1080};
 window.paint=async data=>{
   const img=await createImageBitmap(new Blob([Uint8Array.from(atob(data),c=>c.charCodeAt(0))]));
   const c=surface.getContext('2d');
   c.save();
   c.fillStyle='#efefef';c.fillRect(0,0,surface.width,surface.height);
   if(window.portrait){
     c.translate(surface.width,0);c.rotate(Math.PI/2);
     c.drawImage(img,0,0,surface.height,surface.width);
   }else{
     const h=surface.width*9/16;
     c.drawImage(img,0,(surface.height-h)/2,surface.width,h);
   }
   c.restore();img.close()
 };
 if(!navigator.mediaDevices){
   // Playwright WebKit on Windows omits Blob bytes in intercepted requests.
   // Preserve the exact JPEG in that transport as a binary request body.
   const send=window.fetch;
   window.fetch=async (path,options)=>{
     if(options?.body instanceof Blob){
       options.headers['Content-Type']=options.body.type;
       options.body=await options.body.arrayBuffer()
     }
     return send(path,options)
   };
   return
 }
 navigator.mediaDevices.enumerateDevices=async()=>['rear','second','front-id'].map((deviceId,i)=>({
   deviceId,label:'Test input '+i,kind:'videoinput'
 }));
 navigator.mediaDevices.getUserMedia=async ({video})=>{
   window.lastConstraints=video;
   if(window.deny)throw new DOMException('blocked','NotAllowedError');
   if(window.stale)throw new DOMException('missing','OverconstrainedError');
   const device=video.deviceId?.exact||(video.facingMode?.ideal==='user'?'front-id':'rear');
   const rate=video.frameRate?.ideal||30;
   if(!window.portrait){
     const width=video.width?.ideal||1280;
     if(surface.width!==width){surface.width=width;surface.height=width*9/16}
   }
   const stream=surface.captureStream(rate);
   const track=stream.getVideoTracks()[0];tracks.push(track);
   const timer=setInterval(()=>{
     if(track.readyState==='ended'){clearInterval(timer);return}
     surface.getContext('2d').fillRect((performance.now()/10)%80,0,5,5)
   },1000/rate);
   stream.getVideoTracks()[0].getSettings=()=>({deviceId:device,facingMode:device==='front-id'?'user':'environment',frameRate:rate,
      width:surface.width,height:surface.height,focusDistance:1,exposureTime:8});
    if(window.late)await new Promise(r=>setTimeout(r,700));
   setTimeout(()=>surface.getContext('2d').drawImage(surface,0,0),50);
   return stream
 }
})()"""


def setup(folder):
    # Copy only source assets, never local configuration, credentials or databases.
    (folder/'app').mkdir()
    for item in (ROOT/'app').iterdir():
        if item.suffix in ('.js','.html','.css','.py','.svg') or item.name=='mat_spec.json':
            data=item.read_text('utf8')
            if item.name=='counter.py':
                data=data.replace('ledger=Ledger({}) if VERIFY else Ledger()', 'ledger=Ledger({})')
                data=data.replace('connection=setup(URL,ledger,VERIFY)',FAKE+'\nconnection=setup(URL,ledger,True)')
            (folder/'app'/item.name).write_text(data,encoding='utf8')
    if (ROOT/'app'/'mats').is_dir():
        (folder/'app'/'mats').mkdir()
        for pdf in (ROOT/'app'/'mats').glob('*.pdf'):
            (folder/'app'/'mats'/pdf.name).write_bytes(pdf.read_bytes())
    (folder/'package.json').write_bytes((ROOT/'package.json').read_bytes())
    script=(ROOT/'server.js').read_text('utf8').replace('17839','18439').replace('17841','18441')
    (folder/'server.js').write_text(script,encoding='utf8')
    ca=prepare('127.0.0.1',folder/'tls')
    context=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_verify_locations(cadata=ca.read_bytes())
    return context


def owner(op='status',**fields):
    conn=http.client.HTTPConnection('127.0.0.1',18439,timeout=6)
    conn.request('POST','/shift',json.dumps(dict(op=op,**fields)),
                 {'Origin':LOCAL,'X-Newcoins':'owner','Content-Type':'application/json'})
    response=conn.getresponse()
    assert response.status==200
    return json.loads(response.read())


def launch(folder):
    for port in [18439,18441]:
        with socket.socket() as sock:
            if os.name=='posix':
                sock.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)  # restart after TIME_WAIT
            sock.bind(('127.0.0.1',port))
    entry="""import {start,credentials} from './server.js';
      await start({address:'127.0.0.1',internal:true,netmask:'255.255.255.255'},credentials('127.0.0.1','tls'))"""
    proc=sp.Popen(['node','--input-type=module','-e',entry],cwd=folder,
                  env=dict(os.environ,NEWCOINS_PYTHON=sys.executable),stdout=sp.PIPE,text=True,encoding='utf8')
    assert LOCAL in proc.stdout.readline()
    proc.stdout.readline()
    output=proc.stdout.readline()
    code=owner()['code']
    assert re.fullmatch(r'[0-9]{4}',code) and not re.search(r'\b[0-9]{4}\b',output)
    return proc,code


def stop(proc):
    if proc.poll() is not None:
        return
    conn=http.client.HTTPConnection('127.0.0.1',18439,timeout=5)
    conn.request('POST','/stop',headers={'Origin':LOCAL,'X-Newcoins':'stop'})
    assert conn.getresponse().status==200
    proc.wait(timeout=8)


def test():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp, sync_playwright() as pw:
        folder=Path(tmp)
        trust=setup(folder)
        # The WebKit test transport drops Set-Cookie on fulfilled navigations.
        # Only the synthetic TLS client keeps the session returned by the fixture.
        webkit=os.getenv('ENGINE')=='webkit'
        simulated={}
        def verified(route):
            request=route.request
            assert request.url.startswith(PHONE+'/')
            conn=http.client.HTTPSConnection('127.0.0.1',18441,context=trust,timeout=10)
            headers={k:v for k,v in request.all_headers().items() if k not in ['connection','content-length','host']}
            if webkit:
                context=request.frame.page.context
                if context in simulated:
                    headers['cookie']=simulated[context]
            conn.request(request.method,urlsplit(request.url).path,request.post_data_buffer,headers)
            response=conn.getresponse()
            if webkit and response.getheader('Set-Cookie'):
                simulated[context]=response.getheader('Set-Cookie').split(';',1)[0]
            route.fulfill(status=response.status,headers=dict(response.getheaders()),body=response.read())
            conn.close()

        proc,code=launch(folder)
        stop(proc)
        proc,newcode=launch(folder)
        try:
            assert code!=newcode
            browser=pw.webkit.launch() if os.getenv('ENGINE')=='webkit' else pw.chromium.launch(**(
                {'executable_path':os.environ['BROWSER_EXE']} if os.getenv('BROWSER_EXE') else {'channel':'chrome'}))
            desktop=browser.new_page()
            desktop.goto(LOCAL)
            desktop.click('#account')
            desktop.get_by_role('button',name='Google Таблица',exact=True).click()
            desktop.click('#settings')
            desktop.get_by_text('Открыть смену для телефонов',exact=True).click()
            desktop.get_by_text('Закрыть смену для телефонов',exact=True).wait_for()
            assert desktop.locator('#pairingCode').inner_text().endswith(newcode)
            def connect(width):
                ctx=browser.new_context(viewport={'width':width,'height':844},is_mobile=True,has_touch=True)
                ctx.route(PHONE+'/**',verified)
                ctx.add_init_script(STREAM)
                page=ctx.new_page()
                page.set_default_timeout(15000 if os.getenv('BROWSER_EXE') else 5500)
                page.goto(PHONE)
                name='Касса '+str(width)
                page.fill('#phoneName',name)
                page.fill('#pin',newcode)
                page.click('#join button')
                page.wait_for_selector('#camera')
                assert page.evaluate('isSecureContext && !document.cookie && document.documentElement.scrollWidth<=innerWidth')
                assert page.evaluate("""async()=>{for(const path of ['/google','/ledger','/stop','/shift','/detect','/device-lookup','/device-register','/oauth.local.json']){
                  const r=await fetch(path,{method:'POST',headers:operatorHeaders});if(r.ok)return false
                }return true}""")
                page.click('#settings')
                assert not page.get_by_text('Завершить работу',exact=True).count()
                page.click('#close')
                page.click('#account')
                page.get_by_text('Проверить доступ',exact=True).wait_for()
                assert page.evaluate('!desk')
                label=page.evaluate('deviceLabel')
                assert label and label in page.locator('#body').inner_text()
                assert page.evaluate('''async()=> (await fetch('/sale',{method:'POST',headers:{
                  ...operatorHeaders,'Content-Type':'application/json'},body:'{}'})).status===422''')
                label=name+' · '+label
                desktop.get_by_text('Обновить телефоны',exact=True).click()
                desktop.get_by_text('Подтвердить '+label,exact=True).click()
                desktop.get_by_text('Отозвать '+label,exact=True).wait_for()
                page.wait_for_timeout(300)
                page.get_by_text('Проверить доступ',exact=True).click()
                page.get_by_role('button',name='Google Таблица',exact=True).click()
                page.click('#rangeButton')
                page.fill('#rangeStart','20')
                page.fill('#rangeEnd','30')
                page.click('#rangePanel button[type=submit]')
                assert page.locator('#house option').count()==4
                assert page.locator('#checkout > #house:last-child').is_visible()
                assert page.locator('#checkoutStatus').is_hidden()
                return page

            a,b=connect(390),connect(412)
            assert not a.locator('#deviceLookup').count()
            original={d['label']:d['tag'] for d in owner()['devices']}
            tag_a,tag_b=(original[p.evaluate('deviceLabel')] for p in [a,b])
            assert tag_a!=tag_b and all(re.fullmatch('[A-HJ-NP-Z2-9]{8}',v) for v in original.values())
            def lookup(tag,expected):
                desktop.fill('#deviceLookup input',tag)
                desktop.click('#deviceLookup button')
                expect(desktop.locator('#deviceLookup+small')).to_contain_text(expected)
            lookup(tag_a.lower(),'Касса 390')
            lookup('0000','8 символов')
            # Names can coincide. Grants follow the random session label.
            b.click('#settings')
            b.fill('#phoneName','Касса 390')
            b.get_by_text('Сохранить имя',exact=True).click()
            expect(b.locator('#body')).to_contain_text('Имя сохранено')
            b.click('#close')
            desktop.get_by_text('Обновить телефоны',exact=True).click()
            for phone in [a,b]:
                label=phone.evaluate('deviceLabel')
                desktop.get_by_text('Отозвать Касса 390 · '+label,exact=True).wait_for()
            assert a.evaluate('deviceLabel')!=b.evaluate('deviceLabel')
            lookup(tag_b.lower(),'Касса 412')
            assert {d['label']:d['tag'] for d in owner()['devices']}==original
            assert a.evaluate("""async()=> (await fetch('/device-lookup',{method:'POST',
                headers:{'X-Newcoins':'owner','Content-Type':'application/json'},body:'{}'})).status===403""")
            for payload in [{'name':' '},{'name':'A'*33},{'name':'new','device':a.evaluate('deviceLabel')}]:
                b.wait_for_timeout(300)
                assert b.evaluate("""async data=>(await fetch('/name',{method:'POST',
                    headers:{...operatorHeaders,'Content-Type':'application/json'},body:JSON.stringify(data)})).status""",payload)==400
            if webkit and not a.evaluate("!!navigator.mediaDevices && !!document.createElement('canvas').captureStream"):
                # Windows WebKit may ship without MediaStream. Exercise the same
                # operator screen with oriented JPEGs in that case.
                a.select_option('#house','20')
                for i in (8,2):
                    a.set_input_files('#file',dict(name='test.jpg',mimeType='image/jpeg',buffer=images()[i]))
                    a.wait_for_timeout(300)
                    if i==2:
                        a.click('#chooseField')
                        area=a.locator('#stage')
                        assert abs(area.bounding_box()['width']/area.bounding_box()['height']-16/9)<.02
                        area.tap(position=dict(x=300,y=170))
                        area.tap(position=dict(x=50,y=170))
                        area.tap(position=dict(x=50,y=35))
                        area.tap(position=dict(x=300,y=35))
                        assert a.evaluate('editing.draft.v===2 && editing.draft.points[1][0]>10')
                        a.click('#cancelField')
                    a.click('#actions .primary')
                    if i==8:a.get_by_text('Сохранить ряд',exact=True).click()
                expect(a.locator('#sum')).to_have_text('76')
                browser.close()
                print('WebKit without MediaStream: verified test transport, pairing UI, device grants, wide layout, four taps, JPEG 76 OK')
                return
            def paint(page,i):
                page.evaluate('x=>paint(x)',base64.b64encode(images()[i]).decode())
                page.wait_for_timeout(300)
            def calibrate(page):
                paint(page,8)
                page.click('#camera')
                page.get_by_text('Снять ряд',exact=True).click()
                page.get_by_text('Сохранить ряд',exact=True).click()
                paint(page,2)
            check_layout(a)
            calibrate(a)
            check_layout(a)
            a.click('#chooseField')
            a.locator('#margins input[type=number]').first.fill('2')
            a.click('#saveField')
            assert b.evaluate("!read('profile:cam:rear') && !read('area:cam:rear')")
            calibrate(b)
            assert b.evaluate('zone()[0]===0')
            assert a.evaluate('zone()[0]===2')
            # Portrait stream keeps the full 1080x1920 view without 16:9 cropping and preserves calibration across rotation.
            b.click('#camera')
            b.evaluate('makePortrait()')
            paint(b,2)
            b.click('#camera')
            expect(b.locator('video')).to_be_visible()
            assert b.evaluate('profile?.resolution.join()==="1920,1080" && videoSize().join() === "1080,1920" && !document.querySelector("#turnCamera")')
            b.select_option('#house','20')
            b.get_by_text('Посчитать',exact=True).click()
            expect(b.locator('#sum')).to_have_text('76')
            b.click('#actions button:first-child')
            b.click('#settings')
            b.get_by_text('Новый ряд',exact=True).click()
            paint(b,8)
            b.get_by_text('Снять ряд',exact=True).click()
            b.get_by_text('Сохранить ряд',exact=True).click()
            paint(b,2)
            b.evaluate('makeLandscape()')
            paint(b,2)
            assert b.evaluate('profile?.resolution.join()==="1080,1920" && videoSize().join()==="1920,1080"')
            b.get_by_text('Посчитать',exact=True).click()
            expect(b.locator('#sum')).to_have_text('76')
            b.click('#actions button:first-child')
            b.select_option('#house','')
            b.evaluate('makePortrait()')
            paint(b,2)
            assert b.evaluate('profile && videoSize().join()==="1080,1920"')
            check_layout(b)
            for width,height in ((412,915),(844,390),(412,915)):
                b.set_viewport_size(dict(width=width,height=height))
                b.click('#chooseField')
                b.locator('#stage').scroll_into_view_if_needed()
                b.wait_for_timeout(120)
                box=b.locator('#stage').bounding_box()
                w,h=b.evaluate('videoSize()')
                scale=min(box['width']/w,box['height']/h)
                assert b.evaluate('getComputedStyle(video).objectFit==="contain"')
                for u,v in ((.9,.8),(.15,.8),(.15,.1),(.9,.1)):
                    b.touchscreen.tap(box['x']+box['width']/2+(u-.5)*w*scale,box['y']+box['height']/2+(v-.5)*h*scale)
                assert abs(b.locator('#stage').bounding_box()['y'] - box['y']) < 1
                assert b.evaluate('editing.points.length===4'),(width,box,b.evaluate('editing.points'))
                assert b.evaluate("editing.draft.points.flat().every((v,i)=>Math.abs(v-[90,80,15,80,15,10,90,10][i])<1.1)")
                b.click('#cancelField')
            def background(page,hidden):
                page.evaluate("""hidden=>{
                  Object.defineProperty(document,'hidden',{value:hidden,configurable:true});
                  document.dispatchEvent(new Event('visibilitychange'))
                }""",hidden)
                page.wait_for_timeout(300)
            background(b,True)
            assert b.evaluate("tracks.every(t=>t.readyState==='ended')")
            background(b,False)
            assert b.evaluate("live && profile && tracks.filter(t=>t.readyState==='live').length===1")
            if os.getenv('CAMERA_SOAK'):
                import statistics
                import time
                a.select_option('#house','20')
                requests=[]
                a.on('request',lambda r:requests.append(1) if r.url.endswith('/scan') else None)
                start=time.monotonic()
                times=[]
                a.evaluate("diagnostics=true;updateMeter()")
                for i in range(75):
                    if i%10==0:
                        a.set_viewport_size(dict(width=844,height=390) if i%20 else dict(width=390,height=844))
                    if i and i%20==0:
                        a.click('#camera')
                        a.click('#camera')
                        expect(a.locator('video')).to_be_visible()
                    a.wait_for_timeout(4010)
                    assert len(requests)==i
                    a.click('#actions .primary')
                    expect(a.locator('#sum')).to_have_text('76')
                    assert a.evaluate("tracks.filter(t=>t.readyState==='live').length===1")
                    times.append(a.evaluate('result.latency'))
                    a.click('#actions button:first-child')
                    if (i+1)%15==0:
                        print(i+1,'scans, median',statistics.median(times[-15:]),flush=True)
                assert len(requests)==len(times)
                print('Meter',a.evaluate("""()=>{
                  const m=meter.samples.filter(s=>!s.paused);
                  return {samples:m.length,live:Math.max(...m.map(s=>s.activeStreams)),
                    first:m.slice(0,15).map(s=>s.fps),last:m.slice(-15).map(s=>s.fps),
                    tasks:m.reduce((n,s)=>n+s.longTasks,0),heap:[m[0]?.heapMB,m.at(-1)?.heapMB]}
                }"""),flush=True)
                print('Seconds, p50, p95, max',round(time.monotonic()-start),
                      statistics.median(times),sorted(times)[71],max(times),flush=True)
            # Rapid retry must not be rejected by the operator rate limiter.
            a.select_option('#house','20')
            a.click('#actions .primary')
            expect(a.locator('#sum')).to_have_text('76')
            a.click('#actions button:first-child')
            def review(page,turn):
                page.click(f'[data-turn="{turn}"]')
                page.select_option('#house','20')
                page.get_by_text('Посчитать',exact=True).click()
                expect(page.locator('#sum')).to_have_text('76')
                expect(page.locator('#reviewLine')).to_have_text(f'Дом 20 · {turn}-я инкассация · 76 НК')
                page.click('#actions .primary')
                page.get_by_text('Подтвердить запись',exact=True).wait_for()
            for turn in (1,2):
                review(a,turn)
                a.get_by_text('Подтвердить запись',exact=True).click()
                expect(a.locator('#message')).to_contain_text('подтверждена')
                a.click('#actions .primary')
            review(a,3)
            review(b,3)
            assert b.evaluate('result.coins.length===10 && frame.width===1080 && frame.height===1920')
            background(b,True)
            background(b,False)
            assert b.evaluate("mode==='review' && result && sum(counts)===76 && !stream")
            for page in [a,b]:
                page.evaluate("document.querySelector('dialog .primary').click()")
            for page in [a,b]:
                expect(page.locator('#message')).to_contain_text(re.compile('подтверждена|остановлена'))
            assert sorted(p.evaluate("read('log')[0].status") for p in [a,b])==['duplicate','sent']
            assert (folder/'app'/'sent').read_text().splitlines()==['1 20','2 20','3 20']
            with sqlite3.connect(folder/'app'/'pending.sqlite3') as db:
                assert db.execute("SELECT COUNT(*) FROM orders WHERE state='sent'").fetchone()==(3,)
                saved=dict(db.execute("SELECT turn,tag FROM orders JOIN order_devices ON receipt=id"))
                assert saved[1]==saved[2]==tag_a and saved[3] in (tag_a,tag_b)
            # Force two simultaneous requests through distinct connections to the real ledger.
            raw = dict(date='2026-01-01T00:00:00.000Z',house='22',turn=2,counts=[1,0,0,0,0],total=1)
            def race(phone):
                if phone:
                    conn=http.client.HTTPSConnection('127.0.0.1',18441,context=trust,timeout=6)
                    conn.request('POST','/pair',newcode,{'Origin':PHONE,'Content-Type':'text/plain'})
                    joined=conn.getresponse()
                    assert joined.status==200
                    cookie=joined.getheader('Set-Cookie')
                    assert all(k in cookie for k in ('HttpOnly','Secure','SameSite=Strict'))
                    joined.read()
                    headers={'Origin':PHONE,'X-Newcoins':'operator','Cookie':cookie.split(';')[0]}
                    conn.request('POST','/desk',headers=headers)
                    pending=json.loads(conn.getresponse().read())
                    assert pending['desk'] is None
                    event=owner()['shift']
                    owner('allow',device=pending['device'],shift=event)
                else:
                    conn=http.client.HTTPConnection('127.0.0.1',18439,timeout=6)
                    event='fake-only'
                    headers={'Origin':LOCAL}
                barrier.wait(timeout=5)
                headers['Content-Type']='application/json'
                conn.request('POST','/sale' if phone else '/ledger',
                             json.dumps(dict(raw,id=str(uuid4()),event=event)),headers)
                return json.loads(conn.getresponse().read())['status']
            from threading import Barrier
            barrier=Barrier(2)
            with ThreadPoolExecutor(2) as pool:
                assert sorted(pool.map(race,[False,True]))==['duplicate','sent']
            assert (folder/'app'/'sent').read_text().splitlines().count('2 22')==1
            label='Касса 390 · '+a.evaluate('deviceLabel')
            desktop.get_by_text('Отозвать '+label,exact=True).click()
            desktop.get_by_text('Подтвердить '+label,exact=True).wait_for()
            assert a.evaluate('async()=>!(await operatorDesk())')
            a.wait_for_timeout(300)
            desktop.get_by_text('Закрыть смену для телефонов',exact=True).click()
            desktop.get_by_text('Открыть смену для телефонов',exact=True).wait_for()
            lookup(tag_a,'Касса 390')
            lookup(tag_b,'Касса 412')
            assert a.evaluate('async()=>!(await operatorDesk())')
            a.wait_for_timeout(320)
            assert a.evaluate("""async()=> (await fetch('/sale',{method:'POST',
                headers:{...operatorHeaders,'Content-Type':'application/json'},body:JSON.stringify(read('log')[0])})).status===422""")
            a.reload()
            a.wait_for_selector('#camera')
            assert a.evaluate("!!read('profile:cam:rear') && read('area:cam:rear')[0]===2")
            a.click('#settings')
            a.select_option('#preset','720')
            a.click('dialog .primary')
            paint(a,8)
            a.click('#camera')
            a.get_by_text('Снять ряд',exact=True).wait_for()
            assert a.evaluate("preset==='720' && !profile && !!read('profile:cam:rear')")
            paint(a,8)
            a.get_by_text('Снять ряд',exact=True).click()
            a.get_by_text('Сохранить ряд',exact=True).click()
            paint(a,2)
            # Light then dark calibration share the scan path and require explicit approval.
            from test_rows import scene,rows
            import cv2
            def show(objects):
                data=base64.b64encode(cv2.imencode('.png',scene(objects))[1]).decode()
                a.evaluate('x=>paint(x)',data)
                a.wait_for_timeout(350)
            a.select_option('#layout','light')
            show(rows[:5])
            a.get_by_text('Настроить',exact=True).click()
            a.get_by_text('Сохранить ряд',exact=True).click()
            a.select_option('#layout','dark')
            show(rows[5:7]+rows[8:])
            a.get_by_text('Настроить',exact=True).click()
            expect(a.locator('#message')).to_contain_text('3 (5 НК)')
            assert a.evaluate('!!profile && !profile.learned && !result.profile')
            a.click('#actions button')
            show(rows[5:])
            a.get_by_text('Настроить',exact=True).click()
            a.get_by_text('Сохранить ряд',exact=True).click()
            assert a.evaluate('profile.learned')
            show(rows)
            a.select_option('#layout','double')
            a.get_by_text('Настроить',exact=True).click()
            a.get_by_text('Сохранить оба ряда',exact=True).click()
            assert a.evaluate("profile.learned && layout.value==='light'")
            a.get_by_text('Посчитать',exact=True).click()
            expect(a.locator('#sum')).to_have_text('76')
            a.click('#actions button:first-child')
            # Simulate a hung scan, release the busy state, then submit a fresh frame.
            a.evaluate('''()=>{
                const original=window.fetch;
                window.fetch=(path,options)=>{
                  if(path!=='/scan')return original(path,options);
                  window.fetch=original;
                  return new Promise((resolve,reject)=>options.signal.addEventListener('abort',()=>reject(Error('Cancelled'))))
                }
            }''')
            a.get_by_text('Посчитать',exact=True).click()
            expect(a.locator('#message')).to_contain_text('Нет ответа кассы',timeout=19000)
            a.get_by_text('Посчитать',exact=True).click()
            expect(a.locator('#sum')).to_have_text('76')
            a.click('#actions button:first-child')
            a.click('#settings')
            a.check('#onDemand')
            a.check('#diagnostics')
            a.click('dialog .primary')
            expect(a.locator('#state')).to_contain_text('Стоп-кадр')
            assert a.evaluate("!stream && tracks.every(t=>t.readyState==='ended')")
            # Change the scene after aiming. The frozen preview contains 76.
            show(rows[3:4])
            requests=[]
            a.on('request',lambda r:requests.append(1) if r.url.endswith('/scan') else None)
            a.evaluate("()=>{scan(false);scan(false)}")
            expect(a.locator('#sum')).to_have_text('10')
            assert a.evaluate("!stream && !live && result.frameMs>0 && result.latency>=result.frameMs")
            print('Fresh frame/total ms',a.evaluate('[result.frameMs,result.latency]'),flush=True)
            a.click('#actions button:first-child')
            a.evaluate('window.deny=true')
            a.click('#actions .primary')
            expect(a.locator('#message')).to_contain_text('Разрешите')
            a.evaluate('window.deny=false;window.late=true')
            a.click('#actions .primary')
            background(a,True)
            background(a,False)
            a.wait_for_timeout(650)
            assert a.evaluate("!busy && !stream && tracks.every(t=>t.readyState==='ended')")
            assert len(requests)==1
            a.evaluate('window.late=false; video.requestVideoFrameCallback=()=>-1')
            a.click('#actions .primary')
            expect(a.locator('#message')).to_contain_text('свежий кадр',timeout=7000)
            assert len(requests)==1 and a.evaluate("tracks.every(t=>t.readyState==='ended')")
            a.evaluate('delete video.requestVideoFrameCallback')
            show(rows[5:])
            a.select_option('#layout','dark')
            a.get_by_text('Настроить',exact=True).click()
            a.get_by_text('Сохранить ряд',exact=True).click()
            assert a.evaluate('profile.learned && !stream')
            show(rows)
            # Send a quadrilateral through the actual operator API on a new frame.
            a.click('#chooseField')
            a.locator('#stage').scroll_into_view_if_needed()
            for u,v in ((.1,.06),(.96,.06),(.96,.94),(.3,.94)):
                box=a.locator('#stage').bounding_box()
                a.touchscreen.tap(box['x']+box['width']*u,box['y']+box['height']*v)
            a.click('#saveField')
            assert a.evaluate('zone().v===2')
            a.get_by_text('Посчитать',exact=True).click()
            expect(a.locator('#actions button:first-child')).to_have_text('Заново')
            assert a.evaluate('result.coins.some(edgeCoin) && sum(counts)<76')
            a.click('#actions button:first-child')
            a.evaluate('window.stale=true')
            a.click('#settings')
            a.select_option('#devices','second')
            a.click('dialog .primary')
            expect(a.locator('#message')).to_contain_text('недоступна')
            assert a.evaluate('!read("device") && !stream')
            a.evaluate('window.stale=false')
            a.click('#account')
            a.get_by_text('Выйти с телефона',exact=True).click()
            expect(a.locator('#phoneName')).to_have_value('Касса 390')
            a.fill('#pin',newcode)
            a.click('#join button')
            expect(a.locator('#camera')).to_be_visible()
            a.click('#account')
            a.get_by_text('Проверить доступ',exact=True).wait_for()
            assert a.evaluate('deviceName==="Касса 390" && !desk')
            a.click('#close')
            # Verify on-demand network errors are not misreported as camera failures,
            # camera switches clean up old tracks, #field hides over uncropped live video,
            # listCameras preserves explicit selection before permission, and mid-open pause resumes.
            a.click('#camera')
            expect(a.locator('#state')).to_contain_text('Стоп-кадр')
            a.evaluate('''()=>{
                const orig=window.fetch;
                window.fetch=(path,opts)=>{
                    if(path==='/scan'){window.fetch=orig;return Promise.reject(new TypeError('Failed to fetch'))}
                    return orig(path,opts)
                }
            }''')
            a.click('#actions .primary')
            expect(a.locator('#message')).to_contain_text('окно запуска')
            assert a.evaluate("!stream && tracks.every(t=>t.readyState==='ended')")
            a.click('#settings')
            a.uncheck('#onDemand')
            a.check('#diagnostics')
            a.select_option('#devices','front')
            a.click('dialog .primary')
            expect(a.locator('video')).to_be_visible()
            assert a.evaluate("getComputedStyle(document.querySelector('#field')).display==='none'")
            for dev in ('second',''):
                a.click('#settings')
                a.select_option('#devices',dev)
                a.click('dialog .primary')
                expect(a.locator('video')).to_be_visible()
            assert a.evaluate("live && tracks.filter(t=>t.readyState==='live').length===1")
            assert a.evaluate("getComputedStyle(document.querySelector('#field')).display==='block'")
            assert a.evaluate("""async()=>{
                const s=document.createElement('select'),orig=navigator.mediaDevices.enumerateDevices;
                navigator.mediaDevices.enumerateDevices=async()=>[{deviceId:'',kind:'videoinput',label:''}];
                try{await listCameras(s,'rear');return s.value==='rear'}finally{navigator.mediaDevices.enumerateDevices=orig}
            }""")
            a.click('#camera')
            a.evaluate('window.late=true')
            a.click('#camera')
            a.wait_for_timeout(150)
            background(a,True)
            a.wait_for_timeout(700)
            assert a.evaluate("suspended && !stream && tracks.every(t=>t.readyState==='ended')")
            a.evaluate('window.late=false')
            background(a,False)
            expect(a.locator('video')).to_be_visible()
            assert a.evaluate("live && !suspended && tracks.filter(t=>t.readyState==='live').length===1")
            a.click('#camera')
            print('Fresh-frame timeout, stale device, quadrilateral, name and rejoin OK',flush=True)
            if os.getenv('CAMERA_BENCH'):
                for url in (PHONE+'/bench.html',PHONE):
                    for setting,device in [('native',''),('native','front'),('native','rear'),('native','second'),('720',''),('1080','')]:
                        a.goto(url)
                        minimal=url.endswith('html')
                        if minimal:
                            a.select_option('select[aria-label="Разрешение"]',setting)
                            a.select_option('#choice',device)
                            a.click('#run')
                            expect(a.locator('#export')).to_be_enabled()
                        else:
                            a.click('#settings')
                            a.uncheck('#onDemand')
                            a.select_option('#devices',device)
                            a.select_option('#preset',setting)
                            a.check('#diagnostics')
                            a.click('dialog .primary')
                            a.click('#camera')
                            expect(a.locator('video')).to_be_visible()
                        if setting=='native':
                            assert a.evaluate("!('width' in lastConstraints || 'height' in lastConstraints || 'frameRate' in lastConstraints)")
                        a.wait_for_timeout(4150)
                        with a.expect_download() as event:
                            a.click('#export' if minimal else '#downloadStats')
                        data=event.value.path().read_text('utf8')
                        assert not any(key in data for key in ('deviceId','groupId','rear','token','cookie','image'))
                        records=[s for s in json.loads(data) if not s['paused']]
                        assert len(records)>=3 and all(s['activeStreams']==1 for s in records)
                        assert records[-1]['choice']=={'':'environment','front':'user','rear':'choice-1','second':'choice-2'}[device]
                        print(records[-1]['mode'],records[-1]['choice'],setting,records[-1]['source'],[s['fps'] for s in records],flush=True)
                        a.click('#run' if minimal else '#camera')
                        assert a.evaluate("tracks.every(t=>t.readyState==='ended')")
            browser.close()
            print('TLS verified, restart, shared code, two isolated browser contexts, synthetic stream, range, 3 rounds, duplicate and revocation OK')
        finally:
            stop(proc)


if __name__=='__main__':
    test()
