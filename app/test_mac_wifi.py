"""Exercise Finder launchers in a clean copy. No external DNS, trust store, or Sheet.
The test substitutes macOS hardware discovery, Finder and a prepared Python runtime.
Sockets stay on loopback. The TLS client verifies the generated test CA and IP.
"""
import base64
import http.client
import json
import os
from pathlib import Path
import shlex
import shutil
import socket
import ssl
import subprocess as sp
import sys
import tempfile
import time

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
IP = '192.168.34.17'
# The fixture emulates an isolated subnet at the OS boundary only.
HARDWARE = r"""
import os from 'node:os';
import child from 'node:child_process';
import net from 'node:net';
import {syncBuiltinESMExports} from 'node:module';
const ip='192.168.34.17';
const wifi={address:ip,internal:false,netmask:'255.255.255.0',cidr:ip+'/24'};
os.networkInterfaces=()=>({en7:[wifi],utun4:[{...wifi,address:'10.0.0.2'}]});
const exec=child.execFileSync;
child.execFileSync=(file,args,opts)=>{
  if(file==='networksetup')return 'Hardware Port: VPN\nDevice: utun4\n\nHardware Port: Wi-Fi\nDevice: en7\nEthernet Address: 00';
  if(file==='ipconfig'&&args[1]==='en7')return ip;
  if(file==='open')return '';
  return exec(file,args,opts)
};
syncBuiltinESMExports();
const listen=net.Server.prototype.listen;
net.Server.prototype.listen=function(port,host,...more){
  if(host===ip){
    this.prependListener('secureConnection',s=>Object.defineProperty(s,'remoteAddress',{value:'192.168.34.21'}));
    host='127.0.0.1';
  }
  if(host!=='127.0.0.1')throw Error('Non-local test listener');
  return listen.call(this,port,host,...more);
};
"""


def free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1',0))
        return s.getsockname()[1]


