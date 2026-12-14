import {execFileSync} from 'node:child_process';
import {X509Certificate} from 'node:crypto';
import {lookup} from 'node:dns/promises';
import {once} from 'node:events';
import {existsSync,readFileSync,statSync} from 'node:fs';
import {homedir,networkInterfaces} from 'node:os';
import {join} from 'node:path';
import tls from 'node:tls';
import {pathToFileURL} from 'node:url';
import {createInterface} from 'node:readline/promises';
import {credentials,phonePort,port,selectLAN,start} from '../server.js';

const base=join(homedir(),'Library','Application Support','Newcoins','https');
const run=(file,args)=>execFileSync(file,args,{encoding:'utf8',timeout:15000,stdio:['ignore','pipe','pipe']}).trim();

// Match a hardware port, not the default route, which may belong to a VPN.
export function wifiChoices(list,interfaces,ipFor){
  const choices=[];
  for(const part of list.split(/\r?\n\s*\r?\n/)){
    if(!/:\s*(?:Wi-Fi|AirPort)\s*$/mi.test(part))continue;
    const device=part.match(/:\s*(en\d+)\s*$/m)?.[1];
    if(!device||!interfaces[device])continue;
    try{
      const ip=ipFor(device);
      if(!ip)continue;
      const net=selectLAN(ip,{[device]:interfaces[device]});
      if(!choices.some(c=>c.address===ip))choices.push({...net,device});
    }catch{} // An inactive adapter may have no address.
  }
  return choices;
}

function discover(){
  const ports=run('networksetup',['-listallhardwareports']);
  return wifiChoices(ports,networkInterfaces(),dev=>run('ipconfig',['getifaddr',dev]));
}

async function choose(){
  const nets=discover();
  if(!nets.length)throw Error('Подключите Mac к частной сети Wi-Fi с IPv4 и повторите запуск. VPN и Ethernet не используются.');
  if(nets.length===1)return nets[0];
  nets.forEach((net,i)=>console.log((i+1)+'. '+net.device+' · '+net.address));
  const ui=createInterface({input:process.stdin,output:process.stdout});
  try{
    const answer=await ui.question('Введите номер своего Wi-Fi из списка: ');
    const net=nets[Number(answer.trim())-1];
    if(!net)throw Error('Сеть не выбрана. Запустите файл заново.');
    return net;
  }finally{ui.close()}
}

export async function trustedName(dir,address,resolve=lookup){
  return validateName(readFileSync(join(dir,'hostname.txt'),'utf8'),address,resolve);
}

export async function validateName(name,address,resolve=lookup){
  const dnsName=name.trim().toLowerCase();
  if(dnsName.length>253||!dnsName.includes('.')||!/^[a-z]/.test(dnsName.split('.').at(-1))||
      !dnsName.split('.').every(label=>/^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(label)))
    throw Error('В hostname.txt нужно одно имя без https://, порта и пути.');
  const records=await resolve(dnsName,{all:true});
  if(!records.length||records.some(r=>r.family!==4||r.address!==address))
    throw Error('Домен должен указывать только на текущий IPv4 Wi-Fi этого компьютера. Проверьте DNS.');
  return dnsName;
}

export async function verifyChain(identity,dnsName,ca=tls.rootCertificates){
  // Connect to a temporary loopback listener with normal certificate validation.
  // Nothing listens on the Wi-Fi interface until trust and hostname are verified.
  const probe=tls.createServer({...identity,minVersion:'TLSv1.2'},s=>s.end());
  probe.listen(0,'127.0.0.1');
  await once(probe,'listening');
  let client;
  try{
    client=tls.connect({host:'127.0.0.1',port:probe.address().port,servername:dnsName,
      ca,rejectUnauthorized:true,minVersion:'TLSv1.2'});
    client.setTimeout(5000,()=>client.destroy(Error('Таймаут проверки TLS.')));
    await once(client,'secureConnect');
  }finally{client?.destroy();probe.close()}
}

async function identity(net){
  const dir=join(base,'domain');
  if(existsSync(join(dir,'hostname.txt'))){
    net.dnsName=await trustedName(dir,net.address);
    const key=join(dir,'server.key');
    if(statSync(key).mode&0o077)throw Error('Доступ к server.key должен быть только у владельца.');
    const pair={key:readFileSync(key),cert:readFileSync(join(dir,'fullchain.pem'))};
    await verifyChain(pair,net.dnsName);
    console.log('Подтверждён сертификат для '+net.dnsName);
    return pair;
  }

  const folder=join(base,net.address);
  const file=join(folder,'public','Newcoins-CA.cer');
  const fresh=!existsSync(file);
  try{
    run(process.env.NEWCOINS_PYTHON,['-B','-X','utf8','app/local_cert.py',net.address,folder]);
    const pair=credentials(net.address,folder);
    const ca=new X509Certificate(readFileSync(file));
    if(!new X509Certificate(pair.cert).verify(ca.publicKey))throw Error();
    tls.createSecureContext(pair);
    console.log('Первое подключение каждого телефона требует доверия к локальному сертификату.');
    console.log('Передайте только этот файл:',file);
    console.log('SHA-256:',ca.fingerprint256);
    console.log('Сверьте отпечаток. Не обходите предупреждения браузера. Инструкция в README.md.');
    if(fresh)try{run('open',['-R',file])}catch{}
    return pair;
  }catch{
    throw Error('Не удалось подготовить сертификат. Проверьте Python и срок действия. При замене сохраните старую папку под другим именем: '+folder);
  }
}

export function invite(net){
  const url='https://'+(net.dnsName||net.address)+':'+phonePort+'/';
  try{
    const qr=run(process.env.NEWCOINS_PYTHON,['-B','-c',
      'import cv2 as c,base64,sys; q=c.QRCodeEncoder_create().encode(sys.argv[1]); q=c.copyMakeBorder(q,4,4,4,4,c.BORDER_CONSTANT,value=255); print(base64.b64encode(c.imencode(".png",c.resize(q,None,fx=8,fy=8,interpolation=c.INTER_NEAREST))[1]).decode())',url]);
    return {url,qr};
  }catch{return {url}}
}

export async function launch(){
  const net=await choose();
  console.log('Wi-Fi · '+net.device+' · '+net.address);
  const pair=await identity(net);
  if(process.argv[2]==='--prepare')return;
  if(!discover().some(n=>n.device===net.device&&n.address===net.address))
    throw Error('Wi-Fi изменился. Повторите запуск.');
  net.invite=invite(net);
  await start(net,pair);
  console.log('На Mac откройте «Настройка» для ссылки, QR и кода. Не закрывайте это окно.');
  try{run('open',['http://127.0.0.1:'+port+'/'])}catch{
    console.log('Откройте адрес кассы на Mac вручную.');
  }
}

if(process.argv[1]&&import.meta.url===pathToFileURL(process.argv[1]).href){
  launch().catch(e=>{
    if(e.code==='EADDRINUSE')console.error('Порт занят. Завершите текущий чек и закройте старую кассу перед запуском Wi-Fi.');
    else if(e.code)console.error('Ошибка запуска ('+e.code+'). Проверьте сеть и сертификат по README.md.');
    else console.error(e.message);
    process.exitCode=1;
  });
}
