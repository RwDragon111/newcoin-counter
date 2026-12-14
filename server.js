import http from 'node:http';
import https from 'node:https';
import {X509Certificate,createHash,timingSafeEqual} from 'node:crypto';
import {spawn} from 'node:child_process';
import {randomBytes, randomInt} from 'node:crypto';
import {existsSync, readFileSync} from 'node:fs';
import {networkInterfaces, homedir} from 'node:os';
import {join} from 'node:path';
import {createInterface} from 'node:readline';
import {fileURLToPath, pathToFileURL} from 'node:url';
import {once} from 'node:events';
import {isIPv4} from 'node:net';

const root=fileURLToPath(new URL('.', import.meta.url));
const local='127.0.0.1';
function readPort(value,fallback){
  if(value===undefined||value==='')return fallback;
  const n=Number(value);
  if(!Number.isInteger(n)||n<1024||n>65535)throw Error('Укажите порт от 1024 до 65535.');
  return n
}
export const port=readPort(process.env.NEWCOINS_PORT,17839), phonePort=readPort(process.env.NEWCOINS_PHONE_PORT,17841);
if(port===phonePort)throw Error('Порты кассы и телефона должны различаться.');
const privateIP=ip=>isIPv4(ip)&&/^(10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)/.test(ip);
const number=ip=>ip.split('.').reduce((v,n)=>(v<<8)+Number(n),0);
export function selectLAN(address, networks){
  if(!networks){
    try{networks=networkInterfaces()}
    catch{throw Error('Нет доступа к списку сетевых интерфейсов. Запустите локально без --lan.')}
  }
  const choices=Object.values(networks).flat().filter(n=>!n.internal&&privateIP(n.address)&&n.cidr&&Number(n.cidr.split('/')[1])>=8);
  if(address===undefined&&choices.length===1)return choices[0];
  const match=choices.find(n=>n.address===address);
  if(!match)throw Error('Укажите IPv4 своего Wi-Fi после --lan. Доступные адреса: '+(choices.map(n=>n.address).join(', ')||'нет'));
  return match;
}

const mime={'.html':'text/html; charset=utf-8','.js':'text/javascript; charset=utf-8','.css':'text/css; charset=utf-8','.svg':'image/svg+xml','.json':'application/json; charset=utf-8','.pdf':'application/pdf'};
const matTemplates=['Newcoins-Scan-Mat-A4-Wide.pdf','Newcoins-Scan-Mat-A3-Wide.pdf','Newcoins-A3-Wide-Print-on-2xA4.pdf'];
const files=new Map(['phone.html','phone.css','phone.js','favicon.svg','field.js'].map(name=>[
  name==='phone.html'?'/':'/'+name,[readFileSync(join(root,'app',name)),mime[name.slice(name.lastIndexOf('.'))]]
]));
for(const name of matTemplates){
  const p=join(root,'app','mats',name);
  if(existsSync(p))files.set('/mats/'+name,[readFileSync(p),mime['.pdf']]);
}
const json='application/json';
function reply(res,status,obj,type=json,extra=null){
  if(res.destroyed)return;
  res.writeHead(status,{'Content-Type':type,'Cache-Control':'no-store','Referrer-Policy':'no-referrer',
    'X-Content-Type-Options':'nosniff','Cross-Origin-Resource-Policy':'same-origin',
    'Content-Security-Policy':"default-src 'self'; img-src 'self' blob: data:; style-src 'self' 'unsafe-inline'; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'",
    ...(extra||{})});
  res.end(Buffer.isBuffer(obj)?obj:JSON.stringify(obj));
}
const reject=(res,status=403,error='Доступ закрыт.')=>reply(res,status,{error});
async function read(req,max){
  const n=Number(req.headers['content-length']);
  if(!Number.isSafeInteger(n)||n<1||n>max||req.headers['transfer-encoding'])throw RangeError();
  const pieces=[];
  let size=0;
  for await(const chunk of req){
    if((size+=chunk.length)>n)throw RangeError();
    pieces.push(chunk);
  }
  if(size!==n)throw RangeError();
  return Buffer.concat(pieces,size);
}
function service(fn,tls=null){
  const server=(tls?https:http).createServer({...tls,minVersion:"TLSv1.2",maxHeaderSize:16384,requestTimeout:18000,headersTimeout:8000},(req,res)=>{
    fn(req,res).catch(e=>e instanceof RangeError?reject(res,413,'Неверный размер файла.'):reject(res,503,'Касса временно недоступна.'));
  });
  server.setTimeout(50000,s=>s.destroy());
  server.maxConnections=32;
  return server;
}

