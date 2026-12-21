import {sample,header} from "./three-sync.js";
import * as T from "three";
import { api, projectId } from "./ws.js?v=7";
import { Stage, poseAt } from "./three-render.js";

const $ = id => document.getElementById(id);
const query = projectId === null ? "" : "?" + new URLSearchParams({project:projectId});
const names = {box:"圆角方块",sphere:"球体",torus:"圆环",knot:"扭结",cylinder:"圆柱",crystal:"晶体",particles:"粒子球"};
const camera = () => ({yaw:12,pitch:12,distance:5.7,fov:36,orbit:0,target:[0,0,0],keys:[]});
const lighting = () => ({direction:-40,strength:3,environment:1,color:"#ffead2",exposure:1});
const make = (kind,props={}) => ({kind,name:names[kind] || "模型",color:"#65b5bf",position:[0,0,0],
  rotation:[0,0,0],spin:[0,30,0],scale:1,metalness:.72,roughness:.24,visible:true,override:false,keys:[],clip:-1,...props,anchorId:props.anchorId || crypto.randomUUID()});
function preset(name) {
  if (name==="empty") return [];
  if (name==="studio") return [
    make("box",{name:"展品",color:"#b6cbd3",rotation:[0,28,0],position:[0,.26,0],scale:.84}),
    make("cylinder",{name:"底座",color:"#474f67",position:[0,-1.82,0],scale:1.5,rotation:[0,0,0],spin:[0,0,0]})
  ];
  if (name==="orbit") return [
    make("crystal",{color:"#7aabff",scale:.68,spin:[12,30,0]}),
    make("torus",{color:"#f5b474",rotation:[65,0,12],spin:[10,23,0]}),
    make("particles",{color:"#8fcfff",scale:1.36,spin:[0,-8,0]})
  ];
  return [make("knot",{rotation:[12,0,20],spin:[12,26,6],color:"#59bebe"}),
          make("torus",{name:"金色轨道",color:"#ecb577",scale:1.36,rotation:[54,0,-30],spin:[-8,16,11]})];
}

let doc, stage, scene, id, index=0, fps, width, height, frame=0, dirty=false, busy=false;
let playStart=null, socket=null, drag=null, queued=false, settle;
const current = () => scene.objects[index];
const seconds = () => frame/fps;
const count = () => Math.max(1,Math.ceil(scene.duration*fps-1e-9));
const channel = () => $("channel").value==="camera" ? scene.camera : current();
const localKey = (obj=channel()) => obj?.keys.find(k => Math.round(k.t*fps)===frame);
const uuid = () => crypto.randomUUID();
function status(message,error=false) {
  $("status").textContent = message;
  $("status").dataset.error = error;
}
function fail(error) { status(error.message || String(error),true); }
function change() {
  dirty=true;
  status("场景已修改 · 烘焙后更新主时间轴");
  schedule();
}
function setBusy(value) {
  busy=value;
  document.body.classList.toggle("busy",value);
  for (const el of document.querySelectorAll("aside,.tools,#transport")) el.inert=value;
  $("save").disabled=$("bake").disabled=value;
}
async function action(fn) {
  if (busy) return;
  stop();
  setBusy(true);
  try { await fn(); }
  catch (error) { fail(error); }
  finally { setBusy(false); schedule(); }
}
function fit() {
  const area=$("viewport"), ratio=Math.min(area.clientWidth/width,area.clientHeight/height);
  $("view").style.width=Math.max(1,width*ratio)+"px";
  $("view").style.height=Math.max(1,height*ratio)+"px";
}
function draw() {
  const scale=drag ? .25 : Number($("quality").value);
  stage.draw(scene,seconds(),Math.max(1,Math.round(width*scale)),Math.max(1,Math.round(height*scale)));
  $("clock").value=seconds().toFixed(2)+" / "+scene.duration.toFixed(2)+" s";
  $("time").value=frame;
  keyButtons();
}
function keyButtons() {
  $("unkey").disabled=!localKey();
  $("key").textContent=localKey()?"◆ 已有关键帧":"◇ 添加关键帧";
  $("key").disabled=!channel() || !!localKey();
}
function schedule() {
  if (queued) return;
  queued=true;
  requestAnimationFrame(now=>{
    queued=false;
    if (!stage || !scene || busy) return;
    if (playStart!==null) frame=Math.max(0,Math.floor((now-playStart)/1000*fps))%count();
    try { draw(); } catch (e) { playStart=null;fail(e); }
    if (playStart!==null) schedule();
  });
}
function stop() {
  if (playStart===null) return;
  playStart=null;
  $("play").textContent="▶ 播放";
  controls();
}
function seek(n) {
  stop();
  frame=Math.max(0,Math.min(count()-1,n));
  controls();
  schedule();
}
function keyPose(obj) {
  let key=localKey(obj);
  if (!key) {
    const pose=poseAt(obj,seconds());
    key={t:seconds(),ease:"smooth"};
    for (const k of (obj===scene.camera ? ["target","yaw","pitch","distance","fov"] : ["position","rotation","scale"]))
      key[k]=structuredClone(pose[k]);
    obj.keys.push(key);
    obj.keys.sort((a,b)=>a.t-b.t);
  }
  return key;
}
function marks() {
  keyButtons();
  $("time").max=count()-1;
  $("keys").replaceChildren();
  for (const k of channel()?.keys || []) {
    const n=Math.round(k.t*fps);
    if (n>=count()) continue;
    const b=document.createElement("button");
    b.title="跳至 "+k.t.toFixed(3)+" 秒";
    b.style.left=(100*n/Math.max(1,count()-1))+"%";
    b.onclick=()=>seek(n);
    $("keys").append(b);
  }
}

