const nameBox=document.querySelector('#phoneName');
try{nameBox.value=localStorage.getItem('newcoins-phone-name')||''}catch{}
document.querySelector('#join').onsubmit=async e=>{
  e.preventDefault();
  const pin=document.querySelector('#pin'),button=document.querySelector('button');
  const name=nameBox.value.trim();
  if(!name){document.querySelector('#msg').textContent='Введите имя телефона.';nameBox.focus();return}
  button.disabled=true;
  try{
    const response=await fetch('/pair',{method:'POST',headers:{'Content-Type':'text/plain','X-Phone-Name':encodeURIComponent(name)},body:pin.value});
    if(response.ok){
      try{localStorage.setItem('newcoins-phone-name',name)}catch{}
      location.replace('/');return}
    document.querySelector('#msg').textContent=(await response.json()).error
  }catch{document.querySelector('#msg').textContent='Проверьте соединение с ноутбуком.'}
  finally{pin.value='';button.disabled=false}
};
