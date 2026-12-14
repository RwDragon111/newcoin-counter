import test from 'node:test';
import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {once} from 'node:events';
import {mkdtempSync,readFileSync,rmSync,writeFileSync} from 'node:fs';
import {get} from 'node:https';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {trustedName,verifyChain,wifiChoices} from './app/mac_wifi.mjs';
import {phones,phonePort} from './server.js';

test('select only a physical Wi-Fi port with its current private IPv4',()=>{
  const ports=['Wi-Fi:en7','Ethernet:en0','VPN:utun3','AirPort:en11','Wi-Fi:en4','Wi-Fi:en5']
    .map(p=>p.split(':')).map(([p,d])=>'Hardware Port: '+p+'\nDevice: '+d+'\nEthernet Address: 00').join('\n\n');
  const ips={en7:'192.168.1.12',en0:'172.20.3.4',utun3:'10.1.2.3',en11:'10.2.3.4',en4:'127.0.0.1',en5:'203.0.113.8'};
  const nets=Object.fromEntries(Object.entries(ips).map(([d,address])=>[d,[{address,cidr:address+'/24'}]]));
  assert.deepEqual(wifiChoices(ports,nets,d=>ips[d]).map(n=>n.device),['en7','en11']);
  assert.deepEqual(wifiChoices(ports,nets,()=>''),[]);
  assert.deepEqual(wifiChoices(ports,nets,()=>ips.utun3),[]);
});

test('domain DNS, trust, SNI, Host and Origin on isolated TLS',async t=>{
  const dir=mkdtempSync(join(tmpdir(),'mac-wifi-'));
  t.after(()=>rmSync(dir,{recursive:true,force:true}));
  const name='checkout.example.test',ip='10.1.2.3';
  const config=join(dir,'hostname.txt');
  writeFileSync(config,'https://'+name);
  await assert.rejects(trustedName(dir,ip,()=>[]),/hostname/);
  writeFileSync(config,name+'\n');
  const good={family:4,address:ip};
  assert.equal(await trustedName(dir,ip,()=>[good]),name);
  for(const answer of [[],[good,{family:4,address:'10.1.2.4'}],[{family:6,address:'::1'}]])
    await assert.rejects(trustedName(dir,ip,()=>answer),/DNS/);
  execFileSync('openssl',['req','-newkey','rsa:2048','-nodes','-x509','-days','1','-subj','/CN='+name,
    '-addext','subjectAltName=DNS:'+name,'-keyout','key','-out','cert'],{cwd:dir,stdio:'ignore'});
  const ca=readFileSync(join(dir,'cert'));
  const identity={cert:ca,key:readFileSync(join(dir,'key'))};
  await assert.rejects(verifyChain(identity,name));
  await verifyChain(identity,name,ca);
  await assert.rejects(verifyChain(identity,'other.example.test',ca),{code:'ERR_TLS_CERT_ALTNAME_INVALID'});
  const net={address:'127.0.0.1',internal:true,netmask:'255.0.0.0',dnsName:name};
  assert.throws(()=>phones(net),/HTTPS/);
  const host=name+':'+phonePort,origin='https://'+host;
  const server=phones(net,null,url=>assert.equal(url,origin),Date.now,identity);
  server.listen(0,net.address);
  await once(server,'listening');
  t.after(()=>server.close());
  const request=(Host,Origin)=>new Promise((resolve,reject)=>{
    get({hostname:net.address,port:server.address().port,servername:name,ca,agent:false,
         headers:{Host,Origin}},res=>{res.resume();resolve(res.statusCode)}).on('error',reject);
  });
  assert.equal(await request(host,origin),200);
  assert.equal(await request(ip+':'+phonePort,origin),403);
  assert.equal(await request(host,'https://other.example.test'),403);
});
