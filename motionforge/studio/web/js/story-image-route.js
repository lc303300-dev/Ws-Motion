// Count requested outputs, including several versions of the same shot.
export const cliPermission="codex-cli-builtin-images";
export const useCli=total=>total>=2;
export const routeLabel=(total,limit)=>useCli(total)?
  "Codex CLI · "+(limit?"最多 "+Math.min(total,limit)+" 张同时生成":"并行生成"):"当前对话 · 内置生图";

export async function stopQueue(api,round,control,notify){
  if(!round||control.disabled)return;
  control.disabled=true;
  try{
    const r=await api("story/images/stop",{},{key:round.id});
    notify(r.stopping?"已停止排队，正在生成的图片会继续返回。":"这批已结束，请核对返回的图片。");
  }catch(error){
    control.disabled=false;
    notify(error.message,true);
  }
}