export function desktop(call,close,shift=null){
  const host=local+':'+port;
  const pages=new Set(['/','/app.js','/camera.js','/account.js','/style.css','/field.js','/plate','/favicon.svg','/example/8','/example/2','/ping','/connected','/ledger','/mat-spec.json',...matTemplates.map(n=>'/mats/'+n)]);
  const limits=new Map([['/detect',12000000],['/ledger',8191],['/google',511],['/device-lookup',511]]);
  return service(async(req,res)=>{
    if(req.headers.host!==host)return reject(res);
    let path=req.url==='/?test'?'/':req.url;
    const headers={};
    let body;
    if(shift&&path==='/shift'&&req.method==='POST'&&req.headers.origin==='http://'+host&&
       req.headers['content-type']===json&&req.headers['x-newcoins']==='owner'){
      const result=await shift.owner(JSON.parse(await read(req,1024)));
      return result?reply(res,200,result):reject(res,409,'Сначала выберите подключённый лист с номерами домов.')
    }
    if(req.method==='GET'&&pages.has(path)){
      if(req.headers.origin&&req.headers.origin!=='http://'+host)return reject(res);
    }else if(req.method==='POST'&&req.headers.origin==='http://'+host){
      if(path==='/stop'&&req.headers['x-newcoins']==='stop'){
        res.once('finish',close);
        return reply(res,200,{stopped:true});
      }
      if(!limits.has(path))return reject(res);
      if(path==='/device-lookup'){
        if(req.headers['x-newcoins']!=='owner')return reject(res);
        headers['X-Newcoins']='owner'
      }
      if(path==='/detect')headers['X-Options']=req.headers['x-options']||'{}';
      else if(req.headers['content-type']!==json)return reject(res);
      body=await read(req,limits.get(path));
      headers['Content-Type']=path==='/detect'?'image/jpeg':json;
    }else return reject(res,404);
    if(shift&&path==='/google'&&JSON.parse(body).op!=='status')shift.close();
    const result=await call(path,body,headers);
    if(path==='/ping'&&shift)return reply(res,200,{...JSON.parse(result.bytes),operators:true});
    const extra=path.startsWith('/mats/')&&result.status===200?{'Content-Disposition':'attachment; filename="'+path.slice(6)+'"'}:null;
    reply(res,result.status,result.bytes,result.type,extra);
  });
}

