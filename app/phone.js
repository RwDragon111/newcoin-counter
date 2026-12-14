'use strict';
const el=id=>document.getElementById(id);
const canvas=el('image'),ctx=canvas.getContext('2d');
let draft=null,session='',calibrated=false,shot=null,amount=0,working=false,valid=false;
const say=t=>{el('msg').textContent=t};
const areaKey='newcoins:phone:field:v1';
let points=null,zone=[0,0,0,0],corners=null,clean=null;
try{
  const saved=JSON.parse(localStorage.getItem(areaKey));
  if(saved?.v===2&&validQuad(saved.points))zone=saved;
  else if(Array.isArray(saved)&&saved.length===4&&saved.every(n=>Number.isInteger(n)&&n>=0&&n<=40))zone=saved;
}catch{}
function updateZone(){
  const [l,t,r,b]=zone.v===2?[0,0,0,0]:zone;
  el('margins').hidden=zone.v===2||!!points;
  el('areaSize').textContent=zone.v===2?'Четыре угла':zone.some(Boolean)?(100-l-r)+' × '+(100-t-b)+'%':'Всё поле';
  if(corners)showField(el('field'),canvas.width,canvas.height,corners,zone);
}
function adjust(){
  try{localStorage.setItem(areaKey,JSON.stringify(zone))}catch{}
  if(clean&&!el('receipt').hidden){
    ctx.drawImage(clean,0,0);
    amount=0;el('receipt').hidden=el('manual').hidden=true;
    el('scan').hidden=false;valid=true;
  }
  updateZone();update();
  say(corners?'Зона изменена. Нажмите «Посчитать».':'Снимите монеты для подсчёта.');
}
const sliders=['Слева','Сверху','Справа','Снизу'].map((name,i)=>{
  const label=document.createElement('label'),input=document.createElement('input'),out=document.createElement('output');
  input.type='range';input.min=0;input.max=40;input.value=zone[i]??0;input.setAttribute('aria-label',name);
  out.textContent=input.value+'%';
  input.oninput=()=>{zone[i]=Number(input.value);out.textContent=input.value+'%';adjust()};
  label.append(name,input,out);el('margins').append(label);
  return input;
});
el('whole').onclick=()=>{
  zone=[0,0,0,0];sliders.forEach(input=>{input.value=0;input.nextElementSibling.textContent='0%'});adjust()
};
function editArea(next){
  points=next;
  el('corners').replaceChildren();
  el('chooseArea').textContent=next?'Повторить':'Выбрать поле';
  el('saveArea').hidden=el('cancelArea').hidden=!next;
  updateZone();update()
}
el('chooseArea').onclick=()=>{
  editArea([]);say('Укажите четыре точки по периметру внутри синих меток.')
};
el('cancelArea').onclick=()=>{editArea(null);say('Оставлено прежнее поле.')};
el('saveArea').onclick=()=>{
  if(!validQuad(points))return;
  zone={v:2,points};editArea(null);adjust()
};
el('stage').onclick=e=>{
  if(!points||points.length===4||!corners)return;
  const matrix=el('field').getScreenCTM();
  const {x,y}=new DOMPoint(e.clientX,e.clientY).matrixTransform(matrix.inverse());
  const uv=unprojectSheet(corners,x,y);
  if(!uv.every(v=>v>=0&&v<=1)){say('Коснитесь внутри меток.');return}
  points.push(uv.map(n=>Math.round(n*1000)/10));
  const ok=validQuad(points);
  const path=fieldPath(points,corners,canvas.width,canvas.height);
  showField(el('field'),canvas.width,canvas.height,corners,ok?{v:2,points}:null);
  drawCorners(el('corners'),path,points.length,matrix.a,ok);
  el('saveArea').disabled=!ok;
  say(points.length<4?'Следующий угол · '+(points.length+1)+' из 4':ok?'Проверьте и сохраните поле.':'Недопустимое поле. Нажмите «Повторить».')
};
updateZone();
function clear(){
  draft=null;corners=null;clean=null;editArea(null);
  shot=null;valid=false;amount=0;
  el('manual').value='';el('sum').textContent='';
  el('qty').textContent='';el('breakdown').replaceChildren();
  canvas.hidden=true;canvas.width=canvas.height=1;
  el('empty').hidden=false;
  el('receipt').hidden=el('manual').hidden=true;
  el('scan').hidden=false;
  showField(el('field'),0,0);
  el('stage').style.aspectRatio='';
}
function update(){
  el('join').hidden=!!session;
  el('desk').hidden=!session;
  el('leave').hidden=!session;
  el('reset').hidden=!calibrated;
  el('zonePanel').hidden=!calibrated;
  sliders.forEach(s=>s.disabled=working);
  el('step').textContent=calibrated?'Подсчёт':'Калибровка';
  el('guide').textContent='Монеты в один слой. Оставьте видимыми все четыре точки поля A4.';
  el('mode').hidden=calibrated;
  el('confirmRow').hidden=!draft;
  el('layout').disabled=working;
  if(!calibrated)el('guide').textContent='На компьютере откройте «Настройка → Распечатать поле A4». В кадре нужны четыре точки. Слева направо 1, 2, 5, 10, 20. '+
    (el('layout').value==='double'?'Светлые сверху, тёмные снизу. Одинаковый порядок в обоих рядах.':
     el('layout').value==='dark'?'Положите монеты тёмной стороной вверх.':'Положите монеты лицевой (светлой) стороной вверх. Для тёмной стороны после сохранения нажмите «Новый ряд» и выберите «Чёрная сторона».');
  el('samples').hidden=calibrated;
  el('scan').textContent=calibrated?'Посчитать':el('layout').value==='double'?'Сверить оба ряда':'Сверить ряд';
  document.querySelectorAll('button').forEach(b=>b.disabled=working);
  el('scan').disabled=working||!valid||!!points;
  el('chooseArea').disabled=working||!corners;
  el('whole').disabled=working||!!points;
  el('saveArea').disabled=working||!validQuad(points);
}
async function work(fn){
  if(working)return;
  working=true;update();say('Проверяем…');
  try{await fn()}catch(e){say(e.message||'Повторите попытку.')}
  finally{working=false;update()}
}
window.addEventListener('pagehide',()=>{
  session='';calibrated=false;clear();say('');update();
});
const nextUpload=new Map();
async function post(path,body){
  if(body instanceof Blob){
    const until=nextUpload.get(path)||0;
    if(until>performance.now())await new Promise(resolve=>setTimeout(resolve,until-performance.now()));
    nextUpload.set(path,performance.now()+550);
  }
  const headers={'Content-Type':path==='/pair'?'text/plain':'image/jpeg'};
  if(session)headers['X-Session']=session;
  if(path==='/row')headers['X-Layout']=el('layout').value;
  if(path==='/confirm-row')headers['X-Draft']=draft;
  if(path==='/count')headers['X-Zone']=zone.v===2?JSON.stringify(zone):zone.join(',');
  const ctrl=new AbortController(),timer=setTimeout(()=>ctrl.abort(),25000);
  let r;
  try{r=await fetch(path,{method:'POST',headers,body,signal:ctrl.signal,credentials:'omit',redirect:'error'})}
  catch{throw Error('Нет связи с кассой. Проверьте Wi-Fi и окно запуска.')}
  finally{clearTimeout(timer)}
  if(r.status===401){session='';calibrated=false;clear()}
  const data=await r.json();
  if(!r.ok)throw Error(data.error||'Повторите попытку.');
  return data;
}
el('join').onsubmit=e=>{
  e.preventDefault();
  work(async()=>{
    const pin=el('pin').value;el('pin').value='';
    session=(await post('/pair',pin)).id;say('');
  });
};
el('leave').onclick=()=>work(async()=>{
  try{await post('/leave','')}finally{session='';calibrated=false;clear();say('')}
});
el('reset').onclick=()=>{calibrated=false;clear();say('');update()};
async function prepare(file){
  clear();
  if(!file||file.size>25000000)throw Error('Выберите фото до 25 МБ.');
  const img=new Image(),url=URL.createObjectURL(file);
  try{
    img.src=url;
    try{await img.decode()}catch{throw Error('Фото не открылось. Для HEIC выберите копию в JPEG.')}
    // HTMLImageElement applies EXIF orientation before drawing. The display and upload
    // use the same landscape bitmap. No metadata or overlay is sent to the cashier.
    const w=img.naturalWidth,h=img.naturalHeight,scale=Math.min(1,2048/Math.max(w,h));
    canvas.width=Math.round(Math.max(w,h)*scale);
    canvas.height=Math.round(Math.min(w,h)*scale);
    ctx.save();
    if(h>w){ctx.translate(canvas.width,0);ctx.rotate(Math.PI/2)}
    ctx.drawImage(img,0,0,Math.round(w*scale),Math.round(h*scale));ctx.restore();
  }finally{URL.revokeObjectURL(url)}
  el('stage').style.aspectRatio=canvas.width+'/'+canvas.height;
  el('empty').hidden=true;canvas.hidden=false;
  shot=await new Promise(resolve=>canvas.toBlob(resolve,'image/jpeg',.91));
  if(!shot||shot.size>4000000)throw Error('Снимок слишком большой. Выберите меньший JPEG.');
  const data=await post('/field',shot);
  if(calibrated){
    corners=data.marks;updateZone();
    clean=document.createElement('canvas');clean.width=canvas.width;clean.height=canvas.height;
    clean.getContext('2d').drawImage(canvas,0,0);
  }else showField(el('field'),canvas.width,canvas.height,data.marks);
  valid=true;
  say(calibrated?'Проверьте рамку. Её можно изменить в «Зоне подсчёта».':'Рамка должна пройти по центрам четырёх точек.');
}
for(const [btn,id] of [['take','camera'],['pick','file']]){
  el(btn).onclick=()=>el(id).click();
  el(id).onchange=()=>{
    const file=el(id).files[0];el(id).value='';
    if(file)work(()=>prepare(file));
  };
}
function draw(coins){
  const k=Math.max(1,canvas.width/480);
  for(const c of coins){
    const mismatch=c.digitCheck==='mismatch';
    const color=c.value&&!mismatch?'#89e4ff':'#ff9651';
    ctx.beginPath();
    c.points.forEach(([x,y])=>ctx.lineTo(x,y));ctx.closePath();
    ctx.lineWidth=k*4;ctx.strokeStyle='#141c2b';ctx.stroke();
    ctx.lineWidth=k*2;ctx.strokeStyle=color;ctx.stroke();
    const label=c.value?(mismatch?c.value+'≠'+c.digitHint:String(c.value)):(c.digitHint?c.digitHint+'?':'?');
    ctx.font='bold '+16*k+'px sans-serif';ctx.textAlign='center';ctx.textBaseline='middle';
    ctx.lineJoin='round';ctx.lineWidth=k*4;ctx.strokeStyle='#141c2be0';ctx.strokeText(label,c.x,c.y);
    ctx.fillStyle=color;ctx.fillText(label,c.x,c.y);
  }
}
el('layout').onchange=()=>{if(draft)clear();update();say('')};
el('confirmRow').onclick=()=>work(async()=>{
  await post('/confirm-row','');
  calibrated=true;clear();say('Калибровка сохранена. Снимите монеты для подсчёта.')
});
el('scan').onclick=()=>work(async()=>{
  if(!valid)return;
  const {marks,coins,note,calibrationError,draft:id}=await post(calibrated?'/count':'/row',shot);
  const edge=coins.some(edgeCoin);
  showField(el('field'),canvas.width,canvas.height,marks,calibrated?zone:null,edge);
  draw(coins);valid=false;el('scan').hidden=true;
  if(!calibrated){
    shot=null;draft=id;say(calibrationError||'Сверьте все подписи и сохраните калибровку.');
    return;
  }
  const accepted=coins.filter(c=>c.value);
  amount=accepted.reduce((n,c)=>n+c.value,0);
  el('receipt').hidden=false;
  el('sum').textContent=amount+' НК';
  el('qty').textContent='Учтено монет · '+accepted.length;
  el('breakdown').replaceChildren(...[1,2,5,10,20].map(n=>{
    const span=document.createElement('span'),b=document.createElement('b');
    b.textContent=n;span.append(b,String(accepted.filter(c=>c.value===n).length));return span
  }));
  say(edge?'Сдвиньте монеты от края внутрь рамки. «?» не включены в сумму.':
    coins.length!==accepted.length?'«?» не входят в сумму. Раздвиньте монеты и поверните цифрами вверх.':
    note||(coins.length?'Сверьте метки перед копированием.':'Монеты не найдены. Проверьте освещение.'));
});
el('sum').onclick=el('copy').onclick=async()=>{
  const text=String(amount);
  try{await navigator.clipboard.writeText(text);say('Скопировано')}
  catch{
    const box=el('manual');
    box.value=text;box.hidden=false;box.focus();box.select();box.setSelectionRange(0,text.length);
    let ok=false;
    try{ok=document.execCommand('copy')}catch{}
    box.hidden=ok;say(ok?'Скопировано':'Удерживайте выделенное число и выберите «Скопировать».');
  }
};
update();
