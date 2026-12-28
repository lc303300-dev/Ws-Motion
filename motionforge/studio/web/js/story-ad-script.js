import {icon} from "./actions.js";
import {pendingReceipt} from "./story-receipt.js";
import {adMedia,groupRows,seconds,confirmAdGeneration} from "./story-ad-media.js";
import {scriptMentions} from "./story-drama-views.js";

export const adPages={
  brief:["创意脚本","写下产品、受众、时长和画面想法，或直接粘贴已有脚本…"],
  execution:["镜头卡"],prompts:["即梦 AI 脚本"]
};
export const adInstruction=stage=>stage==="execution"?
  "根据创意脚本盘点项目实景和效果图。缺的关键图留出带说明的空位。按组写执行脚本，安排画面、动作、时长和衔接，填好必要卡片的要求与参考。重点画面用镜头卡定美感，一张可引导多个景别。已有图片够用就直接引用，按需安排角色、道具和场景，保留原有镜号和人工选择。只写入脚本和建卡，不生成媒体。":
  "根据分组文字稿和各组实际用图按主镜号写即梦提示词。正文用 @素材全名 逐图标明用途。镜头卡引导美感、人物和空间，可按内容切换景别，也可用既有角色与实景直出。衔接动作并入前一组，后期字幕和标识留给剪辑。只回填提示词，不生成媒体。";

export function adBoardButton(ctx,current=""){
  const {name,model,read,button,submit,row,pop,modal,rowButtons}=ctx;
  function publish(){
    const visit=()=>ctx.board(name,current?name+"/"+current:"");
    if(row()?.current)return visit();
    const existing=read().shots.filter(s=>s.episode===name);
    if(existing.some(s=>s.takes.some(t=>t.id===model.batch&&(t.assetId||t.submitId||t.status!=="pending")))){
      let n=2;while(existing.some(s=>s.takes.some(t=>t.id==="第 "+n+" 版")))n++;
      const fields=modal("保留画布已有版本");
      const batch=ctx.input("第 "+n+" 版","新批次",120);
      fields.append(ctx.label("批次名称",batch),rowButtons(button("取消",()=>pop.close()),
        button("放入分镜",()=>submit([{op:"storyPublish",batch:batch.value.trim()}],visit),"primary")));
    }else submit([{op:"storyPublish"}],visit);
  }
  return icon(button(row()?.current?"看分镜":"放入分镜",publish,"d-ghost d-map"),"board");
}

