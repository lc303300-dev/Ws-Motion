import {noteReceipt,receiptLabel} from "./story-receipt.js";
import {draftRecipient} from "./conversation.js";
import { videoSeekTime } from "./media-time.js";
// One source player. Changing the search, project metadata or the inbox never rebuilds a playing item.
import {sourceList} from "./story-source-list.js";
import {compare} from "./story-compare.js";
import {segmentEditor} from "./story-segments.js";

export function reviewScreen({referenceUI,dialog,host,api,read,active,refresh,version,go,storage,token,el,button,notify,plan,confirmation,focus,updateBack}){
  const root=el("div","screen");
  root.innerHTML=`<div class="screen-stage">
    <button class="screen-prev" aria-label="上一条" title="上一条 ←" data-icon="left" data-icon-only>‹</button>
    <div class="screen-film"></div>
    <button class="screen-next" aria-label="下一条" title="下一条 →" data-icon="right" data-icon-only>›</button>
  </div>
  <div class="screen-info">
    <div class="screen-caption row"><button class="screen-name" data-icon="clip"></button><div class="screen-actions row"></div></div>
    <div class="screen-editor" hidden></div>
  </div>
  <div class="screen-grid" hidden></div>
  <div class="screen-empty" hidden></div>
  <div class="screen-pop" popover="auto"></div>`;
  const q=s=>root.querySelector(s);
  const film=q(".screen-film"),title=q(".screen-name"),actions=q(".screen-actions");
  const editor=q(".screen-editor"),grid=q(".screen-grid"),pop=q(".screen-pop"),empty=q(".screen-empty");
  const tally=dialog.querySelector(".prod-count"),overview=dialog.querySelector(".grid-toggle");
  const mark=el("button","screen-compare");
  mark.hidden=true;
  overview.before(mark);
  const id=r=>r?.submitId||r?.taskId||r?.key||r?.id;
  const label=r=>(r.label==="原片"?r.shot?.title:"")||r.label||r.title||r.shot?.title||"即梦视频";
  const ready=r=>!!(r.key||r.assetId);
  const picture=r=>(r.purpose||"picture")==="picture";
  const original=r=>r.sourceRevision?{key:r.key,sourceRevision:r.sourceRevision}:{key:r.key};
  const query=r=>new URLSearchParams({project:read().project,...(r.key?original(r):{asset:r.assetId})});
  const mediaURL=r=>r.key?"/api/story/history?"+query(r):
    (r.kind==="image"?"/media/":"/media-proxy/")+encodeURIComponent(r.assetId)+"?"+new URLSearchParams({project:read().project});
  const thumbURL=r=>"/api/story/thumbnail?"+query(r);
  let incoming=[];
  const catalog=sourceList({root,el,button,id,label,ready,picture,thumb,focus,read,
    change:()=>{catalog.strip.scrollTop=0;set(incoming);},
    open:r=>playRow(r),
    choose:(r,control)=>{
      if(busy||anchor||closeParts)return;
      if(id(r)!==id(current))openItem(r);
      place(r,true,control);
    }});
  const {strip}=catalog;
  const stampKey=r=>"mf.source.parts."+JSON.stringify([read().project,r.key,...(r.sourceRevision?[r.sourceRevision]:[])]);
  const lastKey=()=>"mf.source.last."+read().project;
  let list=[],current,player,busy=false,gridMode=false,anchor,opening=null,disposed=false;
  let playback="",messageDraft=null,closeParts=null;
  const time=()=>player?.currentTime||0;
  function pause(){player?.pause?.();}
  function release(){
    pause();
    if(player){
      player.onerror=player.onload=player.onloadedmetadata=null;
      player.removeAttribute("src");player.load?.();
    }
    film.replaceChildren();player=null;playback="";
  }
  function readDraft(key){
    try{return JSON.parse(storage(key)||"null");}catch{return null;}
  }
  function marks(r){
    return r.key?(readDraft(stampKey(r))||{segments:[],trim:null}):r.take;
  }
  function rounds(r){
    return read().rounds.filter(f=>f.sourceKey?f.sourceKey===r.key||
      (!r.key&&f.taskId&&(f.taskId===r.submitId||f.taskId===r.taskId)):
      r.shot&&f.shot===r.shot.id&&f.takeId===r.id).reverse();
  }
  const stamp=n=>{
    const ticks=Math.round(n*100);
    return Math.floor(ticks/6000)+":"+String(Math.floor(ticks/100)%60).padStart(2,"0")+"."+String(ticks%100).padStart(2,"0");
  };
  function dismiss(){
    closeParts?.();
    pop.hidePopover();editor.hidden=true;editor.replaceChildren();messageDraft=null;
    root.classList.remove("writing");
    updateBack();
  }
  function popup(control,content,wide=false){
    pop.hidePopover();pop.classList.toggle("wide",wide);
    pop.replaceChildren(content);
    const target=control.getBoundingClientRect();
    pop.style.left=pop.style.top="0";
    pop.showPopover();
    const w=pop.offsetWidth,h=pop.offsetHeight;
    pop.style.left=Math.max(10,Math.min(innerWidth-w-10,target.right-w))+"px";
    pop.style.top=Math.max(10,Math.min(innerHeight-h-10,target.top-h-8))+"px";
  }
  function setGrid(value){
    gridMode=value;grid.hidden=!value;root.classList.toggle("grid-mode",value);
    overview.hidden=value||list.length<2;
    if(value){pause();dismiss();buildGrid();}
    else{grid.replaceChildren();center();}
    updateBack();
  }
  function pin(r){
    anchor=r;
    mark.hidden=!r;
    mark.textContent=r?"取消对比 ×":"";
    notify(r?"点另一条缩略图对比":"");
    updateBack();
  }
  mark.onclick=()=>pin(null);
  const pair=r=>({kind:r.kind||"video",label:label(r),url:mediaURL(r)});
  function center(){if(!gridMode)catalog.reveal(current);}
  function openItem(r,focus=false){
    if(busy||!r)return;
    if(anchor&&id(r)!==id(anchor)){
      if(!ready(r))return notify("这条还没有生成完成");
      pause();const first=anchor;pin(null);
      compare(read().project,pair(first),pair(r));return;
    }
    dismiss();
    current=r;
    storage(lastKey(),id(r));
    if(gridMode)setGrid(false);
    render();
    if(focus)center();
  }
  function playRow(r){
    if(busy)return;
    const comparing=!!anchor;
    openItem(r,true);
    if(!comparing&&player?.play)player.play().catch(()=>{});
  }
  function step(n){
    const at=list.findIndex(r=>id(r)===id(current));
    if(at<0||at+n<0||at+n>=list.length)return;
    const running=player&&!player.paused&&player.tagName==="VIDEO"&&!anchor;
    const focused=strip.contains(document.activeElement);
    openItem(list[at+n],true);
    if(focused)strip.querySelector('[aria-pressed=true]')?.focus({preventScroll:true});
    if(running&&player?.play)player.play().catch(()=>{});
  }
  q(".screen-prev").onclick=()=>step(-1);
  q(".screen-next").onclick=()=>step(1);
  function thumb(r,n,large=false,old=null){
    const item=old||el("button","screen-thumb");
    const selected=r.shot?.selected&&r.shot.selected===r.id;
    const badge=selected?"✓":r.backup?"★":"";
    const url=ready(r)?thumbURL(r):"";
    const key=JSON.stringify([url,badge,large,label(r),r.status,r.progress]);
    if(item.dataset.stamp!==key){
      item.replaceChildren();item.classList.remove("missing");
      item.dataset.stamp=key;
      item.title=label(r);
      if(url){
        const image=el("img");
        image.alt="";image.loading="lazy";image.decoding="async";
        image.onerror=()=>{if(image.parentNode===item){image.remove();item.classList.add("missing");}};
        image.src=url;item.append(image);
      }else item.append(el("small","",r.status==="generating"?(r.progress??0)+"%":r.status==="failed"?"未完成":"待生成"));
      item.append(el("span","screen-ordinal"));
      if(large&&badge)item.append(el("b","",badge));
      if(large)item.append(el("span","screen-thumb-name",label(r)));
    }
    item.querySelector(".screen-ordinal").textContent=String(n+1).padStart(2,"0");
    item.setAttribute("aria-label",(n+1)+" · "+label(r)+(selected?" · 已采用":""));
    item.setAttribute("aria-pressed",String(id(r)===id(current)));
    item.onclick=()=>playRow(r);
    return item;
  }
  function buildGrid(){
    const top=grid.scrollTop;
    grid.replaceChildren(...list.map((r,i)=>thumb(r,i,true)));
    grid.scrollTop=top;
  }
  function syncStrip(){
    catalog.sync();
    if(gridMode)buildGrid();
  }
  function mount(r){
    const url=ready(r)?mediaURL(r):"";
    if(playback===url&&player)return;
    release();
    if(!url){
      film.append(el("div","screen-wait",r.error||(
        r.status==="generating"?"生成中 "+(r.progress??0)+"%":r.status==="failed"?"生成未完成":"等待生成")));
      return;
    }
    playback=url;
    const video=r.kind!=="image";
    const node=player=el(video?"video":"img");
    if(video){node.controls=true;node.playsInline=true;node.preload="auto";}
    else node.alt=label(r);
    node[video?"onloadedmetadata":"onload"]=sizeFilm;
    node.onerror=()=>{if(player===node)film.replaceChildren(el("div","screen-wait","暂时无法播放这条原片"));};
    node.src=url;
    film.append(node);sizeFilm();
  }
  function sizeFilm(){
    const w=player?.videoWidth||player?.naturalWidth,h=player?.videoHeight||player?.naturalHeight;
    const aspect=w&&h?w/h:16/9;
    root.style.setProperty("--source-ratio",aspect);
    root.style.setProperty("--screen-width",Math.min(film.clientWidth,film.clientHeight*aspect)+"px");
  }
  function render(){
    const r=current,index=list.findIndex(v=>id(v)===id(r));
    tally.textContent=(gridMode?"":(index+1)+" / ")+list.length;
    q(".screen-prev").disabled=index<=0||busy;
    q(".screen-next").disabled=index>=list.length-1||busy;
    catalog.mark(r,busy);
    if(!r){tally.textContent="";return;}
    mount(r);
    title.textContent=label(r);
    title.title=label(r)+" · 点名称提意见";
    title.disabled=!ready(r)||busy;
    title.onclick=()=>write(r);
    actions.replaceChildren();
    if(r.shot){
      const jump=button(String(r.number).padStart(2,"0")+" · "+r.shot.title,
        ()=>{pause();dialog.close();go(r.shot.id,r.take?.id);},"screen-linked","在画布定位这镜");
      if(r.title!==label(r))actions.append(jump);
    }
    if(ready(r)){
      const count=rounds(r).length;
      const note=button("提意见"+(count?" "+count:""),()=>write(r),"screen-note");
      if(r.kind==="video"&&picture(r)){
        const {segments=[],trim}=marks(r);
        const range=trim?" · "+trim.start+"–"+trim.end+" 秒":segments.length>1?" "+segments.length:"";
        actions.append(button("分镜"+range,()=>parts(r),"screen-parts","识别或微调分镜"));
      }
      actions.append(note);
      if(picture(r)){
        const selected=r.shot?.selected&&r.shot.selected===r.id;
        const group=focus()&&read().shots.find(s=>s.id===focus());
        const number=group?String(read().shots.indexOf(group)+1).padStart(2,"0"):"";
        const caption=group?"用在 "+(group.unit||"第 "+number+" 镜"):"用这版";
        const use=button(selected?"已采用":caption,()=>place(r,true,use),"screen-use primary",
          group?"采用到 "+[group.episode,group.title].filter(Boolean).join(" · ")+"，剪辑保持原样":"用这版");
        use.disabled=!!selected;
        actions.append(use);
      }
    }
    const more=button("•••",()=>extras(r,more),"screen-more","更多操作");
    more.setAttribute("aria-label","更多操作");
    actions.append(more);
    if(busy)for(const b of actions.children)b.disabled=true;
  }
  function extras(r,control){
    const box=el("div","screen-extra");
    const add=(name,fn)=>box.append(button(name,()=>{pop.hidePopover();fn();}));
    pause();
    if(ready(r)&&list.length>1)add("对比另一版",()=>pin(r));
    if(r.key){
      add(r.shot?"放回对应镜头":"只加为候选",()=>place(r,false,control));
      if(!r.shot)add("作为参考",()=>place(r,false,control,"reference"));
    }else if(r.shot&&r.assetId&&picture(r)&&r.shot.selected!==r.id){
      add(r.backup?"取消备选":"留作备选",()=>commit(r,{op:"storyBackup",shot:r.shot.id,takeId:r.id,backup:!r.backup},
        r.backup?"已取消备选":"已放进选集").catch(()=>{}));
    }
    if(r.shot)add("在画布定位",()=>{dialog.close();go(r.shot.id,r.id);});
    if(r.prompt||r.taskId||r.submissions?.length)add("提示词与任务",()=>{
      const pane=el("div","screen-details");
      const original=r.submissions?.[0]?.prompt||r.prompt;
      pane.append(el("strong","",r.key||r.submissions?.length||r.submitId?"即梦提交原文":"提示词"),referenceUI.original(r));
      if(original)pane.append(button("复制提示词",async()=>{
        try{await navigator.clipboard.writeText(original);notify("提示词已复制");}
        catch{notify("请选中文字复制");}
      }));
      pane.append(el("small","",[r.model,r.ratio,r.batch,r.taskId,r.submitId].filter(Boolean).join(" · ")));
      popup(control,pane,true);
    });
    popup(control,box);
  }
  async function commit(r,change,done,path="story"){
    if(busy)return;
    busy=true;pause();
    const payload={...version(),...change};
    const at=time();
    const old=player;
    render();
    try{
      await api(path,{...payload,dryRun:true});
      const result=await api(path,{...payload,dryRun:false});
      await refresh(true);
      if(!disposed){
        if(player&&player!==old&&id(current)===id(r))seek(at);
        const after=version();
        notify(done,after.revision===payload.revision+1&&read().canUndo?{
          label:"撤销",click:()=>undo(after)
        }:null);
      }
      return result;
    }catch(e){
      if(!disposed)notify(e.message);
      throw e;
    }finally{busy=false;if(!disposed)render();}
  }
  async function undo(after){
    if(busy||disposed)return;
    if(after.fingerprint!==read().fingerprint||after.revision!==read().revision){
      notify("工程已有新的修改，请回画布查看");return;
    }
    busy=true;pause();
    const at=time(),before=id(current);
    try{
      await api("undo",after);
      await refresh(true);
      if(!disposed){
        if(id(current)===before)seek(at);
        notify("已撤销");
      }
    }catch(e){if(!disposed)notify(e.message);}
    finally{busy=false;if(!disposed)render();}
  }
  function place(r,adopt,control,purpose=r.purpose||"picture"){
    if(busy)return;
    pause();
    const choose=shot=>{
      pop.hidePopover();
      const target=shot.unit||"第 "+String(read().shots.indexOf(shot)+1).padStart(2,"0")+" 镜";
      const message=(adopt?"已采用":purpose==="reference"?"已作为参考加入":"已加入候选")+" · "+target;
      if(!r.key){
        commit(r,{op:"storyPick",shot:shot.id,takeId:r.id},message).catch(()=>{});
        return;
      }
      const saved=purpose==="picture"?readDraft(stampKey(r)):null;
      commit(r,{...original(r),shot:shot.id,purpose,adopt,...(saved||{})},message,"story/attach").catch(()=>{});
    };
    if(focus()){
      const target=read().shots.find(s=>s.id===focus());
      if(!target||r.shot&&r.shot.id!==target.id)return notify("镜头已变化，请重新选择");
      return choose(target);
    }
    if(r.shot)return choose(r.shot);
    const shots=read().shots,box=el("div","screen-picker");
    box.append(el("strong","",adopt?"用在哪一镜？":"加到哪一镜？"));
    const menu=el("div","screen-targets"),filter=el("input");
    filter.type="search";filter.placeholder="搜镜头名或序号";filter.setAttribute("aria-label","找镜头");
    function show(){
      const key=filter.value.trim().toLowerCase();
      menu.replaceChildren();
      for(const [i,shot] of shots.entries()){
        const name=String(i+1).padStart(2,"0")+"　"+[shot.episode,shot.title].filter(Boolean).join(" · ");
        if(!name.toLowerCase().includes(key))continue;
        const linked=r.usage?.clips.includes(i+1);
        const b=button(name,()=>choose(shot),shot.id===active()?"on":"");
        if(linked)b.append(el("small","source-origin","原片在用"));
        b.dataset.shot=shot.id;
        menu.append(b);
      }
      if(!menu.children.length&&shots.length)menu.append(el("small","","没有匹配的镜头"));
    }
    filter.oninput=show;
    if(shots.length>7)box.append(filter);
    box.append(menu,button("新建镜头",()=>{
      pop.hidePopover();
      plan(false,first=>{
        const shot=read().shots.find(s=>s.id===first);
        if(shot&&!disposed)choose(shot);
      });
    },"screen-new"));
    box.append(el("small","","只改画布，剪辑保持不变"));
    show();popup(control,box,true);
    const origin=menu.querySelector(".source-origin")?.parentElement;
    (origin||menu.querySelector(".on"))?.scrollIntoView({block:"nearest"});
  }
  function seek(at){
    const v=player;
    if(!v?.pause)return;
    v.pause();
    const run=()=>{if(v===player)v.currentTime = videoSeekTime(Math.min(v.duration,at));};
    if(v.readyState>=1)run();else v.addEventListener("loadedmetadata",run,{once:true});
  }
  function parts(r){
    if(!player?.pause||busy)return;
    pause();dismiss();notify("");
    const base=version(),local=!!r.key;
    const origin=local?original(r):{shot:r.shot.id,takeId:r.id};
    root.classList.add("writing","splitting");editor.hidden=false;
    closeParts=segmentEditor({take:marks(r),at:time(),local,
      inline:{host:editor,video:player,
        lock(value){busy=value;overview.disabled=value;if(!busy&&!disposed)render();},
        closed(){closeParts=null;editor.hidden=true;root.classList.remove("writing","splitting");updateBack();}},
      detect:()=>api("story/detect",null,{...origin,fingerprint:base.fingerprint}),
      save:async(segments,trim)=>{
        if(local){
          storage(stampKey(r),JSON.stringify({segments,trim}));
          notify("分镜已暂存，选用时一起放入画布");
        }else{
          const change={...base,...origin,op:"storySegments",segments,trim};
          await api("story",{...change,dryRun:true});
          await api("story",{...change,dryRun:false});
          await refresh(true);
        }
      },
      comment:(part,seconds)=>{seek(seconds);write(current,seconds,part);}
    });
    updateBack();
  }
  function write(r,seconds=time(),segment=null,replay=null){
    if(!r||!ready(r)||busy)return;
    pause();dismiss();
    const data=read(),base=version();
    const recorded=marks(r)?.segments||[];
    const selected=(replay&&!r.key?null:segment)||recorded.find((x,i)=>
      x.start<=seconds&&(seconds<x.end||i===recorded.length-1&&seconds===x.end));
    const key="mf.screen.note."+JSON.stringify([data.project,id(r),selected?.id||"",...(r.sourceRevision?[r.sourceRevision]:[])]);
    const draft=readDraft(key)||{text:"",protect:"",seconds,requestId:token()};
    if(selected&&(draft.seconds<selected.start||draft.seconds>selected.end))draft.seconds=seconds;
    if(!replay&&draft.text)seek(draft.seconds);
    root.classList.add("writing");editor.hidden=false;
    const area=el("div","screen-input");
    const tag=el("span","screen-at",[(selected?.title||""),stamp(draft.seconds)].filter(Boolean).join(" · "));
    const field=el("textarea");
    field.maxLength=4000;field.rows=1;field.value=draft.text;
    field.placeholder="这里想怎么改？";field.setAttribute("aria-label","修改意见");
    const protect=el("input","screen-keep");
    protect.maxLength=600;protect.placeholder="哪些地方要保留？";protect.value=draft.protect||"";
    protect.hidden=!protect.value;
    const save=()=>{
      draft.text=field.value;draft.protect=protect.value;draft.destination=recipient.target;
      const receipt=noteReceipt(read().rounds,draft);
      if(receipt==="confirmed")draft.text=draft.protect=field.value=protect.value="";
      if(receipt==="confirmed"||receipt==="changed"||receipt==="failed")draft.requestId=token();
      storage(key,draft.text||draft.protect?JSON.stringify(draft):null);
      const changed=!recipient.check();
      recipient.button.disabled=busy||receipt==="waiting";
      send.disabled=!draft.text.trim()||busy||receipt==="waiting"||changed;
      send.title=receipt==="waiting"?"正在确认送达，请勿重复发送":changed?"接收对话已变化，请核对":
        receipt==="uncertain"?"尚未确认送达，重发前请核对对话":"";
      field.style.height="auto";field.style.height=field.scrollHeight+2+"px";
    };
    const send=button(data.destination?"发送":"复制给 Agent",dispatch,"primary");
    const recipient=draftRecipient(read,()=>{
      send.textContent=recipient.target?"发送":"复制给 Agent";
      save();field.focus({preventScroll:true});
    },draft.destination);
    const keep=button("保留项",()=>{
      protect.hidden=!protect.hidden;if(!protect.hidden)protect.focus();
    },"screen-lock");
    const close=button("×",dismiss,"close-note","收起，保留草稿");
    field.oninput=protect.oninput=save;
    field.onkeydown=protect.onkeydown=e=>{
      if(e.isComposing||e.keyCode===229)return;
      if(e.key==="Enter"&&(e.ctrlKey||e.metaKey)){e.preventDefault();send.click();}
    };
    area.append(tag,field,keep,recipient.button,send,close);
    const history=el("div","screen-history"),notes=rounds(r);
    function fill(){
      history.replaceChildren();
      const all=rounds(r);
      const here=replay?all.findIndex(f=>f.id===replay.id):-1;
      if(here>0)all.unshift(...all.splice(here,1));
      for(const f of all){
        const line=el("div");
        const intro=[stamp(f.seconds),f.segment?.title,receiptLabel(f)];
        line.append(button(intro.filter(Boolean).join(" · "),()=>{seek(f.seconds);write(current,f.seconds,f.segment,f);}),
          el("span","",f.text+(f.protect?"　保留 · "+f.protect:"")));
        if(f.reply)line.append(el("p","",f.reply));
        history.append(line);
      }
    }
    messageDraft={update:()=>{fill();if(!busy)save();}};updateBack();
    editor.append(area,protect);
    if(notes.length||replay){fill();editor.append(history);}
    save();
    if(!replay)field.focus({preventScroll:true});
    async function dispatch(){
      if(send.disabled||busy)return;
      const destination=recipient.target;
      if(!destination){
        const text=["【即梦原片】",data.project,label(r),r.submitId||r.taskId,r.shot?.title,
          selected&&selected.title+" "+selected.start+"–"+selected.end+" 秒",stamp(draft.seconds),
          "\n"+draft.text,draft.protect&&"\n保留 · "+draft.protect].filter(Boolean).join(" · ");
        try{await navigator.clipboard.writeText(text);notify("已复制原片位置和意见");}
        catch{field.select();notify("请按 Ctrl+C 复制意见");}
        return;
      }
      if(noteReceipt(read().rounds,draft)==="uncertain"){
        if(!await confirmation("上次发送可能已入队。已核对接收对话并确认需要重发吗？","确认重发"))return;
        if(busy||!field.isConnected||send.disabled||noteReceipt(read().rounds,draft)!=="uncertain")return;
        draft.requestId=token();
        save();
      }
      if(data.fingerprint!==read().fingerprint||destination!==read().destination){
        notify("工程或接收对话已变，请重新点片名核对");return;
      }
      const source=r.key?{sourceKey:r.key,sourceRevision:r.sourceRevision}:{shot:r.shot.id,takeId:r.id};
      busy=true;field.disabled=protect.disabled=send.disabled=close.disabled=true;
      try{
        const result=await api("story/message",{...source,...draft,fingerprint:base.fingerprint,destination,segment:selected});
        storage(key,null);dismiss();notify(result.notice||"意见已入队");
      }catch(e){notify(e.message);}
      finally{
        await refresh(true);busy=false;
        if(!disposed){
          field.disabled=protect.disabled=send.disabled=close.disabled=false;
          if(field.isConnected)save();
          render();
        }
      }
    }
  }
  function set(rows,round=null,source=null){
    if(disposed)return;
    if(round)opening=round;
    const old=current,offset=strip.scrollTop;
    const oldIndex=old?list.findIndex(r=>id(r)===id(old)):-1;
    const before=catalog.offset(old);
    incoming=rows;
    list=catalog.arrange(rows,!!(opening||source));
    const find=key=>list.find(r=>id(r)===key);
    const previous=find(id(old));
    const target=opening?list.find(r=>r.key===opening.sourceKey||
      (!r.key&&opening.taskId&&(r.submitId===opening.taskId||r.taskId===opening.taskId))):
      source&&list.find(r=>r.key===source||r.receipt===source||r.id==="archive-"+source);
    if(source&&!target)notify("链接中的原片不可用，请核对后再选片");
    current=target||previous||(busy&&oldIndex>=0&&list[Math.min(oldIndex,list.length-1)])||(!focus()&&find(storage(lastKey())))||list.find(ready)||list[0];
    if(!previous||target||old&&mediaURL(old)!==mediaURL(previous))dismiss();
    if(anchor&&!find(id(anchor)))pin(null);
    overview.hidden=gridMode||list.length<2;
    syncStrip();
    empty.hidden=!!current;
    root.classList.toggle("empty",!current);
    if(!current){
      dismiss();release();catalog.mark(null,busy);
      tally.textContent="";empty.textContent="没有找到匹配的视频";
      return;
    }
    render();
    if(previous&&!target){
      const top=catalog.offset(previous);
      strip.scrollTop=before==null||top==null?offset:offset+top-before;
      messageDraft?.update();
    }
    else center();
    if(opening){
      const round=opening;opening=null;
      if(target&&ready(target)){
        setGrid(false);seek(round.seconds);write(target,round.seconds,round.segment,round);
      }else notify("原片已变化，原意见仍保存在「意见」里");
    }
  }
  function backTarget(){
    if(messageDraft||closeParts)return {label:"原片",go:dismiss};
    if(anchor)return {label:"选片",go:()=>pin(null)};
    if(gridMode)return {label:"原片列表",go:()=>{setGrid(false);render();}};
  }
  function keyboard(e){
    if(!dialog.open||e.isComposing||e.defaultPrevented||document.querySelector("dialog[open]:not(.production),:popover-open"))return;
    if(e.key==="Escape"){
      const target=backTarget();
      if(busy||target){
        e.preventDefault();
        if(!busy)target.go();
      }
      return;
    }
    if(e.target.closest("input,textarea,select")||e.altKey||e.ctrlKey||e.metaKey||gridMode||busy||closeParts)return;
    if(e.target.closest("video"))return;
    if(e.key==="ArrowRight"||e.key==="ArrowDown")step(1);
    else if(e.key==="ArrowLeft"||e.key==="ArrowUp")step(-1);
    else if(e.code==="Space"&&player?.play&&(!e.target.closest("button")||e.target.closest(".screen-strip,.source-variants"))){
      if(player.paused)player.play().catch(()=>{});else pause();
    }else return;
    e.preventDefault();
  }
  overview.onclick=()=>{setGrid(true);render();};
  const observer=new ResizeObserver(entries=>{
    for(const {target} of entries)if(target===film)sizeFilm();else center();
  });
  observer.observe(strip);observer.observe(film);
  host.replaceChildren(root);
  setGrid(false);
  document.addEventListener("keydown",keyboard);
  return {set,backTarget,locked:()=>busy,dispose(){
    disposed=true;closeParts?.();release();pop.hidePopover();observer.disconnect();mark.remove();root.remove();
    overview.hidden=true;overview.onclick=null;document.removeEventListener("keydown",keyboard);
  }};
}
