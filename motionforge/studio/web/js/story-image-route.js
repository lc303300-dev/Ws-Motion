// Count requested outputs, including several versions of the same shot.
export const cliPermission="codex-cli-builtin-images";
export const useCli=total=>total>=2;
export const routeLabel=(total,limit)=>useCli(total)?
  "Codex CLI · "+(limit?"最多 "+Math.min(total,limit)+" 张同时生成":"并行生成"):"当前对话 · 内置生图";

// Keep the draft in its own tab. The settings link never grants access or submits.
export function imageAccess(project,changed){
  const link=document.createElement("a"),life=new AbortController();
  link.href="/settings?"+new URLSearchParams({project})+"#codex";
  link.className="image-access";
  link.target="_blank";link.rel="noopener";link.hidden=true;
  let active=false,serial=0,blocked="",checking=false;
  async function refresh(){
    if(!active||life.signal.aborted)return;
    const id=++serial;
    checking=true;blocked="正在检测 Codex CLI…";link.hidden=true;
    try{
      const response=await fetch("/api/settings/apps/codex",{method:"POST",signal:life.signal});
      if(!response.ok)throw new Error();
      const data=await response.json();
      if(id!==serial||life.signal.aborted)return;
      blocked=data.enabled===false?"开启 Codex CLI 后可批量生图。":
        data.enabled&&data.status==="已就绪"?"":data.detail||"Codex CLI 暂不可用。";
      link.textContent=data.enabled===false?"去设置开启":"检查设置";
    }catch{
      if(id!==serial||life.signal.aborted)return;
      blocked="未能检测 Codex CLI。";link.textContent="检查设置";
    }
    checking=false;link.hidden=!blocked;changed();
  }
  function recheck(){
    if(active&&!checking){void refresh();changed();}
  }
  addEventListener("focus",recheck,{signal:life.signal});
  addEventListener("storage",event=>{
    if(event.key==="motion.codex.images"&&active){void refresh();changed();}
  },{signal:life.signal});
  return {link,close:()=>life.abort(),check(needed){
    if(active!==needed){
      active=needed;
      if(active)void refresh();
      else{++serial;checking=false;link.hidden=true;blocked="";}
    }
    return blocked;
  }};
}

export async function stopQueue(api,round,control,notify){
  if(!round||control.disabled)return;
  control.disabled=true;
  try{
    const r=await api("story/images/stop",{},{key:round.id});
    notify(r.stopping?"已停止排队，正在生成的图片会继续返回。":r.interrupted!=null?
      "保留已归档的 "+r.finished+" 张，结束 "+r.interrupted+" 个未完成项。":"这批已结束，请核对返回的图片。");
  }catch(error){
    control.disabled=false;
    notify(error.message,true);
  }
}
