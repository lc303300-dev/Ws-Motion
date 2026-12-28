import {imageAccess,routeLabel,useCli} from "./story-image-route.js";
import {draftRecipient} from "./conversation.js";

function registered(data,id){
  const prefix="img-"+id+"-";
  const receipt=data.batches.find(b=>b.taskIds.some(k=>k.startsWith(prefix)));
  if(receipt){
    if(receipt.deliveryUncertain)return "批次已登记，送达待核对。请查看接收对话，勿重复提交。";
    if(receipt.state==="failed")return receipt.reply||"批次已登记，生成未完成，请查看详情。";
    return "已核对到本批回执，未重复提交。";
  }
  if(data.shots.some(s=>[...s.takes,...s.resources].some(t=>t.taskId?.startsWith(prefix))))
    return "任务已登记，请在制作台核对进度，勿重复提交。";
  return "";
}

export function imageBatch({api,read,active,refresh,storage,token,el,done}){
  const data=read(),dialog=el("dialog","image-batch");
  dialog.setAttribute("aria-label","给镜头配图");
  dialog.innerHTML=`<header class="row"><strong>给镜头配图</strong><button data-icon="close" data-icon-only title="关闭" aria-label="关闭">关闭</button></header>
    <p>每张图回到对应镜头，保留提示词和原图。</p>
    <div class="row"><input aria-label="批次名" placeholder="批次名" maxlength="90">
    <select aria-label="用途"><option value="reference">参考图</option><option value="picture">画面候选</option></select>
    <select aria-label="画幅"><option value="">选画幅</option></select>
    <select aria-label="每镜数量"></select></div>
    <div class="row"><strong>选择镜头</strong><button class="roster" aria-expanded="false" data-icon="paste">粘贴名单</button><button data-icon="select">全选</button><button data-icon="clear">清空</button></div>
    <div class="match-shots" hidden>
      <textarea maxlength="18000" aria-label="镜头名单" placeholder="填镜头 ID、完整名称或 #序号，用逗号或换行隔开"></textarea>
      <div class="row"><small>匹配成功才会替换勾选</small><button data-icon="select">按名单勾选</button></div>
    </div>
    <section></section><textarea maxlength="3000" aria-label="统一画面要求" placeholder="这批图的统一要求，Agent 会结合各镜剧情和已采用画面分别处理"></textarea>
    <details><summary>逐镜补充要求</summary><div class="individual"></div></details>
    <label class="use-selected"><input type="checkbox" checked> 以各镜已采用的画面作参考（如有）</label>
    <small class="total"></small><p role="status"></p><footer class="row"><button data-icon="list">仅建任务</button><button class="primary" data-icon="spark">发给 Agent 生图</button></footer>`;
  document.body.append(dialog);
  const [close,roster,all,none,match,save,send]=dialog.querySelectorAll("button");
  const [purpose,ratio,count]=dialog.querySelectorAll("select");
  const name=dialog.querySelector("input"),prompt=dialog.querySelector("[aria-label=统一画面要求]");
  const status=dialog.querySelector("[role=status]"),total=dialog.querySelector(".total");
  const area=dialog.querySelector(".match-shots"),names=area.querySelector("textarea");
  const list=dialog.querySelector("section"),selected=()=>[...list.querySelectorAll(":checked")].map(c=>c.value);
  for(const v of ["21:9","16:9","3:2","4:3","1:1","3:4","2:3","9:16"])ratio.add(new Option(v,v));
  for(const n of [1,2,3,4])count.add(new Option("每镜 "+n+" 张",n));
  name.value="分镜图 "+new Date().toLocaleString("zh-CN",{month:"numeric",day:"numeric",hour:"2-digit",minute:"2-digit"});
  for(const [i,shot] of data.shots.entries()){
    const label=el("label"),check=el("input");check.type="checkbox";check.value=shot.id;
    check.checked=shot.id===active();label.title=shot.id;
    label.append(check,document.createTextNode((i+1)+" · "+shot.title));list.append(label);
  }
  const individual=dialog.querySelector(".individual"),reference=dialog.querySelector(".use-selected input");
  const fields=new Map();
  for(const [i,shot] of data.shots.entries()){
    const label=el("label","",(i+1)+" · "+shot.title);
    const field=el("textarea");field.maxLength=3000;field.placeholder="这镜的内容、景别或光线";
    label.append(field);fields.set(shot.id,field);individual.append(label);
  }
  const key="mf.batch."+data.project;
  let busy=false,draft;
  try{draft=JSON.parse(storage(key)||"null");}catch{}
  if(!Array.isArray(draft?.shots)||!/^[0-9a-f]{32}$/.test(draft?.requestId))draft=null;
  if(draft){
    const notice=registered(data,draft.requestId);
    if(notice){storage(key,null);dialog.remove();return done(notice);}
    name.value=draft.batch;
    prompt.value=draft.prompt;
    purpose.value=draft.purpose;
    ratio.value=draft.ratio;
    count.value=draft.count;
    reference.checked=draft.reference;
    names.value=draft.names||"";
    if(names.value){area.hidden=false;roster.setAttribute("aria-expanded","true");roster.textContent="收起名单";}
    const checked=new Set(draft.shots);
    for(const input of list.querySelectorAll("input"))input.checked=checked.has(input.value);
    for(const [id,text] of Object.entries(draft.instructions||{}))if(fields.has(id))fields.get(id).value=text;
    if(Object.keys(draft.instructions||{}).length)dialog.querySelector("details").open=true;
    const message=draft.fingerprint===data.fingerprint?"已恢复本页草稿":"工程已变化，请核对恢复的镜头和参考";
    const reset=el("button","quiet","清空草稿");
    reset.onclick=()=>{
      if(busy)return;
      storage(key,null);dialog.close();
      imageBatch({api,read,active,refresh,storage,token,el,done});
    };
    dialog.querySelector("header + p").replaceChildren(document.createTextNode(message+"　"),reset);
  }
  const requestId=draft?.requestId||token();
  const recipient=draftRecipient(read,changed,draft?.destination),access=imageAccess(data.project,update);
  function remember(){
    const instructions=Object.fromEntries([...fields].filter(([,field])=>field.value).map(([id,field])=>[id,field.value]));
    storage(key,JSON.stringify({requestId,fingerprint:data.fingerprint,destination:recipient.target,
      batch:name.value,prompt:prompt.value,purpose:purpose.value,ratio:ratio.value,count:count.value,
      reference:reference.checked,names:names.value,shots:selected(),instructions}));
  }
  function changed(){if(!busy)remember();update();}
  send.before(recipient.button,access.link);
  function update(){
    const ids=new Set(selected());
    const size=ids.size,n=size*Number(count.value);
    for(const [id,field] of fields)field.parentElement.hidden=!ids.has(id);
    total.textContent=size+" 镜 · "+n+" 张"+(n?"　"+routeLabel(n,data.imageConcurrency)+" · 使用 ChatGPT 额度":"");
    send.textContent=n?"生成 "+n+" 张":"生成";
    const empty=!prompt.value.trim()&&[...ids].some(id=>!fields.get(id).value.trim());
    const entered=!!names.value.trim();
    match.disabled=!entered||busy;
    const invalid=!size||size>32||n>64||!ratio.value||empty||!name.value.trim()||busy||entered;
    const needsChat=!useCli(n)&&(!recipient.check()||!recipient.target);
    const blocked=access.check(useCli(n));
    recipient.setActive(!useCli(n));
    recipient.button.disabled=busy;
    save.disabled=invalid;send.disabled=invalid||needsChat||!!blocked;
    status.textContent=entered?"请先按名单勾选，或清空名单再继续。":!size?"请勾选镜头。":size>32||n>64?"每批最多 32 镜、64 张。":needsChat?"连接对话后可发送，或仅建任务。":blocked;
  }
  roster.onclick=()=>{
    area.hidden=!area.hidden;
    roster.setAttribute("aria-expanded",String(!area.hidden));
    roster.textContent=area.hidden?"粘贴名单":"收起名单";
    if(!area.hidden)names.focus();
  };
  match.onclick=()=>{
    const requested=names.value.split(/[\n,，、;；]/).map(s=>s.trim()).filter(Boolean);
    const found=new Set(),problems=[];
    for(const value of requested){
      const rows=data.shots.filter((s,i)=>value===s.id||value===s.title||(/^#\d+$/.test(value)&&Number(value.slice(1))===i+1));
      if(rows.length!==1)problems.push(value+(rows.length?"（重名）":"（未找到）"));
      else if(found.has(rows[0].id))problems.push(value+"（重复）");
      else found.add(rows[0].id);
    }
    if(!requested.length||requested.length>32||problems.length){
      status.textContent="原勾选未变。"+(problems.length?problems.slice(0,4).join("、"):"每批请填写 1–32 个镜头。");
      return;
    }
    for(const c of list.querySelectorAll("input"))c.checked=found.has(c.value);
    names.value="";roster.click();changed();
    list.querySelector(":checked")?.scrollIntoView({block:"nearest"});
  };
  all.onclick=none.onclick=e=>{for(const c of list.querySelectorAll("input"))c.checked=e.target===all;changed();};
  dialog.oninput=changed;dialog.onchange=changed;
  close.onclick=()=>dialog.close();
  dialog.oncancel=e=>{if(busy)e.preventDefault();};
  async function submit(dispatch){
    if(busy||(dispatch?send:save).disabled)return;
    const destination=recipient.target;
    if(dispatch&&!useCli(selected().length*Number(count.value))&&!recipient.check()){update();return;}
    const body={revision:data.revision,fingerprint:data.fingerprint,destination,requestId,
      batch:name.value.trim(),shots:selected(),count:Number(count.value),purpose:purpose.value,
      instructions:Object.fromEntries(selected().map(id=>[id,fields.get(id).value.trim()]).filter(a=>a[1])),
      reference:reference.checked,
      ratio:ratio.value,prompt:prompt.value.trim(),send:dispatch,parallel:dispatch&&useCli(selected().length*Number(count.value))};
    remember();
    busy=true;update();close.disabled=true;
    for(const field of dialog.querySelectorAll("input,textarea,select,button"))field.disabled=true;
    try{
      await api("story/images",{...body,dryRun:true});
      const result=await api("story/images",{...body,dryRun:false});
      storage(key,null);
      await refresh(true);
      dialog.close();done(result.warning||(result.queued?"已入队，结果会回到相应镜头。":"任务已建立，尚未发送。"));
    }catch(e){
      await refresh(true);
      const notice=registered(read(),requestId);
      if(notice){storage(key,null);dialog.close();done(notice);return;}
      for(const field of dialog.querySelectorAll("input,textarea,select,button"))field.disabled=false;
      busy=false;update();
      status.textContent=data.fingerprint!==read().fingerprint?"工程已更新。输入已保留，请重新打开核对镜头。":e.message;
    }
  }
  save.onclick=()=>submit(false);send.onclick=()=>submit(true);
  dialog.onclose=()=>{access.close();dialog.remove();};
  update();dialog.showModal();
}
