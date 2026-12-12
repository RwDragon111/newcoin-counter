"""Local login, selection and two receipts. Uses an in-memory fake, never Google."""
import base64
import hashlib
from pathlib import Path
import secrets
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.parse import parse_qs,urlsplit,urlencode
from urllib.request import urlopen
from urllib.error import HTTPError
from playwright.sync_api import sync_playwright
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
        self.cells={'A1:A4':['№ дома','7','8'],'D1':['Первая инкассация'],'F1':['Вторая инкассация']}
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
        props=dict(sheetType='GRID',gridProperties=dict(rowCount=4,columnCount=6))
        return dict(properties={'title':'Example'},sheets=[dict(properties=dict(props,sheetId=0,title='Demo'))])
    def read(self,ranges):
        assert ranges[0].startswith("'Demo'!")
        cells=self.cells.get(ranges[0].split('!')[1],[])
        rows=[{'values':[dict(formattedValue=c) if isinstance(c,str) else c]} for c in cells]
        return {'sheets':[dict(properties=dict(sheetId=0,title='Demo'),data=[dict(rowData=rows)])]}
    def write(self,requests):
        req=requests[0]['updateCells']
        assert req['start']['rowIndex']==1
        col={3:'D',5:'F'}[req['start']['columnIndex']]
        self.cells[col+'2']=req['rows'][0]['values']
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
        page=browser.new_page(permissions=['clipboard-read','clipboard-write'])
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
        fake.cells['A1:A4'].append('7')
        text(page,'Выбрать лист').click()
        page.locator('#googleInfo').filter(has_text='неповторяющихся').wait_for()
        fake.cells['A1:A4'].pop()
        page.get_by_label('Лист таблицы').select_option('0')
        text(page,'Выбрать лист').click()
        page.get_by_label('Торговый дом').wait_for()
        counter.connection=manager()
        page.reload()
        for turn,n in [(1,8),(2,2)]:
            page.click('#account')
            page.get_by_label('Торговый дом').select_option('7')
            text(page,str(turn)+'-я инкассация').click()
            page.set_input_files('#file',{'name':'demo.jpg','mimeType':'image/jpeg','buffer':images()[n]})
            page.wait_for_timeout(350)
            if turn==1:
                text(page,'Снять ряд').click()
                text(page,'Сохранить ряд').click()
            text(page,'Посчитать').click()
            text(page,'Сверить').wait_for()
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
            text(page,'Подтвердить запись').click()
            page.locator('#message').filter(has_text='подтверждена таблицей').wait_for()
            assert fake.writes==turn
            assert fake.cells[['D2','F2'][turn-1]][0]['userEnteredValue']['numberValue']==38*turn
            text(page,'Следующий чек').click()
        assert fake.refresh not in page.evaluate('JSON.stringify(localStorage)') and fake.refresh not in page.content()
        page.click('#account')
        page.once('dialog',lambda dialog:dialog.accept())
        text(page,'Отключить Google').click()
        text(page,'Подключить Google Таблицу').wait_for()
        assert vault.read() is None and fake.revoked
        browser.close()
        server.shutdown()
        print('Mock OAuth, PKCE, state/replay, redirect, Picker, unique houses, restore, D/F and revoke OK')

if __name__=='__main__':test()