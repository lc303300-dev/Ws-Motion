// Per-layer, non-destructive effect. A single stacked video keeps both views frame-locked.
export function neuralPanel({ api, commit, projectId, stop, current }) {
  const $ = key => document.getElementById("nr" + (key ? "-" + key : ""));
  const dialog=$(), video=$("video"), canvas=$("canvas"), ctx=canvas.getContext("2d");
  const fields=["passes","strength","tone","structure","original","profile","style","flow"];
  const presets={
    material:[1,1,0.15,1,0,"b",0,"High"],
    natural:[1,.85,.55,.8,.1,"b",0,"High"],
    cinema:[2,.7,.8,.7,.2,"b",0,"High"],
    detail:[3,.6,.6,.8,.15,"b",0,"High"],
  };
  let session, result, active, frameId;
  for (const [name,title,min,max] of [
    ["strength","增强强度",.05,2],["tone","局部光调",0,1],
    ["structure","表面结构",0,1],["original","原片混合",0,.95],
  ]) {
    const label=document.createElement("label");
    label.innerHTML=`${title}<output id="nr-${name}-out"></output><input type="range" id="nr-${name}" min="${min}" max="${max}" step="0.05">`;
    $("sliders").append(label);
  }
  function values() {
    return Object.fromEntries(fields.map(k=>[k,["profile","flow"].includes(k)?$(k).value:Number($(k).value)]));
  }
  function reset() {
    result=null;
    $("apply").disabled=true;
    video.pause();
    video.removeAttribute("src");
    video.load();
    $("play").disabled=$("wipe").disabled=$("center").disabled=true;
    $("placeholder").hidden=false;
    ctx.clearRect(0,0,canvas.width,canvas.height);
    for (const k of ["strength","tone","structure","original"]) $(k+"-out").value=Math.round($(k).value*100)+"%";
  }
  function setControls(data) {
    fields.forEach((k,i)=>$(k).value=data[i]);
    $("preset").value=Object.keys(presets).find(k=>presets[k].every((v,i)=>v===data[i])) || "custom";
    reset();
  }
  function status(message,error=false) {
    $("status").textContent=message;
    $("status").dataset.error=String(error);
  }
  function instructions() {
    status("按原始素材时间预览，整段渲染覆盖源视频全长。拖动滑块查看细节。");
  }
  $("preset").onchange=()=>{
    const p=presets[$("preset").value];
    if (p) {setControls(p);instructions();}
  };
  $("fields").oninput=()=>{ $("preset").value="custom"; reset(); instructions(); };
  function busy(value) {
    for (const id of ["frame","clip","full","close","fields","preset","restore"]) $(id).disabled=value;
    $("cancel").hidden=!value;
    $("cancel").disabled=false;
  }
  function paint() {
    if (!video.videoWidth || video.readyState<2) return;
    const w=canvas.width,h=canvas.height,x=Math.round(w*Number($("wipe").value)/100);
    if (x) ctx.drawImage(video,0,0,x,h,0,0,x,h);
    if (x<w) ctx.drawImage(video,w+x,0,w-x,h,x,0,w-x,h);
    if (x>0 && x<w) {
      ctx.fillStyle="#a7ffeb";
      ctx.fillRect(x,0,Math.max(1,w/760),h);
    }
  }
  function tick() {
    paint();
    if (!video.paused) frameId=requestAnimationFrame(tick);
  }
  video.onloadeddata=()=>{
    canvas.width=video.videoWidth/2;
    canvas.height=video.videoHeight;
    $("placeholder").hidden=true;
    $("wipe").disabled=$("center").disabled=false;
    $("play").disabled=video.duration<.03;
    paint();
  };
  video.onerror=()=>{if (video.hasAttribute("src")) status("对比视频解码失败",true);};
  video.onplay=()=>{ $("play").textContent="暂停"; tick(); };
  video.onpause=()=>{ $("play").textContent="播放"; cancelAnimationFrame(frameId); };
  $("play").onclick=()=>video.paused?video.play():video.pause();
  $("wipe").oninput=paint;
  $("center").onclick=()=>{ $("wipe").value=50; paint(); };
  async function render(mode) {
    reset(); busy(true);
    status("正在提交…");
    try {
      const job=await api("neural",{mode,layer:session.layer.id,revision:session.project.revision,
        time:session.time,settings:values()});
      active=job.id;
      let state;
      do {
        await new Promise(resolve=>setTimeout(resolve,500));
        state=await api("neural/"+active);
        status(state.message,state.status==="failed");
      } while (state.status==="running");
      if (state.status!=="ready") return;
      result=state.data;
      const query=projectId==null?"":"?"+new URLSearchParams({project:projectId});
      video.src="/api/neural/"+active+"/compare"+query;
      $("apply").disabled=!result.asset;
      status(`${state.message} · ${result.width}×${result.height} · ${result.fps.toFixed(2)} fps · ${result.frames} 帧 · 对比从源片 ${result.start.toFixed(2)} 秒开始`);
    } catch(e) { status(e.message,true); }
    finally { active=null; busy(false); }
  }
  for (const k of ["frame","clip","full"]) $(k).onclick=()=>render(k);
  $("cancel").onclick=async()=>{
    if (!active) return;
    try { $("cancel").disabled=true; await api("neural/"+active+"/cancel",{}); }
    catch(e) {status(e.message,true);}
  };
  async function change(restore) {
    const {project,layer,index}=session;
    const assets=project.spec.assets;
    const assetId=restore?assets[layer.assetId].neural.sourceId:result.assetId;
    const path="/compositions/main/layers/"+index;
    const ops=[{op:"test",path:path+"/id",value:layer.id},{op:"test",path:path+"/assetId",value:layer.assetId}];
    if (!restore && !assets[assetId]) ops.push({op:"add",path:"/assets/"+assetId,value:result.asset});
    ops.push({op:"replace",path:path+"/assetId",value:assetId});
    try {
      await commit(ops,"spec/patch",{revision:project.revision,rethrow:true,message:restore?"已恢复原片":"已应用神经渲染"});
      dialog.close();
    } catch(e) {status(e.message,true);}
  }
  $("apply").onclick=()=>change(false);
  $("restore").onclick=()=>change(true);
  $("open").onclick=()=>{
    session=current();
    const {layer,project}=session;
    if (layer?.type!=="video") return;
    stop();
    const receipt=project.spec.assets[layer.assetId].neural;
    $("restore").hidden=!receipt;
    $("name").textContent=layer.name || layer.id;
    setControls(receipt?fields.map(k=>receipt.settings[k]):presets.material);
    $("wipe").value=50; busy(false); instructions();
    dialog.showModal();
  };
  dialog.oncancel=e=>{if ($("close").disabled) e.preventDefault();};
  $("close").onclick=()=>dialog.close();
  dialog.onclose=reset;
  return {update(layer,spec) {
    const button=$("open");
    button.hidden=layer?.type!=="video";
    if (!button.hidden) {
      const settings=spec.assets[layer.assetId]?.neural?.settings;
      button.textContent=settings?"AI 神经渲染 · 已应用 "+settings.passes+" 遍":"AI 神经渲染";
    }
  }};
}
