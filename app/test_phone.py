"""Offline synthetic checkout, two separate phone contexts. Never contacts Google."""
import io
import json
import os
import re
import subprocess as sp
import sys
from pathlib import Path
from urllib.request import urlopen, Request
import cv2 as cv
from PIL import Image
from playwright.sync_api import sync_playwright, expect
from test_vision import synthetic, row

ROOT=Path(__file__).resolve().parents[1]
LOCAL='http://127.0.0.1:'+os.getenv('NEWCOINS_PORT','17839')
MOBILE='http://127.0.0.1:'+os.getenv('NEWCOINS_PHONE_PORT','17841')


def shot(layout, rotate=False):
    frame=synthetic(layout,shift=0 if layout==row else 45)
    image=Image.fromarray(cv.cvtColor(frame,cv.COLOR_BGR2RGB))
    exif=Image.Exif()
    if rotate:
        image=image.transpose(Image.Transpose.ROTATE_90)
        exif[274]=6
    data=io.BytesIO()
    image.save(data,'JPEG',quality=95,exif=exif)
    return dict(name='coins.jpg',mimeType='image/jpeg',buffer=data.getvalue())


def launch(network):
    # The test network binds a real second socket on loopback only.
    bind="import {start} from './server.js';await start({address:'127.0.0.1',internal:true,netmask:'255.255.255.255'})"
    args=['--input-type=module','-e',bind] if network else ['server.js']
    proc=sp.Popen(['node',*args],cwd=ROOT,env=dict(os.environ,NEWCOINS_PYTHON=sys.executable),
                  stdout=sp.PIPE,text=True,encoding='utf8')
    assert LOCAL in proc.stdout.readline()
    return proc


def finish(proc):
    if proc.poll() is None:
        try:
            headers={'Origin':LOCAL,'X-Newcoins':'stop'}
            urlopen(Request(LOCAL+'/stop',data=b'',headers=headers),timeout=4)
            proc.wait(timeout=7)
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=5)
    assert proc.returncode==0


def mobile(browser,code,width,height):
    messages=[]
    def connect():
        page=browser.new_page(viewport=dict(width=width,height=height),is_mobile=True,has_touch=True)
        page.on('pageerror',lambda e:messages.append(str(e)))
        page.goto(MOBILE)
        page.fill('#pin',code)
        page.click('#join button')
        expect(page.locator('#desk')).to_be_visible()
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
        assert page.evaluate("document.querySelector('#scan').getBoundingClientRect().bottom <= innerHeight")
        return page
    a,b=connect(),connect()
    def load(layout,rotate=False):
        a.set_input_files('#file',shot(layout,rotate))
        expect(a.locator('#scan')).to_be_enabled()
        assert a.locator('#field').get_attribute('viewBox')=='0 0 1920 1080'
        a.click('#scan')
        expect(a.locator('#scan')).to_be_hidden()
    a.set_input_files('#file',dict(name='bad.heic',mimeType='image/heic',buffer=b'invalid'))
    expect(a.locator('#msg')).to_contain_text('JPEG')
    load(row,True)
    expect(a.locator('#step')).to_have_text('Калибровка')
    a.click('#confirmRow')
    expect(b.locator('#step')).to_have_text('Калибровка')
    from test_vision import pay
    b.select_option('#layout','light')
    b.set_input_files('#file',shot(pay[::2]))
    b.click('#scan')
    b.click('#confirmRow')
    b.click('#reset')
    b.select_option('#layout','dark')
    b.set_input_files('#file',shot(pay[1::2]))
    b.click('#scan')
    b.click('#confirmRow')
    expect(b.locator('#step')).to_have_text('Подсчёт')
    b.set_input_files('#file',shot(pay))
    b.click('#scan')
    expect(b.locator('#sum')).to_have_text('76 НК')
    b.click('#reset')
    b.select_option('#layout','double')
    b.set_input_files('#file',shot(pay))
    b.click('#scan')
    b.click('#confirmRow')
    expect(b.locator('#step')).to_have_text('Подсчёт')
    expect(a.locator('#step')).to_have_text('Подсчёт')
    load([(195,234,20,False),(455,500,10,False)])
    expect(a.locator('#sum')).to_have_text('30 НК')
    assert a.evaluate('document.documentElement.scrollWidth<=innerWidth')
    a.evaluate("Object.defineProperty(navigator,'clipboard',{value:null,configurable:true});document.execCommand=()=>false")
    a.click('#copy')
    expect(a.locator('#manual')).to_have_value('30')
    load([(60,424,20,False)])
    expect(a.locator('#msg')).to_contain_text('от края')
    expect(a.locator('#sum')).to_have_text('0 НК')
    # With the sheet tilted and EXIF rotated, choose a narrower active area.
    load([(195,240,20,False),(390,500,5,False),(800,500,10,False)],True)
    expect(a.locator('#sum')).to_have_text('35 НК')
    a.locator('#zonePanel summary').click()
    a.locator('#margins input').first.fill('30')
    expect(a.locator('#receipt')).to_be_hidden()
    assert b.locator('#margins input').first.input_value()=='0'
    assert a.evaluate("JSON.parse(localStorage.getItem('newcoins:phone:field:v1'))[0]===30")
    from vision import plane
    import numpy as np
    corners = plane(synthetic([(195,240,20,False),(390,500,5,False),(800,500,10,False)],shift=45))[1]
    projected = cv.perspectiveTransform(np.float32([[[390,0],[1300,0],[1300,850],[390,850]]]),corners)
    path=a.locator('#field path').last.get_attribute('d')
    rendered=np.array([float(n) for n in re.findall(r'[-\d.]+',path)]).reshape(1,4,2)
    assert np.max(np.abs(rendered-projected))<3
    a.click('#scan')
    expect(a.locator('#sum')).to_have_text('10 НК')
    expect(a.locator('#msg')).to_contain_text('от края')
    a.click('#chooseArea')
    a.locator('#stage').scroll_into_view_if_needed()
    for uv in ((.52,.02),(.98,.02),(.98,.98),(.14,.98)):
        xy=a.evaluate("""([u,v])=>{
            const [x,y]=projectSheet(corners,u,v);
            const p=new DOMPoint(x,y).matrixTransform(el('field').getScreenCTM());
            return [p.x,p.y]
        }""",list(uv))
        a.touchscreen.tap(*xy)
    assert a.is_enabled('#saveArea'),(a.evaluate('points'),messages)
    a.click('#saveArea')
    a.click('#scan')
    expect(a.locator('#sum')).to_have_text('10 НК')
    expect(a.locator('#msg')).to_contain_text('от края')
    a.click('#whole')
    a.click('#scan')
    expect(a.locator('#sum')).to_have_text('35 НК')
    assert not messages,messages
    a.click('#leave')
    expect(a.locator('#pin')).to_be_visible()
    b.click('#leave')
    a.close();b.close()


