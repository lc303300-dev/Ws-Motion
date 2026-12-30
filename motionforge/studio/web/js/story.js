import {finishingMode} from "./finishing-mode.js";
import {noteReceipt,receiptLabel} from "./story-receipt.js";
import { videoSeekTime } from "./media-time.js";
import {action as styleAction,icon} from "./actions.js";
import {mediaReferences} from "./story-references.js";
import {camera} from "./story-view.js";
import {connectAgent} from "./agent.js";
import {conversationPicker,draftRecipient,showConnection} from "./conversation.js";
import {compare} from "./story-compare.js";
import {reel} from "./story-reel.js";
import {segmentEditor} from "./story-segments.js";
import {production} from "./story-production.js";
import {imageBatch} from "./story-batch.js";
import {planDialog} from "./story-plan.js";
import {dramaDesk} from "./story-drama.js";
import {workspaceBack} from "./workspace-back.js";

const $=id=>document.getElementById(id);
const params=new URLSearchParams(location.search);
const view=camera($("plane"),$("world"),$("scale"));
const cols=new Map();
const pad=i=>String(i+1).padStart(2,"0");
const title=t=>t?.label||t?.id||"剧情";
const states={pending:"等待生成",generating:"生成中",failed:"生成失败",ready:"已完成"};
const phase=t=>t ? states[t.status]+(t.status==="generating"&&t.progress!=null?" "+t.progress+"%":"") : "等待素材";
const token=()=>crypto.randomUUID().replaceAll("-","");
let data,active,busy=false,serial=0,toastTimer,playing=null,frames=false;
let scope=params.get("episode")||"",writing=false,temporary=null,previousKind="drama";
const kindOf=n=>data.episodes.find(e=>e.name===n)?.production||(temporary&&temporary.name===n?temporary.kind:"drama");
const current=()=>cols.get(active);
const tabState=new Map();
const storage=(key,value)=>{
  if(value!==undefined){
    if(value===null)tabState.delete(key);else tabState.set(key,value);
  }
  try {
    if(value===undefined)return tabState.get(key)??sessionStorage.getItem(key);
    if(value===null)sessionStorage.removeItem(key);else sessionStorage.setItem(key,value);
  } catch {return tabState.get(key);}
};
function el(tag,cls="",text=""){
  const node=document.createElement(tag);
  if(cls)node.className=cls;
  if(text)node.textContent=text;
  return node;
}
function button(text,action,cls="",tip=""){
  const b=el("button",cls,text);
  b.type="button";b.onclick=action;b.title=tip||text;
  const symbols={"versions":"versions","script-link":"slate","d-last":"comments","d-used":"link","d-name":"edit",
    "cw-add-link":"plus","cw-style":"palette","compare-pin":"compare","screen-linked":"board"};
  const mark=symbols[cls.split(" ",1)[0]];
  return mark?icon(b,mark,text==="＋"):styleAction(b,text);
}
function show(text,bad=false){
  clearTimeout(toastTimer);
  $("notice").textContent=text;
  $("notice").classList.toggle("bad",bad);
  $("notice").hidden=false;
  toastTimer=setTimeout(()=>$("notice").hidden=true,bad?6500:2600);
}
async function api(path,body,query={},project=data?.project??params.get("project")){
  if(project!=null)query.project=project;
  const res=await fetch("/api/"+path+"?"+new URLSearchParams(query),body?{
    method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)
  }:{});
  const answer=await res.json();
  if(!res.ok)throw Error(typeof answer.detail==="string"?answer.detail:"操作未完成，请核对工程状态。");
  return answer;
}
const referenceUI=mediaReferences({el,button,read:()=>data,openImage,show,compose,stopSequence,
  editPrompt:s=>writeDrama(s.episode,"execution",s.id,"",false,"","ad",{page:"prompt"})});
