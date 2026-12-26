import {action as styleAction} from "./actions.js";
import {workspaceBack} from "./workspace-back.js";
import { curveEditor } from "./cut-curves.js?v=1";
import { draftGrade } from "./cut-color.js?v=2";
import { openLooks } from "./looks.js?v=2";
import { gradeMonitor } from "./cut-monitor.js?v=4";
import { compareDivider } from "./compare-divider.js";
import { liveFeed } from "./cut-live.js";
import { playbackSurface } from "./cut-playback.js";
import { cutTools } from "./cut-tools.js?v=7";
import { dragBounds } from "./cut-bounds.js";
import { sourcePlacement } from "./cut-place.js?v=9";
import { speedPanel } from "./cut-speed.js?v=2";
import { speedPoints } from "./cut-retime.js";
import { view, choice } from "./cut-view.js";

const $ = id => document.getElementById(id);
const el = (tag, text) => {
  const item = document.createElement(tag);
  if (text !== undefined) item.textContent = text;
  return item;
};
const active = (x,t) => x.start <= t && t < x.end;
const globalTabs = ["media","lut","neural"];
const kinds = ["shot","grade","speed","sound",...globalTabs];
const defaults = {passes:1,strength:1,tone:.15,structure:1,original:0,profile:"b",style:0,flow:"High"};
const uuid = () => crypto.randomUUID();
const round = n => Number(n.toFixed(9));
const name = x => x.kind === "lut" ? x.lut.split("/").pop().replace(/\.cube$/i,"") : "DLSS";
const layerPath = i => "/compositions/main/layers/"+i;
const patch = (path,value) => ({op:"add",path,value});

export function effectRows(timeline,fragment) {
  for (const kind of ["neural","lut"]) {
    const list = (timeline.project.adjustments||[]).filter(x=>x.kind===kind);
    if (!list.length) continue;
    const row=el("div"), track=el("div"), label=el("div"),tab=el("button",kind==="lut"?"LUT":"DLSS");
    row.className="timeline-row cut-row fx-lane "+kind;
    label.className="timeline-label";
    tab.onclick=()=> {
      const button=$("global-tabs").querySelector(`[data-effect="${kind}"]`);
      if(button.getAttribute("aria-pressed")!=="true")button.click();
    };
    label.append(tab);
    track.className="timeline-track";
    for (const fx of list) {
      const b=el("button");
      b.className="cut-block fx-block";
      if(fx.enabled===false) b.classList.add("muted");
      b.dataset.fx=fx.id;
      b.dataset.entry="fx:"+fx.id;
      b.title=name(fx)+" · "+fx.start.toFixed(2)+" – "+fx.end.toFixed(2)+" s";
      b.style.left=timeline.percent(fx.start)+"%";
      b.style.width=timeline.percent(fx.end-fx.start)+"%";
      const text=el("span", name(fx)+"   "+Math.round(100*(fx.amount??1))+"%"+(fx.enabled===false?" · 已关闭":""));
      b.append(text);
      track.append(b);
    }
    row.append(label,track);
    fragment.append(row);
  }
}

