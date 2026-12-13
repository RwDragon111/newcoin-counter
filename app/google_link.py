"""Google desktop Picker + PKCE. Only the local server sees OAuth credentials."""
import base64
import hashlib
import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import re
import secrets
import sys
import threading
import time
from urllib.parse import parse_qs, urlencode, urlsplit
import webbrowser

from ledger import Ledger
from sheets import SheetsAPI, SheetWriter

SCOPE='https://www.googleapis.com/auth/drive.file'
TOKEN='https://oauth2.googleapis.com/token'


class Vault:
    """Use an OS vault explicitly. No plaintext keyring fallback."""
    def __init__(self,client,suffix=''):
        if sys.platform=='win32':
            from keyring.backends.Windows import WinVaultKeyring
            self.backend=WinVaultKeyring()
        elif sys.platform=='darwin':
            from keyring.backends.macOS import Keyring
            self.backend=Keyring()
        else:
            raise RuntimeError('No supported OS vault')
        self.service='Newcoins-'+suffix+hashlib.sha256(client.encode()).hexdigest()[:16]

    def read(self):
        value=self.backend.get_password(self.service,'picker')
        return json.loads(value) if value else None

    def save(self,value):
        self.backend.set_password(self.service,'picker',json.dumps(value))

    def clear(self):
        if self.read():
            self.backend.delete_password(self.service,'picker')


class Google:
    def __init__(self,settings):
        self.client=settings['client_id']
        self.secret=settings['client_secret']
        if not self.client.endswith('.apps.googleusercontent.com') or not self.secret:
            raise ValueError('Desktop OAuth configuration')

    def exchange(self,code,verifier,redirect):
        import requests
        data=dict(grant_type='authorization_code',client_id=self.client,client_secret=self.secret,
                  code=code,redirect_uri=redirect,code_verifier=verifier)
        response=requests.post(TOKEN,data=data,timeout=15,allow_redirects=False)
        response.raise_for_status()
        grant=response.json()
        if set(grant.get('scope',SCOPE).split())!={SCOPE}:
            raise ValueError('Scope')
        return grant['refresh_token']

    def open_file(self,connection):
        from google.oauth2.credentials import Credentials
        credentials=Credentials(None,refresh_token=connection['refresh'],client_id=self.client,
            client_secret=self.secret,token_uri=TOKEN,scopes=[SCOPE])
        return SheetsAPI({'spreadsheet_id':connection['file']},credentials)

    def revoke(self,refresh):
        import requests
        r=requests.post('https://oauth2.googleapis.com/revoke',data={'token':refresh},
                        timeout=10,allow_redirects=False)
        return r.status_code==200


