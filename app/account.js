// The HTTPS listener serves only the operator surface. Permissions are enforced by Node.
const operator=location.protocol==='https:';
const operatorHeaders={'X-Newcoins':'operator'};
const devicePrivacy='Кадры обрабатываются на ноутбуке по Wi-Fi';
let deviceLabel='',deviceName='';
let pendingDesk,nextDeskAt=0;
function operatorDesk(){
 // Opening the menu immediately after rejoining can coincide with restoreDesk.
 if(!pendingDesk)pendingDesk=loadOperatorDesk().finally(()=>{pendingDesk=null;nextDeskAt=performance.now()+260});
 return pendingDesk
}
async function loadOperatorDesk(){
 const wait=nextDeskAt-performance.now();
 if(wait>0)await new Promise(resolve=>setTimeout(resolve,wait));
 const res=await fetch('/desk',{method:'POST',headers:operatorHeaders});
 if(!res.ok)throw Error();
 const data=await res.json();deviceLabel=data.device;deviceName=data.name||'';return data.desk
}
async function operatorMenu(){
 const body=dialog('Режим кассира','');
 action('Просто посчитать',()=>chooseDesk(null),!desk,body);
 const info=document.createElement('p');body.append(info);
 info.textContent='Проверяем смену…';
 action('Выйти с телефона',async()=>{
   try{
     const res=await fetch('/leave',{method:'POST',headers:operatorHeaders});
     if(res.ok||res.status===401){stop();location.replace('/');return}
   }catch{}
   info.textContent='Не удалось выйти. Проверьте соединение.'
 },false,body);
 try{
   const current=await operatorDesk();
   if(!current){info.textContent='Телефон '+deviceLabel+'. Откройте смену на ноутбуке и подтвердите этот телефон в настройках.';
     action('Проверить доступ',operatorMenu,false,body);return}
   info.textContent='Открыта смена · '+current.title;
   action('Google Таблица',()=>chooseDesk(current),true,body)
 }catch{info.textContent='Обновите страницу и проверьте подключение к кассе.'}
}
function editPhoneName(body){
 const label=document.createElement('label'),input=document.createElement('input');
 label.textContent='Имя телефона';input.id='phoneName';input.maxLength=32;
 input.value=deviceName||localStorage.getItem('newcoins-phone-name')||'';
 const status=document.createElement('small');
 status.textContent=deviceLabel?'Номер сеанса · '+deviceLabel:'';
 label.append(input,status);body.append(label);
 const save=action('Сохранить имя',async()=>{
   const name=input.value.trim();
   if(!name){status.textContent='Введите имя телефона.';return}
   save.disabled=true;
   try{
     const res=await fetch('/name',{method:'POST',headers:{...operatorHeaders,'Content-Type':'application/json'},
       body:JSON.stringify({name})});
     const data=await res.json();
     if(!res.ok){status.textContent=data.error||'Повторите позже.';return}
     deviceName=input.value=data.name;
     status.textContent='Имя сохранено. На ноутбуке нажмите «Обновить телефоны».';
     try{localStorage.setItem('newcoins-phone-name',data.name)}catch{}
   }catch{status.textContent='Не удалось сохранить имя. Проверьте соединение.'}
   finally{save.disabled=false}
 },false,body)
}
function deviceLookup(body){
 const section=document.createElement('section');
 section.innerHTML='<h3>Чей телефон?</h3><form id="deviceLookup">'+
   '<input name="tag" aria-label="ID устройства" placeholder="ID из заметки" maxlength="16" autocomplete="off" spellcheck="false">'+
   '<button type="submit">Найти</button></form>'+
   '<small role="status">Введите 8 символов из строки «Устройство» в заметке ячейки.</small>';
 const form=section.querySelector('form'),field=form.elements.tag,out=section.querySelector('small');
 let request=0;
 field.oninput=()=>{request++;out.textContent=''};
 form.onsubmit=async event=>{
   event.preventDefault();
   const tag=field.value.trim().toUpperCase(),current=++request;
   if(!/^[A-HJ-NP-Z2-9]{8}$/.test(tag)){
     out.textContent='Нужен ID из 8 символов. У старых чеков и чеков ноутбука его может не быть.';return
   }
   out.textContent='Поиск на этом ноутбуке…';
   try{
     const response=await fetch('/device-lookup',{method:'POST',headers:{'Content-Type':'application/json','X-Newcoins':'owner'},body:JSON.stringify({tag})});
     if(!response.ok)throw Error();
     const {name}=await response.json();
     if(current===request)out.textContent=name===null?'Такого ID на этом ноутбуке нет. Проверьте заметку чека.':
       tag+' · '+(name||'Телефон без имени')+' (имя при подтверждении)'
   }catch{if(current===request)out.textContent='Не удалось проверить ID на ноутбуке. Повторите поиск.'}
 };
 body.prepend(section)
}