export function effectDesk(api,commit,pause,redraw,jump,skim) {
  const panel=$("fx-controls"), globalPanel=$("global-controls"), mode=$("fx-mode");
  const bin=document.querySelector(".cut-bin"), tabs=document.querySelectorAll(".effect-tabs button");
  const side=bin.closest(".cut-side"), inspector=panel.closest(".cut-panel");
  const compact=matchMedia("(max-width:940px)"), sideButton=$("cut-side-toggle");
  const sideOpen=()=>sideButton.getAttribute("aria-expanded")==="true";
  function emptyPanels(leftEmpty,rightEmpty) {
    // Clearing the timeline selection shouldn't hide the library the user just opened.
    side.classList.toggle("cut-empty",leftEmpty&&!sideOpen());
    inspector.classList.toggle("cut-empty",rightEmpty);
  }
  const status=$("fx-status"), overlay=$("fx-frame"), wipe=$("fx-wipe");
  choice(mode,"ai");
  if(Number.isFinite(view.wipe))wipe.value=view.wipe;
  const list=()=>p.spec.adjustments||[];
  const fxAt=kind=>list().find(x=>x.kind===kind && active(x,time));
  let p, shot, time, fps, tab="shot", previous, renderKey, timer, serial=0, busy=false, queued=false;
  let luts=[], selected, drag, savedGrade, debounce;
  const quality=$("preview-quality"), cache=new Map();
  const resolutionForMode=()=>quality.value;
  const cached=index=>cache.get(resolutionForMode()+"/"+index);
  const surface=playbackSurface($("fx-live"),cached);
  let presenting=false;
  const write=ops=>commit(ops,p.revision);
  const save=list=>write([patch("/adjustments",list)]);
  const setFx=(fx,changes)=>save(list().map(a=>a.id===fx.id?{...a,...changes}:a));
  const snap=t=>round(Math.round(t*fps)/fps);
  const message=text=>{
    if(status.textContent!==text){status.textContent=text;status.title=text;}
  };
  const monitor=gradeMonitor(jump,message,(frame,url,live)=>{
    remember(frame,url);
    paintCache();
    if(live&&!shot.layer.finishMix&&mode.value==="smart"&&!seeking&&!playing())
      void feed.fill(p,frame,resolutionForMode(),false);
  });
  const feed=liveFeed(cached,(frame,url,resolution)=>{
    remember(frame,url,resolution);
    if(resolution!==resolutionForMode())return;
    if(frame===Math.round(time*fps)&&!monitor.enabled&&!seeking&&!playing()&&mode.value==="smart"){
      show(url);
      message("DLSS · 预览");
    }
  },paintCache);
  let shots=[], fine=false, seeking=false;
  const plan=$("grade-plan");
  let linked=false;
  async function openPlan(){
    pause();
    const version=p, qs=new URLSearchParams({project:p.gradeProject});
    try{
      const r=await fetch("/api/grade?"+qs);
      const data=await r.json();
      if(version!==p||!monitor.enabled)return;
      if(!r.ok)throw Error(data.detail);
      const videos=shots.filter(s=>s.layer.type==="video");
      if(data.shots.length!==videos.length||data.shots.some((s,i)=>
        s.id!==videos[i].layer.id||s.start!==videos[i].start||s.end!==videos[i].end))
        throw Error("锁剪配方与当前镜头不匹配");
      if(!normal())return message("请定位到视频片段");
      if(!plan.src)plan.src="/grade?"+qs+"&embedded=1&t="+time;
      linked=true;
      schedule();
    }catch(e){message(e.message);}
  }
  function syncPlan(){
    const hidden=!linked||playing()||!normal();
    if(plan.hidden!==hidden){
      plan.hidden=hidden;
      updateBack();
    }
    if(!plan.hidden)plan.contentWindow.postMessage({type:"grade-position",time},location.origin);
    return !plan.hidden;
  }
  addEventListener("message",e=>{
    if(e.origin!==location.origin||e.source!==plan.contentWindow||!linked)return;
    if(e.data?.type==="grade-ready")syncPlan();
    if(e.data?.type==="grade-seek"&&!plan.hidden&&Number.isFinite(e.data.time)&&e.data.time!==time)
      jump(e.data.time);
  });
  const initialTab=kinds.includes(view.tab)?view.tab:monitor.enabled?"grade":"shot";
  let left=globalTabs.includes(initialTab)?initialTab:"media", focused=initialTab;
  tab=globalTabs.includes(initialTab)?"shot":initialTab;
  function closeSide(){
    showSide(false);
    sideButton.focus({preventScroll:true});
  }
  function updateBack(){
    if(!plan.hidden)workspaceBack("片段调色",()=>{linked=false;schedule();});
    else if(sideOpen())workspaceBack("剪辑",closeSide);
    else workspaceBack();
  }
  function showSide(open){
    open=compact.matches&&open;
    if(compact.matches)focused=open&&tab!=="grade"?left:tab;
    sideButton.setAttribute("aria-expanded",String(open));
    updateBack();
    if(open&&window.scrollY)window.scrollTo(0,0);
  }
  sideButton.onclick=()=>{
    showSide(!sideOpen());
    if(sideOpen()&&p&&side.classList.contains("cut-empty")){
      side.classList.remove("cut-empty");
      draw();
    }
  };
  compact.addEventListener("change",()=>showSide(side.contains(document.activeElement)));
  showSide(globalTabs.includes(initialTab));
  window.addEventListener("keydown",event=>{
    if(event.key!=="Escape"||!sideOpen()||event.isComposing||event.defaultPrevented||
        document.body.classList.contains("reviewing")||document.querySelector("dialog[open],:popover-open"))return;
    event.preventDefault();
    event.stopImmediatePropagation();
    closeSide();
  },true);
  if(monitor.enabled!==(tab==="grade"))monitor.toggle(tab==="grade");
  const currentFx=()=>tab==="grade"||left==="media"?null:
    list().find(x=>x.id===selected && x.kind===left) || fxAt(left);
  const normal=()=>shot?.item && shot.layer.type==="video" && shot.layer.enabled!==false && !!speedPoints(shot.layer);
  const gradable=()=>normal() || (shot?.item && shot.layer.type==="image" && shot.layer.enabled!==false);
  const playing=()=>$("play").textContent!=="▶";
  const resetDraft=()=>{clearTimeout(debounce);draftGrade(null,null);};
  function hide(keepLive=false) {
    if(!keepLive)surface.clear();
    presenting=false;
    if(monitor.enabled)monitor.clear();
    clearTimeout(timer);
    ++serial;
    queued=false;
    overlay.hidden=wipe.hidden=$("fx-divider").hidden=true;
    message("");
  }
  const applyWipe=compareDivider($("fx-divider"),wipe,()=>{
    overlay.style.clipPath="inset(0 "+(100-Number(wipe.value))+"% 0 0)";
  });
  function show(url) {
    overlay.src=url;
    overlay.decoding="sync";
    overlay.hidden=false;
    wipe.hidden=playing()||monitor.enabled;
    $("fx-divider").hidden=playing()||monitor.enabled;
    applyWipe();
    message("AI 停帧");
  }
  // The input descriptions (including all keyframes) only change at clip boundaries.
  // Share one signature per interval instead of serializing every cached frame on edit.
  const intervals=new WeakMap();
  function signature(project,index) {
    const s=project.spec,t=index/s.meta.fps;
    let state=intervals.get(s);
    if(!state){
      const bounds=new Set([0,s.meta.duration]);
      for(const l of s.compositions.main.layers){
        bounds.add(l.in??0);bounds.add(l.out??s.meta.duration);
      }
      for(const x of s.adjustments||[]){bounds.add(x.start);bounds.add(x.end);}
      state={cuts:[...bounds].sort((a,b)=>a-b),signatures:new Map()};
      intervals.set(s,state);
    }
    const {cuts,signatures}=state;
    let lo=0,hi=cuts.length;
    while(lo<hi){
      const mid=(lo+hi)>>1;
      if(cuts[mid]<=t)lo=mid+1;else hi=mid;
    }
    if(signatures.has(lo))return signatures.get(lo);
    const layers=s.compositions.main.layers.filter(l=>l.enabled!==false && (l.in??0)<=t && (l.out??s.meta.duration)>t);
    const value=JSON.stringify([s.meta,s.fonts,layers,layers.map(l=>s.assets[l.assetId]),
      s.adjustments?.filter(x=>active(x,t)&&x.enabled!==false).map(({start,end,id,...params})=>params)]);
    signatures.set(lo,value);
    return value;
  }
  function remove(key) {
    if(!cache.has(key))return;
    if(cache.get(key).url.startsWith("blob:"))URL.revokeObjectURL(cache.get(key).url);
    cache.delete(key);
  }
  function remember(index,url,resolution=resolutionForMode()) {
    const key=resolution+"/"+index;
    remove(key);
    cache.set(key,{index,resolution,url,signature:signature(p,index)});
    const here=Math.round(time*fps);
    if(resolution===resolutionForMode()&&index>=here&&index<=here+5)surface.prepare(index);
    if(cache.size>300)remove(cache.keys().next().value);
  }
  function paintCache() {
    const bar=document.querySelector(".neural-cache");
    if(!bar)return;
    const ranges=[];
    const total=p.spec.meta.duration*fps;
    const resolution=resolutionForMode();
    const frames=[...cache.values()].filter(e=>e.resolution===resolution).map(e=>e.index);
    frames.sort((a,b)=>a-b);
    for(let n=0;n<frames.length;){
      const first=frames[n++];
      while(n<frames.length && frames[n]===frames[n-1]+1)n++;
      const range=el("span");
      range.style.left=first/total*100+"%";
      range.style.width=(frames[n-1]+1-first)/total*100+"%";
      ranges.push(range);
    }
    bar.replaceChildren(...ranges);
    bar.dataset.frames=frames.length;
    const {width,height}=p.spec.meta.renderCanvas;
    const limits=p.previewQualities[quality.value];
    const scale=Math.min(limits.scale,limits.maxEdge/Math.max(width,height));
    const dimensions=Math.round(width*scale)+"×"+Math.round(height*scale);
    bar.dataset.resolution=dimensions;
    bar.title="紫色 · "+dimensions+" 已缓存 "+frames.length+" 帧，各档合计最多 300 帧";
  }
  async function preview(count=1) {
    const fx=fxAt("neural");
    if(!fx || fx.enabled===false || fx.amount===0 || mode.value==="off" || !shot.item || playing()) return;
    const frame=Math.round(time*fps);
    if(cached(frame)&&count===1)return show(cached(frame).url);
    if(busy) {queued=true;return;}
    const resolution=resolutionForMode();
    const params=new URLSearchParams({project:p.projectId,revision:p.revision,frame,count,size:resolution});
    busy=true;
    const original=p,token=serial;
    message("AI 计算中…");
    try {
      const r=await fetch("/api/cut/preview?"+params);
      if(!r.ok) throw Error((await r.json()).detail);
      const raw=await r.arrayBuffer(),view=new DataView(raw);
      if(p!==original)return;
      for(let pos=0;pos<raw.byteLength;) {
        const index=view.getUint32(pos,true),size=view.getUint32(pos+4,true);
        pos+=8;
        const url=URL.createObjectURL(new Blob([new Uint8Array(raw,pos,size)],{type:"image/jpeg"}));
        pos+=size;
        remember(index,url,resolution);
      }
      paintCache();
      if(serial===token && !playing() && cached(frame)) show(cached(frame).url);
    } catch(e) {
      if(serial===token)message("AI 预览失败 · "+e.message);
    } finally {
      busy=false;
      if(queued) {queued=false;void preview();}
    }
  }
  function schedule() {
    const frame=Math.round(time*fps),ai=fxAt("neural"),hit=cached(frame);
    const smart=mode.value==="smart", running=playing();
    const enabled=gradable()&&ai&&ai.enabled!==false&&ai.amount!==0;
    const fast=smart&&enabled&&!shot.layer.finishMix&&(ai.settings?.passes??defaults.passes)===1;
    if(!running||!fast)feed.stop();
    if(seeking){hide();return;}
    if(running){
      if(!presenting){
        hide();
        presenting=true;
        syncPlan();
      }
      if(fast)void feed.fill(p,frame,resolutionForMode(),true);
      if(!enabled||mode.value==="off"){surface.clear();message("");return;}
      const last=Math.ceil(Math.min(ai.end,p.spec.meta.duration)*fps-1e-7);
      const visible=surface.draw(frame,shot.layer.id,last,fps);
      message(visible?"AI 缓存":fast?"AI 缓冲中":"");
      return;
    }
    // Only the grade monitor needs a bridge while its images load. A full
    // playback canvas behind the still would mask the original under the wipe.
    const keep=monitor.enabled&&!!hit&&enabled&&mode.value!=="off"&&surface.holds(frame);
    hide(keep);
    if(syncPlan())return;
    surface.prime(frame);
    if(monitor.enabled&&enabled&&mode.value!=="off"&&hit&&!keep)show(hit.url);
    if(monitor.enabled&&gradable()){
      monitor.load(p,shot,frame,!!((smart||mode.value==="exact")&&enabled),resolutionForMode(),smart);
      return;
    }
    if(enabled&&mode.value!=="off"&&hit) {
      show(hit.url);
      message("AI 缓存");
    }
    if(fast){
      timer=setTimeout(()=>{
        if(!hit)message("DLSS · 预览中…");
        void feed.fill(p,frame,resolutionForMode(),false,()=>{if(!playing()&&!cached(frame))void preview();});
      },90);
    }else if(!hit&&enabled&&(smart||mode.value==="exact"))timer=setTimeout(preview,180);
  }
  mode.onchange=()=>{
    if(mode.value==="exact"||mode.dataset.last==="exact"){
      for(const key of cache.keys())remove(key);
      paintCache();
    }
    mode.dataset.last=mode.value;
    schedule();
  };
  quality.addEventListener("change",()=>{
    if(!p)return;
    feed.stop();hide();paintCache();schedule();
  });
  function button(title,action,disabled=false) {
    const b=el("button",title); b.onclick=action; b.disabled=disabled; return styleAction(b,title);
  }
  const expanded=new Set();
  function controls(panel) {
    function slider(title,value,min,max,step,onchange,live) {
      const row=el("label"),input=el("input"),out=el("output",value);
      input.type="range";input.min=min;input.max=max;input.step=step;input.value=value;
      input.setAttribute("aria-label",title);
      if(min===-max)input.className="bipolar";
      row.append(el("span",title),input,out);
      input.oninput=()=>{out.value=input.value;live?.(+input.value);};
      input.onchange=()=>onchange(+input.value);
      panel.append(row);
    }
    function select(title,values,value,fn) {
      const row=el("label",title), sel=el("select");
      sel.setAttribute("aria-label",title==="输入"?"片段输入 LUT":title);
      for(const [k,v] of values) sel.add(new Option(v,k));
      sel.value=String(value);
      sel.onchange=()=>fn(sel.value);
      row.append(sel);panel.append(row);
    }
    function actions(...buttons) {
      const group=el("div");group.className="fx-actions";group.append(...buttons);panel.append(group);
    }
    function heading(title,control) {
      const row=el("div"),name=el("strong",title);
      row.className="fx-heading";name.title=title;row.append(name);
      if(control)row.append(control);
      panel.append(row);
    }
    function toggle(enabled,fn) {
      const b=button(enabled?"已启用":"已关闭",fn);
      b.className="fx-switch";b.setAttribute("role","switch");
      b.setAttribute("aria-checked",String(enabled));
      return b;
    }
    function fold(title,build) {
      const box=el("details"),summary=el("summary",title);
      box.open=expanded.has(title);
      box.ontoggle=()=>{if(box.isConnected)box.open?expanded.add(title):expanded.delete(title);};
      box.append(summary);panel.append(box);
      build();
      while(box.nextSibling)box.append(box.nextSibling);
    }
    return {slider,select,actions,heading,toggle,fold};
  }
  const {slider,select,actions,heading,toggle}=controls(panel);
  const globalControls=controls(globalPanel);
  const curveState={open:false,channel:"rgb"};
  function gradePanel() {
    if(!gradable()) return panel.append(el("p","将播放头移到视频或图片上"));
    const l=shot.layer, path=layerPath(shot.item.i)+"/grade";
    const asset=p.spec.assets[l.assetId].inputLut;
    const input=l.grade?.inputLut||asset;
    const enabled=l.grade?.enabled!==false;
    const modify=changes=>write([patch(path,{...l.grade,...changes})]);
    heading(l.name||l.id,toggle(enabled,()=>modify({enabled:!enabled})));
    const ai=fxAt("neural");
    if(monitor.enabled && l.type==="video" && (l.finishMix || (ai && ai.enabled!==false && ai.amount!==0))) {
      const modes=el("nav");modes.className="fx-modes";
      for(const [value,label] of [[false,"基础调色"],[true,"AI 精修"]]){
        const b=button(label,()=>{fine=value;draw();});
        b.setAttribute("aria-pressed",String(fine===value));modes.append(b);
      }
      panel.append(modes);
      if(fine)return finishPanel(l);
    }
    function preview(grade) {
      feed.stop();hide();clearTimeout(debounce);
      debounce=setTimeout(()=>{draftGrade(l.id,grade);redraw();},55);
    }
    if(p.gradeCurves) {
      panel.append(curveEditor(l.grade,curveState,
        curves=>preview({...l.grade,enabled:true,curves}),
        curves=>{resetDraft();modify({enabled:true,curves});},
        ()=>{resetDraft();redraw();}));
    } else panel.append(el("p","启用曲线需重启 Studio，重启会清空撤销历史。"));
    for(const [key,title] of Object.entries({exposure:"曝光",temperature:"色温",tint:"色调",contrast:"对比度",
        highlights:"高光",shadows:"阴影",saturation:"饱和度"})) {
      const exp=key==="exposure", cap=exp?3:100;
      const change=v=>({...l.grade,enabled:true,[key]:v});
      slider(title,l.grade?.[key]??0,-cap,cap,exp ? .05 : 1,v=>{
        resetDraft(); write([patch(path,change(v))]);
      },v=>preview(change(v)));
    }
    const reset=button("重置参数",()=>modify({
      exposure:0,temperature:0,tint:0,contrast:0,highlights:0,shadows:0,saturation:0,
      ...(l.grade?.curves?{curves:{}}:{})
    }));
    actions(reset,button("复制调色",()=>{savedGrade={...l.grade};draw();message("已复制镜头调色");}),
      ...(savedGrade?[button("粘贴调色",()=>write([patch(path,savedGrade)]))]:[]));
    const noInput=asset && !l.grade?.inputLut && l.grade?.inputAmount===0;
    const amount=input && !noInput ? (l.grade?.inputAmount??1) : 1;
    heading("镜头 LUT",button("预设库",()=>browse(null,modify,amount)));
    if(input||luts.length) {
      const files=[...new Set([input,...luts].filter(Boolean))];
      select("输入",[["","无"],...files.map(file=>[file,file.split("/").pop()])],
        noInput?"":input||"",
        value=>modify({enabled:true,inputLut:value||null,inputAmount:value?1:0}));
      if(input && !noInput)
        slider("强度 %",Math.round(100*amount),0,100,1,v=>modify({inputAmount:v/100,enabled:true}));
    }
    if(p.gradeProject && l.type==="video")actions(button("锁剪配方与参考片",openPlan));
  }
  function finishPanel(l) {
    const fx=fxAt("neural");
    if(!fx||fx.enabled===false||fx.amount===0)
      return panel.append(el("p","请先为当前镜头启用 DLSS 效果条。"));
    const path=layerPath(shot.item.i)+"/finishMix";
    const preset={detail:96,light:85,color:78,skin:50,skinTone:0,highlights:65,shadows:35};
    const set=value=>{
      if(value && monitor.model===false)return message("请先安装肤色分区模型");
      mode.value="smart";
      write([patch(path,value)]);
    };
    if(!l.finishMix) {
      actions(button("启用本镜精修",()=>set(preset)));
      return;
    }
    const mix={...preset,...l.finishMix};
    for(const [key,title] of Object.entries({detail:"材质细节",light:"局部明暗",color:"色彩变化",
        skin:"皮肤纹理保护",skinTone:"皮肤明暗保护",highlights:"高光保护",shadows:"暗部保护"}))
      slider(title,mix[key],0,100,1,v=>set({...mix,[key]:v}));
    actions(button("还原默认",()=>set(preset)),button("关闭精修",()=>set(null)));
  }
  function browse(fx,modify,amount=fx?.amount??1) {
    pause();
    const revision=p.revision,at=time;
    openLooks(p,modify?"应用到当前镜头":fx?"替换当前 LUT":"添加",async(path,strength)=>{
      if(p.revision!==revision||time!==at)throw Error("时间线已变化，请重新打开预设库");
      if(!luts.includes(path))luts.push(path);
      if(modify)return modify({enabled:true,inputLut:path,inputAmount:strength});
      if(fx)return setFx(fx,{enabled:true,lut:path,amount:strength});
      return add("lut",path,strength);
    },amount);
  }
  function availableRange(kind) {
    let start=0,end=p.spec.meta.duration;
    for(const a of list()) {
      if(a.kind!==kind)continue;
      if(a.end<=time)start=Math.max(start,a.end);
      else if(a.start>time)end=Math.min(end,a.start);
      else return null;
    }
    return start<end?{start,end}:null;
  }
  function add(kind,lut,amount=1) {
    const range=availableRange(kind);
    if(!range)return message("当前位置已有同类效果");
    const {start,end}=range;
    const item={id:uuid(),kind,start,end,enabled:true,amount,...(kind==="lut"?{lut}:{settings:defaults})};
    selected=item.id;
    return save([...list(),item]);
  }
  async function upload(fx) {
    const input=el("input");input.type="file";input.accept=".cube";
    input.onchange=async()=>{
      const file=input.files[0];if(!file)return;
      const params=new URLSearchParams({project:p.projectId,name:file.name});
      try {
        const r=await fetch("/api/cut/luts?"+params,{method:"POST",body:file});
        const j=await r.json();
        if(!r.ok) throw Error(j.detail);
        if(!luts.includes(j.path))luts.push(j.path);
        if(fx) setFx(fx,{lut:j.path});else add("lut",j.path);
      } catch(e) {message(e.message);}
    };
    input.click();
  }
  function globalLutOptions() {
    const {fold,actions}=globalControls;
    const graded=p.spec.compositions.main.layers.map((layer,i)=>({layer,i}))
      .filter(({layer})=>["video","image"].includes(layer.type)&&layer.enabled!==false&&layer.grade?.inputLut);
    if(graded.length>1)fold("批量调整 · "+graded.length+" 个带输入 LUT 的镜头",()=>{
      for(const value of [true,false]){
        const ops=graded.filter(({layer})=>(layer.grade.enabled!==false)!==value)
          .map(({i})=>patch(layerPath(i)+"/grade/enabled",value));
        if(ops.length)actions(button(value?"全部启用调色":"全部关闭调色",()=>write(ops)));
      }
    });
  }
  function effectPanel(tab) {
    const panel=globalPanel;
    const {slider,select,actions,heading,toggle,fold}=globalControls;
    const fx=currentFx();
    if(!fx) {
      heading(tab==="lut"?"时间线 LUT":"时间线 DLSS");
      const range=availableRange(tab);
      if(!range)return panel.append(el("small","请选择未添加同类效果的区间"));
      const {start,end}=range;
      panel.append(el("small",start===0&&end===p.spec.meta.duration?"覆盖全片":`覆盖空档 · ${start}–${end} 秒`));
      if(tab==="lut") {
        const browseButton=button("添加",()=>browse());
        browseButton.className="primary";
        actions(browseButton,button("导入 .cube",()=>upload()));
        if(luts.length)select("工程 LUT",[["","选择并添加…"],...luts.map(file=>[file,file.split("/").pop()])],"",file=>{if(file)add("lut",file);});
      } else if(p.spec.compositions.main.layers.some(l=>l.type==="video" && l.enabled!==false &&
        p.spec.assets[l.assetId]?.neural && (l.in??0)<end && (l.out??p.spec.meta.duration)>start)) {
        panel.append(el("p","此版本含已增强底片。切换到原片版本后再添加 DLSS，避免重复增强。"));
      } else {
        const create=button("添加",()=>add("neural"));create.className="primary";
        actions(create,button("环境检查",()=>$("ai-setup").click()));
      }
      return;
    }
    const ai=fx.kind==="neural";
    heading(name(fx),toggle(fx.enabled!==false,()=>setFx(fx,{enabled:fx.enabled===false})));
    const remove=button("删除效果",()=>save(list().filter(a=>a.id!==fx.id)));
    remove.className="fx-remove";
    const edit=()=>actions(button("分割",split,!(time>fx.start && time<fx.end)),remove);
    slider("混合 %",Math.round((fx.amount??1)*100),0,100,1,v=>setFx(fx,{amount:v/100}));
    if(!ai) {
      select("LUT",[...new Set([fx.lut,...luts])].map(a=>[a,a.split("/").pop()]),fx.lut,v=>setFx(fx,{lut:v}));
      actions(button("LUT 预设库",()=>browse(fx)),button("导入 .cube",()=>upload(fx)));
      edit();
      return;
    }
    const s={...defaults,...fx.settings};
    const change=(k,v)=>setFx(fx,{settings:{...s,[k]:v}});
    actions(button("精校当前帧",()=>{pause();mode.value="exact";mode.onchange();},fx.enabled===false||!active(fx,time)||fx.amount===0),
      button("仅看调色",()=>{mode.value="off";mode.onchange();}));
    select("预设",[["a","A"],["b","B · 均衡"]],s.profile,v=>change("profile",v));
    for(const [key,title,max] of [["strength","强度",200],["tone","局部光调",100],["structure","表面结构",100],["original","原片混合",99]])
      slider(title,Math.round(100*s[key]),key==="strength"?1:0,max,1,v=>change(key,v/100));
    fold("高级参数",()=>{
      select("光流",[["High","高"],["Medium","中"],["Low","低"]],s.flow,v=>change("flow",v));
      slider("遍数",s.passes,1,4,1,v=>change("passes",v));
      slider("风格",s.style,0,2,1,v=>change("style",v));
    });
    edit();
  }
  const audioAtHead=()=> (p.spec.audio?.tracks||[]).filter(a=>time>=(a.start??0)&&time<(a.start??0)+a.dur);
  function soundPanel() {
    const tracks=p.spec.audio?.tracks||[];
    if(!tracks.length)return panel.append(el("p","时间线上还没有音频片段。"));
    const keys=tools.state().selected.filter(key=>key.startsWith("audio:"));
    const atHead=audioAtHead();
    const track=keys.length===1?tracks.find(a=>"audio:"+a.id===keys[0]):
      !keys.length&&atHead.length===1?atHead[0]:null;
    const title=a=>a.comment||a.id;
    const options=tracks.map(a=>[a.id,title(a)+" · "+(a.start??0).toFixed(2)+" s"]);
    if(!track)options.unshift(["","选择片段…"]);
    select("音频片段",options,track?.id??"",id=>tools.selectKeys(["audio:"+id]));
    if(!track)return panel.append(el("p","请选择一条音频片段进行调整。"));
    const path="/audio/tracks/"+tracks.indexOf(track)+"/";
    const set=(key,value)=>write([patch(path+key,value)]);
    const enabled=track.enabled!==false;
    heading(track.group==="BGM"?"配乐":"对白 / 音效",button(enabled?"静音":"取消静音",()=>set("enabled",!enabled)));
    slider("增益 dB",track.gainDb??0,-60,12,.1,v=>set("gainDb",v));
    for(const [key,title] of [["fadeIn","淡入 (秒)"],["fadeOut","淡出 (秒)"]])
      slider(title,track[key]??0,0,track.dur,.01,v=>set(key,v));
    actions(button("重置声音",()=>write([...["gainDb","fadeIn","fadeOut"].map(k=>patch(path+k,0)),patch(path+"enabled",true)])));
  }
  function draw() {
    const grading=tab==="grade";
    for(const btn of tabs) {
      const kind=btn.dataset.effect;
      btn.setAttribute("aria-pressed",String(!btn.closest(".cut-empty")&&(kind===tab||(!grading&&kind===left))));
    }
    const hideLeft=grading||side.classList.contains("cut-empty");
    bin.hidden=hideLeft||left!=="media";
    globalPanel.hidden=hideLeft||left==="media";
    globalPanel.replaceChildren();
    if(!globalPanel.hidden) {
      effectPanel(left);
      if(left==="lut")globalLutOptions();
    }
    panel.hidden=tab==="shot";$("fx-shot").hidden=tab!=="shot";
    panel.dataset.panel=tab;
    panel.replaceChildren();
    if(inspector.classList.contains("cut-empty"))return;
    if(grading)gradePanel();
    else if(tab==="sound")soundPanel();
    else if(tab==="speed")speedPanel(panel,p.spec,shot,next=>{
      const at=shot.start;
      pause();
      write([{op:"replace",path:layerPath(shot.item.i),value:next}]).then(()=>{
        if(time>=next.out)jump(at,true);
      });
    });
  }
  function choose(kind,id) {
    focused=kind;
    const global=globalTabs.includes(kind);
    if(kind==="grade")emptyPanels(false,false);
    else (global?side:inspector).classList.remove("cut-empty");
    if(global) {
      left=kind;selected=id;
      if(tab==="grade")tab="shot";
    } else tab=kind;
    if(compact.matches)showSide(global);
    const grading=tab==="grade";
    if(grading!==monitor.enabled) {
      pause();linked=false;resetDraft();
      monitor.toggle(grading);
      monitor.position(p,shots,shot);
      schedule();
    }
    draw();
    (global?globalPanel:panel.parentElement).scrollTop=0;
  }
  tabs.forEach(btn=>btn.onclick=()=>{
    if(p)choose(!btn.closest(".cut-empty")&&tab===btn.dataset.effect?"shot":btn.dataset.effect);
  });
  function split() {
    const fx=currentFx();
    if(fx && time>fx.start && time<fx.end) {
      selected=uuid();
      return save(list().flatMap(a=>a===fx?[{...a,end:time},{...a,start:time,id:selected}]:[a]));
    }
    message("请先定位到效果条内部");
  }
  const tools=cutTools({commit,pause,jump,message,playing,
    onSelection:(keys,cleared)=>{
      if(selected&&!keys.has("fx:"+selected))selected=undefined;
      if(!p)return;
      if(cleared || (keys.size && (side.classList.contains("cut-empty")||inspector.classList.contains("cut-empty")))){
        emptyPanels(cleared,cleared);
        draw();
      } else if(tab==="sound"&&!inspector.classList.contains("cut-empty")){panel.replaceChildren();soundPanel();}
    },
    active:()=>focused==="sound"?null:globalTabs.includes(focused)&&currentFx()?"fx:"+currentFx().id:shot.layer.type==="video"?"layer:"+shot.layer.id:null,
    preview:pos=>{
      if(pos==null){skim(null);schedule();}
      else {feed.stop();hide();skim(pos);}
    }
  });
  function valid(fx,x) {
    return x.start>=0 && x.end<=p.spec.meta.duration && x.end-x.start>=1/fps-1e-8 &&
      !list().some(a=>a.kind===fx.kind && a.id!==fx.id && a.start<x.end && a.end>x.start);
  }
  const timeline=$("timeline");
  let savingDrag=false;
  function placeBlock(block,start,end,duration){
    block.style.left=start/duration*100+"%";
    block.style.width=(end-start)/duration*100+"%";
  }
  function restoreNeighbor(d){
    if(!d.neighbor)return;
    const {block,left,width}=d.neighbor;
    block.style.left=left;
    block.style.width=width;
    d.neighbor=null;
  }
  function previewNeighbor(d,other,start,end,duration){
    if(d.neighbor?.other!==other){
      restoreNeighbor(d);
      const block=d.b.parentElement?.querySelector(`[data-id="${CSS.escape(other.id)}"]`);
      if(!block)return;
      d.neighbor={block,other,left:block.style.left,width:block.style.width};
    }
    placeBlock(d.neighbor.block,start,end,duration);
  }
  sourcePlacement({timeline,project:()=>p,pause,commit,jump,message});
  timeline.addEventListener("pointerdown",e=>{
    const b=e.target.closest("[data-fx],.picture .cut-block");
    if(!b||e.button!==0)return;
    if(savingDrag||drag)return;
    const fx=list().find(x=>x.id===b.dataset.fx);
    const i=p.spec.compositions.main.layers.findIndex(x=>x.id===b.dataset.id);
    const l=p.spec.compositions.main.layers[i];
    if(!fx && (!l||l.type!=="video"||l.timeRemap||l.loop||(l.playbackRate??1)<=0))return;
    pause();
    const rect=b.getBoundingClientRect();
    const edge=Math.min(8,rect.width*.28);
    const part=e.clientX-rect.left<edge?"start":rect.right-e.clientX<edge?"end":"body";
    drag={b,fx,l,i,part,x:e.clientX,w:b.parentElement.clientWidth,revision:p.revision,
      left:b.style.left,width:b.style.width,
      start:fx?fx.start:l.in??0,end:fx?fx.end:l.out??p.spec.meta.duration};
    drag.length=fx?null:p.spec.assets[l.assetId].duration??p.assets[l.assetId]?.duration;
    drag.bounds=dragBounds(drag,p.spec,list(),drag.length);
    e.preventDefault();
    b.setPointerCapture(e.pointerId);
  });
  function reorder(layers,d,delta) {
    const track=layers.filter(l=>l.type==="video" && l.enabled!==false)
      .sort((a,b)=>(a.in??0)-(b.in??0));
    const from=track.indexOf(d.l), center=(d.start+d.end)/2+delta;
    const to=track.findIndex(l=>(l.in??0)<=center && center<(l.out??p.spec.meta.duration));
    if(to<0||from===to)return null;
    const group=track.slice(Math.min(from,to),Math.max(from,to)+1);
    if(group.length>64 || group.some((l,i)=>!l.out || l.timeRemap || l.parent ||
      (i && group[i-1].out!==(l.in??0)) || JSON.stringify(l).includes('"k":')))return null;
    let cursor=group[0].in??0;
    if(from<to)group.push(group.shift());
    else group.unshift(group.pop());
    const ops=[];
    for(const l of group) {
      const path=layerPath(layers.indexOf(l)), out=round(cursor+l.out-(l.in??0));
      ops.push(patch(path+"/in",cursor),patch(path+"/out",out));
      cursor=out;
    }
    return ops;
  }
  timeline.addEventListener("pointermove",e=>{
    if(!drag)return;
    const d=drag, duration=p.spec.meta.duration;
    if(!d.moved && Math.abs(e.clientX-d.x)<3)return;
    d.moved=true;
    const requested=tools.align(d,snap((e.clientX-d.x)*duration/d.w),e.altKey);
    const [min,max]=d.bounds;
    const layers=p.spec.compositions.main.layers;
    let delta=requested, reorderOps=null;
    if(requested<min||requested>max){
      // A body drag may deliberately move to another gap or reorder shots.
      const a=round(d.start+requested),b=round(d.end+requested);
      const move=!d.fx&&d.part==="body"&&a>=0&&b<=duration;
      const free=move&&!layers.some(l=>l!==d.l&&l.type==="video"&&l.enabled!==false&&
        (l.in??0)<b&&(l.out??duration)>a);
      if(move&&!free)reorderOps=reorder(layers,d,requested);
      if(!free&&!reorderOps){
        delta=Math.max(min,Math.min(max,requested));
        tools.guide(d.part==="start"||d.part==="body"&&requested<0?d.start+delta:d.end+delta);
      }
    }
    let start=d.part==="end"?d.start:round(d.start+delta),end=d.part==="start"?d.end:round(d.end+delta);
    d.ops=null;
    let rolling=null;
    if(!delta){
      restoreNeighbor(d);
      d.b.classList.remove("blocked");
      d.b.style.left=d.start/duration*100+"%";
      d.b.style.width=(d.end-d.start)/duration*100+"%";
      message(requested?"已到可拖动边界":"");
      return;
    }
    if(reorderOps)d.ops=reorderOps;
    else if(d.fx && valid(d.fx,{start,end})) {
      d.ops=[patch("/adjustments",list().map(x=>x===d.fx?{...x,start,end}:x))];
    } else if(!d.fx) {
      const path=layerPath(d.i);
      const rate=d.l.playbackRate??1;
      const media=round((d.l.mediaStart??0)+(d.part==="start"?delta*rate:0));
      const length=d.length;
      const others=layers.filter(l=>l!==d.l && l.type==="video" && l.enabled!==false);
      const overlaps=others.filter(l=>(l.in??0)<end && (l.out??duration)>start);
      const collision=overlaps.length>0;
      if(start>=0 && end<=duration && end-start>=1/fps-1e-8 && media>=0 &&
         (length==null?end<=d.end:media+(end-start)*rate<=length+1e-7) && !collision)
        d.ops=[patch(path+"/in",start),patch(path+"/out",end),patch(path+"/mediaStart",media)];
      if(overlaps.length===1 && d.part!=="body" && media>=0) {
        const other=overlaps[0],base=layerPath(layers.indexOf(other));
        if(!other.timeRemap && !other.loop && (other.playbackRate??1)>0) {
          if(d.part==="start" && other.out===d.start && start-(other.in??0)>=1/fps-1e-8){
            rolling=other;
            d.ops=[patch(base+"/out",start),patch(path+"/in",start),patch(path+"/mediaStart",media)];
          }
          if(d.part==="end" && other.in===d.end && (other.out??duration)-end>=1/fps-1e-8 &&
             length!=null && media+(end-start)*rate<=length+1e-7){
            rolling=other;
            d.ops=[patch(path+"/out",end),patch(base+"/in",end),
              patch(base+"/mediaStart",round((other.mediaStart??0)+delta*(other.playbackRate??1)))];
          }
        }
      }
    }
    d.b.classList.toggle("blocked",!d.ops);
    if(rolling)previewNeighbor(d,rolling,d.part==="end"?end:rolling.in??0,
      d.part==="start"?start:rolling.out??duration,duration);
    else restoreNeighbor(d);
    if(d.ops)placeBlock(d.b,start,end,duration);
    message(d.ops?start.toFixed(2)+" – "+end.toFixed(2)+" s"+(delta!==requested?" · 已到边界":""):"与相邻片段重叠或超出余量");
  });
  async function finish(e) {
    if(!drag)return;
    tools.guide(null);
    const d=drag;drag=null;
    d.b.classList.remove("blocked");
    const cancelled=e.type==="pointercancel";
    if(d.moved&&!cancelled)d.b.addEventListener("click",e=>e.stopPropagation(),{once:true});
    if(d.moved){
      try{
        // Keep both sides of the cut painted until hydrate replaces the row.
        if(!cancelled&&d.ops){
          savingDrag=true;
          await commit(tools.dragOps(d),d.revision);
        }
      }catch(err){message(err.message);}
      finally{
        savingDrag=false;
        if(d.b.isConnected){
          d.b.style.left=d.left;
          d.b.style.width=d.width;
          restoreNeighbor(d);
        }
      }
    }
    if(cancelled)return;
    if(d.fx) {
      if(!d.moved && !active(d.fx,time))jump(d.fx.start);
      choose(d.fx.kind,d.fx.id);
    }
  }
  timeline.addEventListener("pointerup",finish);
  timeline.addEventListener("pointercancel",finish);
  timeline.addEventListener("click",e=>{
    if(sideOpen()&&e.target.closest(".picture .cut-block,.sound .cut-block,.music .cut-block"))showSide(false);
    if(e.target.closest(".sound .cut-block,.music .cut-block"))choose("sound");
    else if(e.target.closest(".picture .cut-block")) {
      // Stills and solid cards can be inspected even without an editable timeline key.
      if(side.classList.contains("cut-empty")||inspector.classList.contains("cut-empty")){
        emptyPanels(false,false);
        draw();
      }
      if(tab==="sound")choose("shot");
      else focused=tab;
    }
  });
  api("cut/luts").then(data=>{luts=data;if(p&&(left==="lut"||tab==="grade"))draw();}).catch(e=>message(e.message));
  function update(project,current,t,sequence,scrubbing=false) {
    const changed=p!==project;
    if(p?.projectId!==project.projectId)emptyPanels(false,false);
    seeking=scrubbing;
    if(changed)linked=false;
    if(changed||shot!==current)monitor.position(project,sequence,current);
    shots=sequence;
    if(changed)resetDraft();
    p=project;shot=current;time=t;fps=p.spec.meta.fps;
    tools.update(project,t);
    if(changed) {
      for(const [key,entry] of cache) if(entry.signature!==signature(p,entry.index)) remove(key);
      requestAnimationFrame(paintCache);
    }
    const key=[p.revision,t,playing(),seeking].join("/");
    if(changed||key!==previous) {previous=key;schedule();}
    const gapStart=left!=="media"&&!currentFx()?availableRange(left)?.start:null;
    const soundKey=tab==="sound"?audioAtHead().map(a=>a.id).join(","):"";
    const render=[shot.start,fxAt("lut")?.id,fxAt("neural")?.id,gapStart,soundKey].join("/");
    if(changed||renderKey!==render) {renderKey=render;draw();}
  }
  addEventListener("pagehide",()=>{feed.stop();hide();});
  return {update,agent:{
    state:()=>({...tools.state(),panel:focused,editing:!!drag||savingDrag}),
    select:tools.selectKeys,
    panel(kind){
      if(!kinds.includes(kind))throw Error("unknown panel");
      choose(kind);
    }
  },hide(){
    tools.stopHover();
    clearTimeout(timer);++serial;queued=false;
    presenting=false;
    surface.prime(Math.round(time*fps));
  }};
}
