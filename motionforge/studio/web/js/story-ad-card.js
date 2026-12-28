import {scriptMentions} from "./story-drama-views.js";
import {draftRecipient} from "./conversation.js";
import {icon} from "./actions.js";
import {seconds} from "./story-ad-media.js";

function showPicture(ctx,left,card){
  const {media,openImage,model,focus,button,el,mark,submit,generate}=ctx;
  const lead=focus[0],video=lead.mode==="video",shot=card?.kind==="shot";
  const history=(card?.candidates||[]).map(v=>v.assetId).reverse();
  const candidates=[...new Set([card?.assetId,...history].filter(Boolean))];
  let preview=candidates[0];
  const main=button("",()=>{
    if(preview)openImage(media.url(preview),card.name);
    else if(video)generate(focus);
  },"ad-hero",preview?"放大查看":video?"制作镜头卡":"后期画面");
  left.replaceChildren(main);
  const versions=el("div","ad-versions");
  if(preview){
    const use=mark("用这张",()=>submit([{op:"storyCard",card:{id:card.id,assetId:preview}}]),"check","primary ad-accept");
    const tiles=el("div","ad-options");
    function showVersion(i){
      preview=candidates[i];
      main.replaceChildren(media.photo(preview,card.name,true));
      for(const [j,b] of [...tiles.children].entries())b.setAttribute("aria-pressed",String(j===i));
      use.hidden=preview===card.assetId;
      use.textContent=model.earlierImages?.[card.id]?.includes(preview)?"沿用旧图":"用这张";
      if(tiles.isConnected)tiles.children[i].scrollIntoView({block:"nearest",inline:"nearest"});
    }
    for(const [i,id] of candidates.entries()){
      const b=button("",()=>showVersion(i),"ad-version",id===card.assetId?"已选用":"备选 "+(i+1));
      b.append(media.photo(id));b.setAttribute("aria-label",b.title);
      if(id===card.assetId)b.dataset.picked="";tiles.append(b);
    }
    versions.append(tiles,use);showVersion(0);
  }else if(lead.mode==="black"){main.classList.add("black");main.disabled=true;}
  else main.append(el("span","ad-fallback",card?.description||lead.action||lead.title));
  if(video&&shot)versions.append(mark(preview?"再生成":"生成",()=>ctx.draw([card.id]),"spark","ad-redraw","打开当前镜头的生图要求与参考"));
  else if(video&&!ctx.keyImage(focus))versions.append(mark("做镜头卡",()=>generate(focus),"spark","ad-redraw"));
  if(versions.childElementCount)left.append(versions);
}

