import { frameCount } from "./media-time.js";
import {entries,editSelection,magneticDrag} from "./cut-operations.js";
import {trackControls} from "./cut-tracks.js";
import {view} from "./cut-view.js";
const $=id=>document.getElementById(id);
const icons={
  select:"M5 3l14 10-7 1-3 7z",
  blade:"M4 6h16l2 3-2 3 2 3-2 3H4l-2-3 2-3-2-3z M8 9v6m8-6v6m-6-3h4",
  before:"M20 5 8 12l12 7z M4 4v16",
  after:"M4 5l12 7-12 7z M20 4v16",
  split:"M8 4h2v16H8m8-16h-2v16h2M3 6h2m14 0h2M3 18h2m14 0h2",
  left:"M4 5h1m-1 5h1m-1 5h1m-1 4h1M9 4v16M20 5h-7v14h7",
  right:"M20 5h-1m1 5h-1m1 5h-1m1 4h-1M15 4v16M4 5h7v14H4",
  delete:"M3 6h18m-12 0V3h6v3M6 6l1 15h10l1-15M10 10v7m4-7v7",
  mark:"M5 4h14v10l-7 6-7-6z",
  magnet:"M3 4h5v9a4 4 0 0 0 8 0V4h5v9a9 9 0 0 1-18 0zm0 5h5m8 0h5",
  snap:"M12 2v20M2 8h6v8H2m20-8h-6v8h6M6 3l2 2m10-2-2 2M6 21l2-2m10 2-2-2",
  skim:"M9 3h6l-3 4zM12 7v14M8 9H2v8h6m8-8h6v8h-6",
  fit:"M3 4v16M21 4v16M6 12h12m-9-3-3 3 3 3m6-6 3 3-3 3",
  down:"M5 9l7 7 7-7",
};
function icon(id){
  return '<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="'+icons[id]+'"/></svg>';
}
const modes={select:["选择","V"],blade:["分割","C"],before:["向左全选","Shift+A"],after:["向右全选","A"]};
function button(id,name,title,click){
  const b=$(id);
  b.title=title;b.setAttribute("aria-label",title);b.innerHTML=icon(name);
  if(click)b.onclick=click;
  return b;
}