def test():
    browser_name=os.getenv('ENGINE','chromium')
    with sync_playwright() as pw:
        opts={}
        if os.getenv('BROWSER_EXE'):
            opts['executable_path']=os.environ['BROWSER_EXE']
        browser=getattr(pw,browser_name).launch(**opts)
        proc=launch(False)
        try:
            page=browser.new_page(viewport={'width':1366,'height':768})
            page.goto(LOCAL+'/?test')
            page.click('#demo')
            page.get_by_text('Снять ряд',exact=True).click()
            page.get_by_text('Сохранить ряд',exact=True).click()
            page.get_by_text('Посчитать',exact=True).click()
            expect(page.locator('#sum')).to_have_text('76')
            page.click('#sum')
            page.locator('#manualCopy, #copied:not(:empty)').first.wait_for(timeout=3000)
            assert page.locator('#field').get_attribute('viewBox')=='0 0 1920 1080'
            assert not page.locator('#house').is_visible()
            # Verify the viewBox maps a 10% crop to the same source pixels used by Python.
            page.evaluate("showField(document.getElementById('field'),1920,1080,null,[10,5,10,5])")
            edge=page.locator('#field path').last
            assert edge.get_attribute('d')=='M192 54L1728 54L1728 1026L192 1026Z'
            assert page.evaluate('!!document.querySelector("#field").getScreenCTM()')
            page.close()
        finally:
            finish(proc)
        proc=launch(True)
        try:
            proc.stdout.readline()
            proc.stdout.readline()
            req=Request(LOCAL+'/shift',data=b'{"op":"status"}',
                        headers={'Origin':LOCAL,'X-Newcoins':'owner','Content-Type':'application/json'})
            code=json.load(urlopen(req,timeout=5))['code']
            assert len(code)==4
            mobile(browser,code,390,844)
            mobile(browser,code,412,915)
            mobile(browser,code,360,740)
        finally:
            finish(proc)
        browser.close()
    print(browser_name,'desktop, stop, 3 pairs of phones, EXIF, 30 NK, copy fallback and edge OK')


if __name__=='__main__':
    test()