function openImage(url,name){
  const image=el("img");
  image.src=url;image.alt=name;
  $("viewer").querySelector("div").replaceChildren(image);
  $("viewer").showModal();
}
$("viewer").onclick=e=>{if(!e.target.closest("video,audio"))$("viewer").close();};
$("viewer").onclose=()=>{
  if($("viewer").open)return;
  discard($("viewer"));$("viewer").querySelector("div").replaceChildren();
};
const lazy=new IntersectionObserver(entries=>{
  for(const {target,isIntersecting} of entries){
    if(!isIntersecting)continue;
    lazy.unobserve(target);
    target.src=target.dataset.src;
  }
},{root:$("plane"),rootMargin:"260px"});
function discard(node){
  for(const v of node.querySelectorAll("video,img,audio")){
    lazy.unobserve(v);
    if(v.tagName!=="IMG")v.pause();
  }
}
function media(c,box,take,badge="",reference=false){
  const frame=!take&&c.shot.clip;
  const guide=box===c.main&&c.shot.ad&&!frame&&!take?.assetId&&take?.refs?.find(r=>r.kind==="image");
  if(guide){take=guide;badge="分镜参考 · "+badge;}
  const black=c.shot.ad?.mode==="black"&&!frame&&!take?.assetId;
  box.classList.toggle("ad-black",!!black);
  const key=JSON.stringify([take?.assetId,take?.kind,frame&&data.revision,!!frame,black,data.mediaGeneration]);
  if(box.dataset.key!==key){
    discard(box);box.replaceChildren();box.dataset.key=key;
    if(take?.assetId||frame){
      const video=take?.kind==="video";
      const url=frame?"/api/story/frame?"+new URLSearchParams({project:data.project,shot:c.shot.id,revision:data.revision}):
        (video?"/media-proxy/":"/media/")+encodeURIComponent(take.assetId)+"?"+new URLSearchParams({project:data.project,v:data.mediaGeneration});
      const item=el(video?"video":"img");
      item.dataset.src=url;
      if(video){
        item.playsInline=true;item.preload="metadata";
        const start=button("▶",()=>{
          if(!item.src){lazy.unobserve(item);item.src=url;}
          item.play().catch(()=>show("请检查素材或编码格式。",true));
        },"start","播放 "+(badge||c.shot.title));
        box.append(start);
        item.setAttribute("aria-label",c.shot.title+" "+badge);
        item.onplay=()=>{
          item.controls=true;start.hidden=true;
          if(playing&&!playing.isCurrent(item))stopSequence();
          for(const v of document.querySelectorAll("video,audio"))if(v!==item&&!v.paused)v.pause();
          activate(c);
          if(!reference)c.last=item;
        };
        item.addEventListener("ended",()=>{item.controls=false;start.hidden=false;});
        item.onseeked=()=>{if(!reference&&(item.controls||box===c.main))c.last=item;};
        if(c.shot.clip?.assetId===take.assetId&&c.shot.clip.mediaStart>0){
          item.onloadedmetadata=()=>{if(!item.currentTime&&item.paused)item.currentTime = videoSeekTime(Math.min(c.shot.clip.mediaStart,item.duration));};
        }
      }else{
        item.alt=badge||c.shot.title;item.draggable=false;
        item.onclick=()=>openImage(url,item.alt);
      }
      item.onerror=()=>{
        item.hidden=true;
        box.querySelector(".start")?.remove();
        box.append(el("span","error","素材不可用，请检查原文件"));
      };
      box.append(item);lazy.observe(item);
    }else box.append(el("span","placeholder"));
  }
  const v=box.querySelector("video");
  if(v)v.dataset.take=take?.id||"";
  const placeholder=box.querySelector(".placeholder");
  if(placeholder){
    const parts=box===c.main&&take?.status==="pending"&&!take?.submitId&&c.shot.beats;
    placeholder.classList.toggle("d-strip",!!parts?.length);
    if(parts?.length){
      placeholder.replaceChildren();
      for(const [index,beat] of parts.entries()){
        const line=el("span");
        line.append(el("small","","镜 "+(c.shot.ad?.codes[index]||String(beat.number).padStart(2,"0"))),
          el("b","ellipsis",beat.action||beat.sound||beat.purpose||"待补画面"),
          el("small","",beat.seconds?beat.seconds+"s":""));
        placeholder.append(line);
      }
    }else placeholder.textContent=black?"后期黑场 · "+Number((c.shot.ad.frames/c.shot.ad.fps).toFixed(2))+" 秒":phase(take)+(take?.error?"\n"+take.error:"");
  }
  let tag=box.querySelector(".badge");
  if(!tag&&badge){tag=el("span","badge");box.append(tag);}
  if(tag){tag.textContent=badge;tag.hidden=!badge;}
}
function activate(c,move=false){
  if(!c)return;
  const last=current();
  if(last&&last!==c&&last.mode==="notes"&&!last.field?.disabled)toggle(last,"notes");
  last?.node.classList.remove("active");
  active=c.shot.id;c.node.classList.add("active");
  $("jump").value=active;
  $("prev").disabled=c.i===0;
  $("next").disabled=c.i===cols.size-1;
  if(move)view.center(c.node);
}
function create(shot){
  const c={node:el("section","col"),shot,rows:new Map(),inspecting:null};
  c.node.dataset.shot=shot.id;
  c.node.onpointerdown=()=>{if(c!==current())stopSequence();activate(c);};
  c.node.onclick=()=>{if(view.scale()<.5)activate(c,true);};
  c.shelf=el("div","shelf");c.refs=el("div","refs");
  c.refButton=button("＋",()=>referenceUI.add(c),"ref-add","为修改意见添加 @ 引用");
  c.refButton.setAttribute("aria-label","在审阅中引用素材");
  c.refs.addEventListener("wheel",e=>{
    if(c.refs.scrollWidth<=c.refs.clientWidth)return;
    e.preventDefault();c.refs.scrollLeft+=e.deltaX||e.deltaY;
  },{passive:false});
  c.shelf.append(c.refs,c.refButton);
  const card=el("article","card");
  c.main=el("div","media");
  c.frame=el("div","media");
  c.parts=button("分镜",()=>editParts(c),"part-button","识别分镜、调整范围并针对单镜提意见");
  c.name=button("",()=>compose(c),"name");
  c.script=button("",()=>writeDrama(c.shot.episode,"groups",c.shot.id),"script-link");
  c.foot=el("div","row foot");
  c.versions=button("",()=>{c.expanded=!c.expanded;render(c);if(c.expanded)view.center(c.node,"detail");},"versions");
  c.state=el("span","state ellipsis");
  c.prompt=button("提示词",()=>{if(c.mode!=="prompt")toggle(c,"prompt");},"info","核对这版的提交原文和引用素材");
  c.notes=button("审阅",()=>{if(c.mode==="notes")c.field.focus({preventScroll:true});else compose(c);},"notes","提意见");
  c.pick=button("选片",()=>board(c.shot.episode,c.shot.id,"select"),"d-pick","为这组挑选即梦原片");
  c.foot.append(c.versions,c.pick);
  card.append(c.main,c.frame,c.parts,c.state,c.name,c.foot,c.script);
  c.lower=el("div","lower");c.panel=el("div","panel");
  c.deck=el("div","review-deck");
  const tabs=el("div","review-tabs");
  c.subButton=el("select","ref-groups");c.subButton.setAttribute("aria-label","查看本段内的即梦原片");
  c.subButton.onchange=()=>{
    c.group=Number(c.subButton.value);
    const review=c.mode==="notes";
    if(review)toggle(c,"notes");
    if(review)compose(c);else render(c);
  };
  c.quick=button("写修改意见…",()=>compose(c),"review-quick","给这一镜提意见");
  tabs.append(c.notes,c.prompt,c.subButton);
  c.deck.append(c.shelf,tabs,c.quick,c.panel);
  c.lower.append(c.deck);
  c.node.append(card,c.lower);
  return c;
}
function toggle(c,mode){
  if(c.mode===mode)mode=null;
  discard(c.panel);
  c.mode=mode;c.draft=null;c.panel.replaceChildren();
  if(mode==="prompt")stopSequence();
  render(c);
  if(mode)view.center(c.node,"detail");
}
function signature(c){
  return JSON.stringify([c.i,c.shot,c.rounds,data.destination,c.inspecting,frames,data.referenceCards?.length?data.revision:null,
    (frames||!c.shot.takes.length)&&c.shot.clip?data.revision:null]);
}
function render(c,stamp=signature(c)){
  const s=c.shot,clip=s.clip;
  const chosen=s.takes.find(t=>t.id===s.selected);
  const source=s.takes.find(t=>t.assetId&&t.assetId===clip?.assetId);
  const keep=c.main.querySelector("video");
  const pinned=keep&&(!keep.paused||keep.currentTime>0||c.mode==="notes")&&s.selected===c.previous;
  const t=c.take=s.takes.find(v=>v.id===c.inspecting) || (pinned&&s.takes.find(v=>v.id===keep.dataset.take)) ||
    chosen||source||s.takes.find(v=>v.assetId)||s.takes.at(-1);
  c.previous=s.selected;
  media(c,c.main,t,t?title(t)+(t===source?" · 剪辑中":""):clip?"合成预览":"");
  c.main.hidden=!!(frames&&clip&&t);
  c.frame.hidden=!c.main.hidden;
  c.parts.hidden=frames||t?.kind!=="video";
  c.parts.textContent=t?.segments?.length?"分镜 "+t.segments.length:"分镜";
  if(!c.frame.hidden)media(c,c.frame,null,"合成帧 · "+((clip.start+clip.end)/2).toFixed(2)+" 秒");
  c.name.replaceChildren(el("span","num",s.ad?.codes[0]||pad(c.i)),el("b","",s.ad?s.title.replace(/^镜 [^ ]+ · /,""):s.title));
  c.script.hidden=!s.episode;
  c.pick.hidden=s.ad?s.ad.mode!=="video":!(s.episode||clip||s.takes.some(t=>t.kind==="video"));
  c.pick.classList.toggle("from-cut",!s.episode);
  c.pick.title="为「"+s.title+"」选用即梦原片";
  if(s.episode){
    const cue=s.beats?.find(b=>b.purpose)?.purpose||s.beats?.find(b=>b.sound)?.sound;
    c.script.textContent="查看分镜 · "+(cue?s.beats.length+" 镜 · "+cue:s.summary||s.episode)+" ›";
    c.script.title="查看 "+s.episode+(s.ad?" 的图文分镜":" 的原分镜与台词");
  }
  c.name.title=[s.episode,s.scene,s.title,s.summary||(
    clip&&clip.start.toFixed(2)+" – "+clip.end.toFixed(2)+" 秒"),"点名称提意见"].filter(Boolean).join(" · ");
  referenceUI.rail(c);
  c.versions.textContent=s.takes.length+" 版"+(c.expanded?" ⌃":" ⌄");
  c.versions.hidden=!s.takes.length;
  c.versions.title=c.expanded?"收起候选":"查看候选，选择或对比版本";
  c.versions.classList.toggle("reveal",s.takes.length<=1&&!c.expanded);
  c.versions.setAttribute("aria-expanded",!!c.expanded);
  const work=[...s.takes,...s.resources].filter(v=>v.status==="generating"||
    (v.status==="pending"&&(!s.unit||v.submitId||v.purpose!=="picture")));
  c.state.textContent=chosen?"✓ "+title(chosen):work.length?phase(work[0]):source?"跟随剪辑":t?.assetId?"待选":phase(t);
  if(s.layerId&&!clip)c.state.textContent="关联已断开";
  if(clip&&!clip.enabled)c.state.textContent="剪辑已隐藏";
  if(chosen&&work.length)c.state.textContent+=" · "+work.length+" 处理中";
  c.state.classList.toggle("on",!!chosen);
  c.state.title=c.state.textContent;
  const alert=(s.layerId&&!clip)||(clip&&!clip.enabled);
  c.state.hidden=!!(frames||(!alert&&!chosen&&!(work.length&&t?.assetId)));
  c.main.classList.toggle("inspecting",!!c.inspecting);
  c.prompt.setAttribute("aria-pressed",String(c.mode==="prompt"));
  c.notes.textContent="审阅"+(c.rounds.length?" "+c.rounds.length:"");
  c.notes.setAttribute("aria-pressed",String(c.mode!=="prompt"));
  c.notes.setAttribute("aria-expanded",String(c.mode==="notes"));
  c.panel.hidden=!c.mode;c.quick.hidden=!!c.mode;
  c.panel.classList.toggle("read-prompt",c.mode==="prompt");
  if(c.mode==="notes"){c.redrawMentions?.();updateComposer(c);}
  if(c.mode==="prompt"){
    const d=s.direction;
    const routes={motion:"动效与剪辑",dreamina:"即梦",three:"内置三维",blender:"Blender",reuse:"复用已有画面"};
    referenceUI.prompt(c,[[s.episode,s.scene].filter(Boolean).join(" · "),s.summary,s.characters.join("、"),
      d&&"画面目标　"+d.goal,d?.borrow&&"借用　"+d.borrow,d?.exclude&&"不带入　"+d.exclude,
      d?.protect&&"保留　"+d.protect,d&&"已有依据　"+d.evidence,
      d&&"建议　"+routes[s.route.route]+" · "+s.route.reason,s.route?.review,
      d&&"核对　"+d.check,
      clip&&"时间线 "+clip.start.toFixed(2)+" – "+clip.end.toFixed(2)+" 秒 · "+(clip.name||clip.id),
      t?.model,(t?.submitId||t?.taskId)&&"任务 "+(t.submitId||t.taskId)].filter(Boolean).join("\n\n"));
  }
  candidates(c,chosen);
  c.rendered=stamp;
  updateFold();
}
function updateFold(){
  $("fold").hidden=![...cols.values()].some(v=>v.expanded||v.references||v.mode||v.inspecting);
}
function candidates(c,chosen){
  const s=c.shot;
  for(const [id,row] of c.rows)if(!s.takes.some(t=>t.id===id)){
    discard(row);row.remove();c.rows.delete(id);
  }
  if(!c.expanded){
    for(const row of c.rows.values()){row.hidden=true;row.querySelector("video")?.pause();}
    return;
  }
  let previous=c.deck;
  const ready=s.takes.filter(t=>t.assetId);
  for(const t of s.takes){
    let row=c.rows.get(t.id);
    if(!row){
      row=el("div","choice");
      row.append(el("div","media"),el("div","meta"));
      c.rows.set(t.id,row);
    }
    if(previous.nextElementSibling!==row)previous.after(row);
    previous=row;row.hidden=false;
    row.classList.toggle("chosen",chosen===t);
    media(c,row.firstChild,t);
    const label=button(title(t),()=>{
      c.inspecting=t.id;c.last=null;
      if(c.mode==="notes"){c.mode=null;c.panel.replaceChildren();}
      render(c);view.center(c.node,"detail");
    },"ellipsis","在主卡查看此版和参考资料");
    const same=t.assetId&&t.assetId===s.clip?.assetId;
    const heading=el("div","take-label");
    heading.append(label);
    if(t.assetId&&chosen!==t){
      const alt=button(t.backup?"★":"☆",()=>decide(c,t,"storyBackup"),"star",t.backup?"取消备选":"设为备选");
      alt.setAttribute("aria-pressed",String(t.backup));alt.setAttribute("aria-label",alt.title);
      heading.append(alt);
    }
    const pick=button(chosen===t?"已采用":"采用此版",()=>decide(c,t,"storyPick"),chosen===t?"on":"");
    pick.disabled=chosen===t||!t.assetId;
    const controls=el("div","row");
    controls.append(pick,icon(button("意见",()=>compose(c,t,row.querySelector("video")),"","给此版提意见"),"message",true));
    if(t.assetId&&ready.length>1&&c.take?.assetId&&t!==c.take){
      controls.append(icon(button("对比",()=>{
        stopSequence();
        for(const v of $("world").querySelectorAll("video"))v.pause();
        compare(data.project,c.take,t,c.main.querySelector("video")?.currentTime||0);
      },"","与主卡版本对比"),"compare",true));
    }
    const meta=row.lastChild;
    meta.replaceChildren(heading,el("small","ellipsis",same?"剪辑中":t.trim?"取用 "+t.trim.start+"–"+t.trim.end+" 秒":t.duration?t.duration.toFixed(2)+" 秒":phase(t)),controls);
    if(chosen===t&&s.clip&&(!same||t.trim&&s.clip.mediaStart!==t.trim.start)){
      meta.append(button(t.trim?"同步取用范围":"同步到剪辑",()=>decide(c,t,"storySync"),"on"));
    }
  }
}

