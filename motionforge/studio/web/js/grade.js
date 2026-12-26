import { shotAxis } from "./grade-axis.js";
import { editorContext } from "./workspace-back.js";
const $ = id => document.getElementById(id);
let axis;
const query = new URLSearchParams(location.search), project = query.get("project");
const qs = new URLSearchParams({project});
const origin = editorContext(query);
const embedded=parent!==window && query.has("embedded");
let receiving=false;
if(embedded){
  document.body.classList.add("embedded");
  $("back").hidden=true;
  addEventListener("message",e=>{
    if(e.origin!==location.origin||e.source!==parent||!data||e.data?.type!=="grade-position")return;
    const t=e.data.time;
    const i=data.shots.findIndex(s=>s.start<=t&&t<s.end);
    if(i<0||i===$("shots").selectedIndex&&Math.round(t*25)===+$("time").value)return;
    receiving=true;
    try{selectShot(i,t,180);}finally{receiving=false;}
  });
}
function editor(id,t){
  const target = id===project ? new URLSearchParams(origin) : new URLSearchParams({project:id});
  target.set("t",t);
  if(!target.has("view"))target.set("view","view-cut");
  return "/?"+target;
}
const names = {detail:"材质细节", light:"局部明暗", color:"色彩变化", skin:"皮肤纹理保护", skinTone:"皮肤明暗保护", highlights:"高光保护", shadows:"暗部保护"};
const descriptions = {
  detail:"保留神经渲染带来的细微纹理变化", light:"保留神经渲染带来的大范围明暗变化",
  color:"保留增强后的色度变化，降至 0 使用调色底片的色度", skin:"减少皮肤上的新增纹理和色相偏移",
  skinTone:"降至 0 保留神经渲染的脸部明暗，升至 100 恢复调色底片的脸部明暗",
  highlights:"只限制亮部继续变亮，保留灯罩已压下的亮度", shadows:"减少暗部进一步变黑，保留已提亮的阴影"
};
let data, shot, row, saved, result, mode="final", pending, counter=0, busy=false, saving=false;
const pad = v => String(v).padStart(2,"0");
const tc = frame => [Math.floor(frame/1500),Math.floor(frame/25)%60,frame%25].map(pad).join(":");
const notice = text => { $("error").hidden=!text; $("error").textContent=text; };
const snapshot = () => Object.fromEntries(Object.entries(data.assets).map(([k,v])=>[k,{...v.mix}]));
const dirty = () => JSON.stringify(snapshot())!==JSON.stringify(saved);
async function api(route="", body) {
  const response = await fetch("/api/grade"+route+"?"+qs,body ? {
    method:"POST", headers:{"Content-Type":"application/json"},body:JSON.stringify(body)
  } : {cache:"no-store"});
  const payload=await response.json();
  if(!response.ok) throw Error(typeof payload.detail==="string"?payload.detail:"请求失败，请检查参数");
  return payload;
}
function status() {
  axis?.update(saved);
  const changed=dirty();
  $("save").disabled=busy || !changed || saving;
  $("render").disabled=busy || changed || saving;
  $("render").title=changed?"请先保存配方":"保留当前版本，另存一版";
  if(!busy) $("state").textContent=saving?"正在保存":changed?"配方未保存":"配方已保存";
}
function setMode(value) {
  mode=value;
  $("screen").dataset.view=mode;
  for(const b of document.querySelectorAll(".modes button"))
    b.setAttribute("aria-pressed",b.dataset.view===mode);
  if(!result) return;
  const key=$("compare").value;
  const labels=["分区调色","神经渲染","精修"];
  const i={grade:0,neural:1,final:2}[mode];
  const overlay=mode==="skin";
  $("label").textContent=overlay?"皮肤遮罩":mode==="wipe"?$("compare").selectedOptions[0].text:labels[i];
  $("left").src=overlay?result.mask:mode!=="wipe"?result.images[i]:key==="ref"?$("ref").src:result.images[key];
}
import {drawMeter} from "./grade-meter.js";
function waveform() {
  if(result)drawMeter(document.querySelector("canvas"),$("meter").selectedIndex,result);
}
$("meter").onchange=waveform;
function readouts() {
  const tbody=document.querySelector("tbody");
  tbody.replaceChildren();
  result.scopes.forEach((r,i)=>{
    const tr=tbody.insertRow();
    for(const v of [["分区调色","神经渲染","精修"][i],r.low.toFixed(1),r.mid.toFixed(1),r.high.toFixed(1),r.white.toFixed(3)+"%"])
      tr.insertCell().textContent=v;
  });
}
function requestPreview(delay=120) {
  const n=++counter;
  clearTimeout(pending);
  const t=Number($("time").value)/25;
  axis?.sync($("shots").selectedIndex,Math.round(t*25));
  $("tc").textContent=tc(Math.round(t*25));
  $("back").href=editor(project,t);
  if(!embedded){
    origin.set("t",t);
    history.replaceState(null,"","/grade?"+origin);
  }
  else if(!receiving)parent.postMessage({type:"grade-seek",time:t},location.origin);
  $("loading").hidden=false;
  $("loading").textContent="正在取帧";
  pending=setTimeout(async()=>{
    try {
      const res=await api("/preview",{shot:$("shots").selectedIndex,time:t,revision:data.revision,mix:row.mix});
      if(n!==counter)return;
      result=res;
      waveform();
      $("final").src=res.images[2];
      $("source").textContent="源片 "+(res.index/25).toFixed(2)+"s";
      setMode(mode);
      readouts();
      notice("");
      $("loading").hidden=true;
    } catch(e) {
      if(n===counter){notice(e.message);$("loading").textContent="预览未更新";}
    }
  },delay);
}
function setSliders(){
  for(const [k,v] of Object.entries(row.mix)){
    $(k).value=v;
    $(k+"Val").textContent=v+"%";
  }
  status();
}
function refreshRef(){
  $("ref").src="/api/grade/reference?"+qs+"&ref="+$("references").value;
  if($("compare").value==="ref") setMode("wipe");
}
function selectShot(i,t,delay=0) {
  $("shots").selectedIndex=i;
  shot=data.shots[i];row=data.assets[shot.key];
  const count=data.shots.filter(s=>s.key===shot.key).length;
  const p=row.settings;
  $("group").textContent=shot.key+"  ·  共用此配方的镜头 "+count+" 个";
  $("profile").textContent=p.profile.toUpperCase()+" / STYLE "+p.style+" / ×"+p.passes;
  $("params").textContent="增强 "+Math.round(100*p.strength)+"%  ·  光调 "+Math.round(100*p.tone)+"%  ·  结构 "+Math.round(100*p.structure)+"%  ·  原片 "+Math.round(100*p.original)+"%";
  $("prev").disabled=i===0; $("next").disabled=i===data.shots.length-1;
  const slider=$("time");
  slider.min=Math.ceil(shot.start*25-1e-6); slider.max=Math.ceil(shot.end*25-1e-6)-1;
  slider.value=Math.round(25*(t??(shot.start+shot.end)/2));
  const a=row.analysis;
  $("advice").textContent="取样帧 "+a.frame+"  ·  "+(a.skinP90===null?"皮肤样本不足": "皮肤亮度变化 P90 为 "+a.skinP90+" IRE")+"。"+
     (a.review?.length?"上轮光影有回退，建议保留神经渲染的脸部明暗。":a.highlights>1?"亮部上升，建议加强高光保护。":a.highlights< -1?"亮部已回落，保留柔和过渡。":"亮部变化小，重点观察皮肤与衣料。");
  $("references").replaceChildren(...row.references.map(r=>new Option(r.time.toFixed(2)+" 秒",r.id.slice(4))));
  refreshRef();
  setSliders();
  requestPreview(delay);
}
for(const [k,label] of Object.entries(names)){
  const control=document.createElement("label");
  control.title=descriptions[k];
  control.innerHTML='<span class="line">'+label+'<output id="'+k+'Val"></output></span><input type="range" min="0" max="100" step="1" id="'+k+'" aria-label="'+label+'">';
  $("sliders").append(control);
  $(k).oninput=()=>{row.mix[k]=Number($(k).value);setSliders();if(!["wipe","final"].includes(mode))setMode("wipe");requestPreview();};
}
document.querySelectorAll(".modes button").forEach(b=>b.onclick=()=>setMode(b.dataset.view));
$("split").oninput=()=>$("screen").style.setProperty("--x",$("split").value+"%");
$("resetSplit").onclick=()=>{setMode("wipe");$("split").value=50;$("split").oninput();};
$("fit").onclick=()=>{
  const zoom=$("fit").textContent==="适应";
  $("pictures").style.transform=zoom?"scale(2)":"";
  $("fit").textContent=zoom?"2×":"适应";
};
$("viewer").onpointermove=e=>{
  if($("fit").textContent!=="2×"||e.buttons)return;
  const r=$("screen").getBoundingClientRect();
  $("pictures").style.transformOrigin=(e.clientX-r.x)/r.width*100+"% "+(e.clientY-r.y)/r.height*100+"%";
};
$("time").oninput=()=>requestPreview();
$("shots").onchange=()=>selectShot($("shots").selectedIndex);
$("prev").onclick=()=>selectShot($("shots").selectedIndex-1);
$("next").onclick=()=>selectShot($("shots").selectedIndex+1);
$("references").onchange=refreshRef;
$("compare").onchange=()=>setMode("wipe");
$("openRef").onclick=()=>{$("reference").querySelector("img").src=$("ref").src;$("reference").showModal();};
$("close").onclick=()=>$("reference").close();
$("auto").onclick=()=>{row.mix={...row.auto};setSliders();requestPreview(0);};
$("revert").onclick=()=>{row.mix={...saved[shot.key]};setSliders();requestPreview(0);};
$("copy").onclick=()=>{
  const peers=Object.values(data.assets).filter(r=>r.look===row.look);
  for(const peer of peers)peer.mix={...row.mix};
  status();
  if(!busy)$("state").textContent="已同步 "+peers.length+" 段素材"+(dirty()?" · 待保存":"");
};
$("save").onclick=async()=>{
  saving=true;status();const mixes=snapshot();
  try{
    const response=await api("/save",{revision:data.revision,mixes});
    saved=mixes; data.revision=response.revision;notice("");requestPreview(0);
  }catch(e){notice(e.message);}
  finally{saving=false;status();}
};
async function job(){
  try{
    const j=await api("/job");
    busy=Boolean(j.busy);status();
    if(busy){
      $("state").textContent="渲染中 "+j.done+" / "+j.total;
      setTimeout(job,2200);
    }else if(j.error)notice(j.error);
    else if(j.id && !dirty()){
      const a=document.createElement("a");a.textContent="查看新版本 ↗";
      a.href=editor(j.id,Number($("time").value)/25);
      if(embedded){a.target="_top";a.href+="&mode=cut";}
      $("state").replaceChildren(a);
      if(Object.keys(j.review).length)notice("光影复核提示 · "+Object.keys(j.review).join("、"));
    }
  }catch(e){notice(e.message);}
}
$("render").onclick=()=>$("create").showModal();
$("cancel").onclick=()=>$("create").close();
$("form").onsubmit=async e=>{
  e.preventDefault();
  $("create").close();busy=true;status();
  try{await api("/render",{revision:data.revision,name:$("name").value.trim()});await job();}
  catch(e){busy=false;status();notice(e.message);}
};
addEventListener("beforeunload",e=>{if(data&&saved&&dirty()){e.preventDefault();e.returnValue=true;}});
try{
  $("back").href=editor(project,Number(query.get("t"))||0);
  data=await api();
  saved=snapshot();$("title").textContent=data.title;
  document.querySelector("main").hidden=false;
  data.shots.forEach((s,i)=>$("shots").add(new Option(pad(i+1)+" / "+data.shots.length+"　"+s.title,i)));
  axis=shotAxis({shots:data.shots,assets:data.assets,query:qs,tc,jump(i,frame,delay=0){
    if(i!==$("shots").selectedIndex)return selectShot(i,frame/25,delay);
    $("time").value=frame;
    requestPreview(delay);
  }});
  const time=Number(query.get("t"))||0;
  if(embedded)$("axis-toggle").click();
  const i=data.shots.findIndex(s=>s.start<=time && time<s.end);
  receiving=embedded;
  selectShot(i<0?0:i,i<0?undefined:time);
  receiving=false;
  if(embedded)parent.postMessage({type:"grade-ready"},location.origin);
  await job();
}catch(e){notice(e.message);$("state").textContent="未就绪";}

