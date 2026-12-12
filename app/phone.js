'use strict';
const el=id=>document.getElementById(id);
const canvas=el('image'),ctx=canvas.getContext('2d');
let session='',calibrated=false,shot=null,amount=0,working=false,valid=false;
const say=t=>{el('msg').textContent=t};
function clear(){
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
  el('step').textContent=calibrated?'Подсчёт':'Калибровка';
  el('guide').textContent=calibrated?'Монеты цифрами вверх в один слой. Оставьте видимыми все четыре точки поля A4.':
    'На компьютере откройте «Настройка» → «Распечатать поле A4». Снимите на нём ряд 1, 2, 5, 10, 20 цифрами вверх. После выбора фото отправится на кассу для проверки границ.';
  el('samples').hidden=calibrated;
  el('scan').textContent=calibrated?'Посчитать':'Сверить ряд';
  document.querySelectorAll('button').forEach(b=>b.disabled=working);
  el('scan').disabled=working||!valid;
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
  showField(el('field'),canvas.width,canvas.height,data.marks);
  valid=true;say('Рамка должна пройти по центрам четырёх точек.');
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
    const color=c.value?'#89e4ff':'#ff9651';
    ctx.beginPath();
    c.points.forEach(([x,y])=>ctx.lineTo(x,y));ctx.closePath();
    ctx.lineWidth=k*4;ctx.strokeStyle='#141c2b';ctx.stroke();
    ctx.lineWidth=k*2;ctx.strokeStyle=color;ctx.stroke();
    ctx.beginPath();ctx.arc(c.x,c.y,15*k,0,Math.PI*2);
    ctx.fillStyle='#141c2b';ctx.fill();ctx.stroke();
    ctx.font='bold '+16*k+'px sans-serif';ctx.textAlign='center';ctx.textBaseline='middle';
    ctx.fillStyle=color;ctx.fillText(c.value||'?',c.x,c.y);
  }
}
el('scan').onclick=()=>work(async()=>{
  if(!valid)return;
  const {marks,coins,note}=await post(calibrated?'/count':'/row',shot);
  const edge=coins.some(edgeCoin);
  showField(el('field'),canvas.width,canvas.height,marks,null,edge);
  draw(coins);shot=null;valid=false;el('scan').hidden=true;
  if(!calibrated){
    calibrated=true;say('Ряд распознан. Сверьте метки и снимите монеты для подсчёта.');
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