function editParts(c,at){
  stopSequence();
  const take=c.take,player=c.main.querySelector("video");
  if(!player)return;
  player.pause();activate(c);
  const base={...version(),shot:c.shot.id,takeId:take.id};
  segmentEditor({take,url:player.dataset.src,at:at??player.currentTime,
    detect:()=>api("story/detect",null,{shot:base.shot,takeId:base.takeId,fingerprint:base.fingerprint}),
    save:async(segments,trim)=>{
      const body={...base,op:"storySegments",segments,trim};
      await api("story",{...body,dryRun:true});
      await api("story",{...body,dryRun:false});
      await refresh(true);
    },
    comment:(segment,seconds)=>replay(c,{takeId:take.id,seconds,segment,writing:true})
  });
}
function replay(c,r){
  const take=[...c.shot.takes,...c.shot.resources].find(t=>t.id===r.takeId);
  if(!take){
    compose(c);
    if(r.takeId)show("原候选暂不可用，已保留本轮文字。",true);
    return;
  }
  if(take.purpose==="picture"){c.inspecting=take.id;render(c);}
  const player=take.purpose==="picture"?c.main.querySelector("video"):null;
  const part=take.segments?.find(s=>s.id===r.segment?.id&&s.start<=r.seconds&&s.end>=r.seconds);
  compose(c,take,player,r.seconds,part);
  if(!r.writing)c.field.blur();
  if(player){
    const position=()=>{
      player.pause();
      player.controls=true;
      const start=c.main.querySelector(".start");
      if(start)start.hidden=true;
      player.currentTime = videoSeekTime(Math.min(player.duration,r.seconds));
    };
    if(player.readyState>=1)position();
    else player.addEventListener("loadedmetadata",position,{once:true});
  }
  const row=[...c.history.children].find(node=>node.dataset.id===r.id);
  if(row)c.history.scrollTop=row.offsetTop-c.history.firstChild.offsetTop;
}
function compose(c,requested,video,at=null,part=null){
  if(frames)$("frames").click();
  stopSequence();
  for(const other of cols.values()){
    if(other!==c&&other.mode==="notes")toggle(other,"notes");
  }
  activate(c);
  const player=video||(!requested&&c.last?.isConnected&&!c.last.closest("[hidden]")?c.last:null);
  const t=requested||c.shot.takes.find(v=>v.id===player?.dataset.take)||c.take;
  if(t&&t.purpose==="picture"&&t!==c.take){
    if(c.mode)c.mode=null;
    c.inspecting=t.id;render(c);
  }
  const source=player||(t===c.take?c.main.querySelector("video"):null);
  source?.pause();
  const seconds=at??source?.currentTime??0;
  const segment=part||t?.segments?.find((s,i,list)=>seconds>=s.start&&(seconds<s.end||i===list.length-1&&seconds===s.end));
  const task=t?.submissions?.[c.group||0]?.taskId;
  const key="mf.story."+JSON.stringify([data.project,c.shot.id,t?.id,...(segment?[segment.id]:[]),
    ...(t?.submissions?.length>1?[task]:[])]);
  if(t!==c.take)c.group=0;
  let saved;
  try{saved=JSON.parse(storage(key)||"null");}catch{storage(key,null);}
  const draft=c.draft=saved||{seconds,text:"",requestId:token(),segment};
  if(task)draft.sourceTask=task;
  if(saved&&segment&&JSON.stringify(segment)!==JSON.stringify(saved.segment)){
    draft.segment=segment;draft.seconds=seconds;draft.requestId=token();
    show("切点已调整，草稿保留，请核对新范围。");
  }
  c.mode="notes";c.key=key;c.forTake=t?.id??null;
  const bar=el("div","row");
  c.stamp=el("b");
  c.recipient=draftRecipient(()=>data,()=>{
    c.field.oninput();
    c.field.focus({preventScroll:true});
  },draft.destination);
  bar.append(c.stamp,c.recipient.button,button("收起",()=>toggle(c,"notes")));
  const field=c.field=el("textarea");
  field.maxLength=4000;
  field.placeholder="这一镜想怎么改？输入 @ 引用素材";
  field.setAttribute("aria-label",c.shot.title+" 修改意见");
  field.value=draft.text;
  const actions=el("div","row");
  c.hint=el("small");
  c.send=button("发送给 Agent",()=>send(c),"primary");
  const preserve=el("input","protect");
  preserve.setAttribute("aria-label","本轮保留项");preserve.maxLength=600;
  preserve.placeholder="哪些内容一定保留？";preserve.value=draft.protect||"";preserve.hidden=!preserve.value;
  const lock=button("保留项",()=>{
    preserve.hidden=!preserve.hidden;lock.setAttribute("aria-expanded",String(!preserve.hidden));
    if(!preserve.hidden)preserve.focus({preventScroll:true});
  },"","记录哪些画面、文字和声音保持不变");
  lock.setAttribute("aria-expanded",String(!preserve.hidden));
  actions.append(lock,c.hint,c.send);
  c.history=el("div","history");
  discard(c.panel);c.panel.replaceChildren(bar,field,preserve,actions,c.history);
  c.protect=preserve;
  if(t?.assetId&&t.purpose!=="picture"){
    const url="/media/"+encodeURIComponent(t.assetId)+"?"+new URLSearchParams({project:data.project});
    const preview=el(t.kind==="image"?"img":t.kind,"resource-preview");
    if(t.kind==="image"){
      preview.alt=title(t);preview.onclick=()=>openImage(url,title(t));
    }else{
      preview.controls=true;preview.playsInline=true;
      preview.onloadedmetadata=()=>{preview.currentTime = videoSeekTime(Math.min(preview.duration,draft.seconds));};
      preview.onplay=()=>document.querySelectorAll("video,audio").forEach(v=>{if(v!==preview)v.pause();});
      const mark=button("用当前位置",()=>{
        preview.pause();draft.seconds=preview.currentTime;field.oninput();
      },"on");
      bar.insertBefore(mark,bar.lastChild);
    }
    preview.src=url;bar.after(preview);
  }
  referenceUI.review(c,actions);
  field.oninput=preserve.oninput=()=>{
    c.redrawMentions();
    draft.text=field.value;draft.protect=preserve.value;
    draft.destination=c.recipient.target;
    lock.textContent=preserve.value?"✓ 保留项":"保留项";
    storage(key,field.value||preserve.value?JSON.stringify(draft):null);
    field.style.height="auto";field.style.height=field.scrollHeight+2+"px";
    updateComposer(c);
  };
  field.onkeydown=preserve.onkeydown=e=>{
    if(e.isComposing||e.keyCode===229)return;
    if(e.key==="Enter"&&(e.ctrlKey||e.metaKey)){e.preventDefault();c.send.click();}
    if(e.key==="Escape")toggle(c,"notes");
  };
  render(c);
  field.oninput();
  view.center(c.node,"notes");
  field.focus({preventScroll:true});
}
function updateComposer(c){
  const t=[...c.shot.takes,...c.shot.resources].find(t=>t.id===c.forTake);
  const valid=c.forTake===null||!!t;
  const seg=c.draft.segment;
  c.stamp.textContent=(valid?title(t):"候选已变化")+(seg?" · "+seg.title.slice(0,20)+" ("+seg.start+"–"+seg.end+"s)":"")+
    (["video","audio"].includes(t?.kind)?" · "+c.draft.seconds.toFixed(2)+" 秒":"");
  const changed=!c.recipient.check();
  const receipt=c.field.disabled?"":noteReceipt(c.rounds,c.draft);
  if(receipt==="confirmed"){
    c.draft.text=c.draft.protect=c.field.value=c.protect.value="";
    c.draft.requestId=token();
    c.field.oninput();
    return;
  }
  if(receipt==="changed"||receipt==="failed"){
    c.draft.requestId=token();
    storage(c.key,c.draft.text||c.draft.protect?JSON.stringify(c.draft):null);
  }
  c.recipient.button.disabled=c.field.disabled||receipt==="waiting";
  c.hint.textContent=receipt==="uncertain"?"尚未确认送达，重发前请核对对话":receipt==="waiting"?"正在确认送达，请勿重复发送":changed?"接收对话已变化，请核对":!data.destination?"未绑定对话 · 已保留草稿":c.field.disabled?"正在发送…":"Ctrl + Enter 发送";
  c.send.title=c.send.textContent=data.destination?"发送给 Agent":"复制给 Agent";
  icon(c.send,data.destination?"send":"copy");
  c.protect.disabled=c.field.disabled;
  c.send.disabled=changed||receipt==="waiting"||!valid||!c.field.value.trim()||c.field.disabled;
  if(c.history.rounds===c.rounds&&c.history.takes===c.shot.takes)return;
  c.history.rounds=c.rounds;c.history.takes=c.shot.takes;
  c.history.replaceChildren();
  for(const r of [...c.rounds].reverse()){
    const row=el("div");
    row.dataset.id=r.id;
    const status=receiptLabel(r);
    const heading=el("div","row");
    heading.append(el("small","",[r.label||r.takeId||"剧情",r.segment?.title.slice(0,22),r.seconds.toFixed(2)+" 秒",status].filter(Boolean).join(" · ")));
    if([...c.shot.takes,...c.shot.resources].some(t=>t.id===r.takeId))heading.append(button("回看",()=>replay(c,r),"on"));
    row.append(heading,el("p","",r.text));
    if(r.protect)row.append(el("p","keep","保留 · "+r.protect));
    if(r.edit){
      const cues=[r.revision!=null&&"修订 "+r.revision,
        r.edit.sequenceTime!=null&&"剪辑 "+r.edit.sequenceTime.toFixed(2)+" 秒",
        r.edit.tracks?.length&&r.edit.tracks.length+" 条关联声音"].filter(Boolean);
      if(cues.length)row.append(el("small","",cues.join(" · ")));
    }
    if(r.reply)row.append(el("p",r.state==="failed"?"error":"answer",r.reply));
    c.history.append(row);
  }
}
async function send(c){
  if(c.send.disabled)return;
  const {key,field,draft,forTake,shot}=c;
  const destination=c.recipient.target;
  if(!destination){
    try{
      const seg=draft.segment;
      const context=[data.project,shot.title,shot.id,forTake,seg&&seg.title+" ("+seg.start+"–"+seg.end+"s)",forTake&&draft.seconds.toFixed(3)+" 秒"].filter(Boolean);
      await navigator.clipboard.writeText("【剧情画布】"+context.join(" · ")+" · 修订 "+data.revision+" · "+data.fingerprint.slice(0,10)+
        "\n"+field.value+(draft.protect?"\n保留 · "+draft.protect:""));
      show("已复制镜头和意见，可以粘贴到对话中");
    }catch{field.select();show("无法访问剪贴板，请手动复制",true);}
    return;
  }
  if(noteReceipt(c.rounds,draft)==="uncertain"){
    if(!await confirmation("上次发送可能已入队。已核对接收对话并确认需要重发吗？","确认重发"))return;
    if(c.draft!==draft||c.send.disabled||noteReceipt(c.rounds,draft)!=="uncertain")return;
    draft.requestId=token();
    storage(key,JSON.stringify(draft));
  }
  field.disabled=true;updateComposer(c);
  try{
    const result=await api("story/message",{...draft,shot:shot.id,takeId:forTake,destination,fingerprint:data.fingerprint});
    storage(key,null);
    if(c.field===field&&c.mode==="notes"){
      field.value="";c.protect.value="";c.protect.hidden=true;draft.text="";draft.protect="";draft.requestId=token();
      field.oninput();
    }
    show(result.notice||"意见已入队，回复将显示在同一镜头下");
  }catch(e){show(e.message,true);}
  finally{
    field.disabled=false;
    if(c.mode==="notes")updateComposer(c);
    await refresh();
    const receipt=c.rounds.find(r=>r.requestId===draft.requestId);
    if(receipt?.state==="failed"&&!receipt.deliveryUncertain){
      draft.requestId=token();
      storage(key,JSON.stringify(draft));
    }
  }
}
function confirmation(text,accept="同步画面"){
  const dialog=$("confirm");
  dialog.querySelector("p").textContent=text;
  dialog.querySelector('[value="sync"]').textContent=accept;
  dialog.returnValue="";
  dialog.showModal();
  return new Promise(resolve=>dialog.onclose=()=>resolve(dialog.returnValue==="sync"));
}
const version=()=>({revision:data.revision,fingerprint:data.fingerprint});
async function decide(c,t,op){
  if(busy)return;
  busy=true;
  const body={...version(),op,shot:c.shot.id,takeId:t.id};
  if(op==="storySync"&&t.trim)body.useTrim=true;
  if(op==="storyBackup")body.backup=!t.backup;
  try{
    await api("story",{...body,dryRun:true});
    if(op==="storySync"){
      const range=t.trim?"从取用范围的 "+t.trim.start.toFixed(2)+" 秒开始，按原剪辑时长取用。":"保留原片入点。";
      if(!await confirmation("用「"+title(t)+"」替换「"+c.shot.title+"」的画面？"+range+
        "保留剪点、动效和独立音轨。可在三个工作区撤销。"))return;
    }
    await api("story",{...body,dryRun:false});
    if(op==="storyBackup"){show(body.backup?"已加入选集":"已取消备选");return;}
    stopSequence();
    if(c.mode==="notes"&&c.forTake!==t.id)toggle(c,"notes");
    c.inspecting=null;c.last=null;
    show(op==="storySync"?"画面已同步到 Motion 和剪辑":"已采用 "+title(t)+"，剪辑保留原画面");
  }catch(e){show(e.message,true);}
  finally{busy=false;await refresh(true);}
}
async function historyAction(op){
  if(!data||busy||drama.busy()||desk.locked()||$(op).disabled)return;
  busy=true;
  try{
    await api(op,version());
    stopSequence();
    for(const c of cols.values())c.inspecting=null;
    show(op==="undo"?"已撤销":"已重做");
  }catch(e){show(e.message,true);}
  finally{busy=false;await refresh(true);}
}
function stopSequence(){
  playing?.stop();
}
function sequence(index){
  stopSequence();
  const items=[];
  for(const c of cols.values()){
    const take=c.take,clip=c.shot.clip;
    const node=c.main.querySelector("video,img");
    if(!node||node.hidden)continue;
    const video=node.tagName==="VIDEO";
    const linked=take?.assetId&&clip?.assetId===take.assetId;
    const start=video?(take?.trim?.start??(linked?clip.mediaStart:0)):0;
    const end=take?.trim?.end??(linked?start+clip.end-clip.start:null);
    items.push({c,node,video,start,end,load(){
      if(!node.src){lazy.unobserve(node);node.src=node.dataset.src;}
    }});
  }
  if(!items.length)return show("暂无可播放的镜头");
  $("world").querySelectorAll("video,audio").forEach(v=>v.pause());
  $("play").textContent="停止";icon($("play"),"stop");$("play").setAttribute("aria-pressed","true");
  const height=Math.max(...items.map(({c})=>c.node.offsetHeight));
  playing=reel(items,index,{
    focus(c){activate(c);view.cut(c.node,height);},
    finish(){
      playing=null;
      $("play").textContent="连播";icon($("play"),"play");$("play").setAttribute("aria-pressed","false");
    },
    show
  });
}
function step(n){
  stopSequence();activate([...cols.values()][(current()?.i??0)+n],true);
}
function closeAll(){
  stopSequence();
  for(const c of cols.values()){
    c.expanded=c.references=false;c.inspecting=c.mode=null;
    discard(c.panel);c.panel.replaceChildren();render(c);
  }
  view.center(current()?.node);
}
function draw(first){
  const {project,episodes}=data;
  const available=episodes.slice();
  // A new work can have a local draft but no server-side episode yet.
  if(first&&scope&&!episodes.some(e=>e.name===scope)){
    const kind=storage("mf.board."+JSON.stringify([project,scope]));
    if(kind==="ad"||kind==="drama")temporary={name:scope,kind};
  }
  if(temporary&&!available.some(e=>e.name===temporary.name))available.push(temporary);
  if(!available.some(e=>e.name===scope))scope="";
  boardLabel();
  const shots=scope?data.shots.filter(s=>s.episode===scope):data.shots;
  const chooser=$("episode-filter");
  chooser.replaceChildren(new Option("全部镜头",""));
  for(const [family,label] of [["drama","短剧"],["ad","广告片"]]){
    const section=el("optgroup");section.label=label;
    for(const e of available)if(kindOf(e.name)===family)section.append(new Option(e.name,e.name));
    if(section.childElementCount)chooser.append(section);
  }
  chooser.value=scope;chooser.hidden=!available.length;
  $("board-status").textContent=shots.length?(data.planned?"":"来自剪辑 · ")+shots.length+" "+(scope?"组":"镜头"):"";
  $("new-shot").hidden=!!scope;
  $("world").classList.toggle("portrait",data.portrait);
  const canPlace=scope?shots.length&&shots.every(s=>(s.selected||s.ad?.mode==="black")&&!s.layerId):data.canAssemble;
  $("assemble").hidden=!canPlace;
  $("assemble").textContent=scope&&data.hasEdit?"追加到片尾":"排入剪辑";
  $("frames").hidden=!shots.some(s=>s.clip&&s.takes.length);
  if($("frames").hidden)frames=false;
  const versionName=data.versionName||project.split("/versions/")[1]||"主版本";
  if(!writing)document.title=data.title+" · "+versionName+" · 分镜画布";
  $("version").textContent=versionName+" · "+data.title;
  $("version").title=data.title+" · "+versionName+" · 修订 "+data.revision;
  $("undo").disabled=!data.canUndo;$("redo").disabled=!data.canRedo;
  $("empty").hidden=!!shots.length;
  $("empty").replaceChildren(el("strong","","想从哪里开始？"),
    el("p","","从故事拆出分镜，或直接挑选拍好的片段。"),
    button("写短剧",()=>writeDrama(),"on"),
    button("写广告片",()=>writeDrama(null,null,null,null,null,null,"ad")),
    button("新建镜头",newShot),
    button("看即梦原片",()=>desk.open("即梦")));
  if(!shots.length&&scope){
    const saved=episodes.find(e=>e.name===scope);
    const ready=kindOf(scope)==="ad"?"镜头卡已整理好，在「镜头卡」里点「放入分镜」即可。":"执行脚本已就绪，在脚本里点「放入分镜」即可。";
    $("empty").replaceChildren(el("strong","",scope),el("p","",saved?.states.execution?ready:"这里还没有分镜。点左上角返回创作，从脚本开始。"));
  }
  $("play").disabled=frames||!shots.some(s=>s.clip||s.takes.some(t=>t.assetId));$("jump").disabled=!shots.length;
  const count=shots.filter(s=>s.selected||s.ad?.mode==="black").length;
  $("progress").textContent=count+" / "+shots.length+" 已选";
  $("progress").hidden=!count;
  $("progress").title=data.planned?"按剧情顺序排列":"来自当前时间线";
  const anchor=current(),left=anchor?.node.offsetLeft;
  const previous=new Map(cols);cols.clear();
  const menu=[];
  const discussions=new Map(),registered=new Map();
  for(const shot of shots){
    for(const take of [...shot.takes,...shot.resources]){
      if(!take.assetId)continue;
      for(const task of [take.taskId,take.submitId])if(task)registered.set(task,{shot:shot.id,takeId:take.id});
    }
  }
  for(const original of data.rounds){
    const assigned=original.sourceKey&&registered.get(original.taskId);
    const r=assigned?{...original,...assigned}:original;
    if(!discussions.has(r.shot))discussions.set(r.shot,[]);
    discussions.get(r.shot).push(r);
  }
  for(const [i,s] of shots.entries()){
    const c=previous.get(s.id)||create(s);
    previous.delete(s.id);
    c.i=i;c.shot=s;c.rounds=discussions.get(s.id)||[];
    cols.set(s.id,c);
    const option=el("option","",pad(i)+"　"+[s.episode,s.scene,s.title].filter(Boolean).join(" · "));
    option.value=s.id;menu.push(option);
  }
  for(const c of previous.values()){
    discard(c.node);c.node.remove();
  }
  for(const c of cols.values()){
    const at=$("world").children[c.i];
    if(at!==c.node){
      if(at&&c.node.isConnected&&$("world").moveBefore)$("world").moveBefore(c.node,at);
      else $("world").insertBefore(c.node,at||null);
    }
    const stamp=signature(c);
    if(c.rendered!==stamp)render(c,stamp);
  }
  updateFold();
  $("jump").replaceChildren(...menu);
  const at=Number(params.get("t"));
  const target=current()||cols.get(params.get("shot"))||[...cols.values()].find(c=>c.shot.layerId&&c.shot.layerId===params.get("layer"))||
    [...cols.values()].find(c=>c.shot.clip&&c.shot.clip.start<=at&&at<c.shot.clip.end)||cols.values().next().value;
  activate(target);
  if(target&&(first||!anchor||!cols.has(anchor.shot.id))){
    if(params.has("round")){
      const r=data.rounds.find(r=>r.id===params.get("round")&&r.shot===target.shot.id);
      if(r){
        replay(target,r);
        return;
      }
    }
    if(!params.has("shot")&&!params.has("layer")&&!at&&shots.length<=3&&innerWidth>800)view.fit(false);
    else if(target.i===0&&!at&&!params.has("shot")&&!params.has("layer"))view.begin(target.node);
    else view.center(target.node,"normal",false);
  }else if(anchor&&current())view.shift(left-anchor.node.offsetLeft);
}
conversationPicker(()=>data?.project,()=>refresh(true));
async function refresh(force=false){
  const request=++serial;
  try{
    const result=await api("story",null,{since:force?"":data?.cursor||""});
    if(request!==serial||result.unchanged)return;
    result.referenceCards??=[];result.batches??=[];result.episodes??=[];result.scriptRequests??=[];
    for(const shot of result.shots){
      shot.resources??=[];
      for(const t of shot.takes){t.purpose??="picture";t.segments??=[];}
    }
    const first=!data;data=result;showConnection(data.destination, data.project);draw(first);desk.update();
    if(first&&(["drama","ad"].includes(params.get("production"))||(!params.has("production")&&!params.has("episode")&&!params.has("shot")&&params.get("page")!=="board"&&!result.shots.length))){
      await writeDrama(params.get("episode"),params.get("stage"),params.get("shot"),params.get("round"),params.get("workshop"),params.get("folder"),
        params.get("production")||result.episodes[0]?.production,{page:params.get("page")});
    }else if(first&&params.has("production"))desk.open(params.get("production"),
      data.rounds.find(r=>r.sourceKey&&r.id===params.get("round")),params.get("source"));
    else if(writing)await drama.update();
    finishing.ready();
  }catch(e){
    if(!data)$("empty").textContent=e.message;
    show(e.message,true);
  }
}
function navigate(mode){
  if(!data||desk.locked()||drama.busy())return;
  const query=new URLSearchParams({project:data.project});
  for(const k of ["view","zoom","t"])if(params.has(k))query.set(k,params.get(k));
  const c=current();
  if(c?.shot.clip){
    const clip=c.shot.clip;
    const old=Number(params.get("t"));
    query.set("t",String(old>=clip.start&&old<clip.end?old:clip.start));
    query.set("layer",clip.id);
    if(mode==="cut")query.set("desk",JSON.stringify({selected:["layer:"+clip.id]}));
  }
  if(mode==="review"||mode==="export"){
    query.set("mode","story");
    if(mode==="review")query.set("review","1");
    if(finishing.active)query.set("panel","mcp");
    const here=new URLSearchParams(location.search);
    for(const key of ["production","episode","stage","shot","page","source"])if(here.has(key))query.set(key,here.get(key));
    if(!writing&&c)query.set("shot",c.shot.id);
  }else if(mode==="cut")query.set("mode","cut");
  location.assign((mode==="export"?"/export?":"/?")+query);
}
function plan(drama,done){
  planDialog({api,read:()=>data,refresh,version,token,el,drama,done});
}
function address(options={}){
  const link=new URL(location.href);
  for(const k of ["production","episode","stage","shot","round","source","workshop","folder","page"]){
    if(options[k])link.searchParams.set(k,options[k]);else link.searchParams.delete(k);
  }
  link.searchParams.set("mode","story");
  link.searchParams.set("project",data.project);
  history.replaceState(null,"",link);
  for(const id of ["library-link","reference-link","settings-link"]){
    const item=$(id);
    const target=new URL(item.href);
    target.search=link.search;
    for(const key of ["round","workshop","folder"])target.searchParams.delete(key);
    item.href=target;
  }
}
function changeArea(area,production,source){
  if(area)document.body.dataset.area=area;else delete document.body.dataset.area;
  for(const kind of ["drama","ad"])$(kind+"-mode").setAttribute("aria-pressed",String(writing===kind));
  $("story-location").textContent=area==="sources"?"即梦选片":area==="shots"?"镜头进度":"分镜画布";
  $("drama").inert=!!area;
  for(const id of ["plane","ribbon","bottom"])$(id).inert=!!area||!!writing;
  if(area)address({production,episode:scope,shot:current()?.shot.id,source});
  updateBack();
}
function changePage(visible){
  if(visible)previousKind=visible;
  writing=visible;
  document.body.classList.toggle("writing-drama",!!visible);
  document.body.classList.toggle("writing-ad",visible==="ad");
  $("drama").setAttribute("aria-label",visible==="ad"?"广告片创作":"短剧创作");
  $("drama").hidden=!visible;
  changeArea(null);
}
function pauseBoard(){
  stopSequence();
  for(const c of cols.values())if(c.mode==="notes")toggle(c,"notes");
  $("world").querySelectorAll("video,audio").forEach(v=>v.pause());
}
function writeDrama(name,stage,shot,round,workshop,folder,production,origin){
  if(!data||busy||drama.busy())return;
  const kind=production||kindOf(name);
  if(writing===kind&&!name&&!stage)return;
  pauseBoard();
  if(writing&&writing!==kind)drama.hide();
  if(!writing&&!name&&kindOf(current()?.shot.episode)===kind)name=current()?.shot.episode;
  changePage(kind);
  return drama.open(name,stage,shot,round,workshop,folder,kind,origin);
}
const originKey=name=>"mf.board.origin."+JSON.stringify([data.project,name]);
function returnToWriting(){
  const name=scope||current()?.shot.episode,kind=name?kindOf(name):previousKind;
  let origin;
  try{origin=JSON.parse(storage(originKey(name))||"null");}catch{}
  if(origin?.production!==kind)origin=null;
  return writeDrama(name,origin?.stage,origin?.shot,null,null,null,kind,origin);
}
function updateBack(){
  const target=desk.dialog.open?desk.backTarget():writing?drama.backTarget():
    {label:scope?(kindOf(scope)==="ad"?"广告片创作":"短剧创作"):"脚本创作",go:returnToWriting};
  if(!target)return workspaceBack();
  workspaceBack(target.label,()=>{
    if(!data||busy||desk.locked()||drama.busy())return;
    target.go();
  });
}
function boardLabel(){
  if(scope)previousKind=kindOf(scope);
  updateBack();
}
function board(name="",id,action,part){
  if(!data||drama.busy())return;
  pauseBoard();
  if(writing){
    if(name&&name===drama.current())storage(originKey(name),JSON.stringify(drama.position()));
    temporary=name&&!data.episodes.some(e=>e.name===name)?{name,kind:writing}:null;
    if(temporary)storage("mf.board."+JSON.stringify([data.project,name]),writing);
    drama.hide();
  }
  changePage(false);
  document.title=data.title+" · "+data.versionName+" · 分镜画布";
  const before=scope;
  scope=name||"";
  if(scope!==before)draw(false);
  boardLabel();
  const c=cols.get(id)||current()||cols.values().next().value;
  address({episode:scope,shot:id&&c?.shot.id,page:!scope&&!c?"board":""});
  if(!c)return;
  if(frames&&action)$("frames").click();
  if(id||scope!==before||action){
    activate(c);
    view.center(c.node,"normal",false);
  }
  if(action==="select")desk.open("即梦",null,null,c.shot.id);
  else if(action==="review"){
    if(part.sourceKey&&!part.takeId)desk.open("即梦",part);
    else replay(c,part);
  }
  else if(action==="prompt"){
    c.inspecting=part?.take||null;
    if(part?.sourceTask){
      const take=c.shot.takes.find(t=>t.id===part.take);
      c.refTake=take?.id;c.group=Math.max(0,take?.submissions?.findIndex(r=>r.taskId===part.sourceTask)??0);
    }
    if(c.mode!=="prompt")toggle(c,"prompt");else render(c);
  }
  else if(action==="versions"){
    c.expanded=true;render(c);view.center(c.node,"detail",false);
  }else if(action==="split"){
    c.inspecting=part.takeId;render(c);editParts(c,0);
  }else if(action==="comment"){
    const t=c.shot.takes.find(v=>v.id===part?.takeId);
    if(!t||!t.segments.some(s=>s.id===part.segment.id&&s.start===part.seconds)){
      show("这一镜已变化，请再核对分镜。",true);return;
    }
    replay(c,{...part,writing:true});
  }
}
function newShot(){
  plan(false,id=>board("",id));
}
const drama=dramaDesk({root:$("drama"),activity:$("drama-activity"),api,read:()=>data,version,token,storage,el,button,refresh,
  show,openImage,board,updateBack,link:options=>address({production:"drama",...options})});
