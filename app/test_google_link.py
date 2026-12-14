"""Local login, selection and three receipts. Uses an in-memory fake, never Google."""
import base64
import hashlib
import json
import os
from pathlib import Path
import secrets
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.parse import parse_qs,urlsplit,urlencode
from urllib.request import urlopen
from urllib.error import HTTPError
from playwright.sync_api import sync_playwright
import google_link
from google_link import Connection,SCOPE
from demo import images
sys.argv.append('--verify')
import counter

class Vault:
    value=None
    def read(self):return self.value
    def save(self,item):self.value=item
    def clear(self):self.value=None

class Fake:
    client='test'
    writes=0
    revoked=False
    def __init__(self):
        self.cells={'A1:A8':['№ дома','7','20','26','30','31','19'],'D1':['Первая инкассация'],'F1':['Вторая инкассация']}
        self.code=secrets.token_urlsafe()
        self.refresh=secrets.token_urlsafe()
    def start(self,url):
        q=parse_qs(urlsplit(url).query)
        assert q['scope']==[SCOPE] and q['trigger_onepick']==['true']
        assert q['code_challenge_method']==['S256'] and q['prompt']==['consent']
        self.q=q
        return True
    def exchange(self,code,verifier,redirect):
        assert code==self.code and self.q['redirect_uri']==[redirect]
        assert self.q['code_challenge']==[base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')]
        return self.refresh
    def open_file(self,c):
        assert c['file']=='test-only' and c['refresh']==self.refresh
        return self
    def revoke(self,r):
        self.revoked=r==self.refresh
        return self.revoked
    def metadata(self):
        props=dict(sheetType='GRID',gridProperties=dict(rowCount=8,columnCount=11))
        return dict(properties={'title':'Example'},sheets=[dict(properties=dict(props,sheetId=i,title=t)) for i,t in enumerate(('Demo','Old'))])
    def read(self,ranges):
        name,addr=ranges[0].split('!')
        title=name.strip("'")
        index=('Demo','Old').index(title)
        cells=self.cells.get(addr,[])
        rows=[{'values':[dict(formattedValue=c) if isinstance(c,str) else c]} for c in cells]
        if addr=='1:1' and title=='Demo':
            rows=[{'values':[{}]*7+[{'formattedValue':'Зарплата'}, {}, {'formattedValue':'Третья (финальная) инкассация'}]}]
        return {'sheets':[dict(properties=dict(sheetId=index,title=title),data=[dict(rowData=rows)])]}
    def write(self,requests):
        req=requests[0]['updateCells']
        assert req['start']['rowIndex']==2 and req['start']['sheetId']==0
        col={3:'D',5:'F',9:'J'}[req['start']['columnIndex']]
        self.cells[col+'3']=req['rows'][0]['values']
        self.writes+=1

def text(page,name):
    return page.get_by_text(name,exact=True)

def test():
    fake=Fake()
    vault=Vault()
    with TemporaryDirectory() as tmp, counter.LocalServer(('127.0.0.1',counter.PORT),counter.Handler) as server, sync_playwright() as p:
        Thread(target=server.serve_forever,daemon=True).start()
        def manager():
            return Connection(counter.URL,counter.ledger,fake,vault,fake.start,Path(tmp)/'test.db')
        counter.connection=manager()
        browser=p.chromium.launch(channel='chrome',headless=True)
        page=browser.new_page(viewport={'width':1366,'height':768},permissions=['clipboard-read','clipboard-write'])
        page.set_default_timeout(7500)
        page.goto(counter.URL+'/?test')
        page.click('#account')
        text(page,'Подключить Google Таблицу').click()
        text(page,'Отменить вход').click()
        text(page,'Подключить Google Таблицу').wait_for()
        assert not counter.connection.pending
        text(page,'Подключить Google Таблицу').click()
        text(page,'Отменить вход').wait_for()
        args=dict(code=fake.code,state='wrong',picked_file_ids='test-only')
        root=fake.q['redirect_uri'][0]+'/?'
        try:urlopen(root+urlencode(args))
        except HTTPError as err:assert err.code==400
        else:raise AssertionError('state')
        args['state']=fake.q['state'][0]
        callback=browser.new_page()
        callback.goto(root+urlencode(args))
        assert callback.url==counter.URL+'/connected'
        assert not counter.connection.callback({k:[v] for k,v in args.items()})
        page.get_by_label('Лист таблицы').select_option('0')
        fake.cells['A1:A8'].append('7')
        text(page,'Выбрать лист').click()
        page.locator('#googleInfo').filter(has_text='неповторяющихся').wait_for()
        fake.cells['A1:A8'].pop()
        page.get_by_label('Лист таблицы').select_option('0')
        text(page,'Выбрать лист').click()
        page.get_by_label('Торговый дом').wait_for()
        house=page.locator('#house')
        def choose(tab):
            page.click('#account')
            page.get_by_label('Лист таблицы').select_option(str(tab))
            text(page,'Выбрать лист').click()
            house.wait_for()
        def scope(a,b):
            page.fill('#rangeStart',str(a))
            page.fill('#rangeEnd',str(b))
            text(page,'Применить').click()
        def select_turn(turn):
            page.get_by_role('button',name=str(turn)+'-я инкассация').click()
        def selected():
            return page.locator('#rounds [aria-pressed=true]').inner_text()
        page.click('#rangeButton')
        scope(30,20)
        assert page.inner_text('#rangeError')
        scope(21,25)
        assert house.is_disabled()
        page.click('#rangeButton')
        page.click('#clearRange')
        assert house.locator('option').count()==7
        page.click('#rangeButton')
        scope(20,30)
        assert house.locator('option').all_text_contents()==['Выберите дом','Дом 20','Дом 26','Дом 30']
        select_turn(3)
        for number in ('20','26','30'):
            house.select_option(number)
            assert selected()=='3-я'
        choose(1)
        assert page.locator('#checkout > #house:last-child').is_visible()
        assert page.locator('#checkoutStatus').is_hidden()
        assert page.locator('[data-turn="3"]').is_disabled()
        assert not page.locator('[data-turn="2"]').is_disabled()
        assert house.locator('option').count()==7 and selected()=='1-я'
        choose(0)
        assert selected()=='3-я'
        counter.connection=manager()
        page.reload()
        house.wait_for()
        assert selected()=='3-я' and house.locator('option').count()==4
        assert not house.input_value()
        for width,height in ((1366,768),(1920,1080),(390,844)):
            page.set_viewport_size(dict(width=width,height=height))
            assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
            print('Viewport',width,'rows',page.locator('#rows').bounding_box()['height'],'stage',page.locator('#stage').bounding_box()['height'])
        page.set_viewport_size(dict(width=1366,height=768))
        for turn,n in [(1,8),(2,2),(3,8)]:
            select_turn(turn)
            house.select_option('20')
            page.set_input_files('#file',{'name':'demo.jpg','mimeType':'image/jpeg','buffer':images()[n]})
            page.wait_for_timeout(350)
            if turn==1:
                text(page,'Снять ряд').click()
                text(page,'Сохранить ряд').click()
            text(page,'Посчитать').click()
            text(page,'Сверить').wait_for()
            assert page.is_disabled('#settings')  # Settings must not discard an unconfirmed sale.
            if turn==1:
                page.evaluate("()=>{counts[4]+=100;totals()}")
                before=page.evaluate("[counts,mode,document.querySelector('#message').textContent]")
                page.click('#sum')
                text(page,'Скопировано').wait_for()
                assert page.evaluate("navigator.clipboard.readText()")=='2038'
                for key in ['Enter','Space']:
                    page.evaluate("navigator.clipboard.writeText('check')")
                    page.focus('#sum')
                    page.keyboard.press(key)
                    page.wait_for_timeout(150)
                    assert page.evaluate('navigator.clipboard.readText()')=='2038'
                assert page.evaluate("[counts,mode,document.querySelector('#message').textContent]")==before
                page.evaluate("Object.defineProperty(navigator,'clipboard',{value:null,configurable:true})")
                page.click('#sum')
                assert page.input_value('#manualCopy')=='2038'
                page.click('#close')
                page.evaluate("()=>{counts[4]-=100;totals()}")
                print('Chrome clipboard: click, Enter, Space, manual fallback and unchanged checkout OK')
            text(page,'Сверить').click()
            assert fake.writes==turn-1
            assert 'Дом 20 · '+str(turn)+'-я инкассация' in page.inner_text('.receipt')
            assert house.is_disabled()
            text(page,'Подтвердить запись').click()
            page.locator('#message').filter(has_text='подтверждена таблицей').wait_for()
            assert fake.writes==turn
            assert fake.cells[['D3','F3','J3'][turn-1]][0]['userEnteredValue']['numberValue']==(76 if n==2 else 38)
            row=page.evaluate("read('log')[0]")
            assert counter.connection.ledger.submit(row)['status']=='sent'
            import uuid
            assert counter.connection.ledger.submit(dict(row,id=str(uuid.uuid4())))['status']=='duplicate'
            assert fake.writes==turn and selected()==str(turn)+'-я' and not house.input_value()
            text(page,'Следующий чек').click()
            house.select_option('20')
            assert 'уже в журнале' in page.inner_text('#checkoutStatus')
            house.select_option('26')
            assert selected()==str(turn)+'-я'
        page.click('#log')
        assert page.locator('article').count()==3
        assert row['id'] in page.inner_text('article:first-of-type')
        with page.expect_download() as download:
            text(page,'Скачать CSV').click()
        csv=Path(download.value.path()).read_text('utf-8-sig')
        assert ';Дом 20;3;sent;'+row['id'] in csv
        page.click('#close')
        assert fake.refresh not in page.evaluate('JSON.stringify(localStorage)') and fake.refresh not in page.content()
        page.click('#account')
        text(page,'Сменить таблицу').click()
        text(page,'Отменить вход').click()
        text(page,'Отключить Google').wait_for()
        assert vault.read()['tab']==0
        page.once('dialog',lambda dialog:dialog.accept())
        text(page,'Отключить Google').click()
        text(page,'Подключить Google Таблицу').wait_for()
        assert vault.read() is None and fake.revoked
        browser.close()
        server.shutdown()
        print('Mock OAuth, PKCE, state/replay, redirect, Picker, unique houses, restore, D/F/J, filters, restart, CSV, duplicate, switching, revoke OK')


def test_setup():
    class RecordedVault(Vault):
        def __init__(self,client,suffix=''):
            self.client,self.suffix=client,suffix
            self.service='Newcoins-'+suffix+hashlib.sha256(client.encode()).hexdigest()[:16]
    orig_vault=google_link.Vault
    orig_env={k:os.environ.get(k) for k in ('NEWCOINS_OAUTH_FILE','NEWCOINS_ISOLATED','NEWCOINS_DATA_DIR','NEWCOINS_DISABLE_GOOGLE')}
    try:
        google_link.Vault=RecordedVault
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            oauth_path=root/'oauth.json'
            oauth_path.write_text(json.dumps({'installed':{'client_id':'demo-test.apps.googleusercontent.com','client_secret':'demo-secret'}}),'utf-8')
            data_dir=root/'data'
            assert google_link.setup(counter.URL,counter.ledger,verify=True,oauth_file=oauth_path).provider is None
            os.environ['NEWCOINS_OAUTH_FILE']=str(oauth_path)
            os.environ['NEWCOINS_ISOLATED']='1'
            os.environ['NEWCOINS_DATA_DIR']=str(data_dir)
            os.environ.pop('NEWCOINS_DISABLE_GOOGLE',None)
            iso=google_link.setup(counter.URL,counter.ledger,verify=False)
            assert iso.provider.client=='demo-test.apps.googleusercontent.com'
            assert iso.vault.suffix=='test-' and iso.vault.service.startswith('Newcoins-test-')
            assert iso.path==data_dir/'pending.sqlite3'
            os.environ.pop('NEWCOINS_ISOLATED',None)
            std=google_link.setup(counter.URL,counter.ledger,verify=False)
            assert std.vault.suffix=='' and std.vault.service.startswith('Newcoins-') and not std.vault.service.startswith('Newcoins-test-')
            os.environ['NEWCOINS_DISABLE_GOOGLE']='1'
            off=google_link.setup(counter.URL,counter.ledger,verify=False)
            assert off.provider is None and off.path==data_dir/'pending.sqlite3'
        print('Isolated Google setup, Vault suffix, DB path and disable flag OK')
    finally:
        google_link.Vault=orig_vault
        for k,v in orig_env.items():
            if v is None:os.environ.pop(k,None)
            else:os.environ[k]=v

if __name__=='__main__':
    test_setup()
    test()