document.querySelector('#join').onsubmit=async e=>{
  e.preventDefault();
  const pin=document.querySelector('#pin'),button=document.querySelector('button');
  button.disabled=true;
  try{
    const response=await fetch('/pair',{method:'POST',headers:{'Content-Type':'text/plain'},body:pin.value});
    if(response.ok){location.replace('/');return}
    document.querySelector('#msg').textContent=(await response.json()).error
  }catch{document.querySelector('#msg').textContent='Проверьте соединение с ноутбуком.'}
  finally{pin.value='';button.disabled=false}
};