export function inspectCard(ctx){
  const {media,read,model,groups,focus,tab,header,content,mark,mini,button,el,rowButtons,
    select,picture,linked,plan,requests,request,submit,save,edit,deliver,play}=ctx;
  const lead=focus[0],code=lead.code,unit=plan(focus),index=groups.indexOf(focus),video=lead.mode==="video";
  const cover=picture(focus).card;
  const prompt=video&&tab==="prompt",key=prompt?"prompt":"opinion";
  const previous=mini("left","上一组",()=>select(groups[index-1],tab));
  const next=mini("right","下一组",()=>select(groups[index+1],tab));
  previous.disabled=index===0;next.disabled=index===groups.length-1;
  const nav=el("div","ad-nav");
  nav.append(previous,el("small","ad-counter",(index+1)+" / "+groups.length),next);
  const title=el("strong","ad-heading ellipsis",code+"　"+(lead.title.replace(new RegExp("^(?:镜头?|[sS])?"+code+"[.、_\\s-]+","i"),"")||lead.title));
  const tools=rowButtons(mark("编辑画面",edit,"edit","d-ghost ad-edit","修改画面、拍法、时长和位置"),
    mark("连播",()=>play(focus),"play","d-ghost ad-play"));
  if(video)tools.append(mark("即梦视频",()=>deliver(focus),"film","primary ad-deliver","核对此组提示词和用图"));
  header.append(nav,title,tools);
  const detail=el("div","ad-detail"),left=el("div","ad-left"),right=el("div","ad-right");
  const tabs=el("div","d-tabs");
  for(const [id,label,icon] of [["review","审阅","message"],["prompt","即梦提示词","script"]]){
    if(!video&&id==="prompt")continue;
    const b=mark(label,()=>select(focus,id),icon);
    b.dataset.view=id;b.setAttribute("aria-pressed",String((prompt?"prompt":"review")===id));tabs.append(b);
  }
  right.append(tabs);
  const body=el("div","ad-info");
  const about=lead.rationale||(cover?.kind!=="shot"&&video?"这组可直接用现有素材和提示词做视频。":"");
  if(!prompt){
    body.append(el("small","ad-duration",ctx.duration(focus)+" 秒"+(focus.length>1?" · "+focus.length+" 段":"")));
    if(about)body.append(el("p","ad-rationale",about));
    for(const r of focus){
      const description=[r.action||r.title,r.camera,r.transition].filter(Boolean).join(" · ");
      body.append(el("p","ad-action",(focus.length>1?"镜 "+r.code+"　":"")+description));
      if(r.caption)body.append(el("small","","后期文字 · "+r.caption));
    }
  }
  const refs=el("div","ad-refs");
  const chips=new Map(),savedCard=ctx.saved("previewCard",code);
  const refRow=(caption,cards,picker,switchable=false)=>{
    const line=el("div","ad-ref-line");
    line.append(el("small","",caption));
    const seen=new Set();
    for(const c of cards){
      if(c.assetId&&!c.disabled&&seen.has(c.assetId))continue;
      if(!c.disabled&&c.assetId)seen.add(c.assetId);
      const chip=media.chip(c,switchable?()=>{
        ctx.keep("previewCard",code,c.id);
        previewCard(c);sync();
      }:null);
      if(switchable&&!chip.disabled)chips.set(c.id,{card:c,chip});
      line.append(chip);
    }
    if(picker)line.append(mini("plus","选择"+caption,picker));
    if(line.childElementCount===1)line.append(el("small","","纯文字"));
    return line;
  };
  const change=()=>{
    const selectFor=row=>{
      const working={...row,refs:[...row.refs]};
      media.pick(working,()=>submit([{op:"storyAd",rows:model.ad.rows.map(r=>r.code===row.code?working:r)}]));
    };
    if(focus.length===1)return selectFor(lead);
    const area=ctx.modal("调整哪一段的用图？");
    for(const r of focus)area.append(mark("镜 "+r.code+" · "+r.title,()=>selectFor(r),"image","d-ghost"));
  };
  let active,desc,recipeRow;
  function previewCard(card){
    active=card;
    showPicture(ctx,left,card);
    for(const [id,{chip}] of chips)chip.setAttribute("aria-pressed",String(id===card?.id));
    desc?.remove();recipeRow?.remove();
    if(prompt||card?.kind!=="shot")return;
    const shot=card;
    if(shot.description&&shot.description!==lead.action){
      desc=el("details");desc.append(el("summary","","制卡要求"),el("p","d-plain",shot.description));body.append(desc);
    }
    const recipe=shot.recipe||{},cards=media.cards(recipe.links||[]);
    if(model.sceneStyleId)cards.unshift({assetId:model.sceneStyleId,name:"全片风格"});
    const guide=recipe.imageId||(!shot.recipe&&shot.assetId);
    if(guide)cards.unshift({assetId:guide,name:"构图参考"});
    recipeRow=refRow("制卡参考",cards,()=>ctx.workshop("shot",shot.id));
    refs.prepend(recipeRow);
  }
  if(lead.mode!=="black")refs.append(refRow(video?"即梦用图":"剪辑用图",linked(focus),change,video));
  previewCard(chips.get(savedCard)?.card||cover);
  if(!prompt)right.append(body);
  right.append(refs);
  const message=el("div","ad-notice");
  const area=el("div","ad-input"),field=el("textarea",prompt?"ad-prompt":"ad-review");
  field.placeholder=prompt?"粘贴即梦提示词，输入 @ 引用图片，也可以让 Agent 根据这组画面来写。":"写下这组画面的修改意见…";
  const original=unit?.prompt||"",local=ctx.saved(key,code);
  field.value=local?.text??(prompt?original:"");field.maxLength=prompt?50000:3500;
  field.setAttribute("aria-label",(prompt?"即梦提示词 ":"审阅意见 ")+code);
  const conflict=!!(prompt&&local&&local.base!==original);
  const recipient=draftRecipient(read,()=>{
    if(!prompt){
      send.title=send.textContent=recipient.target?"发给 Agent":"复制任务";
      icon(send,recipient.target?"send":"copy");
    }
    sync();field.focus({preventScroll:true});
  });
  const send=mark(prompt?"让 Agent 写":read().destination?"发给 Agent":"复制任务",async()=>{
    if(!recipient.check())return ctx.message("接收对话已变化，请核对。",true);
    const note="镜 "+code+"（"+lead.title+"），只处理这一组，保留其他组、用图和已选版本。";
    if(prompt)return request("prompts",note+"根据本组参考写即梦提示词，正文用 @素材全名 逐图标明用途，允许同一主画面指导不同景别。只回填提示词，不投递。");
    const value=field.value.trim();
    if(!value)return;
    const result=await request("execution",note+"根据以下意见调整本组画面方案或镜头卡制作要求，只处理文字，保留已有图片，不生成媒体。\n"+value);
    if(result)ctx.keep(key,code,null);
  },prompt?"magic":read().destination?"send":"copy",prompt?"d-ghost ad-write":"primary ad-send");
  // Only the explicit confirmation button may clear a stale, unchanged prompt.
  // Opening the generation checklist also calls pending(), but is not confirmation.
  const keep=mark("保存",()=>{
    if(unit?.stale&&field.value.trim()===original)return submit([{op:"storyAd",prompts:{[code]:original}}]);
    return save();
  },"save","primary ad-save");
  const actions=rowButtons(recipient.button,send);
  if(prompt)actions.append(keep);
  function pending(){
    if(!prompt)return [];
    if(conflict)throw Error("这组提示词已更新，请先核对两个版本。");
    if(field.value.trim()===original)return [];
    return [{op:"storyAd",prompts:{[code]:field.value.trim()}}];
  }
  function sync(){
    const logs=ctx.tasks(),waiting=requests().some(r=>r.stage===(prompt?"prompts":"execution"));
    const clean=field.value.trim()===original;
    send.disabled=!!(conflict||waiting||(!prompt&&!field.value.trim()));
    if(prompt){
      keep.disabled=!!(conflict||(clean&&!unit?.stale)||(!original&&!field.value.trim()));
      keep.textContent=unit?.stale&&clean?"已核对":"保存";
      message.textContent=conflict?"工程里的提示词已更新。":unit?.stale?"分镜或图片有变化，请核对后再生成。":
        !clean?"保存后可核对实际用图。":unit?.missing?.length?unit.missing.join(" · "):"";
      if(conflict){
        const reset=()=>{ctx.keep(key,code,null);select(focus,"prompt");};
        message.append(rowButtons(button("用工程稿",reset),button("保留我的修改",()=>{
          ctx.keep(key,code,{base:original,text:field.value});select(focus,"prompt");
        })));
      }
    }else{
      const last=logs.filter(r=>r.text?.startsWith("镜 "+code+"（")&&r.stage==="execution").at(-1);
      const warning=active&&model.earlierImages?.[active.id]?.includes(active.assetId);
      message.textContent=warning?"当前镜头图沿用旧要求。":last?.reply||(!active?.assetId&&active?.candidates?.length?"这张是备选图，选用后才会提交。":"");
    }
    message.hidden=!message.textContent;
  }
  field.oninput=()=>{
    const changed=prompt?field.value.trim()!==original:!!field.value.trim();
    ctx.keep(key,code,changed?{text:field.value,base:local?.base??original}:null);sync();
  };
  field.onkeydown=e=>{
    if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==="s"&&prompt&&!e.isComposing){e.preventDefault();if(!keep.disabled)keep.click();}
  };
  area.append(field);
  if(prompt)scriptMentions({field,area,model:{materials:model.materials.filter(c=>!c.medium&&c.kind!=="voice")},
    el,button,read,toolbar:actions,attached:unit?.cards});
  right.append(message,area,actions);right.classList.toggle("ad-prompt-open",prompt);
  detail.append(left,right);content.append(detail);
  const selected=chips.get(active?.id)?.chip;
  if(selected){
    const line=selected.parentElement;
    line.scrollLeft=Math.max(0,selected.getBoundingClientRect().right-line.getBoundingClientRect().right);
  }
  return {pending,sync,dispose:()=>{}};
}

