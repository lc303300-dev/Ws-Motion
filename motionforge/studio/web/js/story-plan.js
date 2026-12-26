// A short, checked route into an empty canvas or an existing film.
export function planDialog({api,read,refresh,version,token,el,drama,done}){
  const data=read(), base={...version(),requestId:token(),mode:drama?"drama":"shots"};
  const dialog=el("dialog","story-plan");
  dialog.setAttribute("aria-label",drama?"导入短剧":"新建镜头");
  dialog.innerHTML=`<header class="row"><strong></strong><button data-icon="close" data-icon-only title="关闭" aria-label="关闭">关闭</button></header>
    <div class="row details"><input maxlength="120" aria-label="集名" placeholder="集名，例如 第 1 集">
      <input aria-label="人物" placeholder="人物，多个用顿号隔开（可选）"></div>
    <label class="story-lines"><span></span><textarea aria-label="镜头或执行表" maxlength="500000"></textarea></label>
    <label class="file">读取执行表文件<input type="file" accept=".md,.txt,text/plain"></label>
    <details><summary>逐镜提示词（可选）</summary><textarea maxlength="1500000" aria-label="短剧提示词" placeholder="已通过短剧检查的完整提示词"></textarea>
    <label class="file">读取提示词文件<input type="file" accept=".md,.txt,text/plain"></label></details>
    <div class="plan-output"></div><footer class="row"><small></small><button class="primary" data-icon="see">预览</button></footer>`;
  document.body.append(dialog);
  const q=s=>dialog.querySelector(s), [close,next]=dialog.querySelectorAll("button");
  const [episode,cast,sourceFile,promptFile]=dialog.querySelectorAll("input");
  const [content,prompts]=dialog.querySelectorAll("textarea");
  const status=q(".plan-output");
  q("strong").textContent=drama?"导入短剧":"新建镜头";
  q(".story-lines span").textContent=drama?"执行脚本中的 11 列任务表":"每行一个镜头，按剧情顺序排列";
  content.placeholder=drama?"粘贴完整执行脚本或下方读取本地文件":"清晨的港口\n她在等一艘船\n远处传来汽笛声";
  q(".details").hidden=q(".file").hidden=q("details").hidden=!drama;
  q("small").textContent=data.shots.length?"追加到现有镜头后。保留剪辑，不提交生成。":"建立画布计划，不提交生成。";
  if(!data.planned&&data.shots.length)q("small").textContent="保留现有镜头顺序，后续按计划排列。剪辑不变。";
  let confirmed=false,busy=false;
  function lock(value){
    busy=value;
    dialog.querySelectorAll("button,input,textarea").forEach(e=>e.disabled=value);
  }
  function changed(){
    confirmed=false;status.replaceChildren();next.textContent="预览";
    next.disabled=!content.value.trim()||drama&&!episode.value.trim();
  }
  dialog.oninput=changed;
  for(const [input,dest] of [[sourceFile,content],[promptFile,prompts]]){
    input.onchange=async()=>{
      const file=input.files[0];if(!file)return;
      lock(true);
      try{
        if(file.size>5e6)throw Error("文件过大，请只保留本集的内容。");
        dest.value=await file.text();
        changed();
      }catch(e){status.textContent=e.message;}
      finally{lock(false);input.value="";}
    };
  }
  next.onclick=async()=>{
    if(busy)return;
    lock(true);
    const payload={...base,episode:episode.value.trim(),characters:[...new Set(cast.value.split(/[,，、]/).map(v=>v.trim()).filter(Boolean))],
      content:content.value,prompts:prompts.value,dryRun:!confirmed};
    try{
      const result=await api("story/plan",payload);
      if(!confirmed){
        status.replaceChildren(el("strong","",result.count+(drama?" 个镜头组":" 个镜头")+(result.parts?" · "+result.parts+" 个分镜":"")),
          el("p","",result.names.join("　/　")+(result.count>result.names.length?" …":"")));
        confirmed=true;next.textContent=drama?"确认导入":"添加到画布";
      }else{
        await refresh(true);dialog.close();done(result.first);
      }
    }catch(e){status.textContent=e.message;}
    finally{lock(false);}
  };
  dialog.oncancel=e=>{if(busy)e.preventDefault();};
  dialog.onclose=()=>dialog.remove();close.onclick=()=>dialog.close();
  dialog.showModal();changed();(drama?episode:content).focus();
}
