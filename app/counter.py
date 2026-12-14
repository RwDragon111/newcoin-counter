"""Loopback-only service for a single cashier. No frames saved or sent onward."""
import json
import os
import socket
import threading
import sys
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.request import urlopen
from urllib.error import URLError
import cv2 as cv
import numpy as np
from vision import detect

ROOT = Path(__file__).resolve().parent
from ledger import Ledger
VERIFY='--verify' in sys.argv
ISOLATED = VERIFY or os.getenv('NEWCOINS_ISOLATED') == '1'
INNER = os.environ.pop('NEWCOINS_INNER') if '--node-child' in sys.argv else None
PORT = int(os.getenv('NEWCOINS_PORT') or (17840 if VERIFY else 17839))
if not 1024 <= PORT <= 65535:
    raise ValueError('Port must be 1024..65535')
DATA_DIR = Path(os.environ['NEWCOINS_DATA_DIR']) if os.getenv('NEWCOINS_DATA_DIR') else None
if DATA_DIR:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = (DATA_DIR / 'pending.sqlite3') if DATA_DIR else None
try:
    ledger=Ledger({} if ISOLATED else None, path=DB_PATH)
except (OSError,ValueError,TypeError,AttributeError):
    ledger=Ledger({},path=DB_PATH)
    print('Ошибка параметров таблицы. Включён локальный режим.')
HOST = f'127.0.0.1:{PORT}'
URL = 'http://'+HOST
from google_link import setup
connection=setup(URL,ledger,VERIFY)
ASSETS = {'/':('index.html','text/html; charset=utf-8'),'/style.css':('style.css','text/css'),
          '/app.js':('app.js','text/javascript'),'/plate':('plate.html','text/html; charset=utf-8')}



ASSETS['/camera.js']=('camera.js','text/javascript')
ASSETS['/field.js']=('field.js','text/javascript')
ASSETS['/favicon.svg']=('favicon.svg','image/svg+xml')
ASSETS['/account.js']=('account.js','text/javascript; charset=utf-8')
if (ROOT / 'mat_spec.json').exists():
    ASSETS['/mat-spec.json']=('mat_spec.json','application/json; charset=utf-8')
PDF_TEMPLATES = (
    'Newcoins-Scan-Mat-A4-Wide.pdf',
    'Newcoins-Scan-Mat-A3-Wide.pdf',
    'Newcoins-A3-Wide-Print-on-2xA4.pdf',
)
CACHE = {key: ((ROOT / file).read_bytes(), mime) for key,(file,mime) in ASSETS.items()}
for pdf_name in PDF_TEMPLATES:
    pdf_path = ROOT / 'mats' / pdf_name
    if pdf_path.exists():
        CACHE['/mats/' + pdf_name] = (pdf_path.read_bytes(), 'application/pdf')


from demo import images
for number, picture in images().items():
    CACHE[f'/example/{number}']=(picture, 'image/jpeg')