function controls() {
  const closed=new Set([...document.querySelectorAll("details:not([open])")].map(d=>d.dataset.title));
  const host=$("params");
  host.replaceChildren();
  const obj=current();
  let section;
  function group(title) {
    section=document.createElement("details");
    section.open=!closed.has(title);
    section.dataset.title=title;
    const summary=document.createElement("summary");
    summary.textContent=title;
    section.append(summary); host.append(section);
  }
  function field(title,object,key,type="number",min=-10000,max=10000,step=.1) {
    const label=document.createElement("label");
    label.textContent=title;
    const pose=(object===obj && ["position","rotation","scale"].includes(key))
      || (object===scene.camera && key!=="orbit");
    const from=pose ? poseAt(object,seconds()) : object;
    const vector=Array.isArray(from[key]);
    const row=document.createElement("div");
    if (vector) row.className="vector";
    const values=vector ? from[key] : [from[key]];
    values.forEach((value,j)=>{
      const select=Array.isArray(type);
      const input=document.createElement(select?"select":"input");
      if (select) for (const [v,text] of type) input.add(new Option(text,v));
      else input.type=type;
      if (type==="number") {
        input.min=min; input.max=max; input.step=step;
        input.value=Number(value.toFixed(4));
      } else if (type==="checkbox") input.checked=value;
      else input.value=value;
      if (type==="text") input.maxLength=100;
      input.oninput=()=>{
        stop();
        let v=type==="checkbox" ? input.checked : input.value;
        if (type==="number" || key==="clip") {
          if (v==="" || !Number.isFinite(+v) || +v<min || +v>max) return;
          v=+v;
        }
        if (type==="text" && !v.trim()) return;
        const dest=pose && object.keys.length ? keyPose(object) : object;
        if (vector) dest[key][j]=v; else dest[key]=v;
        if (key==="name" || key==="color" || key==="visible") objects();
        marks(); change();
      };
      if (type==="number" || type==="text") input.onchange=()=>{
        const now=(pose?poseAt(object,seconds()):object)[key];
        input.value=vector?now[j]:now;
      };
      row.append(input);
    });
    label.append(row); section.append(label);
  }
  if (obj) {
    group("物体 · "+(names[obj.kind]||"GLB"));
    field("名称",obj,"name","text");
    field("显示",obj,"visible","checkbox");
    field("位置  X / Y / Z",obj,"position");
    field("旋转  X / Y / Z  (°)",obj,"rotation","number",-10000,10000,1);
    field("等比缩放",obj,"scale","number",.001,100,.05);
    field("自转  X / Y / Z  (°/秒)",obj,"spin","number",-10000,10000,1);
    if (localKey(obj)) field("下一段缓动",localKey(obj),"ease",[["smooth","平滑"],["linear","线性"],["hold","保持"]]);
    const clips=stage.nodes[index]?.clips;
    if (clips?.length) field("模型内置动画",obj,"clip",[[-1,"静止"],...clips.map((c,i)=>[i,c.name || "动画 "+(i+1)])]);
    group("材质");
    if (obj.kind==="glb") field("覆盖原始材质",obj,"override","checkbox");
    field("颜色",obj,"color","color");
    if (obj.kind!=="particles") {
      field("金属度",obj,"metalness","number",0,1,.05);
      field("粗糙度",obj,"roughness","number",0,1,.05);
    }
  }
  const c=scene.camera, l=scene.lighting;
  group("摄影机");
  field("水平角 (°)",c,"yaw");
  field("俯仰角 (°)",c,"pitch","number",-89,89);
  field("距离",c,"distance","number",.1,500);
  field("视场角 (°)",c,"fov","number",5,120,1);
  field("环绕速度 (°/秒)",c,"orbit");
  field("目标点 X / Y / Z",c,"target");
  if (localKey(c)) field("镜头缓动",localKey(c),"ease",[["smooth","平滑"],["linear","线性"],["hold","保持"]]);
  group("灯光");
  field("主光颜色",l,"color","color");
  field("主光方位 (°)",l,"direction");
  field("主光强度",l,"strength","number",0,30);
  field("环境光",l,"environment","number",0,10);
  field("曝光",l,"exposure","number",.01,10);
  marks();
}

