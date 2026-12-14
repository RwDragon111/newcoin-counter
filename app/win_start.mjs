// One Windows entry point for the operator and paired HTTPS cashiers.
import {execFileSync} from 'node:child_process';
import {X509Certificate} from 'node:crypto';
import {existsSync, readFileSync, readdirSync} from 'node:fs';
import {join} from 'node:path';
import {createSecureContext} from 'node:tls';
import {pathToFileURL} from 'node:url';
import {credentials, port, selectLAN, start} from '../server.js';
import {trustedName, validateName, verifyChain, invite} from './mac_wifi.mjs';

const powershell = (script, opts = {}) => execFileSync(
  'powershell.exe', ['-NoProfile', '-NonInteractive', '-Command', "$ErrorActionPreference='Stop'; " + script],
  {encoding:'utf8', windowsHide:true, timeout:20000, ...opts}
);
const probe = 'import cv2,numpy,google.auth,requests,keyring;from cryptography import x509;cv2.aruco.ArucoDetector';

// No execution-policy changes or global installation. Check the archive as well as the cached executable.
const prepareUV = String.raw`
$uv = Join-Path $env:LOCALAPPDATA 'Newcoins\uv-0.9.17\uv.exe'
$exeHash = 'bc89add7d1f5af535d7a17ca7c65eea0df0e25e6496ad07436b1ec9a2fda6671'
if (!(Test-Path -LiteralPath $uv)) {
  $ProgressPreference = 'SilentlyContinue'
  [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($uv)) | Out-Null
  $wheel = Join-Path $env:TEMP ([guid]::NewGuid().ToString()+'.zip')
  try {
    Invoke-WebRequest -UseBasicParsing -Uri 'https://files.pythonhosted.org/packages/08/a0/ab5b1850197bf407d095361b214352e40805441791fed35b891621cb1562/uv-0.9.17-py3-none-win_amd64.whl' -OutFile $wheel
    if ((Get-FileHash -LiteralPath $wheel -Algorithm SHA256).Hash -ne '22fcc26755abebdf366becc529b2872a831ce8bb14b36b6a80d443a1d7f84d3b') {throw 'uv archive checksum mismatch'}
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $archive = [IO.Compression.ZipFile]::OpenRead($wheel)
    try {
      $item = $archive.GetEntry('uv-0.9.17.data/scripts/uv.exe')
      [IO.Compression.ZipFileExtensions]::ExtractToFile($item,$uv)
    } finally { $archive.Dispose() }
  } finally { [IO.File]::Delete($wheel) }
}
if ((Get-FileHash -LiteralPath $uv -Algorithm SHA256).Hash -ne $exeHash) {throw 'uv checksum mismatch'}
`;

function python(base) {
  const runtime = join(base,'runtime-4');
  const py = join(runtime,'Scripts','python.exe');
  function works(p) {
    if (!p) return false;
    try {
      execFileSync(p,['-B','-c',probe],{timeout:30000, stdio:'ignore'});
      return true;
    } catch { return false; }
  }
  if (process.env.NEWCOINS_PYTHON) {
    if (works(process.env.NEWCOINS_PYTHON)) return process.env.NEWCOINS_PYTHON;
    throw Error('Проверьте NEWCOINS_PYTHON и зависимости из app/requirements.txt.');
  }
  const installed = join(process.env.LOCALAPPDATA,'Programs','Python','Python312','python.exe');
  if (works(py)) return py;
  if (works(installed)) return installed;
  console.log('Подготовка Python и инструментов камеры…');
  powershell(prepareUV,{timeout:240000});
  const uv = (args) => execFileSync(join(base,'uv-0.9.17','uv.exe'),args,{stdio:'inherit'});
  uv(['venv','--python','3.12','--allow-existing',runtime]);
  uv(['pip','install','--link-mode','copy','--python',py,'--only-binary',':all:','-r','app/requirements.txt']);
  if (!works(py)) throw Error('Не удалось подготовить Python. Проверьте подключение и повторите запуск.');
  return py;
}

// Never use a default route (VPN), Ethernet, a public profile or a wildcard address.
const getWifi = String.raw`
Get-NetConnectionProfile | Where-Object { $_.NetworkCategory -eq 'Private' } | ForEach-Object {
  $idx = $_.InterfaceIndex
  if ([int](Get-NetAdapter -InterfaceIndex $idx).NdisPhysicalMedium -in 1,9) {
    Get-NetIPAddress -InterfaceIndex $idx -AddressFamily IPv4 | Where-Object {
      $_.AddressState -eq 'Preferred' -and $_.IPAddress -match '^(10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)'
    } | Select-Object -ExpandProperty IPAddress
  }
}
`;