export function cutTools({commit,pause,jump,preview,message,active,playing,onSelection}){
  const timeline=$("timeline"),menu=$("cut-menu"),picker=$("cut-tool");
  const magnet=$("cut-magnet"),snap=$("cut-snap"),skim=$("cut-skim");
  const on=b=>b.getAttribute("aria-pressed")==="true";
  const ruler=()=>timeline.querySelector(".ruler .timeline-track");
  let mode="select",selected=new Set(),rows=new Map(),project,time=0,duration,fps,marks=[],hover=null;
  let pending=false,swallow=false;
  function setMode(id){
    if(project)stopHover();
    mode=id;
    const title=modes[id][0]+"工具 · "+modes[id][1];
    button("cut-tool",id,title);
    picker.insertAdjacentHTML("beforeend",icon("down"));
    timeline.dataset.tool=id;
    for(const b of menu.children)b.setAttribute("aria-checked",String(b.dataset.mode===id));
    if(menu.matches(":popover-open"))menu.hidePopover();
    if(project)timeline.focus({preventScroll:true});
  }
  for(const [id,[title,key]] of Object.entries(modes)){
    const item=document.createElement("button");
    item.dataset.mode=id;item.setAttribute("role","menuitemradio");
    item.innerHTML=icon(id)+"<span>"+title+"</span><kbd>"+key+"</kbd>";
    item.onclick=()=>setMode(id);menu.append(item);
  }
  menu.onbeforetoggle=e=>{
    if(e.newState!=="open")return;
    const r=picker.getBoundingClientRect();
    menu.style.left=Math.max(4,Math.min(innerWidth-196,r.left))+"px";
    menu.style.top=(innerHeight-r.bottom>168?r.bottom+4:r.top-166)+"px";
  };
  setMode(Object.hasOwn(modes,view.tool)?view.tool:"select");
  const controls=[
    ["magnet","主轨磁吸 · 主画面修剪和删除后自动靠拢"],
    ["snap","自动吸附 · 拖动时按 Alt 暂停吸附"],
    ["skim","预览轴 · 悬停看画面，移出恢复播放头"]
  ];
  for(const [name,title] of controls){
    const b=button("cut-"+name,name,title);
    if(typeof view[name]==="boolean")b.setAttribute("aria-pressed",String(view[name]));
    b.onclick=()=>{b.setAttribute("aria-pressed",String(!on(b)));stopHover();};
  }
  button("cut-fit","fit","适应全片",()=>$("zoom-fit").click());
  const blocks=()=>timeline.querySelectorAll("[data-entry]");
  function paint(cleared=false){
    for(const b of blocks()){
      const yes=selected.has(b.dataset.entry);
      b.classList.toggle("cut-selected",yes);
      b.setAttribute("aria-pressed",String(yes));
    }
    $("cut-delete").disabled=!selected.size;
    $("cut-selection").textContent=selected.size?"选中 "+selected.size:"";
    onSelection?.(selected,cleared);
  }
  function act(action,keys=selected,t=time){
    if(!project||pending)return;
    if(!keys.size&&action!=="delete")keys=new Set([active()]);
    try{
      const edit=editSelection(project.spec,rows,keys,action,t,on(magnet));
      stopHover();pause();
      pending=true;
      commit(edit.ops,project.revision).then(()=>{
        selected=edit.after;paint(!selected.size);
      }).finally(()=>pending=false);
    }catch(e){message(e.message);}
  }
  for(const [id,key,label] of [["fx-split","split","在播放头处分割 · Ctrl+B"],["cut-left","left","删除播放头左侧 · Q"],
      ["cut-right","right","删除播放头右侧 · W"],["cut-delete","delete","删除所选片段 · Delete"]])
    button(id,key,label,()=>act(key));
  const markKey=()=>"motionforge.cut.marks."+project.projectId;
  function drawMarks(){
    const host=ruler();
    if(!host)return;
    host.querySelectorAll(".cut-marker").forEach(el=>el.remove());
    for(const frame of marks){
      if(frame>=duration*fps)continue;
      const b=document.createElement("button");
      b.className="cut-marker";b.style.left=frame/(duration*fps)*100+"%";
      b.title="标记 "+(frame/fps).toFixed(2)+" s · 右键移除";
      b.onclick=e=>{e.stopPropagation();jump(frame/fps);};
      b.oncontextmenu=e=>{e.preventDefault();mark(frame);};
      host.append(b);
    }
  }
  function mark(frame=Math.round(time*fps)){
    if(!project)return;
    marks=marks.includes(frame)?marks.filter(n=>n!==frame):[...marks,frame];
    if(!Array.isArray(view.marks))try{localStorage.setItem(markKey(),JSON.stringify(marks));}catch{}
    drawMarks();
  }
  button("cut-mark","mark","添加或移除本机标记 · M",()=>mark());
  const tracks=trackControls({timeline,commit,playing,pause});
  timeline.addEventListener("cut-render",()=>{paint();drawMarks();tracks(project,rows);});
  function at(x){
    const r=ruler().getBoundingClientRect();
    return Math.min(frameCount(duration, fps)-1,Math.max(0,Math.round((x-r.left)*duration*fps/r.width)))/fps;
  }
  const line=document.createElement("div");
  line.className="cut-guide";line.hidden=true;
  function guide(t){
    if(t==null){line.hidden=true;return;}
    const r=ruler().getBoundingClientRect();
    if(!line.isConnected)timeline.append(line);
    line.style.left=(r.left-timeline.getBoundingClientRect().left+timeline.scrollLeft+r.width*t/duration)+"px";
    line.style.height=timeline.scrollHeight+"px";line.hidden=false;
  }
  function stopHover(){
    guide(null);
    if(hover!==null){hover=null;preview(null);}
  }
  timeline.addEventListener("pointermove",e=>{
    if(!project||e.buttons||playing()||e.pointerType==="touch")return;
    if(!on(skim)&&mode!=="blade")return;
    if(!e.target.closest(".timeline-track"))return stopHover();
    const t=at(e.clientX);guide(t);
    if(on(skim)&&t!==hover){hover=t;preview(t);}
  });
  timeline.addEventListener("pointerleave",stopHover);
  function clearSelection(){
    selected.clear();
    paint(true);
  }
  // Native scrollbar events target the scrolling element, just like blank space.
  function onScrollbar(e){
    const el=e.target;
    if(el.scrollHeight<=el.clientHeight&&el.scrollWidth<=el.clientWidth)return false;
    const rect=el.getBoundingClientRect();
    const x=e.clientX-rect.left-el.clientLeft,y=e.clientY-rect.top-el.clientTop;
    return (el.scrollHeight>el.clientHeight && (x<0||x>=el.clientWidth)) ||
      (el.scrollWidth>el.clientWidth && (y<0||y>=el.clientHeight));
  }
  document.addEventListener("pointerdown",e=>{
    if(!project||e.button!==0||e.shiftKey||e.ctrlKey||e.metaKey||document.body.classList.contains("reviewing"))return;
    if(e.target.matches(".stage-area,#stage,#preview,#fx-live,#fx-frame,#grade-screen,#grade-screen img,"+
       ".sequence,.timeline-head,#sequence-zoom,.cut-scroll,#cut-library,.cut-panel,.cut-side,.cut-bin,.cut-row .timeline-label")&&!onScrollbar(e))
      clearSelection();
  });
  timeline.addEventListener("pointerdown",e=>{
    if(e.button!==0||!project)return;
    if(e.target===timeline&&onScrollbar(e)){
      e.stopImmediatePropagation();
      return;
    }
    stopHover();
    swallow=false;
    if(e.target.closest(".ruler,.timeline-label"))return;
    const b=e.target.closest("[data-entry]"), key=b?.dataset.entry;
    const row=rows.get(key), t=at(e.clientX);
    if(mode==="select"&&!e.shiftKey&&!e.ctrlKey&&!e.metaKey){
      selected=new Set(key?[key]:[]);
      paint(!key&&!e.target.closest(".cut-block"));return;
    }
    if(!e.target.closest(".timeline-track"))return;
    swallow=true;
    e.preventDefault();e.stopImmediatePropagation();
    if(mode==="blade"){
      if(row){act("split",new Set([key]),t);}
      else message("点击要分割的片段");
    }else if(mode==="before"||mode==="after"){
      selected.clear();
      for(const el of blocks()){
        const r=rows.get(el.dataset.entry);
        if(r&&(mode==="before"?r.end<=(row?.end??t):r.start>=(row?.start??t)))selected.add(r.key);
      }
    }else if(key){
      if(selected.has(key))selected.delete(key);else selected.add(key);
    }
    paint(!selected.size);
  },true);
  timeline.addEventListener("click",e=>{
    if(swallow){swallow=false;e.preventDefault();e.stopImmediatePropagation();}
  },true);
  window.addEventListener("keydown",e=>{
    if(!project||document.body.classList.contains("reviewing")||e.isComposing||document.querySelector("dialog[open]")||
       e.target.closest?.("textarea,input,select,dialog,[contenteditable]")||e.altKey)return;
    const ctrl=e.ctrlKey||e.metaKey;
    const key=e.code;
    if(ctrl&&key==="KeyB")act("split");
    else if(ctrl)return;
    else if(key==="ArrowLeft"||key==="ArrowRight"){
      stopHover();jump(time+(key==="ArrowRight"?1:-1)/fps);
    }
    else if(key==="KeyV"||key==="KeyC"||key==="KeyA")
      setMode(key==="KeyV"?"select":key==="KeyC"?"blade":e.shiftKey?"before":"after");
    else if(key==="Escape"){stopHover();setMode("select");clearSelection();}
    else if(key==="Delete"||key==="Backspace"){if(!e.repeat)act("delete");}
    else if(key==="KeyQ"||key==="KeyW"){if(!e.repeat)act(key==="KeyQ"?"left":"right");}
    else if(key==="KeyM"){if(!e.repeat)mark();}
    else return;
    e.preventDefault();e.stopImmediatePropagation();
  },true);
  function update(p,t){
    time=t;
    if(p===project)return;
    if(project?.projectId!==p.projectId){
      selected.clear();project=p;
      try{marks=JSON.parse(localStorage.getItem(markKey())||"[]").filter(Number.isInteger);}catch{marks=[];}
      if(Array.isArray(view.marks))marks=[...new Set(view.marks.filter(v=>Number.isFinite(v)&&v>=0).map(t=>Math.round(t*p.spec.meta.fps)))];
      if(Array.isArray(view.selected))selected=new Set(view.selected);
    }
    project=p;fps=p.spec.meta.fps;duration=p.spec.meta.duration;
    rows=entries(p.spec);
    selected=new Set([...selected].filter(k=>rows.has(k)));
  }
  function align(d,delta,alt){
    guide(null);
    if(!on(snap)||alt)return delta;
    const points=[0,time,duration,...marks.map(n=>n/fps)];
    for(const el of blocks()){
      const r=rows.get(el.dataset.entry);
      if(r&&el!==d.b)points.push(r.start,r.end);
    }
    const ends=d.part==="body"?[d.start,d.end]:[d.part==="start"?d.start:d.end];
    let distance=6*duration/d.w,target,result=delta;
    for(const edge of ends)for(const point of points){
      if(Math.abs(point-edge)<1e-6)continue;
      const diff=Math.abs(point-edge-delta);
      if(diff<distance){distance=diff;result=Math.round((point-edge)*fps)/fps;target=point;}
    }
    guide(target);
    return result;
  }
  function dragOps(d){
    if(!on(magnet)||d.fx)return d.ops;
    return magneticDrag(project.spec,d.ops);
  }
  return {update,align,guide,dragOps,stopHover,
    state:()=>({selected:[...selected],tool:mode}),
    selectKeys(keys){
      if(keys.some(k=>!rows.has(k)))throw Error("unknown timeline key");
      selected=new Set(keys);
      paint(!selected.size);
    }
  };
}

