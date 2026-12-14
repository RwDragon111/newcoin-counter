import test from 'node:test';
import assert from 'node:assert/strict';
import {once} from 'node:events';
import {selectLAN, phones, options, pinWindow, formatPin} from './server.js';

const net={internal:false,address:'192.168.0.20',netmask:'255.255.255.0',cidr:'192.168.0.20/24'};
test('explicit private interfaces only',()=>{
  assert.equal(options([]),null);
  assert.equal(options(['--lan',net.address],{wifi:[net]}),net);
  assert.equal(options(['--lan'],{wifi:[net]}),net);
  assert.throws(()=>options(['--lan',net.address,'extra'],{wifi:[net]}));
  assert.throws(()=>options(['--host','0.0.0.0']));
  assert.equal(selectLAN(net.address,{wifi:[net]}),net);
  assert.equal(selectLAN(undefined,{wifi:[net]}),net);
  assert.throws(()=>selectLAN(undefined,{wifi:[net,net]}));
  for(const address of ['0.0.0.0','127.0.0.1','::','203.0.113.45','172.32.0.1']){
    assert.throws(()=>selectLAN(address,{wifi:[{...net,address}]}));
  }
  assert.throws(()=>selectLAN('192.168.0.21',{wifi:[net]}));
});
test('pairing, origin, expiry, isolation and bounded uploads',async t=>{
  const host='127.0.0.1',url='http://'+host+':17841';
  let pin,now=1000000;
  const service=phones({internal:true,address:host,netmask:'255.255.255.255'},
    async(path,b,h)=>{
      assert.equal(path,'/phone');
      const opt=JSON.parse(h['X-Options']);
      if(opt.mode==='count')assert.deepEqual(opt.sizes,[1,2,3,4,5]);
      return {status:200,bytes:JSON.stringify({sizes:[1,2,3,4,5],coins:[],secret:'private'})};
    },(_,code)=>pin=code,()=>now);
  service.listen(17841,host);await once(service,'listening');
  t.after(()=>{service.close();service.closeAllConnections()});
  const post=(path,body,session='',origin=url)=>fetch(url+path,{method:'POST',body,headers:{
    'Content-Type':path==='/pair'?'text/plain':'image/jpeg',Origin:origin,'X-Session':session}});
  const pair=async()=>{const r=await post('/pair',pin);assert.equal(r.status,200);return (await r.json()).id};
  const token=pin;
  assert.equal((await post('/pair',pin,'','http://example.org')).status,403);
  const a=await pair(),b=await pair();
  assert.notEqual(a,b);
  assert.equal(pin,token);
  const jpg=Buffer.from([255,216,255,0]);
  assert.equal((await post('/row',jpg)).status,401);
  assert.equal((await post('/row',jpg,a,'null')).status,403);
  for(const path of ['/google','/ledger','/device-register','/device-lookup','/stop','/detect','/phone','/connected','/account.js','/oauth.local.json','/ping']){
    assert.equal((await fetch(url+path)).status,403);
    assert.equal((await post(path,jpg,a)).status,403);
  }
  const first=await post('/row',jpg,a);
  const {coins,draft}=await first.json();
  assert.deepEqual(coins,[]);
  assert.equal((await post('/count',jpg,a)).status,409);
  const confirm=session=>fetch(url+'/confirm-row',{method:'POST',headers:{
    Origin:url,'X-Session':session,'X-Draft':draft}});
  assert.equal((await confirm(b)).status,409);
  assert.equal((await confirm(a)).status,200);
  assert.equal((await confirm(a)).status,409);
  assert.equal((await post('/row',jpg,a)).status,429);
  now+=500;
  assert.equal((await post('/count',jpg,b)).status,409);
  assert.equal((await post('/count',jpg,a)).status,200);
  now+=500;
  assert.equal((await post('/row',Buffer.alloc(4000001),a)).status,413);
  now+=500;
  assert.equal((await post('/leave','',a)).status,200);
  assert.equal((await post('/field',jpg,a)).status,401);
  now+=900001;
  assert.equal((await post('/field',jpg,b)).status,401);
  assert.equal((await post('/pair',token)).status,200);
  assert.match(pin,/^\d{4}$/);
  const wrong=pin==='0000'?'0001':'0000';
  for(let i=0;i<3;i++)assert.equal((await post('/pair',wrong)).status,401);
  assert.equal((await post('/pair',pin)).status,429);
});

test('leading zero, per-client and shared windows',()=>{
  assert.equal(formatPin(9),'0009');
  const allow=pinWindow();
  for(let i=0;i<3;i++)assert.ok(allow(1,'one',true));
  assert.equal(allow(2,'one',false),false);
  assert.ok(allow(2,'other',false));
  assert.ok(allow(300001,'one',false));
  for(let i=0;i<5;i++)assert.ok(allow(300002,'other'+i,true));
  assert.equal(allow(300003,'new',false),false);
  assert.ok(allow(900003,'new',false))
});