export function wifi(output, networks) {
  const ips = [...new Set(output.trim().split(/\s+/).filter(Boolean))];
  if (ips.length !== 1) throw Error('Нужна одна доверенная сеть Wi-Fi с частным профилем и адресом IPv4.');
  return selectLAN(ips[0], networks);
}

// A configured domain must pass all checks. Never replace an invalid domain with a fresh local CA.
export async function identity(base, net, lookup) {
  const dir = join(base,'https','domain');
  const acme = join(base,'duckdns','acme','certificates');
  let pair;
  if (existsSync(dir)) {
    net.dnsName = await trustedName(dir,net.address,lookup);
    pair = {cert:readFileSync(join(dir,'fullchain.pem')),key:readFileSync(join(dir,'server.key'))};
  } else if (existsSync(acme)) {
    const names = readdirSync(acme).filter(f => /\.duckdns\.org\.crt$/i.test(f));
    if (names.length !== 1) throw Error('Проверьте сертификат DuckDNS или укажите домен явно по README.md.');
    const host = names[0].slice(0,-4);
    net.dnsName = await validateName(host,net.address,lookup);
    pair = {cert:readFileSync(join(acme,names[0])),key:readFileSync(join(acme,host+'.key'))};
    const chain = join(acme,host+'.issuer.crt');
    if (existsSync(chain) && !pair.cert.includes(readFileSync(chain))) {
      pair.cert = Buffer.concat([pair.cert,Buffer.from('\n'),readFileSync(chain)]);
    }
  } else {
    const folder = join(base,'https',net.address);
    const file = join(folder,'public','Newcoins-CA.cer');
    execFileSync(process.env.NEWCOINS_PYTHON,['-B','-X','utf8','app/local_cert.py',net.address,folder],{timeout:20000});
    const local = credentials(net.address,folder);
    const ca = new X509Certificate(readFileSync(file));
    const leaf = new X509Certificate(local.cert);
    if (!ca.ca || !leaf.verify(ca.publicKey) || !leaf.checkIssued(ca)
        || Date.parse(ca.validFrom)>Date.now() || Date.parse(ca.validTo)<=Date.now())
      throw Error('Проверьте локальный сертификат: '+file);
    createSecureContext(local);
    console.log('Первое подключение по IP: следуйте README.md. Передавайте только',file);
    console.log('SHA-256:',ca.fingerprint256);
    return local;
  }
  await verifyChain(pair,net.dnsName);
  return pair;
}

export async function launch() {
  const base = join(process.env.LOCALAPPDATA,'Newcoins');
  process.env.NEWCOINS_PYTHON = python(base);
  // Keep the old checkout's live ledger in place. Fresh installs share a directory outside the ZIP.
  if (!process.env.NEWCOINS_DATA_DIR && !existsSync('app/pending.sqlite3') && process.env.NEWCOINS_ISOLATED !== '1')
    process.env.NEWCOINS_DATA_DIR = join(base,'data');
  const config = join(base,'oauth.local.json');
  if (!process.env.NEWCOINS_OAUTH_FILE && !existsSync('app/oauth.local.json') && existsSync(config))
    process.env.NEWCOINS_OAUTH_FILE = config;

  let net = null, pair = null;
  try {
    const chosen = wifi(powershell(getWifi));
    pair = await identity(base,chosen);
    chosen.invite = invite(chosen);
    if (wifi(powershell(getWifi)).address !== chosen.address) throw Error('Wi-Fi изменился.');
    net = chosen;
  } catch (e) {
    console.warn('Только касса на компьютере. Подключение телефонов отключено.');
    console.warn(e.code ? 'Проверьте Wi-Fi, DNS и сертификат по README.md ('+e.code+').' : e.message);
    console.warn('После исправления перезапустите кассу. Не обходите предупреждения браузера.');
  }
  await start(net,net ? pair : null);
  if (net) console.log('На ноутбуке откройте «Настройка»: ссылка, QR и PIN для телефонов.');
  console.log('Оставьте это окно открытым до завершения смены.');
  const url = 'http://127.0.0.1:'+port+'/';
  try { powershell("Start-Process '"+url+"'"); }
  catch { console.log('Откройте в браузере:',url); }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href)
  launch().catch(e => {
    console.error(e.code === 'EADDRINUSE' ? 'Порт занят. Закройте старую кассу и повторите запуск.' : e.message);
    process.exitCode = 1;
  });