const desk=production({referenceUI,api,read:()=>data,active:()=>active,refresh,version,openImage,show,el,button,plan,storage,token,confirmation,changeArea,updateBack,prepare:pauseBoard,
  go(id,takeId,r){
    if(writing||!cols.has(id))board(data.shots.find(s=>s.id===id)?.episode,id);
    const c=cols.get(id);
    if(!c)return show("此镜头已不在当前版本",true);
    activate(c);
    if(frames)$("frames").click();
    if(r?.parts){
      if(!c.shot.takes.some(t=>t.id===takeId&&t.kind==="video"&&t.assetId))return show("候选已变化，请刷新后再试",true);
      c.inspecting=takeId;
      render(c);view.center(c.node,"normal",false);
      editParts(c,r.seconds);
      return;
    }
    if(r){replay(c,r);return;}
    const resource=c.shot.resources.find(t=>t.id===takeId);
    if(resource){
      compose(c,resource,null,0);return;
    }else if(takeId){c.inspecting=takeId;c.expanded=true;}
    render(c);view.center(c.node,"detail");
  }
});
for(const kind of ["drama","ad"])$(kind+"-mode").onclick=()=>{
  if(!data||busy||desk.locked()||drama.busy()||writing===kind)return;
  writeDrama(null,null,null,null,null,null,kind);
};
$("board-mode").onclick=()=>{if(!busy&&writing&&!desk.locked())board(drama.current());};
$("board-status").onclick=()=>{if(!drama.busy())desk.open("进度");};
$("new-shot").onclick=newShot;
$("episode-filter").onchange=e=>board(e.target.value);
$("production").onclick=()=>{if(!drama.busy()){if(writing)board(drama.current());desk.open("即梦");}};
desk.dialog.addEventListener("close",()=>{
  if(!writing&&!desk.dialog.open)address({episode:scope,shot:current()?.shot.id,page:!scope&&!current()?"board":""});
});
desk.dialog.querySelector(".batch-start").onclick=()=>{
  desk.pauseMedia();
  imageBatch({api,read:()=>data,active:()=>active,refresh,storage,token,el,
  done:msg=>{desk.notify(msg);}
  });
};
$("motion-mode").onclick=()=>navigate("motion");
$("frames").onclick=()=>{
  stopSequence();
  frames=!frames;
  $("frames").setAttribute("aria-pressed",frames);
  $("frames").textContent=frames?"看原片":"合成帧";icon($("frames"),frames?"film":"frame");
  $("play").disabled=frames;
  for(const c of cols.values()){
    c.main.querySelector("video")?.pause();
    render(c);
  }
};
$("assemble").onclick=async()=>{
  if($("assemble").hidden||busy)return;
  busy=true;
  const body={...version(),op:scope?"storyEpisodeCut":"storyAssemble",shot:"",takeId:null,
    ...(scope?{episode:scope,append:data.hasEdit}:{})};
  try{
    const result=await api("story",{...body,dryRun:true});
    const action=body.append?"追加到现有剪辑片尾":"排入空时间线";
    const label=scope?"「"+scope+"」":"全部镜头";
    const ad=data.shots.some(s=>s.ad&&(!scope||scope===s.episode));
    if(!await confirmation("将"+label+"的 "+result.count+" 个画面按顺序"+action+"？"+
      (body.append?"从 "+result.start.toFixed(2)+" 秒开始，保留原剪点，":"")+"片长将为 "+
      result.duration.toFixed(2)+" 秒。"+(ad?"广告片按分镜时长排入，包含后期黑场，视频优先采用已标记的取用范围。":"视频按取用范围排入，图片默认 3 秒。")+"不新增独立音轨。可撤销。",
      body.append?"确认追加":"排入剪辑"))return;
    stopSequence();
    await api("story",{...body,dryRun:false});
    show(body.append?"已将所选分镜追加到片尾":"已按剧情顺序排入剪辑");
  }catch(e){show(e.message,true);}
  finally{busy=false;await refresh(true);}
};
$("cut-mode").onclick=()=>navigate("cut");
$("review-link").onclick=()=>navigate("review");
$("export-link").onclick=()=>navigate("export");
const finishing=finishingMode("story",()=>{
  if(!data)return null;
  const shot=!writing&&!desk.dialog.open?current()?.shot:null;
  return {project:data.project,version:data.versionName,fingerprint:data.fingerprint,destination:data.destination,
    source:"剧情",seconds:shot?.clip?.start||0,useId:shot?.clip?.id,useKind:"layer",name:shot?.title,
    time:shot&&!shot.clip?"未关联时间线":""};
},()=>{
  stopSequence();
  document.querySelectorAll("video,audio").forEach(media=>media.pause());
});
$("undo").onclick=()=>historyAction("undo");
$("redo").onclick=()=>historyAction("redo");
$("play").onclick=()=>playing?stopSequence():sequence(0);
$("jump").onchange=e=>{stopSequence();activate(cols.get(e.target.value),true);};
$("prev").onclick=()=>step(-1);$("next").onclick=()=>step(1);
$("fit").onclick=()=>view.fit();$("scale").onclick=()=>view.zoom(1);
$("more").onclick=()=>view.step(1.2);$("less").onclick=()=>view.step(1/1.2);
$("fold").onclick=closeAll;
window.addEventListener("keydown",e=>{
  if(e.isComposing||e.target.closest("select,input,textarea,video,[contenteditable]")||document.querySelector("dialog[open],:popover-open"))return;
  if(e.ctrlKey||e.metaKey){
    if(e.key.toLowerCase()==="z"){e.preventDefault();historyAction(e.shiftKey?"redo":"undo");}
    return;
  }
  if(writing)return;
  if(e.key==="ArrowRight")step(1);
  else if(e.key==="ArrowLeft")step(-1);
  else if(e.key.toLowerCase()==="f")view.fit();
  else if(e.key==="Escape"){stopSequence();closeAll();}
  else if(e.code==="Space"&&!frames&&!e.target.closest("button")){
    const v=current()?.main.querySelector("video");
    if(playing)playing.toggle();else if(v)v.paused?v.play().catch(()=>show("原片无法播放",true)):v.pause();
  }else return;
  e.preventDefault();
});
document.addEventListener("visibilitychange",()=>{if(!document.hidden)refresh();else stopSequence();});
async function poll(){
  if(!document.hidden&&!busy){await refresh();desk.pulse();}
  setTimeout(poll,2200);
}
poll();