async function ownerControls(body){
 if(operator){editPhoneName(body);return}
 deviceLookup(body);
 try{
   const flags=await (await fetch('/ping')).json();
   if(!flags.operators||!body.isConnected||!modal.open||!$('#markers'))return;
   const group=document.createElement('section');body.prepend(group);
   const update=async (op,device,shift)=>{
     group.replaceChildren();
     const info=document.createElement('p');group.append(info);
     info.textContent='Проверяем доступ телефонов…';
     try{
       const response=await fetch('/shift',{method:'POST',headers:{'Content-Type':'application/json','X-Newcoins':'owner'},
         body:JSON.stringify({op,device,shift,event:desk?.event,title:desk?.title})});
       const data=await response.json();
       if(!response.ok){info.textContent=data.error;return}
       const pin=document.createElement('strong');
       pin.id='pairingCode';pin.textContent='Код телефона · '+data.code;group.prepend(pin);
       if(!data.secure){info.textContent='Режим фото без записи в таблицу.';return}
       if(data.invite){
         const link=document.createElement('p');
         link.textContent=data.invite.url;link.style.overflowWrap='anywhere';
         if(data.invite.qr){
           const img=document.createElement('img');
           img.src='data:image/png;base64,'+data.invite.qr;
           img.width=176;img.height=176;img.alt='QR для входа с телефона по Wi-Fi';
           link.prepend(img,document.createElement('br'))
         }
         pin.after(link)
       }
       info.textContent=data.open?'Смена «'+data.title+'». Сверьте номер на экране телефона перед допуском.':
         desk?'Разрешить подтверждённым телефонам запись в «'+desk.title+'» после их подтверждения?':
          'Смена закрыта. Для доступа телефонов выберите Google Таблицу и лист.';
       if(data.open)action('Закрыть смену для телефонов',()=>update('close'),false,group);
       else if(desk)action('Открыть смену для телефонов',()=>update('open'),false,group);
       if(data.open||data.devices.length){
         action('Обновить телефоны',()=>update('status'),false,group);
         for(const {label,name,allowed,tag} of data.devices){
           const title=name?name+' · '+label:label;
           if(!data.open){
             const p=document.createElement('p');p.textContent=title;group.append(p);continue
           }
           action((allowed?'Отозвать ':'Подтвердить ')+title,
             ()=>update(allowed?'revoke':'allow',label,data.shift),false,group);
           if(tag){
             const badge=document.createElement('small');
             badge.textContent='ID устройства · '+tag;group.append(badge)
           }
         }
       }
     }catch{info.textContent='Проверьте состояние смены на ноутбуке.'}
   };
   await update('status')
 }catch{}
}
let sale=null, desk=null, prefs=null, googleTimer, sending=false;
const statusText={
 closed:'Запись отклонена. Проверьте смену на ноутбуке и сверьте чек в журнале.',
 expired:'Сеанс истёк. Обновите страницу, войдите и повторите из журнала.',
 pending:'В очереди. Повторите из журнала, когда будет связь.',
 sent:'Запись подтверждена таблицей.',
 conflict:'В таблице уже есть запись или изменился дом. Ничего не перезаписано.',
 duplicate:'Повторная отправка остановлена. Сверьте журнал.',
 offline:'Нет подключения. Чек сохранён, повторите из журнала.',
 mismatch:'Выберите исходный лист и повторите из журнала. Проверьте заголовки.'
};
function saleTitle(item){
 return 'Дом '+item.house+' · '+item.turn+'-я инкассация'
}
function selectSale(next){
 sale=null;desk=next;
 $('#checkout').hidden=!desk;
 $('#account').textContent=desk?'Google Таблица ▾':'Просто посчитать ▾';
 $('#sheetButton').hidden=!desk;
 $('#privacy').textContent=operator?devicePrivacy:desk?'В таблицу отправляются только данные подтверждённого чека':'На этом компьютере · Без отправки в сеть';
 modal.close();
 write('activeDesk',desk?.event||null);
 if(!desk)return;
 $('#sheetButton').textContent=desk.title+' ▾';
 $('#sheetButton').title=desk.title;
 prefs=read('desk:'+(desk.preferences||desk.event),{turn:1,range:null});
 if(!desk.turns.includes(prefs.turn))prefs.turn=1;
 fillHouses()
}
function setRangeOpen(open){
 $('#rangePanel').hidden=!open;
 $('#rangeButton').setAttribute('aria-expanded',String(open));
 $('#rangeError').textContent='';
 if(open){
   const [a,b]=prefs.range||['',''];
   $('#rangeStart').value=a;$('#rangeEnd').value=b;
   $('#rangeStart').focus()
 }
}
function fillHouses(){
 setRangeOpen(false);
 const picker=$('#house'),range=prefs.range;
 const houses=desk.houses.filter(n=>!range||(/^\d+$/.test(n)&&+n>=range[0]&&+n<=range[1]));
 houses.sort((a,b)=>a.localeCompare(b,'ru',{numeric:true}));
 $('#rangeButton').textContent='Мои дома'+(range?' · '+range.join('–'):'');
 picker.replaceChildren(new Option(houses.length?'Выберите дом':'Нет домов в диапазоне',''));
 for(const n of houses)picker.add(new Option('Дом '+n,n));
 updateDesk()
}
function updateDesk(){
 const lock=busy||sending||mode==='review'||mode==='setup';
 $('#account').disabled=lock;
 $('#sheetButton').disabled=lock;
 if(!desk)return;
 for(const b of document.querySelectorAll('#rounds button')){
   const turn=Number(b.dataset.turn);
   b.disabled=lock||!desk.turns.includes(turn);
   b.setAttribute('aria-pressed',String(turn===prefs.turn));
   b.title=desk.turns.includes(turn)?turn+'-я инкассация':desk.thirdError
 }
 const picker=$('#house'),house=picker.value;
 $('#rangeButton').disabled=lock;
 picker.disabled=lock||picker.options.length===1;
 const editing=!$('#rangePanel').hidden;
 if(editing&&lock)setRangeOpen(false);
 const existing=house&&read('log',[]).find(r=>r.event===desk.event&&String(r.house)===house&&r.turn===prefs.turn);
 sale=house&&!existing&&desk.turns.includes(prefs.turn)?{event:desk.event,house,turn:prefs.turn}:null;
 $('#checkoutStatus').textContent=existing?'Чек уже в журнале. '+(statusText[existing.status]||statusText.pending):
   picker.options.length===1?'Измените или сбросьте диапазон в «Мои дома».':'';
 if(mode==='idle'&&profile&&source&&!sale){
   const scanButton=$('#actions .primary');
   if(scanButton)scanButton.disabled=true
 }
}
function configureDesk(){
 $('#sheetButton').onclick=()=>accounts();
 $('#house').onchange=()=>{if(mode==='done')ready();else render()};
 $('#rangeButton').onclick=()=>setRangeOpen($('#rangePanel').hidden);
 const save=()=>{
   write('desk:'+(desk.preferences||desk.event),prefs);
   if(mode==='done')ready();else render()
 };
 for(const b of document.querySelectorAll('#rounds button'))b.onclick=()=>{
   prefs.turn=Number(b.dataset.turn);save()
 };
 $('#rangePanel').onsubmit=e=>{
   e.preventDefault();
   const pair=[$('#rangeStart').value.trim(),$('#rangeEnd').value.trim()];
   if(!pair.every(n=>/^\d{1,9}$/.test(n))||+pair[0]>+pair[1]){
     $('#rangeError').textContent='Укажите два целых номера от меньшего к большему.';return
   }
   prefs.range=pair.map(Number);fillHouses();save()
 };
 $('#clearRange').onclick=()=>{prefs.range=null;fillHouses();save()}
}
async function getAccount(op,tab){
 const reply=await fetch('/google',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({op,tab})});
 if(!reply.ok)throw Error();
 const state=await reply.json();
 const info=await (await fetch('/ledger')).json();
 const sheet=state.tabs.find(t=>t.id===state.current);
 const active=info.enabled&&(!state.linked||state.bound)?{
   ...info,turns:info.turns||[1,2],title:sheet?.title||'Лист администратора'
 }:null;
 return {state,active}
}
async function restoreDesk(){
 if(operator){
   if(!read('activeDesk'))return;
   try{
     const current=await operatorDesk();
     if(!busy&&!editing&&!modal.open&&mode==='idle'&&!desk&&current?.event===read('activeDesk'))chooseDesk(current)
   }catch{}
   return
 }
 const event=read('activeDesk');
 if(!event)return;
 try{
   const {active}=await getAccount('status',null);
   if(busy||mode!=='idle'||modal.open||desk||source==='demo'||event!==read('activeDesk'))return;
   if(active?.event===event){selectSale(active);render()}
   else notice('Лист не подключён. Выберите его через меню «Просто посчитать».',true)
 }catch{notice('Не удалось восстановить лист. Проверьте соединение.',true)}
}
function chooseDesk(active){
 selectSale(active);ready()
}
async function accounts(op='status',tab=null){
 if(operator)return operatorMenu();
 if(typeof op!=='string')op='status';
 clearTimeout(googleTimer);
 const body=dialog('Режим кассы','');
 action('Просто посчитать',()=>chooseDesk(null),!desk,body);
 const h=document.createElement('h3');h.textContent='Google Таблица';body.append(h);
 const p=document.createElement('p');p.id='googleInfo';body.append(p);
 if(source==='demo'){p.textContent='В учебном режиме отправка отключена.';return}
 p.textContent='Проверка подключения…';
 let state,active;
 try{({state,active}=await getAccount(op,tab))}
 catch{p.textContent='Касса недоступна. Проверьте окно запуска.';return}
 if(!modal.open||!p.isConnected)return;
 if(state.waiting){
   p.textContent='Войдите в Google и выберите одну таблицу в системном браузере.';
   action('Отменить вход',()=>accounts('cancel'),false,body);
   googleTimer=setTimeout(()=>{if(modal.open&&p.isConnected)accounts()},1200);
   return
 }
 if(state.linked){
   if(op==='select'&&active&&!state.message&&state.current===tab){chooseDesk(active);return}
   p.textContent=state.message||('Файл · '+state.file);
   const list=document.createElement('select');list.setAttribute('aria-label','Лист таблицы');
   list.add(new Option('Выберите лист',''));
   for(const t of state.tabs)list.add(new Option(t.title,String(t.id)));
   if(state.current!=null)list.value=String(state.current);
   body.append(list);
   action('Выбрать лист',()=>{if(!list.value){list.focus();return}chooseDesk(null);accounts('select',Number(list.value))},true,body);
   action('Сменить таблицу',()=>{chooseDesk(null);accounts('switch')},false,body);
   action('Отключить Google',()=>{
     if(!confirm('Удалить подключение с этого компьютера и отозвать разрешение приложения в Google? Журнал останется.'))return;
     chooseDesk(null);accounts('disconnect')
   },false,body)
 }else{
   p.textContent=state.message||(active?'Включена настройка администратора.':'Выберите файл через Google. Кадры останутся на компьютере.');
   if(active)action('Google Таблица',()=>chooseDesk(active),true,body);
   action('Подключить Google Таблицу',()=>accounts('connect'),false,body)
 }
}
function confirmSale(){
 const body=dialog('Подтверждение записи','');
 const line=document.createElement('p');line.className='receipt';
 line.textContent=saleTitle(sale)+' · '+sum(counts)+' НК';
 const p=document.createElement('p');
 p.textContent='Лист «'+desk.title+'». '+(needCheck?'Сверьте кадр и поправки. ':'')+'Записать сумму в таблицу?';
 body.append(line,p);
 action('Вернуться',()=>modal.close(),false,body);
 action('Подтвердить запись',()=>{modal.close();record()},true,body)
}
async function dispatch(entry){
 let status='pending';
 try{
   const {id,house,turn,date,total,event,counts}=entry;
   if(!desk && event.startsWith('sheet-'))await getAccount('status',null);
   const res=await fetch(operator?'/sale':'/ledger',{method:'POST',headers:{'Content-Type':'application/json',...(operator?operatorHeaders:{})},body:JSON.stringify({id,house,turn,date,total,event,counts})});
   if(res.ok)status=(await res.json()).status||status;
   else if(res.status===422)status=operator?'closed':'mismatch';
   else if(operator&&res.status===401)status='expired'
 }catch{}
 const rows=read('log',[]),saved=rows.find(r=>r.id===entry.id);
 if(saved){saved.status=status;write('log',rows)}
 return statusText[status]||statusText.pending
}
async function savedSale(entry){
 sending=true;$('#house').value='';render();notice('Чек сохранён. Отправка в таблицу…');
 const message=await dispatch(entry);
 sending=false;
 if(mode==='done')notice(saleTitle(entry)+'. '+message,message!==statusText.sent);
 render()
}
function statusRow(article,r){
 if(!r.id)return;
 const p=document.createElement('p');p.textContent=saleTitle(r)+' · '+(statusText[r.status]||statusText.pending);article.append(p);
 const ref=document.createElement('small');ref.textContent='Newcoins '+r.id;article.append(ref);
 if(['pending','offline','mismatch','expired'].includes(r.status))action('Повторить отправку',async e=>{
   e.target.disabled=true;p.textContent=saleTitle(r)+' · '+await dispatch(r);e.target.remove();updateDesk()
 },false,article)
}