// The owner opens one shift from loopback. Only a random shift handle reaches operators.
// All clients ultimately submit to the same locked SQLite outbox in Ledger.submit().
export function shiftGate(call,secure=true,invite){
  let pairing=null;
  function bind(code,sessions,prune){pairing={code,sessions,prune}}
  const permitted=s=>!!active&&s.grant===active.desk.event&&pairing.sessions.get(s.token)===s;
  let active=null;
  let revision=0;
  const close=()=>{revision++;active=null};
  async function owner(input){
    if(!pairing)return null;
    pairing.prune();
    if(!secure)return input.op==='status'?{code:pairing.code,secure:false}:null;
    if(input.op==='allow'||input.op==='revoke'){
      const device=[...pairing.sessions.values()].find(s=>s.label===input.device);
      if(!device||!active||input.shift!==active.desk.event)return null;
      const ticket=Symbol();
      device.approval=ticket;
      if(input.op==='revoke'){
        device.grant=null;device.tag=null
      }else if(!permitted(device)){
        const snapshot=device.name;
        const result=await call('/device-register',Buffer.from(JSON.stringify({name:snapshot})),{'Content-Type':json});
        pairing.prune();
        if(result.status!==200||device.approval!==ticket||device.name!==snapshot||
           pairing.sessions.get(device.token)!==device||active?.desk.event!==input.shift)return null;
        const {tag}=JSON.parse(result.bytes);
        if(!/^[A-HJ-NP-Z2-9]{8}$/.test(tag))return null;
        device.tag=tag;device.grant=input.shift
      }
    }else if(input.op==='close')close();
    else if(input.op==='open'){
      const ticket=++revision;
      const reply=await call('/ledger');
      if(ticket!==revision)return null;
      const info=JSON.parse(reply.bytes);
      if(reply.status!==200||!info.enabled||!info.event||info.event!==input.event)return null;
      const {houses,turns,thirdError}=info;
      if(!houses.length||houses.some(n=>!/^\d{1,9}$/.test(n)))return null;
      active={event:info.event,desk:{
        event:randomBytes(16).toString('hex'),houses,turns,thirdError,
        title:String(input.title||'Лист кассы').slice(0,100),
        preferences:createHash('sha256').update(info.event).digest('hex')
      }};
    }
    const devices=[...pairing.sessions.values()].map(s=>({label:s.label,name:s.name,allowed:permitted(s),tag:permitted(s)?s.tag:null}));
    return {title:active?.desk.title||'',open:!!active,shift:active?.desk.event,
      code:pairing.code,secure:true,devices,invite}
  }
  async function submit(entry,session){
    const shift=active;
    if(!shift||!session?.tag||!permitted(session)||entry.event!==shift.desk.event)return null;
    const {id,date,house,turn,total,counts}=entry;
    if(!shift.desk.houses.includes(house)||!shift.desk.turns.includes(turn)||
       typeof id!=='string'||!/^[a-f0-9-]{36}$/.test(id)||typeof date!=='string'||
       !/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$/.test(date)||
       !Number.isSafeInteger(total)||total<=0||!Array.isArray(counts)||counts.length!==5||
       !counts.every(n=>Number.isSafeInteger(n)&&n>=0&&n<=10000)||
       total!==counts.reduce((v,n,i)=>v+n*[1,2,5,10,20][i],0))return null;
    const body=Buffer.from(JSON.stringify({id,date,house,turn,total,counts,event:shift.event}));
    const response=await call('/ledger',body,{'Content-Type':json,'X-Approved-Device':session.tag});
    if(response.status===422)return null;
    const status=response.status===200?JSON.parse(response.bytes).status:'pending';
    return {status:['sent','conflict','duplicate','offline'].includes(status)?status:'pending'}
  }
  return {close,owner,bind,permitted,submit,current:()=>active?.desk||null}
}

function validArea(zone){
  if(Array.isArray(zone))return zone.length===4&&zone.every(n=>Number.isFinite(n)&&n>=0&&n<=90)&&
    zone[0]+zone[2]<=90&&zone[1]+zone[3]<=90;
  const p=zone?.points;
  if(zone?.v!==2||!Array.isArray(p)||p.length!==4||p.some(a=>!Array.isArray(a)||
      a.length!==2||a.some(n=>!Number.isFinite(n)||n<0||n>100)))return false;
  const turns=p.map(([x,y],i)=>{
    const [u,v]=p[(i+1)%4],[s,t]=p[(i+2)%4];
    return (u-x)*(t-y)-(v-y)*(s-x)
  });
  return (turns.every(n=>n>=10)||turns.every(n=>n<=-10))&&Math.abs(turns[0]+turns[2])>=200
}
function operatorOptions(header){
  const {mode,profile,zone,markers,layout,handheld_mat,april_tag}=JSON.parse(header);
  if(layout!==undefined&&(mode!=='calibrate'||!['light','dark','single','double'].includes(layout)))throw RangeError();
  if(!['scan','empty','calibrate'].includes(mode)||typeof markers!=='boolean')throw RangeError();
  const vector=(a,n,lo,hi)=>Array.isArray(a)&&a.length===n&&a.every(x=>Number.isFinite(x)&&x>=lo&&x<=hi);
  const validGlyphs=g=>g===undefined||g===null||(typeof g==='object'&&!Array.isArray(g)&&
    Object.keys(g).length<=5&&Object.entries(g).every(([k,v])=>['1','2','5','10','20'].includes(k)&&
      typeof v==='string'&&v.length>=16&&v.length<=2048&&/^[A-Za-z0-9+/]+={0,2}$/.test(v)));
  if(april_tag===true||handheld_mat===true){
    if(markers||(!profile&&mode==='scan'))throw RangeError();
    if(zone!==null&&zone!==undefined&&!validArea(zone))throw RangeError();
    const outOpts={mode,markers:false,zone:null,layout,...(april_tag?{april_tag:true}:{handheld_mat:true})};
    if(!profile)return {...outOpts,profile:null};
    const {v,kind,spec,pxPerMm,sizes,back,learned,glyphs,mat}=profile;
    if(v!==1||!['apriltag','handheld-mat'].includes(kind)||spec!=='handheld-wide-v1'||!Number.isFinite(pxPerMm)||pxPerMm<1||pxPerMm>20||
       !vector(sizes,5,1,4096)||!vector(back,5,1,4096)||!validGlyphs(glyphs)||
       (mat!==undefined&&mat!==null&&!['a4_wide','a3_wide','a4_std','a3_std'].includes(mat)))
      throw RangeError();
    return {...outOpts,profile:{v,kind,spec,pxPerMm,sizes,back,learned:!!learned,...(mat?{mat}:{}),...(glyphs?{glyphs}:{})}}
  }
  if((handheld_mat!==undefined&&handheld_mat!==false)||(april_tag!==undefined&&april_tag!==false))throw RangeError();
  if(!validArea(zone)||(!profile&&mode==='scan'))throw RangeError();
  if(zone.v===2&&Object.keys(zone).length!==2)throw RangeError();
  if(!profile)return {mode,markers,zone,layout,profile:null};
  const {resolution,sizes,back,marks,learned,glyphs}=profile;
  if(!vector(resolution,2,100,8192)||!vector(sizes,5,1,4096)||!vector(back,5,1,4096)||
     (markers?(!Array.isArray(marks)||marks.length!==4||!marks.every(m=>vector(m,2,0,8192))):marks!==null)||
     !validGlyphs(glyphs))
    throw RangeError();
  return {mode,markers,zone,layout,profile:{resolution,sizes,back,marks,learned:!!learned,...(glyphs?{glyphs}:{})}}
}