connectAgent(()=>{
  if(!data)return null;
  const c=current(),player=[...$("world").querySelectorAll("video")].find(v=>!v.paused);
  const selected=writing?[]:c?["shot:"+c.shot.id]:[];
  if(!writing&&c?.take)selected.push("take:"+c.take.id);
  return {...version(),projectId:data.project,mode:finishing.active?"mcp":"story",fps:data.fps,
    frame:Math.round((player?.currentTime||c?.main.querySelector("video")?.currentTime||0)*data.fps),
    selected,tool:"select",panel:finishing.active?"mcp":writing||c?.mode||(c?.expanded?"takes":"story"),zoom:view.scale(),
    playing:!!playing||!!player,focused:document.hasFocus(),
    busy:!!(finishing.active||busy||writing||$("plane").classList.contains("drag")||document.querySelector("dialog[open],:popover-open")||
      document.activeElement?.matches("textarea,input,select")||[...cols.values()].some(v=>v.mode==="notes"&&v.field.disabled))};
},async({op,value})=>{
  const c=current(),v=c?.main.querySelector("video");
  switch(op){
    case "verify":break;
    case "refresh":await refresh(true);break;
    case "select":{
      const key=value[0];
      const next=key?.startsWith("shot:")?cols.get(key.slice(5)):
        [...cols.values()].find(col=>col.shot.layerId&&"layer:"+col.shot.layerId===key);
      if(value.length!==1||!next)throw Error("select one shot:id or linked layer:id");
      stopSequence();activate(next,true);break;
    }
    case "zoom":view.zoom(value);break;
    case "pause":stopSequence();$("world").querySelectorAll("video").forEach(node=>node.pause());break;
    case "play":
      if(!v)throw Error("no candidate video");
      await v.play();break;
    case "seek":
      if(!v||!Number.isFinite(v.duration)||value/data.fps>v.duration)throw Error("outside candidate video");
      stopSequence();v.pause();v.currentTime = videoSeekTime(value/data.fps,data.fps);break;
    default:throw Error("unsupported story command");
  }
});