export function editGroup(ctx,g){
  const {model,read,submit,modal,el,label,input,rowButtons,mark,mini,message,pop}=ctx;
  const {fps,rows}=model.ad,items=structuredClone(rows),group=g.map(v=>items[rows.indexOf(v)]);
  const area=modal("调整镜头卡"),section=el("div","ad-edit-form");
  const groups=ctx.groups,at=groups.indexOf(g);
  const taken=read().shots.find(s=>s.episode===ctx.name&&s.unit===g[0].code);
  const locked=taken&&(taken.layerId||taken.takes.some(t=>t.assetId||t.submitId||t.status!=="pending"));
  const editor=el("div","ad-edit-rows");
  const position=el("select");position.setAttribute("aria-label","位置");
  groups.forEach((a,i)=>position.add(new Option((i+1)+" / "+groups.length,i)));position.value=at;
  function draw(){
    editor.replaceChildren();
    for(const r of group){
      const tag=el("div","ad-edit-row"),title=input(r.title,"名称",180);
      const time=el("input");time.type="number";time.value=seconds(r.frames,fps);time.step="any";time.min=.001;
      const precise=el("small","",r.frames+" 帧");
      title.oninput=()=>r.title=title.value;
      time.oninput=()=>{r.frames=Math.round(Number(time.value)*fps);precise.textContent=r.frames+" 帧";};
      const length=label("秒",time);length.append(precise);
      tag.append(label("镜 "+r.code,title),length);
      const words=el("textarea");words.value=r.action||"";words.placeholder="画面和动作";words.maxLength=4000;
      words.setAttribute("aria-label","画面和动作");words.oninput=()=>r.action=words.value;
      const camera=input(r.camera||"","拍法与运镜",2000);
      camera.oninput=()=>r.camera=camera.value;
      const more=el("details");more.append(el("summary","","衔接与后期"));
      for(const [k,labelText] of [["transition","衔接"],["caption","后期文字"]]){
        const field=input(r[k]||"",labelText,2000);field.oninput=()=>r[k]=field.value;
        more.append(label(labelText,field));
      }
      const box=el("section");box.append(tag,label("画面和动作",words),label("拍法与运镜",camera),more);editor.append(box);
    }
  }
  draw();
  const remove=mini("trash","移除这组",()=>{
    if(!confirm("移除这组分镜？已有资料卡和图片仍保留。"))return;
    const rest=items.filter(r=>!group.includes(r));
    submit([{op:"storyAd",rows:rest}],()=>ctx.choose("execution"));
  });
  remove.disabled=!!locked;
  const ok=mark("保存",()=>{
    if(group.some(r=>!r.title.trim()||!Number.isInteger(r.frames)||r.frames<1||r.frames>864000))return message("请检查画面名和时长。",true);
    const order=groups.map((v,i)=>i===at?group:v);
    order.splice(+position.value,0,...order.splice(at,1));
    submit([{op:"storyAd",rows:order.flat()}]);
  },"save","primary");
  section.append(editor,rowButtons(remove,el("span","ad-space"),label("位置",position),buttonCancel(),ok));area.append(section);
  function buttonCancel(){return ctx.button("取消",()=>pop.close(),"d-ghost");}
}