const operatorFiles=new Map(['index.html','style.css','account.js','app.js','camera.js','bench.html','field.js','favicon.svg','plate.html','join.html','join.js','phone.css'].map(name=>[
  '/'+name,[readFileSync(join(root,'app',name)),mime[name.slice(name.lastIndexOf('.'))]]
]));
if(existsSync(join(root,'app','mat_spec.json')))
  operatorFiles.set('/mat-spec.json',[readFileSync(join(root,'app','mat_spec.json')),mime['.json']]);
for(const name of matTemplates){
  const p=join(root,'app','mats',name);
  if(existsSync(p))operatorFiles.set('/mats/'+name,[readFileSync(p),mime['.pdf']]);
}
function operatorPage(res,path,session){
  if(path==='/')path=session?'/index.html':'/join.html';
  if(path==='/plate')path='/plate.html';
  if(!session&&!['/join.html','/phone.css','/join.js','/favicon.svg'].includes(path))return reject(res,401);
  if(!operatorFiles.has(path))return reject(res,404);
  const extra=path.startsWith('/mats/')?{'Content-Disposition':'attachment; filename="'+path.slice(6)+'"'}:null;
  return reply(res,200,...operatorFiles.get(path),extra)
}
function phoneName(value){
  if(typeof value!=='string'||/[\p{Cc}\p{Cf}\p{Cs}\p{Zl}\p{Zp}]/u.test(value))return '';
  const clean=value.normalize('NFC').trim().replace(/ +/g,' ');
  return clean.length<=32?clean:''
}
async function operatorAction(req,res,call,shift,s){
  if(req.headers['x-newcoins']!=='operator')return reject(res);
  if(req.url==='/name'){
    if(req.headers['content-type']!==json)return reject(res);
    const data=JSON.parse(await read(req,512));
    const name=phoneName(data?.name);
    if(!name||Object.keys(data).length!==1)return reject(res,400,'Введите имя от 1 до 32 символов.');
    s.name=name;
    return reply(res,200,{name})
  }
  if(req.url==='/desk')return reply(res,200,{device:s.label,name:s.name,desk:shift.permitted(s)?shift.current():null});
  if(req.url==='/sale'&&req.headers['content-type']===json){
    const entry=JSON.parse(await read(req,4096));
    if(!shift.permitted(s))return reject(res,422,'Телефон не подтверждён для этой смены.');
    const result=await shift.submit(entry,s);
    return result?reply(res,200,result):reject(res,422,'Смена закрыта или чек недействителен.')
  }
  if(req.url!=='/scan'||req.headers['content-type']!=='image/jpeg')return reject(res);
  const opts=operatorOptions(req.headers['x-options']);
  const body=await read(req,8000000);
  if(body[0]!==255||body[1]!==216||body[2]!==255)return reject(res,422,'Нужен JPEG.');
  const out=await call('/detect',body,{'Content-Type':'image/jpeg','X-Options':JSON.stringify({...opts,handheld:true})});
  if(out.status!==200)return reject(res,422,JSON.parse(out.bytes).error||'Повторите снимок.');
  const {coins,profile,marks,note,level,ms,objects,range,calibrationError,rectified,rectifiedSize,mat}=JSON.parse(out.bytes);
  return reply(res,200,{coins,profile,marks,note,level,ms,objects,range,calibrationError,
    ...(mat?{mat}:{}),...(rectified?{rectified,rectifiedSize}:{})})
}
// Small rolling window, shared across all clients and all attempts in this process.
export function pinWindow(){
  let failures=[];
  return (now,peer,failed)=>{
    failures=failures.filter(f=>now-f.at<600000);
    if(failures.length>=8||failures.filter(f=>f.peer===peer&&now-f.at<300000).length>=3)return false;
    if(failed)failures.push({peer,at:now});
    return true
  }
}
export const formatPin=n=>String(n).padStart(4,'0');
export function phones(net,call,show,clock=Date.now,tls=null,shift=null){
  if(net.dnsName&&!tls)throw Error('Для доменного имени нужен HTTPS.');
  const host=(net.dnsName||net.address)+':'+phonePort;
  const origin=(tls?'https://':'http://')+host;
  const sessions=new Map();
  const code=formatPin(randomInt(10000));
  const permitted=pinWindow();
  let busy=0;
  function prune(){
    const now=clock();
    for(const [key,s] of sessions)if(now>=s.until||now-s.last>=(tls?3600000:900000))sessions.delete(key);
  }
  shift?.bind(code,sessions,prune);
  show(origin,code);
  const cookie='__Host-newcoins=';
  const flags='; Path=/; Secure; HttpOnly; SameSite=Strict';
  const server=service(async(req,res)=>{
    const peer=req.socket.remoteAddress,now=clock();
    if(!isIPv4(peer)||(!privateIP(peer)&&!net.internal)||((number(peer)^number(net.address))&number(net.netmask))!==0||
       (net.dnsName&&req.socket.servername!==net.dnsName)||
       req.headers.host!==host||req.headers.origin&&req.headers.origin!==origin)return reject(res);
    res.setHeader('Permissions-Policy','camera='+(tls?'(self)':'()')+', microphone=(), geolocation=()');
    prune();
    const id=tls?(req.headers.cookie||'').split(/;\s*/).find(c=>c.startsWith(cookie))?.slice(cookie.length):req.headers['x-session'];
    const previous=sessions.get(id);
    const s=previous?.peer===peer?previous:null;
    if(req.method==='GET'){
      if(tls)return operatorPage(res,req.url,s);
      if(files.has(req.url))return reply(res,200,...files.get(req.url))
    }
    if(req.method!=='POST'||req.headers.origin!==origin)return reject(res);
    if(req.url==='/pair'){
      if(req.headers['content-type']!=='text/plain')return reject(res);
      const input=await read(req,4);
      const correct=input.length===4&&timingSafeEqual(input,Buffer.from(code));
      if(!permitted(clock(),peer,!correct)||sessions.size>=8)
        return reject(res,429,'Лимит входов. Проверьте код на ноутбуке и подождите до 10 минут.');
      if(!correct)return reject(res,401,'Проверьте код в настройках кассы на ноутбуке.');
      let name='';
      if(tls&&req.headers['x-phone-name']!==undefined){
        try{name=phoneName(decodeURIComponent(req.headers['x-phone-name']))}catch{}
        if(!name)return reject(res,400,'Введите имя от 1 до 32 символов.')
      }
      let label;
      do{label=randomBytes(4).toString('hex').toUpperCase()}while([...sessions.values()].some(d=>d.label===label));
      const token=randomBytes(32).toString('hex');
      if(s)sessions.delete(id);
      sessions.set(token,{token,label,name,peer,last:clock(),until:clock()+(tls?28800000:3600000),profile:null,working:false});
      if(tls)res.setHeader('Set-Cookie',cookie+token+flags);
      return reply(res,200,tls?{ok:true}:{id:token});
    }
    if(!s)return reject(res,401,'Сеанс завершён. Обновите страницу и введите код снова.');
    if(req.url==='/leave'){
      sessions.delete(id);
      if(tls)res.setHeader('Set-Cookie',cookie+flags+'; Max-Age=0');
      return reply(res,200,{ok:true})
    }
    if(tls){
      if(!['/scan','/sale','/desk','/name'].includes(req.url))return reject(res);
      if(s.working||busy>=4||now-(s[req.url]||0)<250)return reject(res,429,'Подождите секунду.');
      s.working=true;s[req.url]=s.last=now;busy++;
      try{return await operatorAction(req,res,call,shift,s)}
      finally{s.working=false;busy--}
    }
    if(req.url==='/confirm-row'){
      if(s.working||!s.pending||req.headers['x-draft']!==s.pending.id)
        return reject(res,409,'Повторите съёмку ряда.');
      s.profile=s.pending.profile;s.pending=null;
      return reply(res,200,{ok:true})
    }
    if(!['/field','/row','/count'].includes(req.url)||req.headers['content-type']!=='image/jpeg')return reject(res);
    if(s.working||busy>=2||now-(s[req.url]||0)<400)return reject(res,429,'Подождите секунду.');
    if(req.url==='/count'&&!s.profile)return reject(res,409,'Сначала снимите ряд.');
    s.working=true;s[req.url]=s.last=now;busy++;
    try{
      const body=await read(req,4000000);
      if(body[0]!==255||body[1]!==216||body[2]!==255)return reject(res,422,'Нужен JPEG.');
      const opts={mode:req.url.slice(1)};
      if(req.url==='/row'){
        s.pending=null;
        opts.layout=req.headers['x-layout']||'light';
        if(!['light','dark','single','double'].includes(opts.layout))return reject(res,400);
        if(opts.layout!=='double'&&s.profile)Object.assign(opts,s.profile)
      }
      if(req.url==='/count')Object.assign(opts,s.profile);
      if(req.url==='/count'){
        const raw=req.headers['x-zone']??'0,0,0,0';
        if(raw.startsWith('{')){
          let area;
          try{area=JSON.parse(raw)}catch{}
          if(!validArea(area)||area.v!==2)return reject(res,400,'Проверьте четыре угла.');
          opts.zone={v:2,points:area.points}
        }else{
          if(!/^\d{1,2}(,\d{1,2}){3}$/.test(raw)||raw.split(',').some(n=>Number(n)>40))
            return reject(res,400,'Проверьте отступы поля.');
          opts.zone=raw.split(',').map(Number)
        }
      }
      const out=await call('/phone',body,{'Content-Type':'image/jpeg','X-Options':JSON.stringify(opts)});
      if(out.status!==200)return reject(res,422,JSON.parse(out.bytes).error||'Повторите снимок.');
      const {coins,marks,sizes,back,glyphs,note,calibrationError}=JSON.parse(out.bytes);
      if(req.url==='/row'&&sizes)s.pending={id:randomBytes(12).toString('hex'),profile:{sizes,back,...(glyphs?{glyphs}:{})}};
      return reply(res,200,{coins,marks,note,calibrationError,draft:req.url==='/row'?s.pending?.id:undefined});
    }finally{s.working=false;busy--}
  },tls);
  server.on('close',()=>sessions.clear());
  return server;
}

