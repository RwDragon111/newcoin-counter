// Independent SVG overlay. Its viewBox tracks the unscaled image, including object-fit margins.
function showField(svg,w,h,marks,zone,warning=false){
  if(!w||!h){svg.style.display='none';return}
  svg.style.display='block';
  svg.setAttribute('viewBox','0 0 '+w+' '+h);
  const [l,t,r,b]=(zone||[0,0,0,0]).map((p,i)=>{
    const n=p*(i%2?h:w)/100;
    // Match Python round() at exact half pixels.
    return n%1===.5&&Math.floor(n)%2===0?Math.floor(n):Math.round(n)
  });
  const path=marks||[[l,t],[w-r,t],[w-r,h-b],[l,h-b]];
  const edge='M'+path.map(x=>x.join(' ')).join('L')+'Z';
  svg.firstElementChild.setAttribute('d','M0 0H'+w+'V'+h+'H0Z '+edge);
  svg.lastElementChild.setAttribute('d',edge);
  svg.lastElementChild.setAttribute('stroke',warning?'#ff8c50':'#8edfff');
}
function edgeCoin(c){
  return c.shape==='Край кадра'||c.shape==='У границы поля'
}
