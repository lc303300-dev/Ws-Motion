import { videoSeekTime } from "./media-time.js";
// Keep the canvas and its original media nodes. Only change the camera at hard cuts.
export function reel(items,index,{focus,finish,show}){
  const controller=new AbortController();
  const {signal}=controller;
  let active=null,tick=0,paused=false,position=0,last=0;
  const slots=new Map();
  function prepare(i){
    const item=items[i];
    if(!item)return;
    if(slots.has(i))return slots.get(i);
    const {node,start,video}=item;
    let positioned=false;
    const ready=new Promise(resolve=>{
      const events=video?["loadedmetadata","loadeddata","canplay","seeked"]:["load"];
      const timer=setTimeout(fail,14000);
      function done(ok){
        clearTimeout(timer);
        events.forEach(type=>node.removeEventListener(type,check));
        node.removeEventListener("error",fail);
        signal.removeEventListener("abort",fail);
        resolve(ok);
      }
      function fail(){done(false);}
      function check(){
        if(!node.isConnected||node.hidden)return fail();
        if(!video){
          if(node.complete&&node.naturalWidth)done(true);
          return;
        }
        if(node.readyState<1)return;
        if(start>=node.duration)return fail();
        if(!positioned){
          positioned=true;
          if(Math.abs(node.currentTime-start)>.001)node.currentTime = videoSeekTime(start);
        }
        if(!node.seeking&&node.readyState>=2)done(true);
      }
      events.forEach(type=>node.addEventListener(type,check));
      node.addEventListener("error",fail);
      signal.addEventListener("abort",fail,{once:true});
      if(video)node.preload="auto";
      item.load();
      check();
    });
    slots.set(i,ready);
    return ready;
  }
  function stop(){
    if(signal.aborted)return;
    controller.abort();
    cancelAnimationFrame(tick);
    if(active?.video)active.node.pause();
    for(const [i] of slots){
      const {node,video,c}=items[i];
      c.node.classList.remove("in-reel");
      if(video)node.preload="metadata";
    }
    finish();
  }
  function toggle(){
    if(!active)return;
    if(active.video){
      if(active.node.paused)play(active);
      else active.node.pause();
    }else{
      paused=!paused;last=performance.now();
    }
  }
  function play(item){
    item.node.play().catch(()=>{
      if(!signal.aborted&&item===active){
        stop();show("请点击卡片播放并检查素材。",true);
      }
    });
  }
  function frame(now){
    if(signal.aborted||!active)return;
    const {node,video,end}=active;
    if(!node.isConnected||node.hidden){stop();return;}
    if(video)position=node.currentTime;
    else if(!paused)position+=Math.max(0,now-last)/1000;
    last=now;
    if(video?node.ended||(!node.paused&&position>=end-.004):!paused&&position>=end){
      if(video)node.pause();
      if(index+1<items.length)go(index+1);
      else stop();
      return;
    }
    tick=requestAnimationFrame(frame);
  }
  async function go(i){
    const item=items[i];
    const ready=await prepare(i);
    if(signal.aborted)return;
    if(!ready||!item.node.isConnected||item.node.hidden){
      show("无法播放「"+item.c.shot.title+"」，请检查原片。",true);
      stop();return;
    }
    if(active)active.c.node.classList.remove("in-reel");
    active=item;index=i;paused=false;position=item.start;
    if(item.video)item.end=Math.min(item.node.duration,item.end??Infinity);
    else item.end=item.end||2.2;
    item.c.node.classList.add("in-reel");
    focus(item.c);
    if(item.video)play(item);
    last=performance.now();
    tick=requestAnimationFrame(frame);
    prepare(i+1);
  }
  go(index);
  return {stop,toggle,isCurrent:node=>active?.node===node};
}