function objects() {
  $("objects").replaceChildren();
  scene.objects.forEach((obj,i)=>{
    const b=document.createElement("button"), dot=document.createElement("i"), text=document.createElement("span");
    text.textContent=(obj.visible?"":"隐藏 · ")+obj.name;
    dot.style.background=obj.color;
    b.classList.toggle("active",i===index);
    b.append(dot,text);
    b.onclick=()=>{stop();index=i;objects();controls();schedule();};
    $("objects").append(b);
  });
  $("duplicate").disabled=$("remove").disabled=!current();
}
function menu() {
  $("scenes").replaceChildren();
  const items={...doc.spec.scenes3d,[id]:scene};
  for (const [key,s] of Object.entries(items)) $("scenes").add(new Option(s.name,key,false,key===id));
}
async function checkDLSS5() {
  const option=$("dlss5"), info=$("dlss5-info");
  try {
    const result=await api("three/dlss5");
    option.disabled=result.available!==true;
    info.hidden=!option.disabled;
    info.textContent=option.disabled ? result.message : "";
  } catch {
    option.disabled=true;
    info.textContent="无法检测 DLSS 5，仍可正常烘焙";
  }
  // Machine capability never overwrites the scene preference.
  option.checked=!option.disabled && scene.dlss5!==false;
  option.dataset.ready="true";
}
function refresh() {
  menu();
  $("dlss5").checked=!$("dlss5").disabled && scene.dlss5!==false;
  for (const k of ["name","start","duration"]) $(k).value=scene[k];
  objects(); controls(); fit(); schedule();
}
async function select(key) {
  const duration=doc.spec.compositions.main.duration;
  const start=Math.max(0,Math.min(duration-1/fps,Number(new URLSearchParams(location.search).get("t"))||0));
  const next=key?structuredClone(doc.spec.scenes3d[key]):{
    name:"三维场景 "+(Object.keys(doc.spec.scenes3d||{}).length+1),start,
    duration:Math.min(4,duration-start),objects:preset("knot"),camera:camera(),lighting:lighting()};
  next.dlss5 ??= true;
  next.camera.keys ??= [];
  next.objects=next.objects.map(obj=>make(obj.kind,obj));
  for (const obj of [next.camera,...next.objects]) for (const k of obj.keys) k.ease ??= "smooth";
  await stage.load(next.objects);
  id=key||uuid(); scene=next; index=frame=0; dirty=false;
  refresh();
  status(key?"已加载场景 · 调整后请重新烘焙":"未保存 · 可先调整物体和镜头");
}
async function save() {
  const scenes={...doc.spec.scenes3d,[id]:scene};
  doc=await api("spec/patch",{revision:doc.revision,operations:[{op:"add",path:"/scenes3d",value:scenes}]});
  dirty=false; menu(); status("源场景已保存 · 主时间轴保留上次烘焙结果");
}
async function add(obj) {
  if (scene.objects.length>=100) throw Error("单个场景最多 100 个物体");
  const node=await stage.create(obj);
  stage.nodes.push(node); stage.scene.add(node.group);
  scene.objects.push(obj); index=scene.objects.length-1;
  objects();controls();change();
}

