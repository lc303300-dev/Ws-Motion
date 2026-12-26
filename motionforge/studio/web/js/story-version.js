// A branch snapshots the project. Conversations and active generation stay with their origin.
export function saveVersion({api,source,open}){
  const dialog=document.createElement("dialog");
  dialog.className="story-version";
  dialog.setAttribute("aria-label","另存版本");
  dialog.innerHTML=`<form><strong>另存版本</strong><p></p>
    <label>新版本名称<input maxlength="48" placeholder="例如  原帧版 3" required autofocus></label>
    <p>复制当前画布、剪辑和动效。已有意见及生图请求留在发起它们的版本。原版不变。</p>
    <div role="status"></div><footer class="row"><button type="button" data-icon="close">取消</button><button class="primary" data-icon="versions">另存并打开</button></footer></form>`;
  document.body.append(dialog);
  const [cancel,submit]=dialog.querySelectorAll("button");
  const name=dialog.querySelector("input"),message=dialog.querySelector("[role=status]");
  const {revision,fingerprint}=source;
  dialog.querySelector("p").textContent=source.title+" · "+source.versionName+" · 修订 "+revision;
  dialog.querySelector("form").onsubmit=async event=>{
    event.preventDefault();
    if(submit.disabled)return;
    if(!name.value.trim()){message.textContent="请输入新版本名称。";return;}
    submit.disabled=cancel.disabled=name.disabled=true;
    try{
      const result=await api("versions",{name:name.value.trim(),revision,fingerprint});
      dialog.close();open(result.id);
    }catch(e){
      message.textContent=/changed|revision|冲突/i.test(e.message)?"工程已变化，请关闭后核对当前版本。":e.message;
      submit.disabled=cancel.disabled=name.disabled=false;
    }
  };
  cancel.onclick=()=>dialog.close();
  dialog.oncancel=e=>{if(submit.disabled)e.preventDefault();};
  dialog.onclose=()=>dialog.remove();
  dialog.showModal();
}
