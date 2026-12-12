// Independent SVG overlay. Its viewBox tracks the unscaled image, including object-fit margins.
// Map a point of the rectified sheet back to the photo. Linear interpolation
// along each edge would shift the border when the phone is tilted.
function perspectiveTerms([[x0,y0],[x1,y1],[x2,y2],[x3,y3]]){
  const a=x1-x2,b=x3-x2,c=x0-x1+x2-x3;
  const d=y1-y2,e=y3-y2,f=y0-y1+y2-y3;
  const det=a*e-b*d, g=(c*e-b*f)/det,h=(a*f-c*d)/det;
  return [g,h]
}
function unprojectSheet(marks,x,y){
  const [[x0,y0],[x1,y1],,[x3,y3]]=marks;
  const [g,h]=perspectiveTerms(marks);
  const a=x1-x0+g*(x1-x),b=x3-x0+h*(x3-x);
  const c=y1-y0+g*(y1-y),d=y3-y0+h*(y3-y);
  const det=a*d-b*c;
  return [((x-x0)*d-(y-y0)*b)/det,((y-y0)*a-(x-x0)*c)/det]
}
function projectSheet(marks,u,v){
  const [[x0,y0],[x1,y1],,[x3,y3]]=marks;
  const [g,h]=perspectiveTerms(marks);
  const denom=1+g*u+h*v;
  return [(x0+(x1-x0+g*x1)*u+(x3-x0+h*x3)*v)/denom,
          (y0+(y1-y0+g*y1)*u+(y3-y0+h*y3)*v)/denom];
}
function showField(svg,w,h,marks,zone,warning=false){
  if(!w||!h){svg.style.display='none';return}
  svg.style.display='block';
  svg.setAttribute('viewBox','0 0 '+w+' '+h);
  const [width,height]=marks?[1300,850]:[w,h];
  const [l,t,r,b]=(zone||[0,0,0,0]).map((p,i)=>{
    const n=p*(i%2?height:width)/100;
    // Match Python round() at exact half pixels.
    return n%1===.5&&Math.floor(n)%2===0?Math.floor(n):Math.round(n)
  });
  const rect=[[l,t],[width-r,t],[width-r,height-b],[l,height-b]];
  const path=marks?rect.map(([x,y])=>projectSheet(marks,x/width,y/height)):rect;
  const edge='M'+path.map(x=>x.join(' ')).join('L')+'Z';
  svg.firstElementChild.setAttribute('d','M0 0H'+w+'V'+h+'H0Z '+edge);
  svg.lastElementChild.setAttribute('d',edge);
  svg.lastElementChild.setAttribute('stroke',warning?'#ff8c50':'#8edfff');
}
function edgeCoin(c){
  return c.shape==='Край кадра'||c.shape==='У границы поля'
}
