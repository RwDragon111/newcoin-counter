"""No Google traffic. Test a lost response, server restart, retries, manual rows, local duplicates."""
import tempfile, uuid
from demo import images
from pathlib import Path
from playwright.sync_api import sync_playwright
from ledger import Ledger

config=dict(event='Test',houses=['7','8'],third_column=10)
remote={('8',1):'manual'}
lost=True
def deliver(row):
    global lost
    key=(row['house'],row['turn'])
    remote.setdefault(key,row['id'])
    if lost:
        lost=False
        raise TimeoutError()
    return dict(id=row['id'],status='sent' if remote[key]==row['id'] else 'conflict')

with tempfile.TemporaryDirectory() as tmp, sync_playwright() as p:
    path=Path(tmp)/'test.db'
    def server():
        return Ledger(config,path,deliver)
    def route(r):
        request=r.request
        if request.method=='GET':
            return r.fulfill(json=server().info())
        return r.fulfill(json=server().submit(request.post_data_json))
    browser=p.chromium.launch(channel='chrome',headless=True)
    page=browser.new_page()
    page.set_default_timeout(4500)
    page.route('**/ledger',route)
    page.on('pageerror',lambda err:print(err))
    page.goto('http://127.0.0.1:17840/?test')
    page.click('#account')
    page.get_by_role('button',name='Google Таблица',exact=True).click()
    page.select_option('#house','7')
    page.get_by_role('button',name='3-я инкассация').click()
    for n,button in [(8,'Сохранить ряд'),(2,'Сверить')]:
        page.set_input_files('#file',{'name':'coins.jpg','mimeType':'image/jpeg','buffer':images()[n]})
        page.get_by_text('Фото',exact=True).wait_for()
        page.wait_for_timeout(300)
        page.click('#actions .primary')
        page.get_by_text(button,exact=True).wait_for()
        if n==2:
            for _ in range(2):page.click('[aria-label="Добавить 20"]')
        page.click('#actions .primary')
    assert not path.exists()
    page.get_by_text('Подтвердить запись',exact=True).click()
    page.locator('#message').filter(has_text='очереди').wait_for()
    page.reload()
    page.click('#log')
    page.get_by_text('Повторить отправку',exact=True).click()
    page.get_by_text('Запись подтверждена таблицей.',exact=False).wait_for()
    row=page.evaluate("read('log')[0]")
    assert row['total']==116 and row['status']=='sent'
    assert server().submit(row)['status']=='sent'
    row['id']=str(uuid.uuid4())
    assert server().submit(row)['status']=='duplicate'
    row['house']='8';row['turn']=1
    assert server().submit(row)['status']=='conflict'
    row['id']=str(uuid.uuid4());row['turn']=2
    assert server().submit(row)['status']=='sent'
    assert remote[('8',1)]=='manual' and len(remote)==3
    print('Local emulator OK: confirmation, lost reply, retry after reload, deduplication, third round, manual row untouched')
    browser.close()