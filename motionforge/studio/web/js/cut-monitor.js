import { frameCount } from "./media-time.js";
import {stripArt,releaseStrip} from "./strip.js";
import {sourceTime} from "./gpu_player.js";
import {drawMeter} from "./grade-meter.js";
import {compareDivider} from "./compare-divider.js";
import {view,choice} from "./cut-view.js";

const $ = id=>document.getElementById(id);
const names={base:"调色",ai:"增强",final:"精修"};
const url=new URL(location.href);

// The contact strip shows source media. Follow the midpoint through nested
// timelines without rendering every composition when the panel opens.
function shotArt(btn,project,shot) {
  let {layer,start,end}=shot;
  const {compositions,meta}=project.spec;
  while(layer.type==="precomp") {
    const sub=compositions[layer.compId];
    const t=sourceTime(layer,(start+end)/2,sub.duration,meta.fps);
    const visible=sub.layers.filter(l=>l.enabled!==false && (l.in??0)<=t && t<(l.out??sub.duration));
    layer=visible.find(l=>l.type==="video"||l.type==="precomp") ?? visible.find(l=>l.type==="image");
    if(!layer)return;
    start=end=t;
  }
  stripArt(btn,project.assets[layer.assetId],layer,end-start,start);
}

export function gradeMonitor(jump,message,remember) {
  const screen=$("grade-screen"), [left,right]=screen.querySelectorAll("img");
  const grid=$("grade-shots"), meter=$("grade-meter"), chart=$("grade-chart");
  const a=$("grade-left"), b=$("grade-right"), wipe=$("grade-wipe");
  choice(a,"left");choice(b,"right");
  if(Number.isFinite(view.wipe))wipe.value=view.wipe;
  let enabled=url.searchParams.get("grade")==="1", result, token=0, timer, waiting, busy=false, lastGrid;
  let active, prev=50;
  const recent=new Map();

  function toggle(value) {
    enabled=value;
    document.body.classList.toggle("grading",enabled);
    const loc=new URL(location.href);
    if(enabled)loc.searchParams.set("grade","1");
    else loc.searchParams.delete("grade");
    history.replaceState(history.state,"",loc);
    clear();
  }
  function clear() {
    clearTimeout(timer); ++token;
    result=waiting=null;
    screen.hidden=true;
    chart.getContext("2d").clearRect(0,0,chart.width,chart.height);
    $("grade-values").replaceChildren();
    $("grade-signal").textContent="调色台";
  }
  function position(project,shots,current) {
    if(!enabled)return;
    const videos=shots.filter(s=>s.item && ["video","image","precomp"].includes(s.layer.type));
    const key=JSON.stringify([project.projectId,project.mediaRevision,videos.map(s=>[s.layer.id,s.start,s.end,s.layer.assetId,s.layer.compId,s.layer.mediaStart,s.layer.playbackRate,s.layer.timeRemap])]);
    if(lastGrid!==key) {
      lastGrid=key;
      releaseStrip(grid);grid.replaceChildren();
      $("grade-total").textContent="镜头 · "+videos.length;
      videos.forEach((s,index)=>{
        const btn=document.createElement("button"), label=document.createElement("span");
        label.textContent=String(index+1).padStart(2,"0");
        btn.title=(s.layer.name||s.layer.id)+" · "+s.start.toFixed(2)+" s";
        btn.onclick=()=>jump(frameCount(s.start, project.spec.meta.fps)/project.spec.meta.fps);
        shotArt(btn,project,s);
        btn.append(label);grid.append(btn);
      });
    }
    const next=grid.children[videos.indexOf(current)];
    if(next!==active) {
      active?.classList.remove("current");active=next;
      active?.classList.add("current");
      if(active)grid.scrollTop=active.offsetTop-(grid.clientHeight-active.clientHeight)/2;
    }
    videos.forEach((s,i)=>grid.children[i].classList.toggle("finished",!!s.layer.finishMix));
  }
  function updateRight(){
    if(!result)return;
    const {images,scopes}=result;
    const output=images[Object.keys(scopes).at(-1)];
    const uri=images[b.value]||output;
    screen.hidden=!uri;
    if(uri&&right.getAttribute("src")!==uri)right.src=uri;
  }
  const compare=compareDivider($("grade-divider"),wipe,()=>{
    screen.style.setProperty("--split",wipe.value+"%");
    $("grade-divider").hidden=+wipe.value===0;
    $("grade-full").textContent=+wipe.value===0?"分屏":"单看右侧";
    updateRight();
  });
  $("grade-full").onclick=()=>{
    if(+wipe.value===0)wipe.value=prev;
    else {prev=wipe.value;wipe.value=0;}
    compare();
  };
  function paint() {
    screen.hidden=!result;
    if(!result)return;
    const {images,scopes}=result, out=Object.keys(scopes).at(-1);
    const useLeft=images[a.value]?a.value:"raw";
    left.src=images[useLeft];
    for(const sel of [a,b])for(const opt of sel.options)
      opt.disabled=opt.value!=="out"&&!images[opt.value];
    if(a.value!==useLeft)a.value=useLeft;
    if(b.selectedOptions[0].disabled)b.value="out";
    $("grade-signal").textContent=names[out]+"信号";
    drawMeter(chart,meter.selectedIndex,result);
    const table=$("grade-values");
    table.replaceChildren();
    for(const [k,row] of Object.entries(scopes)){
      const tr=table.insertRow();
      for(const v of [names[k],row.low.toFixed(1),row.mid.toFixed(1),row.high.toFixed(1),row.white.toFixed(2)+"%"])
        tr.insertCell().textContent=v;
    }
    compare();
  }
  a.onchange=b.onchange=meter.onchange=paint;
  async function display(data) {
    const id=token;
    const output=data.images[Object.keys(data.scopes).at(-1)];
    const pair=[data.images[a.value]||data.images.raw,data.images[b.value]||output];
    // Keep the last composited playback frame until both comparison images are ready.
    const decoded=pair.map(src=>{const image=new Image();image.src=src;return image;});
    try{await Promise.all(decoded.map(image=>image.decode()));}
    catch{if(id===token)message("调色预览解码失败");return;}
    if(id!==token)return;
    result=data;
    if(data.cacheable)remember(data.frame,data.images[Object.keys(data.scopes).at(-1)],data.live);
    paint();
    message(data.live?"DLSS · 预览":"单镜 · "+names[Object.keys(data.scopes).at(-1)]);
  }
  async function fetchFrame(query,id,ai) {
    if(id!==token)return;
    if(busy){waiting=()=>fetchFrame(query,id,ai);return;}
    busy=true;
    message(ai?"调色 · AI 计算中…":"调色 · 取帧中…");
    try {
      const r=await fetch("/api/cut/grade?"+query);
      const data=await r.json();
      if(id!==token)return;
      if(!r.ok)throw Error(data.detail);
      recent.set(query.toString(),data);
      if(recent.size>8)recent.delete(recent.keys().next().value);
      display(data);
    } catch(e) {
      if(id===token)message("调色失败 · "+e.message);
    } finally {
      busy=false;
      const next=waiting;waiting=null;next?.();
    }
  }
  function load(p,shot,frame,ai,size,live) {
    const id=token;
    const query=new URLSearchParams({project:p.projectId,revision:p.revision,layer:shot.layer.id,frame,ai,size,live});
    const hit=recent.get(query.toString());
    if(hit)return display(hit);
    timer=setTimeout(()=>fetchFrame(query,id,ai),live?90:180);
  }
  toggle(enabled);
  return {toggle,position,clear,load,get enabled(){return enabled;},get model(){return result?.model;}};
}

