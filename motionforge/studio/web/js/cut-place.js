import { videoSeekTime } from "./media-time.js";
import {stripArt,releaseStrip} from "./strip.js";
import {binAsset} from "./bin-folders.js";
import {speedPoints,average,timedLayer} from "./cut-retime.js";

const $=id=>document.getElementById(id);
const sourceType="application/x-motion-source";
const layersPath="/compositions/main/layers/";
const round=t=>Number(t.toFixed(9));
const clamp=(t,min,max)=>Math.max(min,Math.min(max,t));
const add=(path,value)=>({op:"add",path,value});
function timecode(seconds,fps){
  const n=Math.round(seconds*fps),rate=Math.round(fps);
  return [Math.floor(n/rate/3600),Math.floor(n/rate/60)%60,Math.floor(n/rate)%60,n%rate]
    .map(x=>String(x).padStart(2,"0")).join(":");
}

// Source time is independent of the timeline. No project edits until confirmation.
function replaceClip({asset,source,layer,length,save}){
  const dialog=$("fx-place"),video=$("place-video"),play=$("place-play");
  const strip=$("place-strip"),art=$("place-art"),windowEl=$("place-window");
  const position=$("place-position"),zoom=$("place-zoom"),reuse=$("place-reuse");
  const confirm=dialog.querySelector('[value="replace"]'),note=$("place-note");
  const fps=asset.fps||25;
  const ramps=speedPoints(layer);
  let {start:min,end:max}=source;
  let start=min,span,rate,view,origin,drag,raf,failed=false;
  const status=$("place-loading"),still=$("place-still");
  let ready=false,posterTimer,stripTimer;
  // Keep a decoder free for the frame under the playhead.
  let thumbQueue=Promise.resolve();
  still.onload=()=>{if(!ready)still.hidden=false;};
  function clearStill(){
    thumbQueue=null;
    clearTimeout(posterTimer);
    clearTimeout(stripTimer);
    still.onload=null;
    still.hidden=true;
    still.removeAttribute("src");
  }
  function frameUrl(t,thumb=false){
    const url=new URL(asset.originalUrl,location.href);
    url.searchParams.delete("raw");
    url.searchParams.set("t",Math.min(t,Math.max(0,asset.duration-1/fps)).toFixed(6));
    if(thumb)url.searchParams.set("thumb","true");
    return url.href;
  }
  function poster(t){
    if(ready||!asset.originalUrl)return;
    clearTimeout(posterTimer);
    posterTimer=setTimeout(()=>{still.src=frameUrl(t);},65);
  }
  function paintTile(el){
    if(el.childElementCount)return;
    if(ready){
      stripArt(el,asset,{type:"video",mediaStart:el.from},el.span);
    }else if(asset.originalUrl){
      const count=Math.max(1,Math.round(5*el.span/el.size));
      for(let i=0;i<count;i++){
        const img=new Image();
        img.alt="";
        img.fetchPriority="low";
        el.append(img);
        thumbQueue=thumbQueue.then(()=>{
          if(!thumbQueue||!img.isConnected)return;
          img.src=frameUrl(el.from+el.span*(i+.5)/count,true);
          return img.decode().catch(()=>{});
        });
      }
    }
  }
  const end=()=>Math.min(max,start+span);
  const offset=x=>clamp((x-origin)/view,0,1)*100+"%";
  const snap=t=>min+clamp(Math.round((t-min)*fps),0,Number(position.max))/fps;
  function clock(t){
    $("place-head").style.left=offset(t);
    $("place-clock").textContent=timecode(t,fps);
  }
  function tick(){
    if(!dialog.open||video.paused)return;
    if(video.currentTime>=end()){
      video.pause();
      video.currentTime = videoSeekTime(Math.max(start,end()-1/fps),fps);
    }
    clock(video.currentTime);
    if(!video.paused)raf=requestAnimationFrame(tick);
  }
  function toggle(){
    flushSeek();
    if(!video.paused){video.pause();return;}
    if(video.currentTime<start||video.currentTime>=end()-1/fps-.0001)video.currentTime = videoSeekTime(start,fps);
    video.play().catch(err=>{
      if(dialog.open&&err.name!=="AbortError")note.textContent="无法播放预览，请检查素材。";
    });
  }
  // Scroll existing tiles under the grip. Re-decode only unseen sections of the strip.
  const tiles=new Map();
  function draw(){
    const tile=view/3,first=Math.floor((origin-min)/tile);
    const last=Math.ceil((origin+view-min)/tile)-1;
    for(const [i,el] of tiles){
      if(i<first-1||i>last+1||el.size!==tile||el.from!==min+i*tile){
        releaseStrip(el);
        el.remove();
        tiles.delete(i);
      }
    }
    for(let i=first;i<=last;i++){
      const from=min+i*tile,width=Math.min(tile,max-from);
      if(width<1e-7||tiles.has(i))continue;
      const el=document.createElement("div");
      el.size=tile;
      el.from=from;
      el.style.width=width/view*100+"%";
      art.append(el);
      el.span=width;
      if(ready)paintTile(el);
      tiles.set(i,el);
    }
    for(const el of tiles.values())el.style.left=(el.from-origin)/view*100+"%";
    if(!ready&&asset.originalUrl){
      clearTimeout(stripTimer);
      stripTimer=setTimeout(()=>tiles.forEach(paintTile),180);
    }
  }
  function refresh(center=false){
    const width=Math.min(span,max-min);
    if(center){
      const minimum=Math.min(max-min,width*1.25);
      const maximum=Math.min(max-min,width*9);
      view=minimum*Math.pow(maximum/minimum,1-Number(zoom.value));
      origin=clamp(start+(width-view)/2,min,max-view);
    }else{
      origin=clamp(origin,end()-view,start);
    }
    draw();
    windowEl.style.left=offset(start);
    windowEl.style.width=width/view*100+"%";
    position.value=Math.round((start-min)*fps);
    $("place-span").textContent="片段 "+length.toFixed(2)+" s"+(rate===1?"":" · "+rate+"×");
    const label="入点 "+timecode(start,fps)+"  –  出点 "+timecode(end(),fps);
    windowEl.title=label;
    position.setAttribute("aria-valuetext",label);
    clock(video.currentTime);
  }
  let seekFrame=0,requested;
  function seek(t){
    video.pause();
    requested=t;
    poster(t);
    clock(t);
    if(!seekFrame)seekFrame=requestAnimationFrame(flushSeek);
  }
  function flushSeek(){
    cancelAnimationFrame(seekFrame);
    seekFrame=0;
    if(requested!==undefined){
      video.currentTime = videoSeekTime(requested,fps);
      requested=undefined;
    }
  }
  function move(t,center=false){
    start=snap(t);
    refresh(center);
    seek(start);
  }
  function configure(){
    const unsupported=reuse.checked&&!ramps;
    rate=reuse.checked&&ramps?average(ramps):1;
    span=round(length*rate);
    position.max=Math.max(0,Math.floor((max-min-span)*fps+1e-6));
    position.disabled=Number(position.max)===0;
    $("place-reset").hidden=min===0&&Math.abs(max-asset.duration)<1e-6;
    const issue=failed?"素材预览加载失败":unsupported?"倒放、循环或时间重映射无法直接复用，请取消勾选或在 Motion 中替换。":
      span>max-min+1e-7?"选段不足，需 "+span.toFixed(2)+" 秒素材才能保持原时长。":"";
    note.textContent=issue;
    confirm.disabled=!!issue;
    video.playbackRate=clamp(rate,.25,4);
    const maximum=Math.min(max-min,span*9);
    zoom.value=maximum>span*2.85?Math.log(maximum/(span*2.85))/Math.log(maximum/(1.25*span)):0;
    zoom.disabled=span*1.25>=max-min;
    $("place-less").disabled=$("place-more").disabled=zoom.disabled;
    move(start,true);
  }
  $("place-name").textContent=source.name;
  reuse.checked=true;
  reuse.onchange=configure;
  $("place-reset").onclick=()=>{min=0;max=asset.duration;configure();};
  position.oninput=()=>move(min+Number(position.value)/fps,true);
  zoom.oninput=()=>refresh(true);
  for(const [id,step] of [["place-less",-.1],["place-more",.1]])
    $(id).onclick=()=>{zoom.value=Number(zoom.value)+step;refresh(true);};
  let scrollFrame=0;
  function scrollEdge(now){
    const d=drag;
    if(!d)return;
    const elapsed=clamp(now-d.last,0,40)/1000;
    d.last=now;
    d.pan=clamp(d.pan+d.speed*elapsed,min-d.target,max-span-d.target);
    move(d.target+d.pan);
    if(d.speed>0?end()+1/fps<=max+1e-7:start>min)
      scrollFrame=requestAnimationFrame(scrollEdge);
  }
  strip.onpointerdown=e=>{
    if(e.button!==0||drag)return;
    e.preventDefault();
    video.pause();
    flushSeek();
    strip.setPointerCapture(e.pointerId);
    const rect=strip.getBoundingClientRect(),scale=view/rect.width;
    const point=origin+(e.clientX-rect.left)*scale;
    const inside=e.target===windowEl||e.target===$("place-head");
    const scrub=e.target===$("place-head")||e.shiftKey;
    drag={id:e.pointerId,scrub,x:e.clientX,scale,rect,inside,point,pan:0,
      base:inside?start:snap(point-span/2)};
    if(!inside&&!scrub)move(drag.base);
  };
  function scrubAt(t){
    seek(clamp(min+Math.round((t-min)*fps)/fps,start,Math.max(start,end()-1/fps)));
  }
  const listeners=new AbortController();
  const listen=(type,fn)=>document.addEventListener(type,fn,{capture:true,signal:listeners.signal});
  listen("pointermove",e=>{
    const d=drag;
    if(!d||d.id!==e.pointerId)return;
    if(!e.buttons)return release(e);
    if(!d.moved&&Math.abs(e.clientX-d.x)<2)return;
    d.moved=true;
    const delta=(e.clientX-d.x)*d.scale;
    if(d.scrub)return scrubAt(d.point+delta);
    cancelAnimationFrame(scrollFrame);
    d.target=clamp(d.base+delta,min-d.pan,max-span-d.pan);
    move(d.target+d.pan);
    const distance=e.clientX-d.rect.left;
    const edge=distance<16?distance-16:Math.max(0,distance-d.rect.width+16);
    if(edge&&span<max-min){
      d.speed=clamp(edge/90,-1,1)*view;
      d.last=performance.now();
      scrollFrame=requestAnimationFrame(scrollEdge);
    }
  });
  function release(e){
    if(!drag||drag.id!==e.pointerId)return;
    cancelAnimationFrame(scrollFrame);
    if(e.type==="pointerup"&&!drag.moved&&(drag.inside||drag.scrub))scrubAt(drag.point);
    drag=null;
    flushSeek();
  }
  listen("pointerup",release);
  listen("pointercancel",release);
  window.addEventListener("blur",()=>{drag=null;cancelAnimationFrame(scrollFrame);flushSeek();},{signal:listeners.signal});
  play.onclick=video.onclick=toggle;
  play.textContent="▶";play.dataset.icon="play";
  video.onplaying=()=>{
    play.textContent="Ⅱ";play.dataset.icon="pause";
    cancelAnimationFrame(raf);
    tick();
  };
  video.onpause=video.onended=()=>{play.textContent="▶";play.dataset.icon="play";};
  status.textContent=asset.originalUrl?"正在准备播放代理，可拖动选段预览原片":"正在加载预览…";
  video.onloadeddata=()=>{
    ready=true;
    clearStill();
    status.textContent="";
    for(const el of tiles.values()){
      if(el.childElementCount&&[...el.children].every(img=>img.naturalWidth))continue;
      el.replaceChildren();
      paintTile(el);
    }
  };
  video.onerror=()=>{status.textContent="";failed=true;confirm.disabled=true;note.textContent="素材预览加载失败，请检查视频代理。";};
  dialog.onkeydown=e=>{
    if(e.code==="Space")toggle();
    else if(["ArrowLeft","ArrowRight"].includes(e.code)&&e.target!==zoom)
      move(start+(e.code==="ArrowRight"?1:-1)/fps);
    else return;
    e.preventDefault();
  };
  confirm.onclick=()=>{if(!confirm.disabled)dialog.close("replace");};
  dialog.querySelector('[value="cancel"]').onclick=()=>dialog.close("cancel");
  dialog.returnValue="cancel";
  dialog.onclose=()=>{
    listeners.abort();
    cancelAnimationFrame(raf);
    cancelAnimationFrame(scrollFrame);
    cancelAnimationFrame(seekFrame);
    clearStill();
    drag=null;
    releaseStrip(art);
    art.replaceChildren();
    video.onloadeddata=video.onerror=video.onplaying=video.onpause=video.onended=null;
    video.pause();
    video.removeAttribute("src");
    video.load();
    if(dialog.returnValue!=="replace"||confirm.disabled)return;
    const next=reuse.checked&&layer.timeRemap?
      timedLayer({...layer,assetId:asset.id},layer.in??0,layer.out,start,ramps):
      {...layer,assetId:asset.id,mediaStart:round(start)};
    if(!reuse.checked){
      for(const field of ["baseMatrix","transform","grade","finishMix","masks","effects","blend",
          "timeRemap","loop","playbackRate","reverseTrim","fit"])delete next[field];
      next.fit="cover";
    }
    save(next);
  };
  video.src=asset.proxyUrl||asset.url;
  dialog.showModal();
  configure();
  toggle();
}