function python(){
  if(process.env.NEWCOINS_PYTHON)return process.env.NEWCOINS_PYTHON;
  const win=process.platform==='win32';
  const choices=win?[join(process.env.LOCALAPPDATA||'','Newcoins','runtime-4','Scripts','python.exe'),
    join(process.env.LOCALAPPDATA||'','Programs','Python','Python312','python.exe')]:
    [join(homedir(),'Library','Application Support','Newcoins','runtime-4','bin','python')];
  return choices.find(p=>existsSync(p))||(win?'python':'python3');
}

export function credentials(address,dir){
  const cert=readFileSync(join(dir,'server.pem'));
  const identity=new X509Certificate(cert);
  if(!identity.checkIP(address)||Date.parse(identity.validFrom)>Date.now()||Date.parse(identity.validTo)<=Date.now())
    throw Error('Проверьте срок сертификата и IP-адрес Wi-Fi.');
  return {cert,key:readFileSync(join(dir,'server.key'))}
}

export async function start(net,tls=null){
  if(net && !(net.internal && net.address===local) && (!privateIP(net.address)||net.internal))
    throw Error('Нужен частный адрес Wi-Fi.');
  const key=randomBytes(32).toString('hex');
  const child=spawn(python(),['-B','-X','utf8','-u','app/counter.py','--node-child'],{
    cwd:root,windowsHide:true,stdio:['pipe','pipe','inherit'],env:{...process.env,NEWCOINS_INNER:key,OPENCV_IO_MAX_IMAGE_PIXELS:'16000000'}});
  const servers=[];
  let closing=false,inner;
  function close(){
    if(closing)return;
    closing=true;
    for(const s of servers){s.close();s.closeAllConnections()}
    child.stdin.end();
    const timer=setTimeout(()=>child.kill(),4500);timer.unref();
  }
  child.stdin.on('error',()=>{});
  child.once('exit',()=>{if(!closing){process.exitCode=1;close()}});
  process.once('SIGINT',close);process.once('SIGTERM',close);
  try{
    const lines=createInterface({input:child.stdout});
    const line=await new Promise((resolve,reject)=>{
      const t=setTimeout(()=>reject(Error('Python не ответил.')),30000);
      const fail=()=>{clearTimeout(t);reject(Error('Проверьте Python и зависимости из app/requirements.txt.'))};
      child.once('error',fail);child.once('exit',fail);
      lines.on('line',v=>{if(/^READY \d+$/.test(v)){clearTimeout(t);resolve(v)}});
    });
    const backendPort=Number(line.split(' ')[1]);
    inner='http://127.0.0.1:'+backendPort;
    // Only a direct loopback socket. Never inherit proxy routing or follow redirects.
    const agent=new http.Agent({keepAlive:false});
    function call(path,body,headers){
      return new Promise((resolve,reject)=>{
        const request=http.request({hostname:local,port:backendPort,path,agent,
          method:body?'POST':'GET',signal:AbortSignal.timeout(path==='/detect'?14000:45000),
          headers:{...headers,Origin:inner,'X-Internal':key,...(body?{'Content-Length':body.length}:{})}
        },async response=>{
          try{
            const chunks=[];
            for await(const chunk of response)chunks.push(chunk);
            resolve({status:response.statusCode,bytes:Buffer.concat(chunks),type:response.headers['content-type']||json});
          }catch(error){reject(error)}
        });
        request.on('error',reject);
        request.end(body);
      });
    }
    const listen=async(s,address,port)=>{
      servers.push(s);s.listen(port,address);await once(s,'listening');
    };
    const shift=net?shiftGate(call,!!tls,net.invite):null;
    await listen(desktop(call,close,shift),local,port);
    console.log('Касса  http://127.0.0.1:'+port+'   ·   Ctrl+C для выхода');
    if(net){
      let pending;
      const display=url=>{pending='Телефон  '+url+'   ·   Код в меню «Настройка» на ноутбуке'};
      await listen(phones(net,call,display,Date.now,tls,shift),net.address,phonePort);
      console.log(tls?'HTTPS · Для записи откройте смену в настройках на ноутбуке.':'HTTP без шифрования. Только фото в доверенной частной сети.');
      console.log(pending);
    }
    return close;
  }catch(e){close();throw e}
}

export function options(args,networks){
  if(args.length&&(args[0]!=='--lan'||args.length>2))throw Error('Запуск: node server.js [--lan [IPv4]]');
  return args.length?selectLAN(args[1],networks):null;
}

if(process.argv[1]&&import.meta.url===pathToFileURL(process.argv[1]).href){
  try{
    const args=process.argv.slice(2);
    if(args[0]==='--https'){
      if(args.length!==3)throw Error('Запуск: node server.js --https IPv4 папка-сертификата');
      const net=selectLAN(args[1]);
      await start(net,credentials(net.address,args[2]));
    }else await start(options(args));
  }catch(e){
    console.error(e.code==='EADDRINUSE'?'Сначала закройте другую запущенную кассу.':e.message);
    process.exitCode=1;
  }
}