export function adPaper(ctx){
  const {sheet,model,name,read,stage,el,button,rowButtons,save,choose,submit,request}=ctx;
  const prompts=stage==="prompts",ad=model.ad,media=adMedia(ctx);
  const area=el("div","drama-paper ad-paper"),text=el("div","ad-page"),bottom=el("div","d-writing");
  const footer=rowButtons(),saveButton=button("保存",save,"d-save"),count=el("small","d-count");
  const last=button("",null,"d-last d-ghost","查看 Agent 回复");
  const groups=groupRows(ad.rows).filter(g=>!prompts||g[0].mode==="video");
  const entries=[],local=!prompts&&ctx.saved("lines","execution"),base=JSON.stringify(ad.rows);
  const conflict=!!local&&local.base!==base;
  const rows=local&&!conflict?local.rows:structuredClone(ad.rows);
  const dirtyRows=()=>!prompts&&JSON.stringify(rows)!==base;
  const current=read().shots.find(s=>s.id===ctx.openShot&&s.episode===name)?.unit||ctx.openShot;
  let target,disposed=false;
  const active=()=>read().scriptRequests.filter(r=>r.episode===name&&pendingReceipt(r));
  const draftPrompt=e=>e.field.value.trim()!==e.original||e.verified;
  const pending=()=>{
    if(!prompts){
      if(conflict)throw Error("工程里的镜头卡文字稿已更新，请先核对。");
      return dirtyRows()?[{op:"storyAd",rows}]:[];
    }
    const changes={};
    for(const e of entries){
      if(e.conflict)throw Error("镜 "+e.code+" 的提示词已更新，请先核对。");
      if(draftPrompt(e))changes[e.code]=e.field.value.trim();
    }
    return Object.keys(changes).length?[{op:"storyAd",prompts:changes}]:[];
  };
  async function ready(){
    try{
      const edits=pending();if(!edits.length)return true;
      if(await submit(edits))sheet.querySelector(".ad-paper .d-next")?.click();
    }catch(e){ctx.show(e.message,true);}
    return false;
  }
  function deliver(){
    const props={...ctx,planPrompts:()=>request("prompts",adInstruction("prompts")+"只补缺失或有改动的组。")};
    confirmAdGeneration(props,current);
  }
  const map=adBoardButton(ctx,current);
  const feedback=button("提意见",ctx.feedback,"d-ghost","请 Agent 改写这份脚本");
  const caption=prompts?"进入生成":"生成即梦 AI 脚本";
  const go=button(caption,async()=>{
    if(!prompts)return ctx.next();
    if(await ready())deliver();
  },"primary d-next");
  const waiting=el("div","ad-no-script");
  function sync(){
    if(disposed)return;
    const jobs=active(),inProgress=jobs.some(r=>r.stage===stage&&!r.generate);
    const proceeding=jobs.some(r=>prompts?r.generate:r.stage==="prompts");
    const dirty=prompts?entries.some(draftPrompt):dirtyRows();
    const stale=entries.some(e=>e.conflict)||(!prompts&&conflict);
    saveButton.hidden=!dirty;saveButton.disabled=stale||!dirty;
    feedback.disabled=inProgress||stale;
    go.disabled=stale||!!proceeding||!!inProgress||(prompts?!entries.some(e=>e.field.value.trim()):!groups.some(g=>g[0].mode==="video"));
    go.textContent=proceeding?"已交给 Agent":caption;
    count.textContent=stale?"待核对":dirty?"未保存":groups.length+" 组";
    map.hidden=dirty||stale;
    if(!groups.length){
      const hasPlan=ad.rows.length>0;
      const note=hasPlan?"这些分组只用于后期，无需即梦提示词。":"先按创意脚本分组，再为视频组写提示词。";
      waiting.replaceChildren(el("p","",inProgress?"Agent 正在写，完成后会回到这里。":note));
    }
  }
  function grow(field){
    field.style.height="auto";field.style.height=Math.max(field.scrollHeight+3,38)+"px";
  }
  function line(field,record,key){
    field.value=record[key]||"";field.maxLength=key==="action"?4000:2000;field.readOnly=conflict;
    field.oninput=()=>{
      record[key]=field.value;grow(field);
      ctx.keep("lines","execution",dirtyRows()?{base:local?.base??base,rows}:null);sync();
    };
  }
  if(conflict){
    const warning=ctx.warn("工程里的镜头卡有更新。下方保留了你改过的画面文字，请核对后再保存。");
    // Only action is editable here. Leave untouched rows and all other fields from the latest plan intact.
    const original=new Map(JSON.parse(local.base).map(r=>[r.code,r.action||""]));
    const currentRows=new Map(rows.map(r=>[r.code,r]));
    let removed=false;
    for(const draft of local.rows){
      const before=original.get(draft.code),record=currentRows.get(draft.code);
      if((draft.action||"")===before)continue;
      if(!record){
        removed=true;
        warning.append(el("p","","镜 "+draft.code+" 已移除。如需保留，请先复制这段草稿。\n"+(draft.action||"（空）")));
        continue;
      }
      if((record.action||"")!==before&&record.action!==draft.action){
        warning.append(el("p","","镜 "+draft.code+" 的工程稿为「"+(record.action||"空")+"」"));
      }
      record.action=draft.action;
    }
    warning.append(rowButtons(button("用工程稿",()=>{ctx.keep("lines","execution",null);ctx.viewText();}),
      button(removed?"保留其余修改":"保留我的修改",()=>{
        ctx.keep("lines","execution",dirtyRows()?{base,rows}:null);ctx.viewText();
      })));
    text.append(warning);
  }
  for(const g of groups){
    const lead=g[0],code=lead.code,plan=model.plan?.groups.find(v=>v.unit===code);
    const section=el("section","ad-paragraph"),words=el("div","ad-lines");
    section.dataset.code=code;
    const title=el("div","ad-line-title");
    const label=lead.title.replace(new RegExp("^(?:镜头?|[sS])?"+code+"[.、_\\s-]+","i"),"")||lead.title;
    title.append(el("b","",code+"　"+label),el("small","",seconds(g.reduce((n,r)=>n+r.frames,0),ad.fps)+" 秒"));
    words.append(title);
    const cards=media.cards(plan?.cards||g.flatMap(r=>r.refs)),shot=cards.find(c=>!c.disabled&&c.kind==="shot");
    const image=shot?.assetId||shot?.candidates?.at(-1)?.assetId||cards.find(c=>!c.disabled&&!c.medium&&c.assetId)?.assetId;
    const look=button("",()=>ctx.previewCards(code),"ad-line-image","查看镜 "+code+" 的用图与意见");
    look.setAttribute("aria-label",look.title);
    if(image)look.append(media.photo(image));
    else if(lead.mode==="black")look.classList.add("black");
    else icon(look,"image");
    if(!prompts){
      for(const part of g){
        const record=rows.find(r=>r.code===part.code)||part;
        const field=el("textarea","ad-copy");field.rows=1;field.placeholder="写下画面和动作…";
        field.setAttribute("aria-label","镜 "+part.code+" 的画面和动作");
        if(g.length>1)words.append(el("small","","镜 "+part.code+" · "+seconds(part.frames,ad.fps)+" 秒"));
        line(field,record,"action");words.append(field);
        const extra=[record.camera,record.transition,record.caption&&"后期 · "+record.caption].filter(Boolean);
        if(extra.length)words.append(el("p","ad-camera",extra.join("　")));
      }
      if(lead.rationale)words.append(el("small","",lead.rationale));
    }else{
      const field=el("textarea","ad-copy ad-prompt");field.rows=2;field.placeholder="输入这组的即梦提示词，@ 引用图片…";
      field.setAttribute("aria-label","镜 "+code+" 即梦提示词");field.maxLength=50000;
      const old=ctx.saved("prompt",code),original=plan?.prompt||"";
      const entry={code,field,original,verified:false,conflict:!!old&&old.base!==original};
      field.value=old?.text??original;
      const ack=icon(button("已核对",()=>{entry.verified=true;ack.hidden=true;sync();},"d-ghost"),"check");
      ack.hidden=!plan?.stale;
      field.oninput=()=>{
        ctx.keep("prompt",code,field.value.trim()!==original?{base:old?.base??original,text:field.value}:null);
        ack.hidden=!plan?.stale||draftPrompt(entry);grow(field);sync();
      };
      entries.push(entry);words.append(field);
      if(plan?.stale)words.append(el("small","ad-issue","参考或分镜已变动，请核对提示词。"),ack);
      if(entry.conflict){
        const warning=ctx.warn("这组提示词有新版本。");
        warning.append(rowButtons(button("用工程稿",()=>{ctx.keep("prompt",code,null);choose(stage,code);}),
          button("保留我的修改",()=>{ctx.keep("prompt",code,{base:original,text:field.value});choose(stage,code);})));
        words.append(warning);
      }
      scriptMentions({field,area,model:{materials:model.materials.filter(c=>!c.medium&&c.kind!=="voice")},
        el,button,read,toolbar:title,attached:plan?.cards});
    }
    if(cards.length){
      const refs=el("small","ad-inline-refs",cards.map(c=>c.name+(c.disabled?"（停用）":!c.assetId?"（待补图）":"")).join(" · "));
      if(cards.some(c=>c.disabled||!c.assetId))refs.classList.add("ad-issue");
      words.append(refs);
    }
    section.append(words,look);text.append(section);
    if(g.some(r=>r.code===current))target=section;
  }
  if(!groups.length){text.append(waiting);bottom.append(last);}
  else{
    footer.append(count,last);
    footer.append(map);bottom.append(footer,rowButtons(feedback,saveButton,go));
  }
  area.append(text,bottom);sheet.append(area);
  const fields=[...text.querySelectorAll("textarea")];
  const layout=()=>{for(const f of fields)f.style.height="auto";const heights=fields.map(f=>f.scrollHeight);
    for(const [i,f] of fields.entries())f.style.height=Math.max(heights[i]+3,38)+"px";};
  const observer=new ResizeObserver(layout);observer.observe(text);
  layout();sync();
  if(target)text.scrollTop=target.offsetTop;
  area.onkeydown=e=>{
    if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==="s"&&!e.isComposing){e.preventDefault();if(!saveButton.disabled)save();}
  };
  return {pending,sync,hasRows:()=>!!groups.length,dispose:()=>{disposed=true;observer.disconnect();}};
}
