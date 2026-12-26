// Drag feedback extrapolates the low/high frequency changes measured in the
// last real pair. Only show it while waiting for a new model frame.
function draftRenderer(pair) {
  const scale = Math.min(1, 640 / Math.max(pair.width/2, pair.height));
  const w = Math.round(pair.width/2*scale), h = Math.round(pair.height*scale);
  const temp = document.createElement("canvas");
  temp.width=w; temp.height=h;
  const c = temp.getContext("2d",{willReadFrequently:true});
  function pixels(side, filter) {
    c.filter=filter;
    c.drawImage(pair,side*pair.width/2,0,pair.width/2,pair.height,0,0,w,h);
    return c.getImageData(0,0,w,h).data;
  }
  const a=pixels(0,"none"), b=pixels(1,"none");
  const lowA=pixels(0,"blur(5px)"), lowB=pixels(1,"blur(5px)");
  const output=c.createImageData(w,h), out=output.data;
  return (base, target)=>{
    const gain=target.strength/base.strength;
    const tone=gain*(1+target.tone-base.tone);
    const detail=gain*(1+target.structure-base.structure);
    for (let i=0;i<out.length;i+=4) {
      for (let j=i;j<i+3;j++) {
        out[j]=a[j]+detail*(b[j]-a[j])+(tone-detail)*(lowB[j]-lowA[j]);
      }
      out[i+3]=255;
    }
    c.putImageData(output,0,0);
    return temp;
  };
}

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
  let session, result, frameId, original, comparison, playingFrame = false;
  const after = dialog.querySelector(".nr-after");
  function imageURL(path, params = {}) {
    const query = new URLSearchParams(params);
    if (projectId != null) query.set("project", projectId);
    return "/api/neural/" + path + "?" + query;
  }
  async function bitmap(url) {
    const response = await fetch(url, {cache:"no-store"});
    if (!response.ok) throw new Error((await response.json()).detail || "无法读取预览");
    return createImageBitmap(await response.blob());
  }
  function showOriginal() {
    after.hidden = true;
    $("placeholder").hidden = !!original;
    $("placeholder").textContent = "正在读取原片…";
    if (!original) { ctx.clearRect(0, 0, canvas.width, canvas.height); return; }
    canvas.width = original.width;
    canvas.height = original.height;
    ctx.drawImage(original, 0, 0);
  }
  async function loadOriginal(owner) {
    try {
      const image = await bitmap(imageURL("source-frame", {
        layer:owner.layer.id, revision:owner.project.revision, time:owner.time,
      }));
      if (session !== owner) { image.close(); return; }
      original = image;
      if (!comparison) showOriginal();
    } catch (error) {
      if (session === owner && !comparison) $("placeholder").textContent = error.message;
    }
  }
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
  const wipe=$("wipe"), compare=$("compare"), divider=$("divider");
  const cache=new Map();
  let lastLive, draft, draftFrame, drag, wanted, running, timer, displayedKey;
  function outputs() {
    for (const k of ["strength","tone","structure","original"]) $(k+"-out").value=Math.round($(k).value*100)+"%";
  }
  function setControls(data) {
    fields.forEach((k,i)=>$(k).value=data[i]);
    $("preset").value=Object.keys(presets).find(k=>presets[k].every((v,i)=>v===data[i])) || "custom";
    outputs();
  }
  function status(message,error=false) {
    $("status").textContent=message;
    $("status").dataset.error=String(error);
  }
  function busy(value) {
    for (const id of ["clip","full","close","fields","preset","restore"]) $(id).disabled=value;
    $("cancel").hidden=!value;
    $("cancel").disabled=false;
  }
  function fitCompare() {
    if (!comparison) return;
    const box=canvas.getBoundingClientRect();
    const scale=Math.min(box.width/canvas.width,box.height/canvas.height);
    compare.style.width=canvas.width*scale+"px";
    compare.style.height=canvas.height*scale+"px";
  }
  new ResizeObserver(fitCompare).observe(canvas);
  function paint() {
    if (!comparison) return;
    const source = playingFrame && video.readyState >= 2 ? video : comparison;
    const w=canvas.width,h=canvas.height,x=Math.round(w*Number(wipe.value)/100);
    const live=comparison===lastLive?.image;
    const mix=live?Number($("original").value):0;
    const left=mix?w:x;
    if (left) ctx.drawImage(source,0,0,left,h,0,0,left,h);
    if (x===w) return;
    ctx.globalAlpha=1-mix;
    if (live && draftFrame) {
      const dx=x/w*draftFrame.width;
      ctx.drawImage(draftFrame,dx,0,draftFrame.width-dx,draftFrame.height,x,0,w-x,h);
    } else {
      ctx.drawImage(source,w+x,0,w-x,h,x,0,w-x,h);
    }
    ctx.globalAlpha=1;
  }
  function moveDivider() {
    divider.style.left=wipe.value+"%";
    paint();
  }
  wipe.oninput=moveDivider;
  $("center").onclick=()=>{wipe.value=50; moveDivider();};
  function slide(event) {
    if (event.pointerId!==drag?.id) return;
    const box=compare.getBoundingClientRect();
    if (box.width) wipe.value=100*(event.clientX-box.left-drag.offset)/box.width;
    moveDivider();
  }
  compare.onpointerdown=e=>{
    if (e.button!==0 || drag || !e.isPrimary) return;
    e.preventDefault();
    const grip=divider.getBoundingClientRect();
    drag={id:e.pointerId,offset:divider.contains(e.target)?e.clientX-grip.left-grip.width/2:0};
    compare.setPointerCapture(e.pointerId);
    compare.classList.add("dragging");
    slide(e);
  };
  compare.onpointermove=slide;
  compare.onpointerup=slide;
  compare.onlostpointercapture=compare.onpointercancel=()=>{
    drag=null;
    compare.classList.remove("dragging");
  };
  function display(image) {
    comparison=image;
    if (!image) {
      compare.hidden=wipe.disabled=$("center").disabled=true;
      showOriginal();
      return;
    }
    if (canvas.width!==image.width/2) canvas.width=image.width/2;
    if (canvas.height!==image.height) canvas.height=image.height;
    $("placeholder").hidden=true;
    after.hidden=compare.hidden=wipe.disabled=$("center").disabled=false;
    fitCompare();
    moveDivider();
  }
  function clearVideo() {
    if (comparison && comparison!==lastLive?.image) comparison.close();
    comparison=null;
    result=null;
    $("apply").disabled=$("play").disabled=true;
    playingFrame=false;
    if (video.hasAttribute("src")) {
      cancelAnimationFrame(frameId);
      video.pause();
      video.removeAttribute("src");
      video.load();
    }
    $("play").textContent="播放";$("play").dataset.icon="play";
  }
  function tick() {
    if (!comparison || video.paused) return;
    playingFrame=true;
    paint();
    if (!video.paused) frameId=requestAnimationFrame(tick);
  }
  video.onloadeddata=()=>{
    if (comparison) $("play").disabled=false;
  };
  video.onerror=()=>{if (video.hasAttribute("src")) {
    playingFrame=false;
    $("play").disabled=true;
    paint();
    status("对比视频解码失败，已保留首帧对比",true);
  }};
  video.onplaying=()=>{ cancelAnimationFrame(frameId); $("play").textContent="暂停";$("play").dataset.icon="pause"; tick(); };
  video.onpause=()=>{ $("play").textContent="播放";$("play").dataset.icon="play"; cancelAnimationFrame(frameId); };
  $("play").onclick=()=>video.paused?video.play():video.pause();
  // Serialize work on the single GPU. Only the most recent request may paint.
  function cancelJob(job) {
    if (!job || job.cancelled) return;
    job.cancelled=true;
    if (job.id) void api("neural/"+job.id+"/cancel",{}).catch(()=>{});
  }
  function schedule(mode,settings,key,delay) {
    clearTimeout(timer);
    wanted={mode,settings,key,owner:session};
    timer=setTimeout(()=>{
      timer=null;
      if (running) cancelJob(running);
      else void runNext();
    },delay);
  }
  function useLive(entry) {
    displayedKey=entry.key;
    lastLive=entry;
    draft=draftFrame=null;
    cache.delete(entry.key);
    cache.set(entry.key,entry);
    // Bound decoded frames to about 80 MiB even for large sources.
    let pixels=0;
    for (const [index,item] of [...cache.values()].reverse().entries()) {
      pixels+=item.image.width*item.image.height;
      if (item!==entry && (pixels>20_000_000 || index>=8)) {
        cache.delete(item.key);
        item.image.close();
      }
    }
    after.textContent="增强";
    display(entry.image);
    status(`实时单帧 · ${entry.data.width}×${entry.data.height} · 源片 ${entry.data.start.toFixed(2)} 秒 · 拖动画面中线对比`);
  }
  let drawId;
  function preview(delay=0) {
    if (!session) return;
    outputs();
    const settings=values();
    settings.original=0; // Mixed on the canvas, including while a job is running.
    const key=JSON.stringify(settings);
    $("retry").hidden=true;
    cancelAnimationFrame(drawId);
    if (result) {
      clearVideo();
      display(lastLive?.image);
    }
    if (cache.has(key)) {
      clearTimeout(timer);
      timer=wanted=null;
      cancelJob(running);
      if (displayedKey===key) {
        drawId=requestAnimationFrame(paint);
      } else useLive(cache.get(key));
      return;
    }
    displayedKey=null;
    const base=lastLive?.settings;
    const approximate=base && ["strength","tone","structure"].some(k=>base[k]!==settings[k]);
    after.textContent=approximate?"快速预览":base?"上次结果":"增强";
    status((approximate?"快速预览 · ":"")+"正在计算当前帧…");
    drawId=requestAnimationFrame(()=>{
      draftFrame=null;
      if (approximate) {
        draft ??= draftRenderer(lastLive.image);
        draftFrame=draft(base,settings);
      }
      paint();
    });
    if (wanted?.key===key && (timer===null || delay)) return;
    schedule("live",settings,key,delay);
  }
  $("preset").onchange=()=>{
    const p=presets[$("preset").value];
    if (p) {setControls(p); preview();}
  };
  $("fields").oninput=e=>{
    $("preset").value="custom";
    preview(e.target.type==="range"?160:0);
  };
  $("fields").onchange=e=>{if (e.target.type==="range") preview();};
  $("retry").onclick=()=>preview();
  async function runNext() {
    if (!wanted || running || timer!==null) return;
    const job=running=wanted;
    const {mode,owner,settings}=job;
    const live=mode==="live";
    try {
      const response=await api("neural",{mode,layer:owner.layer.id,revision:owner.project.revision,
        time:owner.time,settings});
      job.id=response.id;
      const path="neural/"+job.id;
      if (job.cancelled) await api(path+"/cancel",{});
      let state;
      do {
        await new Promise(resolve=>setTimeout(resolve,live?90:400));
        state=await api(path);
        if (job===wanted && !live) status(state.message,state.status==="failed");
      } while (state.status==="running");
      if (job!==wanted || job.cancelled) return;
      if (state.status!=="ready") throw new Error(state.message);
      const pair=job.id+"/compare";
      const image=await bitmap(imageURL(pair,{still:true}));
      if (job!==wanted || job.cancelled) { image.close(); return; }
      cancelAnimationFrame(drawId);
      if (live) {
        useLive({image,settings,key:job.key,data:state.data});
      } else {
        result=state.data;
        displayedKey=draftFrame=null;
        after.textContent="增强";
        display(image);
        if (result.duration*result.fps>1.5) video.src=imageURL(pair);
        $("apply").disabled=!result.asset;
        status(`${state.message} · ${result.width}×${result.height} · ${result.fps.toFixed(2)} fps · ${result.frames} 帧 · 对比从源片 ${result.start.toFixed(2)} 秒开始`);
      }
    } catch(e) {
      if (job===wanted) {
        status(e.message,true);
        $("retry").hidden=!live && !!displayedKey;
      }
    } finally {
      running=null;
      if (job===wanted) {
        wanted=null;
        if (!live) busy(false);
        if (job.cancelled) {
          if (!displayedKey) preview();
          else status("已取消");
        }
      }
      void runNext();
    }
  }
  for (const mode of ["clip","full"]) $(mode).onclick=()=>{
    busy(true);
    $("retry").hidden=true;
    cancelAnimationFrame(drawId);
    clearVideo();
    display(lastLive?.image);
    status("正在准备渲染…");
    schedule(mode,values(),null,0);
  };
  $("cancel").onclick=()=>{
    $("cancel").disabled=true;
    if (wanted===running) cancelJob(running);
    else {
      clearTimeout(timer);
      timer=wanted=null;
      busy(false);
      preview();
    }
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
    wipe.value=50; busy(false); display(null);
    dialog.showModal();
    void loadOriginal(session);
    preview();
  };
  dialog.oncancel=e=>{if ($("close").disabled) e.preventDefault();};
  $("close").onclick=()=>dialog.close();
  dialog.onclose=()=>{
    session=null;
    original?.close();
    original=null;
    clearTimeout(timer);
    cancelAnimationFrame(drawId);
    timer=wanted=drag=null;
    compare.classList.remove("dragging");
    cancelJob(running);
    clearVideo();
    for (const item of cache.values()) item.image.close();
    cache.clear();
    lastLive=draft=draftFrame=displayedKey=null;
    display(null);
  };
  return {update(layer,spec) {
    const button=$("open");
    button.hidden=layer?.type!=="video";
    if (!button.hidden) {
      const settings=spec.assets[layer.assetId]?.neural?.settings;
      button.textContent=settings?"AI 神经渲染 · 已应用 "+settings.passes+" 遍":"AI 神经渲染";
    }
  }};
}