def loopback(manager,origin):
    class Callback(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass

        def do_GET(self):
            if self.headers.get('Host')!=self.server.authority or urlsplit(self.path).path!='/':
                return self.send_error(404)
            try:
                args=parse_qs(urlsplit(self.path).query,max_num_fields=30)
                accepted=manager.callback(args)
            except Exception:
                accepted=False
            if not accepted:
                self.send_error(400,'Invalid or expired sign-in')
                return
            self.send_response(303)
            self.send_header('Location',origin+'/connected')
            self.send_header('Cache-Control','no-store')
            self.send_header('Referrer-Policy','no-referrer')
            self.end_headers()
            self.server.finished=True

    server=HTTPServer(('127.0.0.1',0),Callback)
    server.authority='127.0.0.1:'+str(server.server_port)
    server.finished=False
    server.timeout=1
    def serve():
        limit=time.monotonic()+300
        with server:
            while not server.finished and time.monotonic()<limit:
                server.handle_request()
    threading.Thread(target=serve,daemon=True).start()
    return server


class Connection:
    def __init__(self,origin,legacy,provider=None,vault=None,launch=webbrowser.open,path=None):
        self.origin,self.legacy=origin,legacy
        self.provider,self.vault=provider,vault
        self.launch,self.path=launch,path
        self.lock=threading.RLock()
        self.pending=self.connection=self.active=self.listener=None
        self.message=''
        self.title=''
        self.tabs=[]
        self.api=None
        if self.vault:
            self.connection=self.vault.read()

    def start(self,switch=False):
        if not self.provider:
            self.message='Владелец приложения ещё не настроил вход Google. Можно считать и копировать сумму.'
            return
        if self.connection and not switch:
            self.message='Сначала отключите текущую таблицу.'
            return
        self.cancel()
        self.listener=loopback(self,self.origin)
        redirect='http://'+self.listener.authority
        verifier=secrets.token_urlsafe(56)
        challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
        state=secrets.token_urlsafe(32)
        params=dict(client_id=self.provider.client,redirect_uri=redirect,response_type='code',
                    scope=SCOPE,access_type='offline',prompt='consent',trigger_onepick='true',
                    mimetypes='application/vnd.google-apps.spreadsheet',state=state,
                    code_challenge=challenge,code_challenge_method='S256')
        self.pending=(state,verifier,redirect,time.monotonic()+300)
        self.message=''
        if not self.launch('https://accounts.google.com/o/oauth2/v2/auth?'+urlencode(params)):
            self.cancel()
            self.message='Не удалось открыть системный браузер.'

    def cancel(self):
        if self.listener:
            self.listener.finished=True
        self.pending=None

    def callback(self,args):
        with self.lock:
            if not self.pending or len(args.get('state',[]))!=1:
                return False
            state,verifier,redirect,until=self.pending
            if time.monotonic()>until or not secrets.compare_digest(state,args['state'][0]):
                return False
            self.pending=None
            previous=(self.connection,self.api,self.active,self.tabs,self.title)
            try:
                if 'error' in args or len(args.get('picked_file_ids',[]))!=1 or len(args.get('code',[]))!=1:
                    raise ValueError('No selection')
                file=args['picked_file_ids'][0]
                if not re.fullmatch('[A-Za-z0-9_-]{8,200}',file):
                    raise ValueError('Invalid selection')
                refresh=self.provider.exchange(args['code'][0],verifier,redirect)
                self.connection=dict(file=file,refresh=refresh)
                self.load()
                self.vault.save(self.connection)
                self.active=None
                self.message=''
            except Exception:
                self.connection,self.api,self.active,self.tabs,self.title=previous
                self.message='Вход отменён или файл недоступен. Повторите выбор таблицы.'
            return True

    def load(self):
        api=self.provider.open_file(self.connection)
        meta=api.metadata()
        tabs=[s['properties'] for s in meta['sheets'] if s['properties'].get('sheetType')=='GRID'
              and not s['properties'].get('hidden') and s['properties']['gridProperties']['columnCount']>=6]
        self.api=api
        self.tabs=tabs
        self.title=meta['properties']['title']

    def bind(self,tab_id):
        tab=next((s for s in self.tabs if s['sheetId']==tab_id),None)
        if not tab:
            raise ValueError('Лист недоступен.')
        rows=tab['gridProperties']['rowCount']
        if not 2<=rows<=5000:
            raise ValueError('Поддерживаются листы от 2 до 5000 строк.')
        scope=self.connection['file']+'#'+str(tab_id)
        config=dict(event='sheet-'+hashlib.sha256(scope.encode()).hexdigest()[:24],
                    tab=tab['title'],sheet_id=tab_id,last_row=rows)
        writer=SheetWriter(config,self.api)
        ids=writer.cell('A1:A'+str(rows))
        def label(cells):
            return cells[0].get('formattedValue','').strip() if cells else ''
        if (label(ids),label(writer.cell('D1')),label(writer.cell('F1')))!=('№ дома','Первая инкассация','Вторая инкассация'):
            raise ValueError('Проверьте A1, D1, F1. Нужны «№ дома», «Первая инкассация», «Вторая инкассация».')
        houses=[c.get('formattedValue','').strip() for c in ids[1:] if c.get('formattedValue','').strip()]
        if not houses or len(houses)!=len(set(houses)):
            raise ValueError('Нужен список неповторяющихся номеров домов в колонке A.')
        config['houses']=houses
        bound=dict(self.connection,tab=tab_id)
        self.vault.save(bound)
        self.connection=bound
        self.active=Ledger(config,self.path,writer)
        self.message=''

    def disconnect(self):
        self.cancel()
        old=self.connection
        if old:
            self.vault.clear()
        self.connection=self.api=self.active=None
        self.title=''
        self.tabs=[]
        self.message='Таблица отключена.'
        if old:
            try:
                if self.provider.revoke(old['refresh']):
                    return
            except Exception:
                pass
            self.message='Данные удалены с компьютера. Отзовите доступ также в настройках аккаунта Google.'

    def action(self,op,tab=None):
        with self.lock:
            if self.pending and time.monotonic()>self.pending[3]:
                self.cancel()
                self.message='Время входа истекло. Повторите попытку.'
            try:
                if op in ('connect','switch'):
                    self.start(switch=op=='switch')
                elif op=='cancel':
                    self.cancel()
                elif op=='disconnect':
                    self.disconnect()
                elif self.connection:
                    if not self.api:
                        self.load()
                    if not self.active and 'tab' in self.connection and op!='select':
                        self.bind(self.connection['tab'])
                    if op=='select':
                        self.bind(tab)
            except ValueError as err:
                # Only expose validation messages we construct ourselves.
                self.message=str(err) if str(err).startswith(('Лист ','Поддерживаются ','Проверьте A1','Нужен список')) else 'Не удалось проверить таблицу.'
            except Exception:
                self.message='Нет доступа к Google. Проверьте сеть или отключите таблицу и войдите снова.'
            return dict(configured=bool(self.provider),waiting=bool(self.pending),message=self.message,
                        file=self.title,linked=bool(self.connection),bound=bool(self.active),
                        current=self.connection.get('tab') if self.connection else None,
                        tabs=[dict(id=t['sheetId'],title=t['title']) for t in self.tabs])

    @property
    def ledger(self):
        return self.active or (Ledger({}) if self.connection else self.legacy)


def setup(origin,legacy,verify=False,path=None,vault_suffix=None,oauth_file=None):
    if path is None and not verify and os.getenv('NEWCOINS_DATA_DIR'):
        path=Path(os.environ['NEWCOINS_DATA_DIR'])/'pending.sqlite3'
    if vault_suffix is None:
        vault_suffix='test-' if os.getenv('NEWCOINS_ISOLATED')=='1' else ''
    if oauth_file:
        file=Path(oauth_file)
    elif os.getenv('NEWCOINS_OAUTH_FILE'):
        file=Path(os.environ['NEWCOINS_OAUTH_FILE'])
    else:
        file=Path(__file__).with_name('oauth.local.json')
    if file.exists() and not verify and os.getenv('NEWCOINS_DISABLE_GOOGLE')!='1':
        try:
            provider=Google(json.loads(file.read_text('utf-8-sig'))['installed'])
            return Connection(origin,legacy,provider,Vault(provider.client,suffix=vault_suffix),path=path)
        except Exception:
            print('Проверьте настройку клиента Google и системное хранилище.')
    return Connection(origin,legacy,path=path)
