'use strict';
const $=s=>document.querySelector(s), values=[1,2,5,10,20];
const canvas=$('canvas'), ctx=canvas.getContext('2d'), video=$('video'), modal=$('dialog');
const base=operator?'newcoins-operator:':location.search==='?test'?'newcoins-test:':'newcoins-v1:';
const read=(key,fallback=null)=>JSON.parse(localStorage.getItem(base+key)||'null')??fallback;
function write(key,value){
  try{localStorage.setItem(base+key,JSON.stringify(value));return true}
  catch{alert('Не удалось сохранить данные в этом браузере. Проверьте свободное место.');return false}
}
const blank=()=>[0,0,0,0,0], sum=a=>a.reduce((s,n,i)=>s+n*values[i],0);
let counts=blank(), original=blank(), stream, frame, blob, result, profile, source='', mode='idle', busy=false;
let edits=[], selected=read('device',''), marked=read('markers',false), needCheck=false, live=false;
let handheldMat=read('handheldMat',false), handheldCalibrating=false, handheldPendingSetup=false;
const HANDHELD_PROFILE_KEY='profile:handheld-mat:v1';
const HANDHELD_SPEC='handheld-wide-v1';
const HANDHELD_PX_PER_MM=4;
const DEFAULT_MAT_TEMPLATES=[
  {filename:'Newcoins-Scan-Mat-A4-Wide.pdf',title:'Поле A4 Wide (1 лист A4)',note:'Один лист A4, альбомная ориентация, метки ID 8–11.'},
  {filename:'Newcoins-Scan-Mat-A3-Wide.pdf',title:'Поле A3 Wide (1 лист A3)',note:'Один лист A3, альбомная ориентация, метки ID 12–15.'},
  {filename:'Newcoins-A3-Wide-Print-on-2xA4.pdf',title:'Поле A3 Wide на 2 листах A4',note:'Два вертикальных листа A4: 1-й слева, 2-й справа, склейте встык без нахлёста. Те же метки ID 12–15 и масштаб A3.'}
];
const PRINT_GUIDE='Печатайте на матовой белой бумаге в масштабе 100 %, без подгонки. Контрольная риска должна быть ровно 50 мм.';
const validHandheldProfile=p=>!!(p&&p.v===1&&p.kind==='handheld-mat'&&p.spec===HANDHELD_SPEC&&
  Number(p.pxPerMm)===HANDHELD_PX_PER_MM&&Array.isArray(p.sizes)&&p.sizes.length===5&&Array.isArray(p.back)&&p.back.length===5);
