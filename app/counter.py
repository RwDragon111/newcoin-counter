"""Loopback-only service for a single cashier. No frames saved or sent onward."""
import json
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
PORT = 17840 if VERIFY else 17839
try:
    ledger=Ledger({}) if VERIFY else Ledger()
except (OSError,ValueError,TypeError,AttributeError):
    ledger=Ledger({})
    print('Ошибка параметров таблицы. Включён локальный режим.')
HOST = f'127.0.0.1:{PORT}'
URL = 'http://'+HOST
from google_link import setup
connection=setup(URL,ledger,VERIFY)
ASSETS = {'/':('index.html','text/html; charset=utf-8'),'/style.css':('style.css','text/css'),
          '/app.js':('app.js','text/javascript'),'/plate':('plate.html','text/html; charset=utf-8')}



ASSETS['/favicon.svg']=('favicon.svg','image/svg+xml')
ASSETS['/account.js']=('account.js','text/javascript; charset=utf-8')
CACHE = {key: ((ROOT / file).read_bytes(), mime) for key,(file,mime) in ASSETS.items()}


from demo import images
for number, picture in images().items():
    CACHE[f'/example/{number}']=(picture, 'image/jpeg')


class LocalServer(ThreadingHTTPServer):
    # On Windows SO_REUSEADDR can let two servers share the same live port.
    allow_reuse_address = False


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, body, mime='application/json', status=200):
        data = body if isinstance(body,bytes) else json.dumps(body,ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header('Content-Type',mime)
        self.send_header('Content-Length',str(len(data)))
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Content-Security-Policy',"default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' blob: data:; object-src 'none'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.headers.get('Host')!=HOST:
            return self.send_error(403)
        path=self.path.split('?')[0]
        if path=='/connected':
            return self.reply('<!doctype html><meta charset="UTF-8"><title>Ньюкоины</title><p>Вернитесь в окно кассы, чтобы проверить результат входа и выбрать лист. Эту вкладку можно закрыть.</p>'.encode(),'text/html; charset=utf-8')
        if path=='/ledger':
            with connection.lock:
                return self.reply(connection.ledger.info())
        if path=='/ping':
            return self.reply({'app':'newcoins-17839','version':5})
        if path not in CACHE:
            return self.send_error(404)
        self.reply(*CACHE[path])

    def do_POST(self):
        if self.headers.get('Host')!=HOST or self.headers.get('Origin')!=URL or self.path not in ('/detect','/ledger','/stop','/google'):
            return self.send_error(403)
        try:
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
                    return self.reply(connection.ledger.submit(json.loads(self.rfile.read(n))))
            start = time.perf_counter()
            options = json.loads(self.headers['X-Options'])
            n = int(self.headers['Content-Length'])
            if not 0 < n <= 12_000_000:
                raise ValueError('Слишком большой снимок.')
            frame = cv.imdecode(np.frombuffer(self.rfile.read(n),np.uint8),cv.IMREAD_COLOR)
            if frame is None:
                raise ValueError('Нужен кадр с камеры или фото.')
            result=detect(frame, **options)
            result['ms']=round((time.perf_counter()-start)*1000)
            self.reply(result)
        except ValueError as e:
            self.reply({'error':str(e)},status=422)
        except Exception:
            self.reply({'error':'Не удалось разобрать кадр. Повторите настройку.'},status=400)


if __name__=='__main__':
    test = '--test' in sys.argv
    try:
        server=LocalServer(('127.0.0.1',PORT), Handler)
    except OSError:
        try:
            running=json.load(urlopen(URL+'/ping',timeout=2))
            if running.get('app')=='newcoins-17839':
                if running.get('version')!=5:
                    sys.exit('Закройте старое окно запуска Ньюкоинов и повторите запуск.')
                if not VERIFY and '--quiet' not in sys.argv:
                    webbrowser.open(URL+('/?test' if test else '/'))
                sys.exit(0)
        except (URLError,ValueError, TimeoutError):
            pass
        sys.exit('Port 17839 is unavailable')
    print('Ньюкоины  •  '+URL+'   |   Чтобы остановить, закройте это окно.')
    if not VERIFY and '--quiet' not in sys.argv:
        webbrowser.open(URL+('/?test' if test else '/'))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
