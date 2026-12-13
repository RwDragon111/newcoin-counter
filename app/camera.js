'use strict';
// Both the isolated HTTPS bench and checkout request the same camera modes.
function mobileVideo(preset,device){
  const settings={};
  if(device&&device!=='front')settings.deviceId={exact:device};
  else settings.facingMode={ideal:device==='front'?'user':'environment'};
  if(preset==='native')return settings;
  settings.frameRate={ideal:30};
  if(preset==='wide'){
    settings.width={ideal:1600};
    settings.height={ideal:1200}
  }else if(preset!=='auto'){
    settings.width={ideal:preset==='720'?1280:1920};
    settings.height={ideal:preset==='720'?720:1080}
  }
  return settings
}
async function listCameras(select,choice){
  select.replaceChildren(new Option('Задняя · авто',''),new Option('Фронтальная · авто','front'));
  select.value=choice==='front'?choice:'';
  try{
    const cams=(await navigator.mediaDevices.enumerateDevices()).filter(d=>d.kind==='videoinput'&&d.deviceId);
    cams.forEach((d,i)=>select.add(new Option((i+1)+' · '+(d.label||'Камера'),d.deviceId)));
    if(cams.some(c=>c.deviceId===choice))select.value=choice;
    else if(choice&&choice!=='front'&&!cams.length){
      select.add(new Option('Выбранная камера',choice));
      select.value=choice
    }
  }catch{}
}
function cameraAlias(select){
  if(!select.value)return 'environment';
  if(select.value==='front')return 'user';
  return 'choice-'+(select.selectedIndex-1)
}
// A cancelled request can still resolve after the permission dialog closes.
function openVideo(constraints,signal){
  return new Promise((resolve,reject)=>{
    const abort=()=>reject(Error('Съёмка отменена.'));
    if(signal.aborted)return abort();
    signal.addEventListener('abort',abort,{once:true});
    navigator.mediaDevices.getUserMedia({video:constraints,audio:false}).then(s=>{
      if(signal.aborted){s.getTracks().forEach(t=>t.stop());return}
      resolve(s)
    },reject).finally(()=>signal.removeEventListener('abort',abort))
  })
}
function freshVideoFrame(video,track,signal){
  return new Promise((resolve,reject)=>{
    const rvfc=typeof video.requestVideoFrameCallback==='function';
    let id,count=0,last=-1,start=performance.now(),stable=0,prior;
    function finish(err){
      clearTimeout(timeout);
      if(rvfc)video.cancelVideoFrameCallback(id);else cancelAnimationFrame(id);
      signal.removeEventListener('abort',abort);
      track.removeEventListener('ended',abort);
      err?reject(err):resolve()
    }
    const abort=()=>finish(Error('Съёмка прервана. Повторите снимок.'));
    const timeout=setTimeout(()=>finish(Error('Камера не дала свежий кадр. Повторите или смените источник.')),4500);
    const request=()=>{id=rvfc?video.requestVideoFrameCallback(tick):requestAnimationFrame(tick)};
    function tick(now,meta){
      if(signal.aborted||document.hidden||track.readyState!=='live')return abort();
      if(track.muted){
        count=stable=0;start=now
      }else if(video.readyState>=2&&video.videoWidth){
        const stamp=meta?.presentedFrames??video.currentTime;
        if(stamp!==last){
          count++;last=stamp;
          const s=track.getSettings();
          const focus=[s.focusDistance,s.exposureTime].filter(Number.isFinite);
          stable=focus.length&&prior&&focus.every((v,i)=>Math.abs(v-prior[i])<=.04*Math.max(.001,Math.abs(v)))?stable+1:0;
          prior=focus;
          if(count>=3&&now-start>=(stable>=2?130:350))return finish()
        }
      }
      request()
    }
    if(signal.aborted)return abort();
    signal.addEventListener('abort',abort,{once:true});
    track.addEventListener('ended',abort,{once:true});
    request()
  })
}
function centerFrame(video,crop){
  const w=video.videoWidth,h=video.videoHeight;
  if(!w||!h)return [0,0,0,0,0,0];
  const k=crop?Math.min(1,1920/Math.max(w,h)):1;
  return [0,0,w,h,Math.round(w*k),Math.round(h*k)]
}
// No stream, frame copies, storage or network of its own. Samples are opt-in,
// bounded to ten minutes and only include numeric/categorical camera settings.
function cameraMeter(video,mode,preset,output,streams){
  let source='unknown',opened=0,muted=0,unmuted=0,bound;
  let callback,timer,observer,previous,presented,missed=0,long=0,blocked=0;
  const samples=[],intervals=[],start=performance.now();
  const rvfc=typeof video.requestVideoFrameCallback==='function';
  const mute=()=>muted++,unmute=()=>unmuted++;
  const clearFrames=()=>{previous=presented=undefined};
  function bind(track,choice,at=performance.now()){
    bound?.removeEventListener('mute',mute);bound?.removeEventListener('unmute',unmute);
    bound=track;
    if(!track)return;
    source=choice;opened=at;muted=unmuted=missed=0;
    intervals.length=0;clearFrames();last=performance.now();lastFrames=video.getVideoPlaybackQuality?.().totalVideoFrames??0;
    track.addEventListener('mute',mute);track.addEventListener('unmute',unmute)
  }
  video.addEventListener('pause',clearFrames);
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
      choice:source,sinceOpenMs:opened?Math.round(t-opened):null,presented:presented??null,
      muted:track?.muted??null,muteCount:muted,unmuteCount:unmuted,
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
  return {samples,bind,snapshot(frameMs,resultMs){
    const s=bound?.getSettings()||{};
    const sample={mode,preset,choice:source,frameMs,resultMs,source:[video.videoWidth,video.videoHeight],
      crop:centerFrame(video,true).slice(4),presented:presented??null,muteCount:muted,unmuteCount:unmuted};
    for(const key of ['width','height','frameRate','facingMode','zoom','focusMode','focusDistance','exposureMode','exposureTime'])
      if(s[key]!=null)sample[key]=s[key];
    samples.push(sample);if(samples.length>600)samples.shift();return sample
  },stop(){
    bind(null);
    video.removeEventListener('pause',clearFrames);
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
  const choice=document.querySelector('#choice');
  listCameras(choice,'');
  let meter,attempt=0,controller,timer;
  function stopBench(){
    attempt++;clearTimeout(timer);controller?.abort();choice.disabled=false;
    video.srcObject?.getTracks().forEach(track=>track.stop());video.srcObject=null;
    meter?.stop();button.textContent='Запустить';button.disabled=false;preset.disabled=false
  }
  button.onclick=async()=>{
    if(video.srcObject)return stopBench();
    const token=++attempt;
    const start=performance.now();
    controller=new AbortController();
    button.disabled=preset.disabled=choice.disabled=true;
    timer=setTimeout(()=>{stopBench();output.textContent='Нет ответа. Смените камеру.'},16000);
    try{
      const s=await openVideo(mobileVideo(preset.value,choice.value),controller.signal);
      if(token!==attempt||document.hidden){s.getTracks().forEach(t=>t.stop());if(token===attempt)stopBench();return}
      video.srcObject=s;await video.play();
      if(token!==attempt||document.hidden){s.getTracks().forEach(t=>t.stop());if(token===attempt)stopBench();return}
      meter?.stop();
      meter=cameraMeter(video,'minimal',preset.value,output,()=>Number(!!video.srcObject?.active));
      clearTimeout(timer);
      meter.bind(s.getVideoTracks()[0],cameraAlias(choice),start);
      listCameras(choice,choice.value);
      button.textContent='Остановить';button.disabled=false;
      document.querySelector('#export').disabled=false
    }catch{if(token===attempt){stopBench();output.textContent='Не удалось открыть камеру. Проверьте разрешение.'}}
  };
  document.querySelector('#export').onclick=()=>meter?.download();
  window.addEventListener('pagehide',stopBench);
  document.addEventListener('visibilitychange',()=>{if(document.hidden)stopBench()})
}
