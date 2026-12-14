"""No installed Google account, desktop programs or real network interfaces used."""
import base64
import http.client
import json
import os
from pathlib import Path
import shutil
import ssl
import subprocess as sp
import sys
import tempfile
import time
from zipfile import ZipFile

import cv2
import numpy as np

from windows_zip import build, FILES, LAUNCHER, ROOT
sys.path.insert(0,str(ROOT / 'app'))
from test_mac_wifi import HARDWARE, IP, free_port


def check():
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        stage = base / 'source'
        for name in FILES:
            (stage / name).parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(ROOT / name,stage / name)
        first = base / 'first.zip'
        second = base / 'second.zip'
        build(first,stage)
        for name in ('app/oauth.local.json','app/pending.sqlite3','app/server.key','test.cmd','app/phone.png'):
            (stage / name).write_bytes(b'PRIVATE_TEST_MARKER')
        build(second,stage)
        assert first.read_bytes() == second.read_bytes()
        dest = base / 'Готовый финал'
        with ZipFile(second) as z:
            assert z.testzip() is None
            assert [n for n in z.namelist() if n.lower().endswith(('.cmd','.bat','.command'))] == [LAUNCHER]
            assert b'\r\n' in z.read(LAUNCHER)
            assert all(b'PRIVATE_TEST_MARKER' not in z.read(n) for n in z.namelist())
            z.extractall(dest)
        print('Reproducible ZIP, single CMD, no local data, Cyrillic paths OK')

        # Use the same synthetic private Wi-Fi and loopback-only sockets as the Mac integration test.
        stub = HARDWARE.replace("if(file==='open')return '';",
            "if(file==='powershell.exe')return args.at(-1).includes('Get-NetConnectionProfile')?ip:'';")
        (dest / 'hardware.mjs').write_text(stub,encoding='utf-8')
        local,phone = free_port(),free_port()
        while local == phone:
            phone = free_port()
        env = {k:v for k,v in os.environ.items() if not k.startswith(('NEWCOINS_','NODE_'))}
        env.update(LOCALAPPDATA=str(base), NEWCOINS_PORT=str(local), NEWCOINS_PHONE_PORT=str(phone),
                   NEWCOINS_PYTHON=sys.executable, NEWCOINS_ISOLATED='1', NEWCOINS_DISABLE_GOOGLE='1',
                   NEWCOINS_DATA_DIR=str(base / 'data'))
        proc = sp.Popen(['node','--import=./hardware.mjs','app/win_start.mjs'],cwd=dest,env=env,
                        stdout=sp.PIPE,stderr=sp.STDOUT)
        try:
            def owner(path,body):
                conn = http.client.HTTPConnection('127.0.0.1',local,timeout=4)
                headers = {'Origin':f'http://127.0.0.1:{local}', 'Content-Type':'application/json',
                           'X-Newcoins':'stop' if path=='/stop' else 'owner'}
                conn.request('POST',path,json.dumps(body),headers)
                res = conn.getresponse()
                assert res.status == 200
                return json.loads(res.read())

            for _ in range(500):
                if proc.poll() is not None:
                    raise RuntimeError(proc.stdout.read().decode('utf-8','replace'))
                try:
                    status = owner('/shift',{'op':'status'})
                    break
                except OSError:
                    time.sleep(.1)
            else:
                raise TimeoutError('No desktop socket')
            url = f'https://{IP}:{phone}/'
            assert status['secure'] and status['invite']['url'] == url
            assert len(status['code']) == 4 and status['code'].isdigit()
            qr = np.frombuffer(base64.b64decode(status['invite']['qr']),dtype=np.uint8)
            assert cv2.QRCodeDetector().detectAndDecode(cv2.imdecode(qr,0))[0] == url
            ca = (base / 'Newcoins' / 'https' / IP / 'public' / 'Newcoins-CA.cer').read_bytes()
            trust = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            trust.load_verify_locations(cadata=ca)
            conn = http.client.HTTPSConnection(IP,phone,context=trust,timeout=8)
            dial = conn._create_connection
            conn._create_connection = lambda addr,*args: dial(('127.0.0.1',phone),*args)
            conn.request('POST','/pair',status['code'],{'Content-Type':'text/plain','Origin':url[:-1]})
            res = conn.getresponse()
            assert res.status == 200 and 'Secure' in res.getheader('Set-Cookie')
            res.read()
            conn.close()
            owner('/stop',{})
            assert proc.wait(12) == 0
            print('Extracted Windows Node entry: real Python, local TLS chain, QR, PIN and secure pairing OK')
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(12)


if __name__ == '__main__':
    check()