class LocalServer(ThreadingHTTPServer):
    # On Windows SO_REUSEADDR can let two servers share the same live port.
    allow_reuse_address = False

    def process_request(self, request, client_address):
        try:
            request.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass
        super().process_request(request, client_address)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, body, mime='application/json', status=200, headers=None):
        data = body if isinstance(body,bytes) else json.dumps(body,ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header('Content-Type',mime)
        self.send_header('Content-Length',str(len(data)))
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Content-Security-Policy',"default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' blob: data:; object-src 'none'; frame-ancestors 'none'; base-uri 'none'")
        if headers:
            for k, v in headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def allowed(self):
        return not INNER or self.headers.get('X-Internal') == INNER

    def do_GET(self):
        if not self.allowed():
            return self.send_error(403)
        if self.headers.get('Host')!=HOST:
            return self.send_error(403)
        path=self.path.split('?')[0]
        if path=='/connected':
            return self.reply('<!doctype html><meta charset="UTF-8"><title>Ньюкоины</title><p>Вернитесь в окно кассы, чтобы проверить результат входа и выбрать лист. Эту вкладку можно закрыть.</p>'.encode(),'text/html; charset=utf-8')
        if path=='/ledger':
            with connection.lock:
                return self.reply(connection.ledger.info())
        if path=='/ping':
            return self.reply({'app':f'newcoins-{PORT}','version':5})
        if path not in CACHE:
            return self.send_error(404)
        extra = {'Content-Disposition': f'attachment; filename="{path.rsplit("/", 1)[-1]}"'} if path.startswith('/mats/') else None
        self.reply(*CACHE[path], headers=extra)

    def do_POST(self):
        paths = ('/detect','/ledger','/stop','/google','/device-lookup') + (('/phone','/device-register') if INNER else ())
        if (not self.allowed() or self.headers.get('Host')!=HOST or
                self.headers.get('Origin')!=URL or self.path not in paths):
            return self.send_error(403)
        try:
            if self.path in ('/device-register','/device-lookup'):
                n=int(self.headers['Content-Length'])
                if self.headers.get('Content-Type')!='application/json' or not 0<n<512:
                    return self.send_error(400)
                data=json.loads(self.rfile.read(n))
                if self.path=='/device-register':
                    return self.reply({'tag':ledger.register_device(data['name'])})
                if self.headers.get('X-Newcoins')!='owner':
                    return self.send_error(403)
                return self.reply({'name':ledger.lookup_device(data.get('tag'))})
            if self.path=='/google':
                n=int(self.headers['Content-Length'])
                if self.headers.get('Content-Type')!='application/json' or not 0<n<512:
                    return self.send_error(400)
                event=json.loads(self.rfile.read(n))
                return self.reply(connection.action(event['op'],event.get('tab')))
            if self.path=='/stop':
                if self.headers.get('X-Newcoins')!='stop':
                    return self.send_error(403)
                self.reply({'stopped':True})
                self.server.shutdown()
                return
            if self.path=='/ledger':
                n=int(self.headers['Content-Length'])
                if self.headers.get('Content-Type')!='application/json' or not 0<n<8192:
                    return self.send_error(400)
                with connection.lock:
                    device=self.headers.get('X-Approved-Device') if INNER else None
                    return self.reply(connection.ledger.submit(json.loads(self.rfile.read(n)),device=device))
            start = time.perf_counter()
            options = json.loads(self.headers['X-Options'])
            n = int(self.headers['Content-Length'])
            if not 0 < n <= 12_000_000:
                raise ValueError('Слишком большой снимок.')
            frame = cv.imdecode(np.frombuffer(self.rfile.read(n),np.uint8),cv.IMREAD_COLOR)
            if frame is None:
                raise ValueError('Нужен кадр с камеры или фото.')
            if self.path=='/phone':
                from phone import phone
                return self.reply(phone(frame, **options))
            result=detect(frame, **options)
            result['ms']=round((time.perf_counter()-start)*1000)
            self.reply(result)
        except ValueError as e:
            self.reply({'error':str(e)},status=422)
        except Exception:
            self.reply({'error':'Не удалось разобрать кадр. Повторите настройку.'},status=400)


if __name__=='__main__':
    if INNER:
        with LocalServer(('127.0.0.1',0),Handler) as server:
            HOST = '127.0.0.1:'+str(server.server_port)
            URL = 'http://'+HOST
            def monitor_parent():
                sys.stdin.buffer.read()
                server.shutdown()
            threading.Thread(target=monitor_parent,daemon=True).start()
            print('READY',server.server_port,flush=True)
            server.serve_forever()
        sys.exit(0)
    test = '--test' in sys.argv
    try:
        server=LocalServer(('127.0.0.1',PORT), Handler)
    except OSError:
        try:
            running=json.load(urlopen(URL+'/ping',timeout=2))
            if running.get('app')==f'newcoins-{PORT}':
                if running.get('version')!=5:
                    sys.exit('Закройте старое окно запуска Ньюкоинов и повторите запуск.')
                if not VERIFY and '--quiet' not in sys.argv:
                    webbrowser.open(URL+('/?test' if test else '/'))
                sys.exit(0)
        except (URLError,ValueError, TimeoutError):
            pass
        sys.exit(f'Port {PORT} is unavailable')
    print('Ньюкоины  •  '+URL+'   |   Чтобы остановить, закройте это окно.')
    if not VERIFY and '--quiet' not in sys.argv:
        webbrowser.open(URL+('/?test' if test else '/'))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
