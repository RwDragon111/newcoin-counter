import os
from playwright.sync_api import sync_playwright
import numpy as np
import cv2
import base64
import tempfile
from test_vision import synthetic,row,pay
from pathlib import Path
from layout_checks import check_layout

url='http://127.0.0.1:'+os.getenv('COIN_TEST_PORT','17840')+'/?test'
def video_frame(layout,gain=1):
    img=synthetic(layout,gain=gain)
    return base64.b64encode(cv2.imencode('.png',img)[1]).decode()

preload="""(() => {
 const camera=document.createElement('canvas');
 camera.width=1920;camera.height=1080;
 const g=camera.getContext('2d');
 window.paint=async data=>{
   const bytes=Uint8Array.from(atob(data),x=>x.charCodeAt(0));
   const img=await createImageBitmap(new Blob([bytes],{type:'image/png'}));
   g.drawImage(img,0,0); img.close();
 };
 navigator.mediaDevices.getUserMedia=async ()=>{
   const stream=camera.captureStream(30);
   const track=stream.getVideoTracks()[0];
   track.getSettings=()=>({deviceId:'test-camera',width:1920,height:1080});
   setTimeout(()=>g.drawImage(camera,0,0),80);
   return stream;
 };
})();"""
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d, sync_playwright() as p:
    def launch():
        global context,page
        context=p.chromium.launch_persistent_context(d,channel='chrome',headless=True,viewport={'width':1440,'height':900})
        context.add_init_script(preload)
        page=context.new_page()
        page.set_default_timeout(4000)
        page.on('pageerror',lambda e:print('ERROR',e))
        page.goto(url)
    def until(expr):
        for _ in range(100):
            if page.evaluate(expr):return
            page.wait_for_timeout(35)
        raise AssertionError(page.locator('body').inner_text())
    def click(css):page.locator(css).click()
    def paint(data):
        page.evaluate('data=>window.paint(data)',data)
        page.wait_for_timeout(115)
    def start(data):
        paint(data)
        click('#camera')
        until('live && video.readyState>=2 && !busy')
    def snap(mode):
        page.keyboard.press('Space')
        until('mode==="'+mode+'" && !busy')
    launch()
    check_layout(page)
    click('#settings')
    page.check('#markers')
    click('dialog .primary')
    dark_row=[(x,y,v,True) for x,y,v,_ in row]
    start(video_frame(dark_row[1:]))
    page.select_option('#layout','dark')
    snap('setup')
    assert page.evaluate('!!result.calibrationError && !result.profile && !profile')
    assert 'Чёрная сторона' in page.locator('#message').inner_text()
    page.keyboard.press('Enter')
    assert page.evaluate('!profile')
    click('#actions button')
    paint(video_frame(row))
    page.select_option('#layout','light')
    snap('setup')
    assert page.evaluate("result.profile && !result.profile.learned && result.coins.length===5")
    click('#actions .primary')
    assert page.evaluate("profile && !profile.learned")
    paint(video_frame(dark_row))
    page.select_option('#layout','dark')
    click('#calibrate')
    until("mode==='setup'")
    assert page.evaluate("result.profile.learned && result.coins.length===5")
    click('#actions .primary')
    assert page.evaluate("profile.learned")
    click('#settings')
    page.get_by_text('Новый ряд',exact=True).click()
    paint(video_frame(row))
    page.select_option('#layout','light')
    click('#actions .primary')
    until("mode==='setup' && !busy")
    click('#actions .primary')
    paint(video_frame(dark_row))
    page.select_option('#layout','dark')
    click('#calibrate')
    until("mode==='setup'")
    click('#actions .primary')
    assert page.evaluate('profile.learned')
    check_layout(page)
    # Pick opposite corners on the perspective-corrected sheet in live video.
    click('#chooseField')
    for uv in [[.86,.84],[.12,.84],[.12,.18],[.86,.18]]:
        x,y=page.evaluate('''([u,v])=>{
            const [x,y]=projectSheet(profile.marks,u,v);
            const p=new DOMPoint(x,y).matrixTransform(document.querySelector('#field').getScreenCTM());
            return [p.x,p.y]
        }''',uv)
        page.mouse.click(x,y)
    assert np.allclose(page.evaluate('editing.draft.points'),[[86,84],[12,84],[12,18],[86,18]],atol=.5)
    click('#saveField')
    assert page.evaluate('zone().points[1][0]>11 && profile.learned')
    click('#chooseField')
    click('#fullField')
    click('#saveField')
    payloads=[video_frame(pay,g) for g in [.80,.95,1,1.1,1.13]]
    times=[]
    for i in range(25):
        paint(payloads[i%5])
        snap('review')
        assert page.evaluate('sum(counts)===76 && counts.every(n=>n===2) && !needCheck'),page.evaluate('({counts,result})')
        times.append(page.evaluate('result.latency'))
        if i==0:

            click('#actions .primary')
            until("mode==='done'")
            click('#actions .primary')
        else:click('#actions button:first-child')
    print('Browser','n',len(times),'p50 p95 max',np.percentile(times,[50,95,100]),times)
    context.close()
    launch()
    start(payloads[2])
    assert page.evaluate('profile.learned && profile.marks && historyRows().length===1')
    snap('review')
    assert page.evaluate('sum(counts)===76')
    print('Relaunch OK')
    context.close()