export function sourcePlacement({timeline,project,pause,commit,jump,message}){
  const append=$("place-append"),host=timeline.closest(".sequence");
  const sourceDrag=e=>e.dataTransfer.types.includes(sourceType);
  const hit=e=>e.target.closest(".picture .cut-block[data-entry],#place-append");
  $("cut-library").addEventListener("dragstart",e=>{if(sourceDrag(e))append.hidden=false;});
  function clear(){
    append.hidden=true;
    host.querySelectorAll(".drop").forEach(el=>el.classList.remove("drop"));
  }
  document.addEventListener("dragend",clear);
  host.addEventListener("dragover",e=>{
    if(!sourceDrag(e)||!hit(e))return;
    e.preventDefault();
    e.dataTransfer.dropEffect="copy";
    hit(e).classList.add("drop");
  });
  host.addEventListener("dragleave",e=>hit(e)?.classList.remove("drop"));
  host.addEventListener("drop",e=>{
    const target=hit(e);
    if(!target||!sourceDrag(e))return;
    e.preventDefault();
    clear();
    pause();
    const p=project(),{revision,spec}=p,{duration,fps}=spec.meta;
    let source;
    try{source=JSON.parse(e.dataTransfer.getData(sourceType));}catch{return;}
    const local=binAsset(source?.key);
    const id=Object.keys(spec.assets||{}).find(k=>spec.assets[k].type==="video" &&
      (spec.assets[k].sourceKey===source?.key || local && spec.assets[k].src===local.src)) ?? local?.id;
    if(!source?.key||!id)return message("请先在本版本登记原片与代理");
    const asset={...(p.assets[id]||local),id,originalUrl:local?.url};
    const {start,end}=source;
    if(!(Number.isFinite(start)&&Number.isFinite(end)&&0<=start&&start<end&&end<=asset.duration+1e-7))return;
    const index=spec.compositions.main.layers.findIndex(l=>l.id===target.dataset.id&&l.type==="video");
    function save(ops,t){
      if(revision!==project().revision)return message("工程已更新，请重新选择素材");
      if(local && !spec.assets?.[id]){
        const {type,src,fps,duration}=local;
        const entry={type,src,fps,duration};
        ops.unshift(spec.assets ? add("/assets/"+id,entry) : add("/assets",{[id]:entry}));
      }
      commit(ops,revision).then(()=>jump(t));
    }
    if(index>=0){
      const layer=spec.compositions.main.layers[index],at=layer.in??0;
      replaceClip({asset,source,layer,length:round((layer.out??duration)-at),
        save:next=>save([{op:"replace",path:layersPath+index,value:next}],at)});
      return;
    }
    const dialog=$("append-place"),span=Math.floor((end-start)*fps+1e-7)/fps;
    dialog.querySelector("p").textContent=source.name+" · 追加 "+span.toFixed(2)+" 秒画面，其他轨道保持原位。";
    dialog.querySelector('[value="append"]').disabled=span<=0;
    dialog.returnValue="cancel";
    dialog.onclose=()=>{
      if(dialog.returnValue!=="append"||span<=0)return;
      const out=round(duration+span);
      save([add("/meta/duration",out),add("/compositions/main/duration",out),
        add(layersPath+"-",{id:crypto.randomUUID(),type:"video",group:"新增镜头",assetId:id,name:source.name,
          width:spec.compositions.main.width,height:spec.compositions.main.height,
          mediaStart:start,in:duration,out,fit:"cover"})],duration);
    };
    dialog.showModal();
  });
}