async function bake() {
  await save();
  status("正在检查三维缓存…");
  $("progress").hidden=$("cancel").hidden=false;
  $("progress").value=0;
  const started=performance.now();
  try {
    const done=await new Promise((resolve,reject)=>{
      const ws=socket=new WebSocket((location.protocol==="https:"?"wss://":"ws://")+location.host+"/ws/three"+query);
      let plan;
      ws.onopen=()=>ws.send(JSON.stringify({scene:id,revision:doc.revision,sync:1}));
      ws.onclose=()=>reject(Error("烘焙连接已关闭，重新打开场景可检查入轨结果"));
      ws.onerror=()=>reject(Error("无法连接三维编码服务"));
      $("cancel").onclick=()=>{reject(Error("已取消烘焙"));ws.close();};
      ws.onmessage=async event=>{
        try {
          const msg=JSON.parse(event.data);
          if (msg.type==="error") throw Error(msg.detail);
          if (msg.type==="done") {resolve(msg);return;}
          if (msg.type==="ready") {
            plan=msg;
            $("progress").max=plan.frames;
          }
          const n=msg.count||0;
          $("progress").value=n;
          status(plan.dlss5Status+" · ProRes 4444 · "+n+" / "+plan.frames+" 帧");
          if (n===plan.frames) { $("cancel").disabled=true;return; }
          const rgba=await stage.draw(scene,n/plan.fps,plan.width,plan.height,true);
          if (plan.sync===1) {
            const anchors=new Map(stage.nodes.filter(n=>n.obj.visible).map(n=>[n.obj.anchorId,n.group]));
            ws.send(header(n,sample(stage.camera,anchors,plan)));
          }
          for (let p=0;p<rgba.length;p+=plan.chunk) {
            if (ws.readyState!==WebSocket.OPEN) return;
            ws.send(rgba.subarray(p,p+plan.chunk));
          }
        } catch (error) { reject(error); }
      };
    });
    doc.revision=done.revision;
    const elapsed=((performance.now()-started)/1000).toFixed(1);
    status((done.cached?"缓存命中":"烘焙完成")+" · 已入轨 · "+done.dlss5Status+" · "+(done.bytes/1048576).toFixed(2)+" MiB · "+elapsed+" 秒");
  } finally {
    socket?.close();socket=null;
    $("cancel").disabled=false;
    $("progress").hidden=$("cancel").hidden=true;
    stage.reset();
  }
}
function bind() {
  $("back").href="/"+query;
  $("save").onclick=()=>action(save);
  $("bake").onclick=()=>action(bake);
  $("dlss5").onchange=()=>{if (!$("dlss5").disabled) {scene.dlss5=$("dlss5").checked;change();}};
  $("new").onclick=()=>action(async()=>{ if (dirty) await save(); await select(); });
  $("scenes").onchange=()=>{
    const key=$("scenes").value;
    $("scenes").value=id;
    action(async()=>{ if (dirty) await save(); await select(key); });
  };
  for (const k of ["name","start","duration"]) $(k).onchange=()=>{
    const text=$(k).value.trim();
    if (!text || (k!=="name" && (!Number.isFinite(+text)||+text<0||(k==="duration" && +text===0)))) {
      $(k).value=scene[k];return;
    }
    scene[k]=k==="name"?text:Number(text);
    menu();seek(frame);change();
  };
  for (const [kind,name] of Object.entries(names)) $("shape").add(new Option(name,kind));
  $("add").onclick=()=>action(()=>add(make($("shape").value)));
  $("duplicate").onclick=()=>action(()=>{
    const copy=structuredClone(current());
    copy.name=(copy.name+" 副本").slice(0,100);
    for (const p of [copy,...copy.keys]) p.position[0]+=.4;
    return add(copy);
  });
  $("remove").onclick=()=>{
    stop();
    stage.release(stage.nodes.splice(index,1)[0]);
    scene.objects.splice(index,1); index=Math.max(0,index-1);
    objects(); controls(); change();
  };
  for (const b of document.querySelectorAll("[data-preset]")) b.onclick=()=>action(async()=>{
    if (dirty && !confirm("用预设替换当前物体、镜头和灯光？")) return;
    const models=preset(b.dataset.preset);
    await stage.load(models);
    scene.objects=models;scene.camera=camera();scene.lighting=lighting();index=frame=0;
    refresh();change();
  });
  $("glb").onclick=()=>$("file").click();
  $("file").onchange=()=>action(async()=>{
    const file=$("file").files[0];
    $("file").value="";
    if (!file) return;
    status("正在导入 "+file.name);
    const res=await fetch("/api/three/model"+query,{method:"POST",body:file});
    const payload=await res.json();
    if (!res.ok) throw Error(payload.detail);
    await add(make("glb",{name:file.name.slice(0,100),model:payload.model,spin:[0,0,0]}));
  });
  $("play").onclick=()=>{
    if (playStart!==null) return stop();
    playStart=performance.now()-seconds()*1000;
    $("play").textContent="Ⅱ 暂停"; schedule();
  };
  $("prev").onclick=()=>seek(frame-1);
  $("next").onclick=()=>seek(frame+1);
  $("time").oninput=()=>seek(Number($("time").value));
  $("channel").onchange=()=>{stop();controls();schedule();};
  $("key").onclick=()=>{stop();keyPose(channel());controls();change();};
  $("unkey").onclick=()=>{
    stop();
    const key=localKey(), obj=channel();
    if (!key) return;
    obj.keys.splice(obj.keys.indexOf(key),1);
    if (!obj.keys.length) {
      const {t,ease,...pose}=key;
      Object.assign(obj,pose);
    }
    controls(); change();
  };
  $("quality").onchange=schedule;
  $("grid").onclick=()=>$("view").classList.toggle("grid");
  $("reset").onclick=()=>{scene.camera=camera();controls();change();};
  const canvas=$("view");
  canvas.onpointerdown=e=>{
    if (busy) return;
    stop();
    canvas.setPointerCapture(e.pointerId);
    drag=[e.clientX,e.clientY];
  };
  canvas.onpointermove=e=>{
    if (!drag || busy) return;
    const c=scene.camera.keys.length ? keyPose(scene.camera) : scene.camera;
    c.yaw=(c.yaw-(e.clientX-drag[0])*.35)%360;
    c.pitch=T.MathUtils.clamp(c.pitch+(e.clientY-drag[1])*.35,-89,89);
    drag=[e.clientX,e.clientY];change();
  };
  canvas.onlostpointercapture=()=>{drag=null;controls();schedule();};
  canvas.onwheel=e=>{
    e.preventDefault();
    if (busy) return;
    stop();
    const c=scene.camera.keys.length ? keyPose(scene.camera) : scene.camera;
    c.distance=T.MathUtils.clamp(c.distance*Math.exp(e.deltaY*.001),.1,500);
    clearTimeout(settle);settle=setTimeout(controls,120);change();
  };
  canvas.ondblclick=e=>{
    if (busy) return;
    const bounds=canvas.getBoundingClientRect(), ray=new T.Raycaster();
    ray.setFromCamera({x:(e.clientX-bounds.left)*2/bounds.width-1,y:1-(e.clientY-bounds.top)*2/bounds.height},stage.camera);
    const hit=ray.intersectObjects(stage.nodes.filter(n=>n.obj.visible).map(n=>n.group),true)[0];
    if (!hit) return;
    let group=hit.object;
    while (group.parent && group.parent!==stage.scene) group=group.parent;
    index=stage.nodes.findIndex(n=>n.group===group);
    objects();controls();schedule();
  };
  new ResizeObserver(fit).observe($("viewport"));
  window.onbeforeunload=e=>{if (dirty || socket) {e.preventDefault();e.returnValue="";}};
}

async function init() {
  setBusy(true);
  doc=await api("project");
  fps=doc.spec.meta.fps || 30;
  ({width,height}=doc.spec.meta.renderCanvas);
  $("project").textContent=doc.spec.meta.title||doc.projectId;
  $("resolution").textContent=width+" × "+height+" · "+fps+" fps";
  $("back").href="/"+query;
  stage=new Stage($("view"),query);
  bind();
  const selected=new URLSearchParams(location.search).get("scene");
  const first=selected && Object.hasOwn(doc.spec.scenes3d||{},selected) ? selected : Object.keys(doc.spec.scenes3d||{})[0];
  try { await select(first); }
  catch (e) { await select();fail(e); }
  setBusy(false);schedule();
  checkDLSS5();
}
init().catch(fail);
