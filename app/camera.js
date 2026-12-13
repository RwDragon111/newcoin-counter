'use strict';
// Both the isolated HTTPS bench and checkout request the same camera modes.
function mobileVideo(preset,device){
  const settings={frameRate:{ideal:30}};
  if(device)settings.deviceId={exact:device};
  else settings.facingMode={ideal:'environment'};
  if(preset!=='auto'){
    settings.width={ideal:preset==='720'?1280:1920};
    settings.height={ideal:preset==='720'?720:1080}
  }
  return settings
}
function centerFrame(video,crop){
  const w=video.videoWidth,h=video.videoHeight;
  if(!crop||!w||!h)return [0,0,w,h,w,h];
  const sw=Math.min(w,h*16/9),sh=Math.min(h,w*9/16);
  return [(w-sw)/2,(h-sh)/2,sw,sh,Math.round(sw),Math.round(sh)]
}
// No stream, frame copies, storage or network of its own. Samples are opt-in,
// bounded to ten minutes and only include numeric/categorical camera settings.
function cameraMeter(video,mode,preset,output,streams){
  let callback,timer,observer,previous,presented,missed=0,long=0,blocked=0;
  const samples=[],intervals=[],start=performance.now();
  const rvfc=typeof video.requestVideoFrameCallback==='function';
  const frame=(now,meta)=>{
    if(previous!==undefined){
      intervals.push(now-previous);
      missed+=Math.max(0,meta.presentedFrames-presented-1)
    }
    previous=now;presented=meta.presentedFrames;
    callback=video.requestVideoFrameCallback(frame)
  };
  if(rvfc)callback=video.requestVideoFrameCallback(frame);
  if(window.PerformanceObserver?.supportedEntryTypes?.includes('longtask')){
    observer=new PerformanceObserver(list=>{
      for(const entry of list.getEntries()){long++;blocked+=entry.duration}
    });
    observer.observe({type:'longtask'})
  }
  let last=start,lastFrames=video.getVideoPlaybackQuality?.().totalVideoFrames;
  timer=setInterval(()=>{
    const t=performance.now(),q=video.getVideoPlaybackQuality?.();
    const track=video.srcObject?.getVideoTracks()[0],s=track?.getSettings()||{};
    const ordered=intervals.splice(0).sort((a,b)=>a-b);
    const count=rvfc?ordered.length:q&&lastFrames!=null?Math.max(0,q.totalVideoFrames-lastFrames):null;
    const fps=count==null?null:Math.round(10000*count/(t-last))/10;
    const sample={seconds:Math.round((t-start)/1000),mode,preset,fps,rvfc,
      source:[video.videoWidth,video.videoHeight],crop:centerFrame(video,true).slice(4),
      medianMs:Math.round(ordered[Math.floor(ordered.length*.5)])||null,
      p95Ms:Math.round(ordered[Math.floor(ordered.length*.95)])||null,
      callbackGaps:rvfc?missed:null,droppedTotal:q?.droppedVideoFrames??null,
      longTasks:observer?long:null,blockedMs:observer?Math.round(blocked):null,
      activeStreams:streams(),paused:video.paused,hidden:document.hidden,
      heapMB:performance.memory?Math.round(performance.memory.usedJSHeapSize/1048576):null};
    for(const key of ['width','height','frameRate','facingMode','zoom','focusMode','focusDistance',
      'exposureMode','exposureTime','whiteBalanceMode','colorTemperature','iso','resizeMode']){
      if(['number','string'].includes(typeof s[key]))sample[key]=s[key]
    }
    samples.push(sample);if(samples.length>600)samples.shift();
    lastFrames=q?.totalVideoFrames;last=t;long=blocked=missed=0;
    output.textContent=sample.source.join(' × ')+' → '+sample.crop.join(' × ')+' · '+(fps??'—')+
      ' кадр/с · p95 '+(sample.p95Ms??'—')+' мс · '+samples.length+' замеров'
  },1000);
  return {samples,stop(){
    clearInterval(timer);observer?.disconnect();
    if(rvfc)video.cancelVideoFrameCallback(callback)
  },download(){
    const a=document.createElement('a');
    a.download='newcoins-camera.json';
    a.href=URL.createObjectURL(new Blob([JSON.stringify(samples)],{type:'application/json'}));
    a.click();setTimeout(()=>URL.revokeObjectURL(a.href),2000)
  }}
}
if(document.querySelector('#bench')){
  const video=document.querySelector('video'),preset=document.querySelector('select');
  const output=document.querySelector('output'),button=document.querySelector('#run');
  let meter,attempt=0;
  function stopBench(){
    attempt++;
    video.srcObject?.getTracks().forEach(track=>track.stop());video.srcObject=null;
    meter?.stop();button.textContent='Запустить';button.disabled=false;preset.disabled=false
  }
  button.onclick=async()=>{
    if(video.srcObject)return stopBench();
    const token=++attempt;
    button.disabled=preset.disabled=true;
    try{
      const s=await navigator.mediaDevices.getUserMedia({audio:false,video:mobileVideo(preset.value,JSON.parse(localStorage.getItem('newcoins-operator:device')||'null'))});
      if(token!==attempt||document.hidden){s.getTracks().forEach(t=>t.stop());return}
      video.srcObject=s;await video.play();
      if(token!==attempt)return;
      meter=cameraMeter(video,'minimal',preset.value,output,()=>Number(!!video.srcObject?.active));
      button.textContent='Остановить';button.disabled=false;
      document.querySelector('#export').disabled=false
    }catch{if(token===attempt){stopBench();output.textContent='Не удалось открыть камеру. Проверьте разрешение.'}}
  };
  document.querySelector('#export').onclick=()=>meter?.download();
  window.addEventListener('pagehide',stopBench);
  document.addEventListener('visibilitychange',()=>{if(document.hidden)stopBench()})
}