const readHandheldProfile=()=>{const p=read(HANDHELD_PROFILE_KEY);return validHandheldProfile(p)?p:null};
let preset=operator?read('cameraPreset',read('reduced',false)?'720':'1080'):'1080';
let diagnostics=false,meter,geometry=null,requestCamera,shotRequest;
let onDemand=operator&&read('onDemand',false);
let cameraChoice=selected==='front'?'user':selected?'explicit':'environment';
const liveCameraTracks=new Set();
const cameraSlot=()=>source+(operator&&isCam()?(preset==='720'?':720':preset==='auto'?':auto':preset==='native'?':native':preset==='wide'?':wide':''):'');
const sameScale=(a,b)=>Array.isArray(a)&&Array.isArray(b)&&((a[0]===b[0]&&a[1]===b[1])||(a[0]===b[1]&&a[1]===b[0]));
const layout=$('#layout');
function guide(){
  if(handheldMat){
    return layout.value==='double'?'Сверху светлые, снизу тёмные на поле A4 или A3 Wide. В каждом ряду 1, 2, 5, 10, 20 с зазорами. Все четыре метки AprilTag должны быть видны.':
      'Положите светлые 1, 2, 5, 10, 20 слева направо с зазорами на поле A4 или A3 Wide (все четыре метки видны).'+(profile?' Для оборота переверните весь ряд и снимите калибровочный кадр.':'')
  }
  return layout.value==='double'?'Сверху светлые, снизу тёмные. В каждом ряду слева направо 1, 2, 5, 10, 20. Оставьте зазоры.':
    'Положите светлые 1, 2, 5, 10, 20 слева направо с зазорами.'+(profile?' Для оборота переверните весь ряд и нажмите «Настроить».':'')
}
layout.onchange=()=>notice(guide());
const key=()=>handheldMat?HANDHELD_PROFILE_KEY:'profile:'+cameraSlot();
const isCam=()=>!handheldMat&&source.startsWith('cam:');
const hasMarks=()=>!handheldMat&&isCam()&&marked;
const logKey=()=>source==='demo'?'demo-log':'log';
const historyRows=()=>read(logKey(),[]);
const state=t=>{$('#state').textContent=t;$('#dot').classList.toggle('on',!!stream)};
const notice=(s,warn=false)=>{$('#message').textContent=s;$('#message').classList.toggle('warn',warn)};
const action=(title,cb,primary=false,parent=$('#actions'))=>{
  const b=document.createElement('button'); b.textContent=title; b.onclick=cb;
  if(primary)b.className='primary';parent.append(b);return b
};
$('#art').innerHTML=values.map((n,i)=>{
  const size=[32,40,48,64,80][i];
  return '<g transform="translate('+[54,109,173,251,345][i]+' '+(107-size/2)+')"><path d="M-20 -50H20L50 -20V20L20 50H-20L-50 20V-20Z" fill="#efd4a5" stroke="#bd8b53" stroke-width="3" transform="scale('+size/100+')"/><text text-anchor="middle" y="6" font-weight="700" fill="#704823" font-size="18">'+n+'</text></g>'
}).join('');
$('#rows').innerHTML=values.map((v,i)=>'<div class="line"><span class="token">'+v+'</span><span class="spacer"></span><button data-step="-1" aria-label="Убрать '+v+'">−</button><b>0</b><button data-step="1" aria-label="Добавить '+v+'">+</button><span class="subtotal">0</span></div>').join('');
function totals(){
  $('#sum').textContent=sum(counts).toLocaleString('ru');
  $('#reviewLine').textContent=mode==='review'
    ? (desk&&sale?saleTitle(sale)+' · ':'')+$('#sum').textContent+' НК' : '';
  $('#sum').setAttribute('aria-label','Скопировать сумму '+sum(counts));
  $('#copied').textContent='';
  $('#count').textContent=counts.reduce((a,b)=>a+b,0)+' шт.';
  $('#badge').textContent=historyRows().length;
  document.querySelectorAll('.line').forEach((line,i)=>{
    line.querySelector('b').textContent=counts[i];
    line.querySelector('.subtotal').textContent=counts[i]*values[i];
    line.querySelectorAll('button').forEach(b=>{
      const step=Number(b.dataset.step);
      b.disabled=busy||mode!=='review'||counts[i]+step<0;
      b.onclick=()=>{counts[i]+=step;edits.push((step>0?'+':'−')+values[i]);totals()}
    })
  })
}
$('#account').onclick=accounts;
configureDesk();
const zoneKey=()=> (hasMarks()?'area:plate:':'area:')+cameraSlot();
const zone=()=>handheldMat?null:(isCam()||source==='photo'?read(zoneKey(),[0,0,0,0]):null);
function outline(offsets=editing?.draft??zone()){
  if(handheldMat){
    if(frame&&result?.mat?.polygonPx){
      if(operator)stage.style.aspectRatio=frame.width+'/'+frame.height;
      showMatZone($('#field'),frame.width,frame.height,result.mat.polygonPx,!!result?.coins?.some(edgeCoin));
    }else{
      if(operator&&!frame)stage.style.aspectRatio='';
      $('#field').style.display='none';
    }
    return
  }
  const [w,h]=live?videoSize():[frame?.width,frame?.height];
  const marks=result?.marks||(hasMarks()?profile?.marks:null);
  const activeZone=offsets?.v===2?validQuad(offsets.points):Array.isArray(offsets)&&offsets.some(Boolean);
  const warning=!!result?.coins.some(edgeCoin);
  if(operator)stage.style.aspectRatio=w&&h?w+'/'+h:'';
  showField($('#field'),w,h,marks,marks&&mode==='setup'?null:offsets,warning);
  if(live&&operator&&!editing&&!marks&&!activeZone&&!warning)$('#field').style.display='none'
}
// The editor only owns a draft. Scans always read the committed offsets.
let editing=null;
const editor=$('#zoneEditor'), choose=$('#chooseField'), stage=$('#stage');
const anchor=$('#anchor'), hint=$('#zoneHint'), saveField=$('#saveField');
const controls=['Слева','Сверху','Справа','Снизу'].map((name,i)=>{
  const label=document.createElement('div');
  label.innerHTML='<span>'+name+'</span><input type="range"><input type="number">';
  $('#margins').append(label);
  const pair=[...label.querySelectorAll('input')];
  for(const input of pair){
    input.min=0;input.max=90;input.step=0.1;
    input.setAttribute('aria-label',name+', %'+(input.type==='range'?' (ползунок)':''));
    input.oninput=()=>{
      clearCorners();
      const values=controls.map((p,j)=>j===i?input.valueAsNumber:p[1].valueAsNumber);
      if(input.validity.valid&&Number.isFinite(values[i]))(input===pair[0]?pair[1]:pair[0]).value=values[i];
      preview(values,false)
    }
  }
  return pair
});
function fieldError(){
  if(handheldMat)return 'В режиме «Скан с руки» рабочее поле задаётся метками AprilTag на листе.';
  if(mode!=='idle'||busy||sending)return 'Вернитесь к новому кадру, чтобы выбрать поле.';
  if(!zone())return 'Включите камеру или откройте фото для выбора поля.';
  if(hasMarks()&&!profile?.marks)return 'Сначала снимите и сохраните ряд с четырьмя метками.';
  return ''
}
function setEditor(open){
  $('#register').hidden=open;
  editor.hidden=!open;
  $('header').inert=open;
  stage.classList.toggle('choosing',open);
  choose.textContent=open?'Отмена':'Калибровка поля';
  choose.setAttribute('aria-expanded',String(open));
  render()
}
function beginField(){
  if(fieldError())return;
  const [width,height]=live?videoSize():[frame.width,frame.height];
  editing={key:zoneKey(),width,height};
  setEditor(true);resetField()
}
function endField(){
  editing=null;anchor.replaceChildren();setEditor(false);
  stage.tabIndex=-1;stage.focus({preventScroll:true})
}
function preview(values,sync=true){
  const [l,t,r,b]=values;
  const valid=values.every(v=>v>=0&&v<=90&&Number.isInteger(v*10))&&l+r<=90&&t+b<=90;
  saveField.disabled=!valid;
  if(!valid){
    hint.textContent='Шаг отступов 0,1 %. Оставьте хотя бы 10 % ширины и высоты.';
    return
  }
  editing.draft=values;
  if(sync)controls.forEach((pair,i)=>pair.forEach(input=>input.value=values[i]));
  hint.textContent=
    'Поле '+Number((100-l-r).toFixed(1))+' × '+Number((100-t-b).toFixed(1))+' % · Проверьте рамку.';
  outline(values)
}
function clearCorners(){
  editing.points=[];
  anchor.replaceChildren();
  $('#margins').hidden=false;$('#rectangle').hidden=true
}
function resetField(){
  clearCorners();
  const old=zone();
  preview(old.v===2?[0,0,0,0]:old);
  editing.draft=old;outline(old);
  $('#margins').hidden=old.v===2;
  $('#rectangle').hidden=old.v!==2;
  saveField.disabled=true;
  hint.textContent='Укажите четыре угла по периметру, начиная с любого. Можно по часовой стрелке или против.'
}
choose.onclick=()=>editing?endField():beginField();
$('#cancelField').onclick=endField;
$('#repeatField').onclick=resetField;
$('#fullField').onclick=()=>{clearCorners();preview([0,0,0,0])};
$('#rectangle').onclick=()=>{clearCorners();preview([0,0,0,0]);hint.textContent='Задайте отступы прямоугольника. Текущее поле изменится только после сохранения.'};
saveField.onclick=()=>{
  if(!editing||saveField.disabled||editing.key!==zoneKey())return;
  const values=editing.draft;
  if(!write(editing.key,values))return;
  endField();
  notice(values.v===2?'Поле по четырём точкам сохранено.':'Поле сохранено. Отступы слева, сверху, справа и снизу — '+values.join(' / ')+' %.')
};
function fieldPoint(event){
  // The bitmap is already oriented by the browser. Exclude object-fit:contain bars.
  const box=stage.getBoundingClientRect();
  const {width:w,height:h}=editing;
  const scale=Math.min(box.width/w,box.height/h);
  const x=(event.clientX-box.left-box.width/2)/scale+w/2;
  const y=(event.clientY-box.top-box.height/2)/scale+h/2;
  const [u,v]=hasMarks()?unprojectSheet(profile.marks,x,y):[x/w,y/h];
  if(!(x>=0&&x<=w&&y>=0&&y<=h&&u>=0&&u<=1&&v>=0&&v<=1))return;
  return [Math.round(u*1000),Math.round(v*1000),x,y,scale]
}
function pointField(event){
  if(!editing)return;
  const click=event.type==='click';
  if(click)event.stopPropagation();
  const {points,width,height}=editing;
  if(points.length===4||(!click&&(!points.length||event.pointerType==='touch')))return;
  const point=fieldPoint(event);
  if(!point){
    if(click)hint.textContent=hasMarks()?'Выберите точку внутри синих меток.':'Выберите точку внутри изображения.';
    return
  }
  const [x,y,,,scale]=point,corner=[x/10,y/10];
  if(click)points.push(corner);
  const shown=click?points:[...points,corner];
  const path=fieldPath(shown,hasMarks()?profile.marks:null,width,height);
  const valid=validQuad(shown);
  drawCorners(anchor,path,points.length,scale,valid);
  $('#margins').hidden=true;$('#rectangle').hidden=false;
  saveField.disabled=points.length!==4||!valid;
  editing.draft=valid?{v:2,points:shown}:null;
  outline(editing.draft||[0,0,0,0]);
  hint.textContent=points.length<4?'Точка '+(points.length+1)+' из 4. Продолжайте по периметру.':
    valid?'Проверьте четыре угла и сохраните поле.':'Поле слишком мало или стороны пересекаются. Нажмите «Повторить» и обойдите углы по порядку.'
}
stage.addEventListener('click',pointField,true);
stage.addEventListener('pointermove',pointField);
video.addEventListener('resize',()=>{
  if(!live)return;
  if(operator&&stream&&!busy){readCameraProfile();render()}
  describeCamera();
  const [w,h]=videoSize();
  if(editing&&(w!==editing.width||h!==editing.height)){
    endField();notice('Размер кадра изменился. Выберите поле ещё раз.',true)
  }else outline()
});
// Keep the same buttons and event handlers when the viewport changes.
const compactDesk=matchMedia('(max-width: 1180px), (pointer: coarse) and (max-width: 1366px)');
function placeActions(){
  const ground=$('#ground'), near=compactDesk.matches||mode==='setup'||(source&&!profile);
  const parent=$(near?'.viewer':'#register');
  if(ground.parentElement!==parent){
    const focused=ground.contains(document.activeElement)?document.activeElement:null;
    if(near)stage.after(ground);else parent.append(ground);
    focused?.focus({preventScroll:true})
  }
  ground.hidden=!!editing
}
compactDesk.addEventListener('change',placeActions);
const emptyTitle=$('#empty h1').textContent, emptyBody=$('#empty p').innerHTML;
function setHandheldMat(next){
  next=!!next;
  if(busy||sending||editing||mode!=='idle')return;
  if(next===handheldMat)return;
  stop();
  handheldMat=next;
  handheldCalibrating=false;
  write('handheldMat',handheldMat);
  if(handheldMat){
    source='handheld';
    profile=readHandheldProfile();
  }else{
    source='';
    profile=null;
  }
  ready()
}
$('#handheldMode').onclick=()=>setHandheldMat(!handheldMat);
async function openTemplates(){
  let templates=DEFAULT_MAT_TEMPLATES, printGuide=PRINT_GUIDE;
  try{
    const res=await fetch('/mat-spec.json');
    if(res.ok){
      const spec=await res.json();
      if(Array.isArray(spec.templates)&&spec.templates.length)templates=spec.templates;
      if(spec.printGuide)printGuide=spec.printGuide;
    }
  }catch{}
  const body=dialog('Шаблоны поля AprilTag Wide','');
  const guideEl=document.createElement('p');
  guideEl.textContent=printGuide;
  body.append(guideEl);
  const list=document.createElement('div');
  list.className='tplList';
  for(const t of templates){
    const row=document.createElement('div');row.className='tplItem';
    const info=document.createElement('div');
    const title=document.createElement('strong');title.textContent=t.title;
    const note=document.createElement('small');note.textContent=t.note;
    info.append(title,note);
    const link=document.createElement('a');
    link.className='tplDownload';
    link.href='/mats/'+t.filename;
    link.download=t.filename;
    link.textContent='Скачать PDF';
    row.append(info,link);
    list.append(row);
  }
  body.append(list);
}
$('#templatesBtn').onclick=openTemplates;
$('#calibrate').onclick=()=>{
  if(handheldMat){
    if(busy||sending||mode!=='idle')return;
    handheldCalibrating=true;
    ready();
    notice('Выберите один или два ряда и снимите калибровочный кадр. '+guide());
    return
  }
  scan(true)
};
function triggerHandheld(setup,useCamera){
  if(busy||sending||editing)return;
  if(!setup&&desk&&!sale){notice('Выберите дом без чека для этой инкассации.',true);return}
  handheldPendingSetup=!!setup;
  $(useCamera?'#handheldCamera':'#handheldFile').click()
}
function render(){
  placeActions();
  outline();

  document.body.classList.toggle('handheld-mat',handheldMat);
  $('#handheldMode').textContent=handheldMat?'Закреплённая камера':'Скан с руки';
  $('#handheldMode').setAttribute('aria-pressed',String(handheldMat));
  $('#handheldMode').disabled=busy||sending||mode!=='idle'||!!editing;
  $('#camera').hidden=handheldMat;
  $('#photo').hidden=handheldMat;
  $('#templatesBtn').hidden=!handheldMat;
  $('#templatesBtn').disabled=busy||sending;
  $('#chooseField').hidden=handheldMat;
  $('#empty h1').textContent=handheldMat?'Скан с руки · AprilTag Wide':emptyTitle;
  $('#empty p').innerHTML=handheldMat?'Разложите монеты на печатном поле A4 или A3 Wide<br>в один слой и сделайте один снимок.':emptyBody;
  $('#demo').hidden=operator||handheldMat;

  const a=$('#actions');a.replaceChildren();
  $('#camera').textContent=onDemand?(isCam()?'Обновить кадр':'Снять для наведения'):stream?'Выключить':'Включить камеру';
  $('#profile').textContent=handheldMat
    ?(profile?'Скан с руки · '+(profile.learned?'обе стороны':'светлая сторона'):'Скан с руки · нет калибровки')
    :(profile?(hasMarks()?'Поле по меткам':'Калибровка сохранена')+(profile.learned?' · обе стороны':''):'Нет калибровки');
  $('.calibration').hidden=mode!=='idle'||source==='demo';
  $('#rowMode').hidden=!!editing;
  $('#calibrate').hidden=!source||!profile||(handheldMat&&handheldCalibrating);
  $('#calibrate').disabled=layout.disabled=busy||sending;
  if(busy)action('Обработка…',null,true).disabled=true;
  else if(mode==='setup'){
    action('Повторить',ready);
    if(result.profile)action(layout.value==='double'?'Сохранить оба ряда':'Сохранить ряд',saveProfile,true)
  }else if(mode==='review'){
    action('Заново',ready);action(needCheck?'Сверить':'Подтвердить',commit,true)
  }else if(mode==='done'){
    action(sending?'Отправка…':'Следующий чек',ready,true).disabled=sending
  }else if(handheldMat){
    if(!profile||handheldCalibrating){
      if(handheldCalibrating)action('Отмена',()=>{handheldCalibrating=false;ready()});
      action('Выбрать фото',()=>triggerHandheld(true,false));
      action('Снять ряд',()=>triggerHandheld(true,true),true);
    }else{
      action('Выбрать фото',()=>triggerHandheld(false,false));
      action('Снять и распознать',()=>triggerHandheld(false,true),true);
    }
  }else if(!source)action('Начать с камеры',openCamera,true);
  else {
    action(profile?'Посчитать':'Снять ряд',()=>scan(!profile),true)
  }
  for(const id of ['photo','camera','settings','log','demo'])$('#'+id).disabled=busy||sending;
  totals();updateDesk();
  if(handheldMat&&mode==='idle'&&!busy&&!sending){
    if(handheldCalibrating){
      for(const b of $('#actions').querySelectorAll('button'))b.disabled=false;
    }else if(profile&&desk&&!sale){
      for(const b of $('#actions').querySelectorAll('button'))b.disabled=true;
    }
  }
  choose.title=fieldError()||'Укажите четыре угла по периметру';
  choose.disabled=!!fieldError();
  if(editing||operator&&['setup','review'].includes(mode))$('#camera').disabled=$('#photo').disabled=true;
  if(operator&&['setup','review'].includes(mode))$('#settings').disabled=true;
  if(live)describeCamera()
}
function ready(){
  if(mode==='done'&&source==='photo'&&desk)stop();
  result=null;counts=blank();edits=[];needCheck=false;mode='idle';$('#timer').textContent='';
  if(handheldMat){
    if(frame){frame.width=frame.height=0;frame=null}
    canvas.width=canvas.height=0;blob=null;
    source='handheld';
    if(!profile)profile=readHandheldProfile();
    live=false;video.hidden=true;canvas.hidden=true;$('#empty').hidden=false;
    state('Скан с руки · AprilTag Wide');
    notice(!profile||handheldCalibrating?guide():'Разложите монеты в один слой внутри рамки A4 или A3 Wide и нажмите «Снять и распознать».');
    render();
    return
  }
  if(suspended){resumeIfNeeded();return}
  live=!!stream;video.hidden=!live;canvas.hidden=live||!frame;$('#empty').hidden=live||!!frame;
  if(!live&&frame){draw();if(onDemand&&isCam())state('Стоп-кадр · при подсчёте снимем новый')}
  if(live){
    state('Камера включена');
    if(video.paused)video.play().catch(()=>{if(live)notice('Включите камеру заново.',true)})
  }
  notice(!source?'Включите камеру или выберите фото с рядом монет.':
    !profile?guide():
    source==='demo'?'Учебный кадр. Записи сохраняются отдельно.':
    isCam()?'Выложите монеты в один слой с промежутками.':'Проверьте масштаб. Для снимка с другой высоты повторите настройку.');
  render()
}
let suspended=false, cameraEpoch=0, lastStopAt=0;
function videoSize(){return centerFrame(video,operator).slice(4)}
function describeCamera(){
  if(!operator||!live||!stream||stream.getVideoTracks()[0]?.muted)return;
  const [w,h]=videoSize();
  state('Камера · '+w+' × '+h);
  if(!profile&&geometry?.incompatible)
    notice('Изменились кадр или ориентация. Верните прежнее положение или переснимите ряд. '+guide(),true)
}
function readCameraProfile(){
  const raw=[video.videoWidth,video.videoHeight],size=videoSize();
  geometry={raw,cropped:false};
  profile=read(key());
  if(!!profile?.marks!==marked)profile=null;
  if(operator&&profile&&!(marked&&profile.marks)&&!sameScale(profile.resolution,size)){geometry.incompatible=true;profile=null}
}
function updateMeter(){
  meter?.stop();meter=null;$('#metrics').hidden=!diagnostics;
  if(!diagnostics)return;
  meter=cameraMeter(video,onDemand?'snapshot':'checkout',preset,$('#metrics output'),()=>[...liveCameraTracks].filter(t=>t.readyState==='live').length);
  if(stream)meter.bind(stream.getVideoTracks()[0],cameraChoice);
  $('#downloadStats').onclick=()=>meter.download()
}
function releaseCamera(keep=false){
  cameraEpoch++;requestCamera?.abort();requestCamera=null;
  meter?.bind(null);
  const old=video.srcObject;
  let hadLive=false;
  for(const s of new Set([stream,old].filter(Boolean))){
    s.getTracks().forEach(t=>{if(t.readyState==='live')hadLive=true;t.onended=t.onmute=t.onunmute=null;t.stop()});
  }
  if(hadLive)lastStopAt=performance.now();
  stream=null;video.pause();video.srcObject=null;live=false;
  liveCameraTracks.clear();if(!keep)geometry=null
}
function pauseInBackground(){
  if(!operator)return;
  if(onDemand){
    shotRequest?.abort();
    if(requestCamera)releaseCamera(true);
    return
  }
  if(!stream&&!requestCamera)return;
  if(editing)endField();
  suspended=true;
  releaseCamera();
  if(!result)state('Камера на паузе')
}
function resumeIfNeeded(){
  if(!suspended||busy||document.hidden||mode!=='idle'||result)return;
  suspended=false;openCamera()
}
if(operator){
  document.addEventListener('visibilitychange',()=>document.hidden?pauseInBackground():resumeIfNeeded());
  window.addEventListener('pagehide',pauseInBackground);
  window.addEventListener('pageshow',resumeIfNeeded)
}
function stop(){
  if(editing)endField();
  suspended=false;releaseCamera();
  if(frame){frame.width=frame.height=0;frame=null}
  canvas.width=canvas.height=0;blob=null;
  if(operator)stage.style.aspectRatio='';
  source='';profile=null;state('Камера выключена')
}
function deadline(promise,ms,message){
  let timer;
  return Promise.race([promise,new Promise((_,reject)=>{
    timer=setTimeout(()=>reject(Error(message)),ms)
  })]).finally(()=>clearTimeout(timer))
}
function cameraError(e){
  if(e.name==='NotAllowedError')return 'Разрешите доступ к камере в браузере.';
  if(selected&&selected!=='front'&&['OverconstrainedError','NotFoundError'].includes(e.name)){
    selected='';cameraChoice='environment';write('device','');
    return 'Выбранная камера недоступна. Повторите запуск с автоматическим выбором задней камеры.'
  }
  return e instanceof TypeError||e instanceof DOMException?'Камера недоступна. Выберите другой источник в настройках.':e.message
}
async function acquireCamera(fresh){
  const started=performance.now();
  const epoch=cameraEpoch;
  requestCamera=new AbortController();
  const {signal}=requestCamera;
  const cooldown=lastStopAt?150-(started-lastStopAt):0;
  if(cooldown>0){
    await new Promise((resolve,reject)=>{
      const onAbort=()=>{clearTimeout(timer);reject(Error('Съёмка отменена.'))};
      if(signal.aborted)return onAbort();
      signal.addEventListener('abort',onAbort,{once:true});
      const timer=setTimeout(()=>{signal.removeEventListener('abort',onAbort);resolve()},cooldown)
    });
    if(signal.aborted||epoch!==cameraEpoch||operator&&document.hidden)throw Error('Съёмка отменена.');
  }
  const constraints=operator?mobileVideo(preset,selected):{width:{ideal:1920},height:{ideal:1080}};
  if(selected&&!operator)constraints.deviceId={exact:selected};
  const s=await deadline(openVideo(constraints,signal),15000,'Нет ответа камеры.');
  if(signal.aborted||epoch!==cameraEpoch||operator&&document.hidden){
    s.getTracks().forEach(t=>t.stop());throw Error('Съёмка отменена.')
  }
  stream=s;
  const t=s.getVideoTracks()[0];
  liveCameraTracks.add(t);video.srcObject=s;
  if(fresh){video.hidden=false;canvas.hidden=true;$('#empty').hidden=true}
  await deadline(video.play(),6500,'Нет изображения.');
  meter?.bind(t,cameraChoice,started);
  if(fresh)await freshVideoFrame(video,t,signal);
  if(signal.aborted||epoch!==cameraEpoch||t.readyState!=='live'||operator&&document.hidden)
    throw Error('Съёмка отменена.');
  const settings=t.getSettings();
  const next='cam:'+(operator?(settings.deviceId||settings.facingMode||selected||'default'):settings.deviceId);
  if(fresh&&source&&(next!==source||!sameScale(geometry?.raw,[video.videoWidth,video.videoHeight])))
    throw Error('Изменились камера или ориентация. Нажмите «Обновить кадр» и проверьте поле.');
  if(!source){source=next;readCameraProfile()}
  if(fresh){
    captureFrame();
    return
  }
  t.onmute=()=>{if(epoch===cameraEpoch&&live)state('Камера временно на паузе')};
  t.onunmute=()=>{if(epoch===cameraEpoch&&live){state('Камера включена');describeCamera()}};
  t.onended=()=>{
    if(epoch!==cameraEpoch)return;
    if(result){releaseCamera();suspended=true;state('Камера отключена');render();return}
    stop();ready();notice('Камера отключилась. Подключите её снова.',true)
  }
}
async function still(){
  const start=performance.now();
  state('Получаем новый кадр…');
  try{
    await acquireCamera(true);
    meter?.snapshot(Math.round(performance.now()-start),null);
  }finally{
    releaseCamera(true);
    video.hidden=true;canvas.hidden=!frame;$('#empty').hidden=!!frame;
    if(frame)draw();
    state(frame?'Стоп-кадр · при подсчёте снимем новый':'Камера выключена')
  }
}
async function openCamera(){
  if(busy||sending||editing)return;
  if(stream){stop();ready();return}
  stop();busy=true;ready();state('Подключение…');
  try{
    if(onDemand)await still();else await acquireCamera(false);
    ready()
  }catch(e){
    if(suspended){releaseCamera();ready();return}
    stop();ready();notice(cameraError(e),true)
  }finally{busy=false;render();resumeIfNeeded()}
}
function captureFrame(){
  const [width,height]=videoSize();
  if(!frame)frame=document.createElement('canvas');
  if(frame.width!==width)frame.width=width;
  if(frame.height!==height)frame.height=height;
  const g=frame.getContext('2d');
  g.drawImage(video,...centerFrame(video,operator).slice(0,4),0,0,width,height);blob=null
}
async function loadPicture(file,kind){
  const picture=await createImageBitmap(file);
  const k=Math.min(1,2048/Math.max(picture.width,picture.height));
  stop();mode='idle';source=kind;profile=read(key());frame=document.createElement('canvas');
  frame.width=Math.round(picture.width*k);frame.height=Math.round(picture.height*k);
  frame.getContext('2d').drawImage(picture,0,0,frame.width,frame.height);picture.close();
  blob=k===1&&file.type==='image/jpeg'?file:null;
  state(kind==='demo'?'Учебное фото':'Фото');ready()
}
async function example(n){
  selectSale(null);
  await loadPicture(await (await fetch('/example/'+n)).blob(),'demo');
  if(n===8)profile=null;
  ready()
}
$('#camera').onclick=openCamera;$('#demo').onclick=()=>example(8);
$('#photo').onclick=()=>$('#file').click();
$('#file').onchange=async e=>{
  const file=e.target.files[0];e.target.value='';
  if(file)try{await loadPicture(file,'photo')}catch{notice('Не удалось открыть файл. Используйте JPG или PNG.',true)}
};
async function decodeOrientedImage(file){
  if(typeof createImageBitmap==='function'){
    try{return await createImageBitmap(file)}catch{}
  }
  const img=new Image(),url=URL.createObjectURL(file);
  try{img.src=url;await img.decode();return img}
  finally{URL.revokeObjectURL(url)}
}
async function loadRectified(dataUrl,size){
  const img=new Image();
  img.src=dataUrl;
  await img.decode();
  const w=size?.[0]||img.naturalWidth, h=size?.[1]||img.naturalHeight;
  const c=document.createElement('canvas');
  c.width=w;c.height=h;
  c.getContext('2d').drawImage(img,0,0,w,h);
  return c
}
async function scanHandheldFile(file,setup){
  if(busy||sending||editing)return;
  if(!setup&&desk&&!sale){notice('Выберите дом без чека для этой инкассации.',true);return}
  if(file.size>25000000){notice('Выберите фото до 25 МБ.',true);return}
  const controller=new AbortController();
  const start=performance.now();
  busy=true;result=null;counts=blank();edits=[];needCheck=false;mode='idle';
  render();
  state('Распознаём поле…');
  notice('Ищем метки AprilTag и выравниваем снимок…');
  try{
    const pic=await decodeOrientedImage(file);
    let data;
    try{
      const pw=pic.naturalWidth||pic.width, ph=pic.naturalHeight||pic.height;
      if(!pw||!ph)throw Error('Не удалось открыть снимок. Используйте JPG или PNG.');
      const k=Math.min(1,2400/Math.max(pw,ph));
      const tmp=document.createElement('canvas');
      tmp.width=Math.round(pw*k);tmp.height=Math.round(ph*k);
      tmp.getContext('2d').drawImage(pic,0,0,tmp.width,tmp.height);
      data=await deadline(new Promise(resolve=>tmp.toBlob(resolve,'image/jpeg',.90)),6000,'Кадр не готов. Повторите снимок.');
      if(data&&data.size>7500000)data=await deadline(new Promise(resolve=>tmp.toBlob(resolve,'image/jpeg',.82)),6000,'Кадр не готов.');
      tmp.width=tmp.height=0;
    }finally{pic.close?.()}
    if(!data||data.size>7900000)throw Error('Снимок слишком большой. Повторите съёмку или выберите меньший JPEG.');
    const options={
      zone:null,
      mode:setup?'calibrate':'scan',
      profile:setup&&(layout.value==='double'||!profile)?null:profile,
      markers:false,
      handheld_mat:true,
      ...(setup?{layout:layout.value}:{})
    };
    const request=async()=>{
      const wait=nextUploadAt-performance.now();
      if(operator&&wait>0)await new Promise(resolve=>setTimeout(resolve,wait));
      const response=await fetch(operator?'/scan':'/detect',{
        signal:controller.signal,
        method:'POST',
        headers:{'Content-Type':'image/jpeg','X-Options':JSON.stringify(options),...(operator?operatorHeaders:{})},
        body:data
      });
      if(operator)nextUploadAt=performance.now()+260;
      const info=await response.json();
      if(!response.ok)throw Error(info.error||'Не удалось распознать поле. Переснимите.');
      return info
    };
    const info=await deadline(request(),18000,'Нет ответа кассы за 18 секунд. Проверьте Wi-Fi и повторите снимок.');
    if(!info.rectified)throw Error('Касса не вернула выровненный кадр. Обновите страницу и повторите снимок.');
    frame=await loadRectified(info.rectified,info.rectifiedSize);
    result=info;
    live=false;video.hidden=true;canvas.hidden=false;$('#empty').hidden=true;
    mode=setup?'setup':'review';
    outline();draw();
    const matLabel=info.mat?.label||'AprilTag Wide';
    state((setup?'Сверка ряда · ':'Проверка кадра · ')+matLabel);
    if(setup){
      notice(result.calibrationError||(layout.value==='double'?'Сверьте обе строки 1, 2, 5, 10, 20. Светлые сверху, тёмные снизу.':
        result.profile?.learned?'Сверьте все пять подписей оборота.':'Сверьте пять подписей слева направо.'),!!result.calibrationError)
    }else{
      counts=values.map(v=>result.coins.filter(c=>c.value===v).length);original=counts.slice();
      const issues=result.coins.filter(c=>!c.value);
      const edge=issues.some(edgeCoin);
      const reverse=!profile.learned&&result.coins.some(c=>c.side==='B');
      needCheck=!!(issues.length||result.note||reverse||!sum(counts));
      notice((issues.length?'Проверьте «?» ('+issues.length+'). '+(edge?'Сдвиньте монеты от края внутрь рамки':issues[0].digitHint?'По гравировке похоже на '+issues[0].digitHint+' НК':issues[0].shape||issues[0].uncertain||'')+'. ':'')+
        (result.note||(reverse?'Оборот без отдельной калибровки. Сверьте тёмные монеты.':!sum(counts)?'Нет распознанных монет.':issues.length?'':'Сверьте метки и нажмите «Подтвердить». Исправления доступны по клику или кнопками − и +.')),needCheck)
    }
    result.latency=Math.round(performance.now()-start);
    $('#timer').textContent=result.latency+' мс'
  }catch(e){
    if(frame){frame.width=frame.height=0;frame=null}
    canvas.width=canvas.height=0;result=null;counts=blank();mode='idle';
    canvas.hidden=true;$('#empty').hidden=false;
    state('Скан с руки · повторите снимок');
    notice(e instanceof TypeError?'Проверьте, что окно запуска открыто.':(e.message||'Не удалось обработать снимок. Переснимите.'),true)
  }finally{controller.abort();busy=false;render()}
}
for(const inputId of ['handheldCamera','handheldFile']){
  $('#'+inputId).onchange=async e=>{
    const file=e.target.files[0];e.target.value='';
    if(file)await scanHandheldFile(file,handheldPendingSetup||!profile||handheldCalibrating);
  };
}
function draw(){
  if(canvas.width!==frame.width)canvas.width=frame.width;
  if(canvas.height!==frame.height)canvas.height=frame.height;
  ctx.drawImage(frame,0,0);
  if(!result)return;
  const fit=Math.min($('#stage').clientWidth/canvas.width,$('#stage').clientHeight/canvas.height);
  const scale=Math.max(1,.78/fit);
  function polygon(points,color){
    ctx.beginPath();points.forEach(([x,y])=>ctx.lineTo(x,y));ctx.closePath();
    ctx.lineWidth=4*scale;ctx.strokeStyle='#142238b0';ctx.stroke();
    ctx.lineWidth=2*scale;ctx.strokeStyle=color;ctx.stroke()
  }
  result.coins.forEach(c=>{
    const mismatch=c.digitCheck==='mismatch';
    const color=c.value&&!c.localCheck&&!mismatch?'#95e3fc':'#ff9953';polygon(c.points,color);
    const label=c.value?(mismatch?c.value+'≠'+c.digitHint:String(c.value)):(c.digitHint?c.digitHint+'?':'?');
    ctx.font='bold '+17*scale+'px Segoe UI';ctx.textAlign='center';ctx.textBaseline='middle';
    ctx.lineJoin='round';ctx.lineWidth=4*scale;ctx.strokeStyle='#142238e0';ctx.strokeText(label,c.x,c.y);
    ctx.fillStyle=color;ctx.fillText(label,c.x,c.y)
  })
}
let nextUploadAt=0;
async function scan(setup,empty=false){
  if(busy||!source||sending||editing)return;
  if(!setup&&!empty&&desk&&!sale){notice('Выберите дом без чека для этой инкассации.',true);return}
  if(isCam()&&!stream&&!onDemand){notice('Подключите камеру заново.',true);return}
  const controller=new AbortController();
  const start=performance.now();busy=true;render();
  const snapshot=onDemand&&isCam();
  let frameMs,sample,fromCamera=false;
  try{
    if(snapshot){
      shotRequest=controller;
      fromCamera=true;
      await still();
      fromCamera=false;
      frameMs=Math.round(performance.now()-start);
      sample=meter?.samples.at(-1)
    }else if(stream){
      if(stream.getVideoTracks()[0].muted)throw Error('Нет свежего видео. Подождите или смените источник.');
      if(video.readyState<2||!video.videoWidth)throw Error('Дождитесь кадра с камеры.');
      if(operator&&!sameScale(geometry?.raw,[video.videoWidth,video.videoHeight])){
        readCameraProfile();throw Error('Кадр изменился. Проверьте поле и повторите снимок.')
      }
      captureFrame()
    }
    if(operator&&isCam()&&profile&&!setup&&!(hasMarks()&&profile.marks)&&!sameScale(profile.resolution,[frame.width,frame.height]))
      throw Error('Изменилось разрешение камеры. Выберите «Новый ряд» в настройках.');
    const capturedRaw=geometry?.raw,capturedSlot=key();
    const data=blob||await deadline(new Promise(resolve=>frame.toBlob(resolve,'image/jpeg',setup?.92:operator?.86:.92)),5000,'Кадр не готов. Повторите снимок.');
    if(!data)throw Error('Не удалось получить снимок. Повторите ещё раз.');
    const options={zone:zone(),mode:empty?'empty':setup?'calibrate':'scan',profile:setup&&(layout.value==='double'||!profile)?null:profile,markers:hasMarks(),...(setup?{layout:layout.value}:{})};
    const request=async()=>{
      // Capture immediately, but respect the 250 ms interval on the operator socket.
      const wait=nextUploadAt-performance.now();
      if(operator&&wait>0)await new Promise(resolve=>setTimeout(resolve,wait));
      if(snapshot&&(document.hidden||controller.signal.aborted))throw Error('Съёмка отменена.');
      const response=await fetch(operator?'/scan':'/detect',{signal:controller.signal,method:'POST',headers:{'X-Options':JSON.stringify(options),...(operator?operatorHeaders:{})},body:data});
      if(operator)nextUploadAt=performance.now()+260;
      const info=await response.json();
      if(!response.ok)throw Error(info.error);
      return info
    };
    const info=await deadline(request(),15000,'Нет ответа кассы за 15 секунд. Проверьте Wi-Fi и повторите снимок.');
    if(empty){
      notice(info.note+' Яркость '+info.range.join('–')+' из 255.',true);
      return
    }
    result=info;if(operator&&isCam()){result.raw=capturedRaw;result.slot=capturedSlot}
    live=false;if(operator&&stream)video.pause();video.hidden=true;canvas.hidden=false;draw();mode=setup?'setup':'review';
    state(setup?'Сверка ряда':source==='demo'?'Учебный чек':'Проверка кадра');
    if(setup){
      notice(result.calibrationError||(layout.value==='double'?'Сверьте обе строки 1, 2, 5, 10, 20. Светлые сверху, тёмные снизу.':
        result.profile.learned?'Сверьте все пять подписей оборота.':'Сверьте пять подписей слева направо.'),!!result.calibrationError)
    }else{
      counts=values.map(v=>result.coins.filter(c=>c.value===v).length);original=counts.slice();
      const issues=result.coins.filter(c=>!c.value);
      const edge=issues.some(edgeCoin);
      const reverse=!profile.learned&&result.coins.some(c=>c.side==='B');

      needCheck=!!(source==='photo'||issues.length||result.note||reverse||!sum(counts));
      notice((issues.length?'Проверьте «?» ('+issues.length+'). '+(edge?'Сдвиньте монеты от края внутрь рамки':issues[0].digitHint?'По гравировке похоже на '+issues[0].digitHint+' НК':issues[0].shape||issues[0].uncertain||'')+'. ':'')+
        (result.note||(reverse?'Оборот без отдельной калибровки. Сверьте тёмные монеты.':!sum(counts)?'Нет распознанных монет.':issues.length?'':'Сверьте метки. Исправьте количество кнопками − и +.')),needCheck)
    }
    result.latency=Math.round(performance.now()-start);
    if(snapshot){result.frameMs=frameMs;if(sample?.frameMs)sample.resultMs=result.latency}
    $('#timer').textContent=(snapshot?'Кадр '+frameMs+' мс · всего ':'')+result.latency+' мс'
  }catch(e){
    notice(fromCamera?cameraError(e):e instanceof TypeError?'Проверьте, что окно запуска открыто.':e.message,true)
  }finally{shotRequest=null;controller.abort();busy=false;render();resumeIfNeeded()}
}
async function saveProfile(){
  if(!result?.profile||result.calibrationError||busy)return;
  const next={...result.profile};
  if(handheldMat){
    if(!write(HANDHELD_PROFILE_KEY,next))return;
    profile=next;handheldCalibrating=false;layout.value='single';
    ready();
    notice('Калибровка «Скана с руки» сохранена. Можно снимать монеты на A4 и A3 Wide без повторной настройки.');
    return
  }
  if(operator&&isCam())next.raw=geometry?.raw||result.raw;
  if(!write(result.slot||key(),next))return;
  if(stream&&operator)readCameraProfile();
  layout.value='single';
  if(!operator||!stream)profile=next;
  if(source==='demo')await example(2);else ready()
}
function dialog(title,html){
  $('#dialog h2').textContent=title;const body=$('#body');body.innerHTML=html;
  if(!modal.open)modal.showModal();return body
}
$('#close').onclick=()=>modal.close();
canvas.onclick=e=>{
  if(mode!=='review')return;
  const box=canvas.getBoundingClientRect(), k=Math.min(box.width/canvas.width,box.height/canvas.height);
  const x=(e.clientX-box.left-box.width/2)/k+canvas.width/2,y=(e.clientY-box.top-box.height/2)/k+canvas.height/2;
  const coin=result.coins.find(c=>Math.hypot(x-c.x,y-c.y)<Math.max(20/k,Math.min(c.d*.44,60/k)));
  if(!coin)return;
  const body=dialog('Исправить метку','');
  const detail=document.createElement('p');
  let reason=coin.shape||coin.uncertain||'Укажите номинал';
  if(coin.digitCheck==='mismatch')reason='Размер похож на '+coin.value+', а гравировка — на '+coin.digitHint+' НК. Сверьте монету.';
  else if(coin.digitCheck==='hint'&&!coin.value)reason=(coin.uncertain||'Размер не определён')+'. По гравировке похоже на '+coin.digitHint+' НК — проверьте и подтвердите.';
  else if(coin.localCheck)reason='Сверьте 20. Отклонение от местного размера '+coin.localError20+'%.';
  else if(!coin.shape&&coin.reject)reason=coin.reject==='size'
    ?'Размер отличается от ближайшего образца на '+coin.error+'%.'
    :'Два близких номинала. Разница ошибок '+coin.gap+' п. п.';
  if(coin.localCheck||coin.digitCheck==='mismatch'||!coin.value)reason+=' Размер по контуру '+Math.round(coin.d)+' пикс.';
  detail.textContent=reason;body.append(detail);
  for(const n of [...values,0])action(n||'Пропустить',()=>{
    const before=coin.value;
    if(before&&counts[values.indexOf(before)]>0)counts[values.indexOf(before)]--;
    if(n)counts[values.indexOf(n)]++;
    coin.value=n;delete coin.localCheck;delete coin.digitCheck;delete coin.digitHint;edits.push((before||'?')+' → '+n);modal.close();draw();totals();
    notice('Проверьте итог и поправки перед записью.')
  },n&&n===coin.digitHint,body)
};
function commit(){
  if(mode!=='review'||sending)return;
  if(desk&&!sale){notice('Нет доступного дома. Нажмите «Заново».',true);return}
  if(!sum(counts)){notice('Нулевой чек не записан. Поправьте счёт или переснимите.',true);return}
  if(sale&&source!=='demo')return confirmSale();
  if(needCheck){
    const body=dialog('Ручная сверка','<p>Проверьте все метки и количество в строках. Контуры со знаком «?» в сумму не входят.</p>');
    action('Вернуться',()=>modal.close(),false,body);
    action('Сумма верна · '+sum(counts)+' НК',()=>{modal.close();record()},true,body)
  }else record()
}
function record(){
  if(mode!=='review'||sending||desk&&!sale)return;
  if(sale&&historyRows().some(r=>r.event===sale.event&&String(r.house)===sale.house&&r.turn===sale.turn)){
    notice('Такой чек уже есть в журнале.',true);return
  }
  const entry={date:new Date().toISOString(),counts,original,edits,total:sum(counts),
    source:handheldMat?'Скан с руки':isCam()?'Камера':source==='demo'?'Пример':'Фото',ms:result.latency,manual:needCheck,
    doubts:result.coins.filter(c=>!c.value).length};
  if(sale&&source!=='demo')Object.assign(entry,sale,{id:crypto.randomUUID(),status:'pending'});
  if(!write(logKey(),[entry,...historyRows()]))return;
  mode='done';if(entry.id){savedSale(entry);return}notice(source==='demo'?'Учебный чек сохранён отдельно.':'Чек сохранён в журнале. Уберите монеты со стола.');render()
}
$('#settings').onclick=async()=>{
  const body=dialog('Настройка','<p>Камера сверху, матовый белый лист и ровный свет. Для нового фона размер монет настраивать заново не нужно.</p>'+
  '<label><input id="handheldMatOpt" type="checkbox"> Скан с руки (печатное поле AprilTag Wide, без видеопотока)</label>'+
  '<div class="tplLinks">'+
    '<a href="/mats/Newcoins-Scan-Mat-A4-Wide.pdf" download>A4 Wide PDF</a>'+
    '<a href="/mats/Newcoins-Scan-Mat-A3-Wide.pdf" download>A3 Wide PDF</a>'+
    '<a href="/mats/Newcoins-A3-Wide-Print-on-2xA4.pdf" download>A3 из 2×A4 PDF</a>'+
  '</div>'+
  '<p><small>'+PRINT_GUIDE+' Для A3 из двух A4: 1-й лист слева, 2-й справа, склейте встык без нахлёста.</small></p>'+
  '<label>Камера<select id="devices"><option value="">По умолчанию</option></select></label>'+
  '<label><input id="markers" type="checkbox"> Выравнивать по четырём синим меткам</label>'+
  '<p><a href="/plate" target="_blank">Распечатать поле A4</a> · Центры на расстоянии 260 × 170 мм. Без меток держите камеру строго параллельно столу. После сдвига снимите ряд заново.</p>'+
  '<p>Для оборота сохраните сначала ряд цифрами вверх. Переверните все пять монет на месте и нажмите «Настроить».</p>');
  const devices=$('#devices'),marks=$('#markers'),hm=$('#handheldMatOpt');marks.checked=marked;hm.checked=handheldMat;
  if(mode!=='idle')hm.disabled=true;
  if(operator&&mode==='idle'){
    const row=document.createElement('label');
    row.innerHTML='Параметры видео<select id="preset"><option value="native">Без ограничений</option><option value="auto">Авто</option><option value="wide">Широкий 4:3</option><option value="720">720p</option><option value="1080">1080p</option></select>';
    devices.parentElement.after(row);
    $('#preset').value=preset;
    const diag=document.createElement('div');
    diag.innerHTML='<label><input type="checkbox" id="onDemand"> Кадр по нажатию</label><p>Снимите стоп-кадр для наведения. Для каждого подсчёта камера включится заново и сразу выключится.</p><label><input type="checkbox" id="diagnostics"> Замеры камеры без снимков</label><p>Чтобы сравнить, выключите камеру и откройте <a href="/bench.html">стенд без кассы</a>. Скачайте замеры до перехода.</p>';
    row.after(diag);$('#onDemand').checked=onDemand;$('#diagnostics').checked=diagnostics;
    diag.querySelector('a').onclick=e=>{if(stream){e.preventDefault();alert('Сначала выключите камеру в кассе.')}}
  }
  if(!fieldError()){
    action('Отступы рабочей зоны',()=>{modal.close();beginField()},false,body)
  }else{
    const help=document.createElement('p');help.textContent=fieldError();body.append(help)
  }
  if(live||onDemand&&isCam())action('Проверить пустое поле',()=>{modal.close();scan(false,true)},false,body);
  action('Применить',()=>{
    const nextHandheld=hm.checked;
    const next=$('#preset')?.value??preset;
    const fresh=$('#onDemand')?.checked??onDemand;
    const changed=selected!==devices.value||marked!==marks.checked||next!==preset||fresh!==onDemand;
    if(fresh!==onDemand){if(!write('onDemand',fresh))return;onDemand=fresh}
    cameraChoice=cameraAlias(devices);
    if(next!==preset){if(!write('cameraPreset',next))return;preset=next}
    selected=devices.value;marked=marks.checked;write('device',selected);write('markers',marked);
    const restart=changed&&isCam()&&!nextHandheld;
    if(restart)stop();
    if($('#diagnostics')&&diagnostics!==$('#diagnostics').checked){
      diagnostics=$('#diagnostics').checked;updateMeter()
    }else if(diagnostics&&changed)updateMeter();
    modal.close();
    if(nextHandheld!==handheldMat){setHandheldMat(nextHandheld);return}
    if(restart)openCamera();else render()
  },true,body);
  ownerControls(body);
  if(!operator&&!busy&&mode==='idle')action('Завершить работу',async()=>{
    if(!confirm('Выключить камеру и остановить локальный сервер кассы на этом компьютере?'))return;
    modal.close();stop();ready();
    try{
      const r=await fetch('/stop',{method:'POST',headers:{'X-Newcoins':'stop'}});
      if(!r.ok)throw Error();
      notice('Касса остановлена. Можно закрыть вкладку.');
    }catch{notice('Проверьте окно запуска.',true)}
  },false,body);
  if(source)action('Новый ряд',()=>{
    modal.close();
    if(handheldMat){profile=null;handheldCalibrating=false;write(HANDHELD_PROFILE_KEY,null)}
    else profile=null;
    ready()
  },false,body);
  if(!operator&&!handheldMat)action('Учебный пример',()=>{modal.close();example(8)},false,body);
  if(operator){
    const apply=body.querySelector('button.primary');
    if(apply)apply.disabled=true;
    await listCameras(devices,selected);
    if(apply)apply.disabled=false;
    return
  }
  try{
    const cams=(await navigator.mediaDevices.enumerateDevices()).filter(d=>d.kind==='videoinput'&&d.deviceId);
    cams.forEach((d,i)=>devices.add(new Option(d.label||'Камера '+(i+1),d.deviceId)));
    devices.value=selected
  }catch{}
};
$('#log').onclick=()=>{
  const rows=historyRows(),body=dialog(source==='demo'?'Учебный журнал':'Журнал чеков','<p>Всего '+rows.length+' · '+rows.reduce((s,r)=>s+r.total,0)+' НК</p>');
  if(!rows.length)return;
  action('Скачать CSV',()=>{
    const data=[['Дата','Источник',...values,'Сумма','Авто 1','Авто 2','Авто 5','Авто 10','Авто 20','Поправки','Сверка','Пропущено','мс','Дом','Инкассация','Статус','ID чека'],
      ...rows.map(r=>[r.date,r.source,...r.counts,r.total,...r.original,r.edits.length?'Правка '+r.edits.join(', '):'',r.manual?'Да':'Нет',r.doubts,r.ms,r.house?'Дом '+r.house:'',r.turn||'',r.status||'',r.id||''])];
    const url=URL.createObjectURL(new Blob(['\ufeff'+data.map(row=>row.map(x=>/[;"\r\n]/.test(x)?'"'+String(x).replaceAll('"','""')+'"':x).join(';')).join('\r\n')],{type:'text/csv;charset=utf-8'}));
    const a=document.createElement('a');a.href=url;a.download='Ньюкоины-'+new Date().toISOString().slice(0,10)+'.csv';a.click();
    setTimeout(()=>URL.revokeObjectURL(url),1000)
  },true,body);
  for(const r of rows.slice(0,150)){
    const article=document.createElement('article');
    const strong=document.createElement('strong');strong.textContent=r.total+' НК · '+new Date(r.date).toLocaleString('ru');
    const details=document.createElement('small');
    details.textContent=[r.source,...r.counts.map((n,i)=>values[i]+' × '+n),...r.edits].join('　');
    article.append(strong,document.createElement('br'),details);statusRow(article,r);body.append(article)
  }
};
document.addEventListener('keydown',e=>{
  if(editing){
    if(e.key==='Escape'){e.preventDefault();endField()}
    return
  }
  if(sending||e.target.closest('#checkout,input,select')||e.target.id==='sum'||e.repeat||busy||modal.open||e.altKey||e.ctrlKey||e.metaKey)return;
  if(e.key==='Escape'&&mode!=='idle'){ready();return}
  if(e.code==='Space'&&source&&!handheldMat&&!e.target.matches('button:focus-visible')){e.preventDefault();if(mode==='idle')scan(!profile);else if(mode==='done')ready()}
  if(e.key==='Enter'&&mode!=='idle'&&!e.target.matches('button:focus-visible')){
    e.preventDefault();if(mode==='setup')saveProfile();else if(mode==='review')commit();else ready()
  }
});
if(operator){
  $('#demo').hidden=true;
  $('#privacy').textContent=devicePrivacy;
  document.body.classList.add('operator')
}
if(handheldMat){source='handheld';profile=readHandheldProfile()}
ready();
restoreDesk();

let copyTimer;
$('#sum').onclick=async()=>{
  const number=String(sum(counts));
  try{
    await navigator.clipboard.writeText(number);
    clearTimeout(copyTimer);
    $('#copied').textContent='Скопировано';
    copyTimer=setTimeout(()=>{$('#copied').textContent=''},2200)
  }catch{
    const body=dialog('Скопируйте число вручную','<p>Браузер не дал доступ к буферу. Нажмите Ctrl+C или ⌘C.</p>');
    const input=document.createElement('input');
    input.id='manualCopy';input.readOnly=true;input.value=number;input.setAttribute('aria-label','Сумма без единиц');
    body.append(input);input.focus();input.select()
  }
};
