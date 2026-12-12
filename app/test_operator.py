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
 const surface=document.createElement('canvas');
 surface.width=1920;surface.height=1080;
 window.paint=async data=>{
   const img=await createImageBitmap(new Blob([Uint8Array.from(atob(data),c=>c.charCodeAt(0))]));
   surface.getContext('2d').drawImage(img,0,0);img.close()
 };
 navigator.mediaDevices.getUserMedia=async ({video})=>{
   if(video.facingMode?.ideal!=='environment')throw Error('Rear camera expected');
   const stream=surface.captureStream(20);
   stream.getVideoTracks()[0].getSettings=()=>({deviceId:'rear'});
   setTimeout(()=>surface.getContext('2d').drawImage(surface,0,0),50);
   return stream
 }
})()"""


def setup(folder):
    # Copy only source assets, never local configuration, credentials or databases.
    (folder/'app').mkdir()
    for item in (ROOT/'app').iterdir():
        if item.suffix in ('.js','.html','.css','.py','.svg'):
            data=item.read_text('utf8')
            if item.name=='counter.py':
                data=data.replace('ledger=Ledger({}) if VERIFY else Ledger()', 'ledger=Ledger({})')
                data=data.replace('connection=setup(URL,ledger,VERIFY)',FAKE+'\nconnection=setup(URL,ledger,True)')
            (folder/'app'/item.name).write_text(data,encoding='utf8')
    (folder/'package.json').write_bytes((ROOT/'package.json').read_bytes())
    script=(ROOT/'server.js').read_text('utf8').replace('17839','18439').replace('17841','18441')
    (folder/'server.js').write_text(script,encoding='utf8')
    ca=prepare('127.0.0.1',folder/'tls')
    context=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_verify_locations(cadata=ca.read_bytes())
    return context


def launch(folder):
    for port in [18439,18441]:
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',port))
    entry="""import {start,credentials} from './server.js';
      await start({address:'127.0.0.1',internal:true,netmask:'255.255.255.255'},credentials('127.0.0.1','tls'))"""
    proc=sp.Popen(['node','--input-type=module','-e',entry],cwd=folder,
                  env=dict(os.environ,NEWCOINS_PYTHON=sys.executable),stdout=sp.PIPE,text=True,encoding='utf8')
    assert LOCAL in proc.stdout.readline()
    proc.stdout.readline()
    return proc,re.search(r'(\d{8})\s*$',proc.stdout.readline()).group(1)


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
        def verified(route):
            request=route.request
            assert request.url.startswith(PHONE+'/')
            conn=http.client.HTTPSConnection('127.0.0.1',18441,context=trust,timeout=10)
            headers={k:v for k,v in request.all_headers().items() if k not in ['connection','content-length','host']}
            conn.request(request.method,urlsplit(request.url).path,request.post_data_buffer,headers)
            response=conn.getresponse()
            route.fulfill(status=response.status,headers=dict(response.getheaders()),body=response.read())
            conn.close()

        proc,code=launch(folder)
        stop(proc)
        proc,newcode=launch(folder)
        try:
            assert code!=newcode
            browser=pw.chromium.launch(channel='chrome')
            desktop=browser.new_page()
            desktop.goto(LOCAL)
            desktop.click('#account')
            desktop.get_by_role('button',name='Google Таблица',exact=True).click()
            desktop.click('#settings')
            desktop.get_by_text('Открыть смену для телефонов',exact=True).click()
            desktop.get_by_text('Закрыть смену для телефонов',exact=True).wait_for()
            def connect(width):
                ctx=browser.new_context(viewport={'width':width,'height':844},is_mobile=True,has_touch=True)
                ctx.route(PHONE+'/**',verified)
                ctx.add_init_script(STREAM)
                page=ctx.new_page()
                page.set_default_timeout(5500)
                page.goto(PHONE)
                page.fill('#pin',newcode)
                page.click('#join button')
                page.wait_for_selector('#camera')
                assert page.evaluate('isSecureContext && !document.cookie && document.documentElement.scrollWidth<=innerWidth')
                assert page.evaluate("""async()=>{for(const path of ['/google','/ledger','/stop','/shift','/detect','/oauth.local.json']){
                  const r=await fetch(path,{method:'POST',headers:operatorHeaders});if(r.ok)return false
                }return true}""")
                page.click('#settings')
                assert not page.get_by_text('Завершить работу',exact=True).count()
                page.click('#close')
                page.click('#account')
                page.get_by_role('button',name='Google Таблица',exact=True).click()
                page.click('#rangeButton')
                page.fill('#rangeStart','20')
                page.fill('#rangeEnd','30')
                page.click('#rangePanel button[type=submit]')
                assert page.locator('#house option').count()==4
                return page

            a,b=connect(390),connect(412)
            def paint(page,i):
                page.evaluate('x=>paint(x)',base64.b64encode(images()[i]).decode())
                page.wait_for_timeout(300)
            def calibrate(page):
                paint(page,8)
                page.click('#camera')
                page.get_by_text('Снять ряд',exact=True).click()
                page.get_by_text('Сохранить ряд',exact=True).click()
                paint(page,2)
            calibrate(a)
            a.click('#chooseField')
            a.locator('#margins input[type=number]').first.fill('2')
            a.click('#saveField')
            assert b.evaluate("!read('profile:cam:rear') && !read('area:cam:rear')")
            calibrate(b)
            assert b.evaluate('zone()[0]===0')
            assert a.evaluate('zone()[0]===2')
            def review(page,turn):
                page.click(f'[data-turn="{turn}"]')
                page.select_option('#house','20')
                page.get_by_text('Посчитать',exact=True).click()
                expect(page.locator('#sum')).to_have_text('76')
                page.click('#actions .primary')
                page.get_by_text('Подтвердить запись',exact=True).wait_for()
            for turn in (1,2):
                review(a,turn)
                a.get_by_text('Подтвердить запись',exact=True).click()
                expect(a.locator('#message')).to_contain_text('подтверждена')
                a.click('#actions .primary')
            review(a,3)
            review(b,3)
            for page in [a,b]:
                page.evaluate("document.querySelector('dialog .primary').click()")
            for page in [a,b]:
                expect(page.locator('#message')).to_contain_text(re.compile('подтверждена|остановлена'))
            assert sorted(p.evaluate("read('log')[0].status") for p in [a,b])==['duplicate','sent']
            assert (folder/'app'/'sent').read_text().splitlines()==['1 20','2 20','3 20']
            with sqlite3.connect(folder/'app'/'pending.sqlite3') as db:
                assert db.execute("SELECT COUNT(*) FROM orders WHERE state='sent'").fetchone()==(3,)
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
                    event=json.loads(conn.getresponse().read())['desk']['event']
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
            desktop.get_by_text('Закрыть смену для телефонов',exact=True).click()
            desktop.get_by_text('Открыть смену для телефонов',exact=True).wait_for()
            assert a.evaluate('async()=>!(await operatorDesk())')
            a.wait_for_timeout(320)
            assert a.evaluate("""async()=> (await fetch('/sale',{method:'POST',
                headers:{...operatorHeaders,'Content-Type':'application/json'},body:JSON.stringify(read('log')[0])})).status===422""")
            a.reload()
            a.wait_for_selector('#camera')
            assert a.evaluate("!!read('profile:cam:rear') && read('area:cam:rear')[0]===2")
            browser.close()
            print('TLS verified, restart, shared code, two isolated Chrome contexts, synthetic stream, range, 3 rounds, duplicate and revocation OK')
        finally:
            stop(proc)


if __name__=='__main__':
    test()
