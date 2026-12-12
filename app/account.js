let sale=null;
const statusText={
 pending:'В очереди. Повторите из журнала, когда будет связь.',
 sent:'Запись подтверждена таблицей.',
 conflict:'Уже есть запись для этой инкассации. Проверьте таблицу. Строка не изменена.',
 duplicate:'Этот дом и инкассация уже в журнале. Повторная отправка остановлена.',
 offline:'Нет подключения. Чек сохранён, повторите из журнала.'
};
function saleTitle(item){
 return 'Дом '+item.house+' · '+item.turn+'-я инкассация'
}
function selectSale(next){
 sale=next;
 $('#account').textContent=(next?saleTitle(next):'Просто посчитать')+' ▾';
 $('#privacy').textContent=next?'В таблицу отправляются только данные подтверждённого чека':'На этом компьютере · Без отправки в сеть';
 modal.close()
}
let googleTimer;
async function accounts(op='status',tab=null){
 if(typeof op!=='string')op='status';
 clearTimeout(googleTimer);
 const body=dialog('Режим кассы','');
 action('Просто посчитать',()=>selectSale(null),!sale,body);
 const h=document.createElement('h3');h.textContent='Учёт в Google Таблице';body.append(h);
 const p=document.createElement('p');p.id='googleInfo';body.append(p);
 if(source==='demo'){p.textContent='В учебном режиме отправка отключена.';return}
 p.textContent='Проверка подключения…';
 let state,info;
 try{
   const reply=await fetch('/google',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({op,tab})});
   state=await reply.json();
   info=await (await fetch('/ledger')).json()
 }catch{p.textContent='Касса недоступна. Проверьте окно запуска.';return}
 if(!modal.open||!p.isConnected)return;
 if(state.waiting){
   p.textContent='Войдите в Google и выберите одну таблицу в системном браузере.';
   action('Отменить вход',()=>accounts('cancel'),false,body);
   googleTimer=setTimeout(()=>{if(modal.open&&p.isConnected)accounts()},1200);
   return
 }
 if(state.linked){
   p.textContent=state.message||('Файл · '+state.file);
   const list=document.createElement('select');list.setAttribute('aria-label','Лист таблицы');
   list.add(new Option('Выберите лист',''));
   for(const t of state.tabs)list.add(new Option(t.title,String(t.id)));
   if(state.current!=null)list.value=String(state.current);
   body.append(list);
   action('Выбрать лист',()=>{if(!list.value){list.focus();return}selectSale(null);accounts('select',Number(list.value))},false,body);
   action('Отключить Google',()=>{
     if(!confirm('Удалить подключение с этого компьютера и отозвать разрешение приложения в Google? Журнал останется.'))return;
     selectSale(null);accounts('disconnect')
   },false,body);
   if(!state.bound)return
 }else{
   p.textContent=state.message||(info.enabled?'Включена настройка администратора.':'Выберите файл через Google. Кадры останутся на компьютере.');
   action('Подключить Google Таблицу',()=>accounts('connect'),false,body)
 }
 if(!info.enabled)return;
 const select=document.createElement('select');select.setAttribute('aria-label','Торговый дом');
 select.add(new Option('Выберите номер дома',''));
 for(const n of info.houses)select.add(new Option('Дом '+n,n));
 body.append(select);
 for(const turn of [1,2])action(turn+'-я инкассация',()=>{
   if(!select.value){select.focus();return}
   const next={event:info.event,house:select.value,turn};
   if(read('log',[]).some(r=>r.event===next.event&&r.house===next.house&&r.turn===turn)){
     const p=document.createElement('p');p.textContent='Такой чек уже есть. Посмотрите его статус в журнале.';body.append(p);return
   }
   selectSale(next)
 },false,body)
}
function confirmSale(){
 const body=dialog('Подтверждение записи','');
 const p=document.createElement('p');
 p.textContent=saleTitle(sale)+' · '+sum(counts)+' НК. '+(needCheck?'Есть замечания. Сверьте кадр и исправления. ':'')+'Сохранить чек и отправить данные в таблицу?';
 body.append(p);
 action('Вернуться',()=>modal.close(),false,body);
 action('Подтвердить запись',()=>{modal.close();record()},true,body)
}
async function dispatch(entry){
 let status='pending';
 try{
   const {id,house,turn,date,total,event,counts}=entry;
   const res=await fetch('/ledger',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id,house,turn,date,total,event,counts})});
   if(res.ok)status=(await res.json()).status||status
 }catch{}
 const rows=read('log',[]),saved=rows.find(r=>r.id===entry.id);
 if(saved){saved.status=status;write('log',rows)}
 return statusText[status]||statusText.pending
}
async function savedSale(entry){
 selectSale(null);notice('Чек сохранён. Отправка в таблицу…');
 const message=await dispatch(entry);
 if(mode==='done')notice(message,true)
}
function statusRow(article,r){
 if(!r.id)return;
 const p=document.createElement('p');p.textContent=saleTitle(r)+' · '+(statusText[r.status]||statusText.pending);article.append(p);
 if(['pending','offline'].includes(r.status))action('Повторить отправку',async e=>{
   e.target.disabled=true;p.textContent=await dispatch(r);e.target.remove()
 },false,article)
}