def test():
    with tempfile.TemporaryDirectory(prefix='Mac Wi-Fi ') as tmp:
        home=Path(tmp)
        root=home/'Ньюкоины для теста'
        root.mkdir()
        for name in ('server.js','package.json','Ньюкоины.command','Ньюкоины Wi-Fi.command'):
            shutil.copy2(ROOT/name,root/name)
        (root/'app').mkdir()
        for f in (ROOT/'app').iterdir():
            if f.suffix in ('.html','.js','.mjs','.css','.svg','.py') and not f.name.startswith('test_'):
                shutil.copy2(f,root/'app'/f.name)
        (root/'hardware.mjs').write_text(HARDWARE)
        base=home/'Library/Application Support/Newcoins'
        runtime=base/'runtime-4'
        (runtime/'bin').mkdir(parents=True)
        py=runtime/'bin/python'
        py.write_text('#!/bin/bash\nexec '+shlex.quote(sys.executable)+' "$@"\n')
        py.chmod(0o700)
        (runtime/'ready').touch()
        local,port=free_port(),free_port()
        while port==local:
            port=free_port()
        env={k:v for k,v in os.environ.items() if not k.startswith(('NEWCOINS_','NODE_'))}
        env.update(HOME=str(home),NODE_OPTIONS='--import=./hardware.mjs',NEWCOINS_PORT=str(local),
                   NEWCOINS_PHONE_PORT=str(port),NEWCOINS_ISOLATED='1',NEWCOINS_DISABLE_GOOGLE='1')
        local_url='http://127.0.0.1:'+str(local)
        origin=f'https://{IP}:{port}'
        def desk(path,op=None):
            c=http.client.HTTPConnection('127.0.0.1',local,timeout=4)
            headers={'Origin':local_url,'Content-Type':'application/json',
                     'X-Newcoins':'stop' if path=='/stop' else 'owner'}
            c.request('GET' if op is None else 'POST',path,None if op is None else json.dumps(op),headers)
            res=c.getresponse()
            assert res.status==200
            return json.loads(res.read())

        def launch(args):
            proc=sp.Popen(args,env=env,cwd=home,stdout=sp.PIPE,stderr=sp.STDOUT)
            for _ in range(200):
                if proc.poll() is not None:
                    raise RuntimeError(proc.stdout.read().decode())
                try:
                    if desk('/ping'):return proc
                except OSError:time.sleep(.1)
            proc.terminate()
            raise TimeoutError('No desktop socket')

        def stop(proc):
            try:
                desk('/stop',{})
                assert proc.wait(10)==0
            finally:
                if proc.poll() is None:proc.terminate()

        for file in root.glob('*.command'):
            assert os.access(file,os.X_OK)
            sp.run(['/bin/bash','-n',str(file)],check=True)
        proc=launch([root/'Ньюкоины.command','--verify'])
        try:assert not desk('/ping').get('operators')
        finally:stop(proc)
        # Avoid reusing the Python server's port during TIME_WAIT.
        local=free_port()
        while local==port:local=free_port()
        env['NEWCOINS_PORT']=str(local)
        local_url='http://127.0.0.1:'+str(local)
        wifi=root/'Ньюкоины Wi-Fi.command'
        sp.run([wifi,'--prepare'],cwd=home,env=env,check=True,stdout=sp.PIPE,timeout=40)
        folder=base/'https'/IP
        ca=(folder/'public/Newcoins-CA.cer').read_bytes()
        assert ((folder/'server.key').stat().st_mode & 0o077)==0
        trust=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        trust.load_verify_locations(cadata=ca)
        def phone(path,body=None,**headers):
            c=http.client.HTTPSConnection(IP,port,context=trust,timeout=5)
            dial=c._create_connection
            c._create_connection=lambda addr,*args:dial(('127.0.0.1',port),*args)
            c.request('POST' if body else 'GET',path,body,headers)
            response=c.getresponse()
            return response.status,response.read(),response.getheader('Set-Cookie')

        proc=launch([wifi])
        try:
            assert desk('/ping')['operators']
            info=desk('/shift',{'op':'status'})
            assert info['secure'] and info['invite']['url']==origin+'/'
            qr=np.frombuffer(base64.b64decode(info['invite']['qr']),dtype=np.uint8)
            assert cv2.QRCodeDetector().detectAndDecode(cv2.imdecode(qr,0))[0]==origin+'/'
            assert (folder/'public/Newcoins-CA.cer').read_bytes()==ca
            if os.getenv('BROWSER_EXE'):
                from playwright.sync_api import sync_playwright
                with sync_playwright() as pw:
                    browser=pw.chromium.launch(executable_path=os.environ['BROWSER_EXE'])
                    page=browser.new_page()
                    page.goto(local_url)
                    page.click('#settings')
                    pin=page.locator('#pairingCode')
                    assert pin.inner_text(timeout=10000).endswith(info['code'])
                    link=page.locator('#pairingCode + p')
                    assert link.text_content()==origin+'/'
                    assert link.locator('img').evaluate('img=>img.decode().then(()=>img.naturalWidth>0)')
                    browser.close()
                print('Desktop settings rendered PIN, invite URL and QR')
            assert phone('/')[0]==200
            assert phone('/',Host='wrong.invalid')[0]==403
            assert phone('/pair',info['code'],Origin='https://wrong.invalid')[0]==403
            status,_,cookie=phone('/pair',info['code'],Origin=origin,**{'Content-Type':'text/plain'})
            assert status==200 and 'HttpOnly' in cookie and 'Secure' in cookie
            auth=dict(Cookie=cookie.split(';')[0])
            assert b'id="camera"' in phone('/',**auth)[1]
            assert phone('/shift','{}',Origin=origin,**auth)[0]==403
            assert phone('/google','{}',Origin=origin,**auth)[0]==403
            assert not desk('/shift',{'op':'status'})['devices'][0]['allowed']
        finally:stop(proc)
        print('Both launchers, private IP, TLS, certificate reuse, QR, pairing and isolation OK')


if __name__=='__main__':
    test()
