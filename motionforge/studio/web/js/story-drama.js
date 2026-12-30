import {pendingReceipt,receiptLabel as status} from "./story-receipt.js";
import {cliPermission} from "./story-image-route.js";
import {draftRecipient,noteDraft} from "./conversation.js";
// A single writing surface. Only three documents are exposed to the author.
import {cardShelf,scriptMentions} from "./story-drama-views.js";
import {cardWorkshop} from "./story-card-workshop.js";

import {adWall} from "./story-ad.js";
import {adPages,adPaper,adInstruction} from "./story-ad-script.js";
import {adImport} from "./story-ad-import.js";

const dramaPages={
  novel:["小说式脚本","写下这一集的故事，或粘贴已有小说…"],
  execution:["执行脚本","写下每段发生什么、怎么拍、人物说什么。也可以直接粘贴执行脚本…"],
  prompts:["即梦 AI 脚本","粘贴或修改准备交给即梦的脚本…"]
};
const nextPage={brief:"execution",novel:"execution",execution:"prompts"};
const pageFor=k=>({outline:"novel",dialogue:"novel",diagnosis:"novel",director:"execution",
  groups:"execution",style:"prompts",delivery:"prompts"}[k]||k);
const empty=name=>({name,pages:{},materials:[],warnings:{},batch:""});

// A verified source used by the displayed cut is visible without a silent project import.
function includeArchive(model,state,firstEpisode){
  const byId=new Map(model.materials.map(c=>[c.id,c]));
  const usage=model.usage??={};
  model.archived=[];
  for(const [i,shot] of state.shots.entries()){
    if(shot.episode?shot.episode!==model.name:model.name!==firstEpisode)continue;
    const current=shot.takes.find(t=>t.id===shot.selected)||shot.takes.find(t=>t.assetId&&t.assetId===shot.clip?.assetId)
      ||shot.takes.find(t=>t.assetId);
    for(const t of shot.takes){
      const sources=t.submissions|| (t.compositeRefs?[{refs:t.compositeRefs,label:"后期合成"}]:[]);
      const used=t===current||t.assetId&&t.assetId===shot.clip?.assetId;
      for(const source of sources)for(const r of source.refs){
        if(!r.category||!r.key||r.kind!=="image"||r.missing)continue;
        const id="linked-"+r.key;
        if(!byId.has(id)){
          if(!used)continue;
          const row={kind:r.category,archive:r.key,id,name:r.label.replace(/\.[^.]+$/,"")};
          model.archived.push(row);byId.set(id,row);
        }
        const list=usage[id]??=[];
        if(list.some(u=>u.take===t.id&&u.shot===shot.id&&u.sourceTask===source.taskId))continue;
        const card=byId.get(id);
        const stale=!card.archive&&r.originalAssetId&&r.originalAssetId!==card.assetId;
        list.push({shot:shot.id,episode:shot.episode,take:t.id,version:source.label,
          sourceTask:source.taskId,origin:used?(stale?"replaced":"take"):"previous",title:shot.title,
          assetId:used&&stale?r.originalAssetId:null,
          label:shot.unit||"镜 "+String(i+1).padStart(2,"0")});
      }
    }
  }
}

export function dramaDesk({root,activity,api,read,version,token,storage,el,button,refresh,show,openImage,board,link,updateBack}){
  const rail=el("div","drama-rail"),main=el("div","drama-main"),sheet=el("div","drama-sheet");
  const pop=el("dialog","drama-pop");
  document.querySelector("#story-nav .scope").append(rail);
  root.append(main,pop);main.append(sheet);
  let name="",stage="novel",model,stamp,saving=false,loading=0,openShot="",round="";
  let pendingUpdate=false,waiting=false,folder,syncWriting;
  const apiPath="story/drama",filter={};
  let ad=false,pages=dramaPages,editor,textView=false,cardTab="review",paperOrigin=null,wallTop=0;
  const gallery=()=>ad&&stage==="execution"&&!textView;
  const firstStage=()=>ad?"brief":"novel";
  const firstPage=row=>row?.states.prompts?"prompts":row?.states.execution?"execution":firstStage();
  const groupName=()=>ad?"广告片":"剧集",nameLabel=()=>ad?"片名":"剧集名",production=()=>ad?"ad":"drama";
  const allEpisodes=()=>read()?.episodes||[];
  const episodes=()=>allEpisodes().filter(e=>(e.production==="ad")===ad);
  const exists=value=>allEpisodes().some(e=>e.name===value)||localNames().includes(value);
  const libraryKinds=()=>["character","scene","shot","prop",ad?"reference":"voice"];
  const row=()=>episodes().find(e=>e.name===name);
  const localNames=()=>saved(key("names","",""),[]).filter(n=>!allEpisodes().some(e=>e.name===n));
  const choices=()=>episodes().concat(localNames().map(name=>({name,local:true})));
  function keepName(value,on){
    const names=new Set(localNames());
    if(on)names.add(value);else names.delete(value);
    storage(key("names","",""),JSON.stringify([...names]));
  }
  const page=()=>model?.pages[stage];
  const text=()=>page()?.text??(stage==="novel"?[model?.pages.outline?.text,model?.pages.dialogue?.text].filter(Boolean).join("\n\n"):"");
  const key=(kind="draft",section=stage,episode=name)=>"mf."+production()+"."+JSON.stringify([read().project,episode,section,kind]);
  const last=()=>"mf."+production()+".last."+read().project;
  const saved=(place,otherwise=null)=>{try{return JSON.parse(storage(place)||"null")??otherwise;}catch{return otherwise;}};
  const draft=()=>saved(key())||(stage==="novel"&&!page()?saved(key("draft","outline")):null);
  const valid=value=>Object.hasOwn(pages,value);
  const unique=()=>{
    let n=1;
    const value=()=>ad?"广告片 "+String(n).padStart(2,"0"):"第"+n+"集";
    while(name===value()||exists(value()))n++;
    return value();
  };
  const input=(value,label,limit=120)=>{
    const field=el("input");field.value=value;field.setAttribute("aria-label",label);field.maxLength=limit;
    field.autocomplete="off";return field;
  };
  const label=(name,field)=>{
    const group=el("label");group.append(el("span","",name),field);return group;
  };
  const warn=note=>el("div","drama-warning",note);
  const rowButtons=(...buttons)=>{
    const line=el("div","d-buttons");line.append(...buttons);return line;
  };
  function message(t,bad=false){
    if(!pop.open)return show(t,bad);
    const info=pop.querySelector(".drama-alert");
    info.classList.toggle("error",bad);info.textContent=t;
  }
  function clearDialog(){
    pop.querySelectorAll("audio,video").forEach(a=>a.pause());
    delete pop.dataset.folder;delete pop.dataset.work;delete pop.dataset.links;delete pop.dataset.ad;
    pop.classList.remove("d-hover");
    pop.ondragover=pop.ondragleave=pop.ondrop=null;
  }
  function modal(title){
    clearDialog();
    const heading=el("div","d-head"),fields=el("div","drama-fields");
    const cancel=button("×",()=>pop.close(),"d-dismiss","关闭");
    cancel.setAttribute("aria-label","关闭");
    heading.append(el("h2","",title),cancel);
    pop.replaceChildren(heading,fields,el("div","drama-alert"));
    pop.setAttribute("aria-label",title);
    if(!pop.open)pop.showModal();
    return fields;
  }
  for(const type of ["dragover","drop"])document.addEventListener(type,e=>{
    if(!root.hidden&&Array.from(e.dataTransfer?.types||[]).includes("Files"))e.preventDefault();
  });
  const work=cardWorkshop({pop,el,button,modal,read,episode:()=>model,api,submit,request,importFiles,
    storage,token,openImage,message,writeScript:()=>{pop.close();choose(firstStage());},
    back:(kind,top,from)=>!from&&gallery()&&kind==="shot"?pop.close():folder(from||kind,top),canPlan:()=>!!(draft()?.value?.trim()||
      model.ad?.rows.length||editor?.hasRows()||["brief","novel","execution","prompts","director","outline","dialogue"].some(k=>model.pages[k]?.text))});
  pop.oncancel=e=>{if(saving)e.preventDefault();else if(pop.dataset.work&&work.escape())e.preventDefault();};
  pop.onclose=()=>{
    if(pop.open)return;
    clearDialog();pop.replaceChildren();
    if(pendingUpdate&&!saving)update();
  };
  function lock(on){
    saving=on;
    for(const node of [rail,sheet,pop])node.inert=on;
    root.setAttribute("aria-busy",String(on));
  }
  function remember(){
    storage(last(),JSON.stringify({name,stage}));
    storage(key("stage",""),stage);
    document.title=name+" · "+(textView?"镜头卡文字稿":pages[stage][0])+" · "+read().title+" · "+read().versionName;
    link({production:production(),episode:name,stage,shot:openShot,round,page:pageMode()});
    updateBack();
  }
  function pageMode(){
    return textView?"text":gallery()&&openShot&&cardTab==="prompt"?"prompt":"";
  }
  function position(){
    return {production:production(),stage,shot:openShot,page:pageMode(),paperOrigin,wallTop,top:main.scrollTop,
      scroll:sheet.querySelector(".ad-page,.drama-text")?.scrollTop};
  }
  function restoreScroll(origin){
    main.scrollTop=origin.top||0;
    const field=sheet.querySelector(".ad-page,.drama-text");
    if(field&&origin.scroll!=null)field.scrollTop=origin.scroll;
  }
  function choose(next,shot="",reply="",textOnly=false,fromPaper=null){
    if(saving||waiting)return;
    if(gallery()&&!openShot)wallTop=main.scrollTop;
    paperOrigin=fromPaper;
    next=pageFor(next);
    if(valid(next))stage=next;
    textView=ad&&stage==="execution"&&textOnly;cardTab="review";
    openShot=shot;round=reply;remember();render();
  }
  function createEpisode(){
    const fields=modal("新建"+groupName()),field=input(unique(),nameLabel());
    const create=()=>{
      const value=field.value.trim();
      if(!value||/[\/\\\x00-\x1f]/.test(value))return message("请填写名称，不含斜杠。",true);
      if(exists(value))return message("已有同名剧集或广告片，请换一个名字。",true);
      pop.close();open(value,firstStage());
    };
    field.onkeydown=e=>{if(e.key==="Enter"&&!e.isComposing)create();};
    fields.append(label(nameLabel(),field),el("p","","保存第一份稿件或资料卡后，"+groupName()+"会出现在工程里。"),
      rowButtons(button("开始写",create,"primary")));
    field.select();
  }
  function renameNew(){
    const fields=modal(nameLabel()),field=input(name,nameLabel());
    const submit=()=>{
      const value=field.value.trim();
      if(!value||/[\/\\\x00-\x1f]/.test(value))return message("请填写名称，不含斜杠。",true);
      if(value!==name&&exists(value))return message("已有同名剧集或广告片。",true);
      if(value!==name){
        for(const section of Object.keys(pages))for(const kind of ["draft","ask"]){
          const old=key(kind,section),next=key(kind,section,value);
          for(const suffix of kind==="ask"?["",".recipient"]:[""]){
            if(storage(old+suffix)!=null){storage(next+suffix,storage(old+suffix));storage(old+suffix,null);}
          }
        }
        if(localNames().includes(name)){keepName(name,false);keepName(value,true);}
        name=value;model.name=name;remember();render();
      }
      pop.close();
    };
    field.onkeydown=e=>{if(e.key==="Enter"&&!e.isComposing)submit();};
    fields.append(label("保存后用这个名字标记每组镜头",field),rowButtons(button("确定",submit,"primary")));
    field.select();
  }
  function side(){
    const pick=el("div","drama-episode"),select=el("select");
    if(row()){
      select.setAttribute("aria-label","选择"+groupName());
      for(const episode of choices())select.add(new Option(episode.name+(episode.local?" · 草稿":""),episode.name));
      select.value=name;
      select.onchange=()=>open(select.value);
      pick.append(select);
    }else{
      const title=button(ad?name:name+" ✎",renameNew,"d-name","设置"+nameLabel());
      pick.append(title);
      if(choices().some(e=>e.name!==name)){
        select.setAttribute("aria-label","选择已有"+groupName());select.className="d-other";
        select.add(new Option("切换…",""));
        for(const episode of choices())if(episode.name!==name)select.add(new Option(episode.name+(episode.local?" · 草稿":""),episode.name));
        select.onchange=()=>{if(select.value)open(select.value);};
        pick.append(select);
      }
    }
    const add=button("＋",createEpisode,"d-add","新建"+groupName());add.setAttribute("aria-label","新建"+groupName());
    pick.append(add);rail.replaceChildren(pick);
  }
  function localText(value){
    const base=draft()?.base??text();
    storage(key(),value.trim()===text()?null:JSON.stringify({base,value}));
    if(!row())keepName(name,Object.keys(pages).some(k=>storage(key("draft",k))));
  }
  async function open(next,section,shot,reply,workshop,library,kind=production(),origin){
    if(saving)return;
    editor?.dispose();editor=syncWriting=null;
    textView=false;cardTab="review";ad=kind==="ad";pages=ad?adPages:dramaPages;
    const foreign=n=>allEpisodes().some(e=>e.name===n&&(e.production==="ad")!==ad);
    const previous=saved(last());
    name=next&&!foreign(next)?next:previous?.name&&!foreign(previous.name)?previous.name:episodes().at(-1)?.name||unique();
    const target=pageFor(section)||pageFor(storage(key("stage","")));
    stage=valid(target)?target:ad?(row()?.states.execution?"execution":"brief"):firstPage(row());
    if(ad&&stage==="execution"){
      if(!shot)textView=origin?.page==="text"||(origin?.page!==""&&!!saved(key("lines","execution")));
      else if(origin?.page==="prompt")cardTab="prompt";
    }
    paperOrigin=origin?.paperOrigin||null;wallTop=origin?.wallTop||0;
    openShot=shot||"";round=reply||"";
    model=empty(name);pendingUpdate=false;remember();
    rail.replaceChildren();sheet.replaceChildren(el("p","d-hint","正在打开 "+name+"…"));
    await load();
    if(root.hidden)return;
    if(origin?.top!=null)restoreScroll(origin);
    if(shot&&section==="groups"&&!ad)seeGroup(shot);
    else if(reply)showRound(reply);
    else if(workshop&&libraryKinds().includes(workshop)&&!["voice","reference"].includes(workshop)&&folder)work.open(workshop);
    else if(folder&&(libraryKinds().includes(library)||(ad&&library==="all")))folder(library);
    else if(ad&&section==="materials"&&folder)folder("all");
  }
  async function load(keep=false){
    const query=++loading,initial=version();
    waiting=true;
    try{
      const result=row()?await api(apiPath,null,{episode:name}):initial;
      if(query!==loading||root.hidden)return;
      if(result.fingerprint!==read().fingerprint){
        waiting=false;await refresh(true);
        if(query===loading&&result.fingerprint!==read().fingerprint)throw Error("版本已变化，请重新打开。");
        if(query!==loading)return;
      }
      const scroll=main.scrollTop,field=sheet.querySelector("textarea"),focus=field&&field===document.activeElement;
      const start=field?.selectionStart,end=field?.selectionEnd,top=field?.scrollTop;
      model=result.episode||empty(name);stamp={revision:result.revision,fingerprint:result.fingerprint};
      if(ad){
        model.production="ad";
        model.ad??={fps:read().fps,rows:[],prompts:{},bases:{},notes:""};
      }else includeArchive(model,read(),episodes()[0]?.name||name);
      pendingUpdate=false;render(keep);
      if(keep){
        main.scrollTop=scroll;
        const next=sheet.querySelector("textarea");
        if(next&&focus){next.focus({preventScroll:true});next.setSelectionRange(start,end);next.scrollTop=top;}
      }
    }catch(e){
      if(query!==loading)return;
      sheet.replaceChildren(warn(e.message),button("重新读取",()=>load()));
    }finally{if(query===loading)waiting=false;}
  }
  async function update(){
    if(root.hidden||saving||waiting)return;
    const changed=stamp?.fingerprint!==read().fingerprint||stamp?.revision!==read().revision;
    if(!changed&&!pendingUpdate){
      notices();
      if(pop.open&&pop.dataset.work)work.progress();
      if(pop.open&&pop.dataset.folder)folder?.progress();
      return;
    }
    if(!pop.open)return load(true);
    if(pop.dataset.work){
      if(!work.canRefresh()){pendingUpdate=true;work.progress();return;}
      await load(true);
      if(pop.open&&pop.dataset.work)work.reload();
      return;
    }
    const kind=pop.dataset.folder;
    if(!kind||pop.querySelector(".d-rename")||[...pop.querySelectorAll("audio,video")].some(a=>!a.paused)){
      pendingUpdate=true;return;
    }
    const top=pop.querySelector(".d-files")?.scrollTop;
    await load(true);
    if(pop.open&&pop.dataset.folder===kind&&!pop.querySelector(".d-rename"))folder(kind,top);
  }
  function hide(){
    loading++;waiting=false;pendingUpdate=false;
    editor?.dispose();editor=syncWriting=null;
    if(pop.open)pop.close();
    root.querySelectorAll("audio,video").forEach(a=>a.pause());
  }
  async function submit(edits,after,stay=false){
    if(saving||waiting)return;
    if(ad&&!textView&&saved(key("lines","execution"))&&edits.some(e=>e.op==="storyAd"||e.op==="storyPublish")){
      return message("文字稿还有未保存的修改。请先到「镜头卡」打开文字稿核对。",true);
    }
    lock(true);
    try{
      const body={...stamp,episode:name,production:production(),edits};
      await api(apiPath,{...body,dryRun:true});
      const result=await api(apiPath,{...body,dryRun:false});
      keepName(name,false);
      if(ad)for(const edit of edits)if(edit.op==="storyAd"){
        if(edit.rows)storage(key("lines","execution"),null);
        for(const code of Object.keys(edit.prompts||{}))storage(key("prompt",code),null);
      }
      for(const item of edits)if(item.op==="storyDraft"){
        storage(key("draft",item.stage),null);
        if(item.stage==="novel")storage(key("draft","outline"),null);
      }
      if(pop.open&&!stay)pop.close();
      await refresh(true);
      await load();
      lock(false);
      after?.(result);
      return result;
    }catch(e){
      message(e.message,true);
      await refresh(true);
      if(!pop.open)await load(true);else pendingUpdate=true;
    }finally{lock(false);}
  }
  async function importFiles(kind,files,options={}){
    if(saving||waiting||root.hidden||!files.length)return;
    if(!options.purpose&&files.length>512-model.materials.length)return message("最多存放 512 份参考，请减少文件数量。",true);
    if(files.reduce((n,f)=>n+f.size,0)>1024**3)return message("本次超过 1 GB，请分批拖入。",true);
    const params=new URLSearchParams({...stamp,project:read().project,episode:name,kind,production:production(),...options});
    const manifest=JSON.stringify(files.map(({name,size})=>({name,size})))+"\n";
    lock(true);message("正在导入 "+files.length+" 个文件…");
    try{
      const reply=await fetch("/api/story/drama/import?"+params,{method:"POST",
        body:new Blob([manifest,...files],{type:"application/octet-stream"})});
      const info=await reply.json();
      if(!reply.ok)throw Error(typeof info.detail==="string"?info.detail:"导入失败，请检查文件。");
      const count=info.added.length;
      if(count){
        keepName(name,false);
        await refresh(true);await load(true);
        if(pop.open&&(pop.dataset.folder===kind||pop.dataset.folder==="all"))folder(pop.dataset.folder,Infinity);
      }
      const missed=info.skipped;
      const warning=missed.length?"已跳过 "+missed.length+" 个空文件、格式不符或损坏的文件（"+missed.slice(0,3).join("、")+(missed.length>3?"…":"")+"）":"";
      const filled=info.filled?"，已补齐 "+info.filled+" 张同名空卡":"";
      message((count?"已导入 "+count+" 个文件"+filled+"。":"")+warning,!!missed.length);
      return {...info,warning};
    }catch(e){
      await refresh(true);
      if(stamp?.fingerprint!==read().fingerprint||stamp?.revision!==read().revision){
        await load(true);
        if(pop.open&&(pop.dataset.folder===kind||pop.dataset.folder==="all"))folder(pop.dataset.folder);
      }
      message(e.message,true);
    }finally{lock(false);}
  }
  async function importAsset(file){
    if(saving||waiting||root.hidden||!pop.open)return;
    const params=new URLSearchParams({...stamp,project:read().project,filename:file.name,compact:"true"});
    lock(true);message("正在导入本地素材…");
    try{
      const reply=await fetch("/api/assets/import?"+params,{method:"POST",body:file,
        headers:{"Content-Type":"application/octet-stream"}});
      const info=await reply.json();
      if(!reply.ok)throw Error(typeof info.detail==="string"?info.detail:"文件未能导入。");
      stamp={fingerprint:info.fingerprint,revision:info.revision};
      await refresh(true);
      message("已导入工程，保存资料卡后关联。");
      return {assetId:info.importedAssetId,kind:info.kind,label:info.label};
    }catch(e){message(e.message,true);pendingUpdate=true;}
    finally{lock(false);}
  }
  function pendingEdits(){
    if(editor)return editor.pending();
    const changes=draft();
    if(!changes)return [];
    if(changes.base!==text())throw Error("这一稿在别处有更新，请先对照两个版本。");
    if(!changes.value.trim())throw Error("请先写下内容，或打开已有文件。");
    return [{op:"storyDraft",stage,text:changes.value.trim()}];
  }
  async function save(){
    try{
      const edits=pendingEdits();
      if(!edits.length)return message("内容没有变化");
      await submit(edits,()=>show("已保存到 "+name));
    }catch(e){message(e.message,true);}
  }
  function conversations(){
    const shots=new Map(read().shots.filter(s=>s.episode).map(s=>[s.id,s]));
    const notes=read().rounds.filter(r=>shots.has(r.shot)).map(r=>{
      const shot=shots.get(r.shot);
      return {...r,episode:shot.episode,scene:shot.title};
    });
    const match=new Set(episodes().map(e=>e.name));
    return [...read().scriptRequests,...notes].filter(r=>match.has(r.episode)).sort((a,b)=>b.createdAt.localeCompare(a.createdAt));
  }
  activity.onclick=()=>{
    if(saving||waiting)return;
    const all=conversations(),fields=modal(ad?"广告片沟通":"短剧沟通");
    const filter=el("input"),list=el("div","d-activity-list");
    filter.type="search";filter.placeholder="搜索"+groupName()+"、镜头、意见和回复";
    filter.setAttribute("aria-label","搜索沟通记录");
    const title=r=>r.scene||(r.generate?"视频生成":r.prepare?.length?"按脚本建卡":r.draw?.length?"资料卡生图":pages[pageFor(r.stage)]?.[0]||"资料卡");
    function draw(){
      const term=filter.value.trim().toLowerCase();
      list.replaceChildren();
      for(const r of all){
        const caption=r.episode+" · "+title(r)+(r.segment?" · "+r.segment.title:"");
        if(![caption,r.text,r.reply,status(r)].join(" ").toLowerCase().includes(term))continue;
        const item=el("article","drama-receipt"),head=el("div","d-head");
        head.append(el("strong","",caption),el("small","",status(r)));
        const isCards=r.draw?.length||r.prepare?.length;
        const go=button(r.scene?"回看这镜":isCards?"查看卡片":"打开这一稿",async()=>{
          pop.close();
          if(r.scene)board(r.episode,r.shot,"review",r);
          else if(isCards){
            await open(r.episode);
            const hit=model.materials.find(c=>r.draw?.includes(c.id));
            const kind=r.prepare?.[0]||hit?.kind||"character";
            if(ad&&kind==="reference")folder("reference");else work.open(kind,hit?.id);
          }else open(r.episode,r.stage);
        },"d-ghost");
        item.append(head,el("p","d-requirement",r.text));
        if(r.reply)item.append(el("p","",r.reply));
        item.append(rowButtons(el("small","",new Date(r.createdAt).toLocaleString("zh-CN",{hour12:false})),go));
        list.append(item);
      }
      if(!list.children.length)list.append(el("p","","没有找到匹配的记录。"));
    }
    filter.oninput=draw;draw();fields.append(filter,list);filter.focus();
  };
  function showRound(id){
    const item=conversations().find(r=>r.id===id);
    if(!item)return;
    const fields=modal(item.episode+" · "+status(item));
    fields.append(el("p","d-plain",item.text));
    if(item.reply)fields.append(el("p","d-plain",item.reply));
    if(item.generate)fields.append(rowButtons(button("去即梦选片",()=>{pop.close();document.getElementById("production").click();},"primary")));
  }
  function notices(){
    syncWriting?.();
    const all=conversations();
    activity.hidden=!all.length;
    activity.textContent="沟通";
    const pending=all.filter(r=>pendingReceipt(r));
    activity.classList.toggle("active",!!pending.length);
    const view=sheet.querySelector(".d-last");
    if(!view)return;
    const item=all.find(r=>r.episode===name&&r.stage===stage);
    view.hidden=!item;
    if(item){
      view.textContent=(item.generate?"生成请求":"Agent")+" · "+status(item);
      view.onclick=()=>showRound(item.id);
    }
  }
  async function copy(value){
    try{await navigator.clipboard.writeText(value);message("已复制，粘贴到你的 Agent 对话即可。");}
    catch{
      const fields=modal("复制任务");
      const box=el("textarea");box.value=value;box.readOnly=true;
      fields.append(el("p","","请复制以下内容到当前项目的 Agent 对话。"),box);
      box.focus();box.select();
    }
  }
  async function request(focus,note,options={}){
    if(saving||waiting)return;
    const destination=read().destination,sourceName=name;
    if(stamp.fingerprint!==read().fingerprint||stamp.revision!==read().revision||pendingUpdate){
      return message("工程有更新，请重新核对。",true);
    }
    if(!options.draw){
      let edits;
      try{edits=pendingEdits();}catch(e){return message(e.message,true);}
      if(edits.length&&!(await submit(edits,null,!!pop.dataset.work)))return;
    }
    if(!row()||name!==sourceName)return message("请先保存稿件或卡片。",true);
    const workshop=pop.open&&pop.dataset.work;
    if(pop.open&&!workshop)pop.close();
    if(!destination&&options.draw?.permission!==cliPermission){
      if(options.draw||options.generate||options.prepare)return message("接收对话已断开，请点「连接 Agent」核对后再提交。",true);
      return copy("请按 knowledge/guides/"+(ad?"ad":"drama")+".md 读取 WsMotion 工程 "+JSON.stringify(read().project)+
        " 的 "+JSON.stringify(name)+"，只回填 "+pages[focus][0]+"（"+focus+"）。只写脚本，不生成媒体。\n"+note);
    }
    lock(true);
    try{
      const requestId=token();
      let result;
      try {
        result=await api(apiPath+"/request",{...stamp,destination,episode:name,stage:focus,
          requestId,text:note,...options});
      } catch(error) {
        // The server may have committed a receipt before the response was lost.
        await refresh(true);
        const receipt=read().scriptRequests.find(r=>r.requestId===requestId&&r.episode===sourceName);
        if(!receipt||receipt.deliveryUncertain||!["received","queued"].includes(receipt.state))throw error;
        result={receipt:receipt.id,notice:"已核对本次回执，"+status(receipt)+"，未重复提交。"};
      }
      await refresh(true);
      lock(false);
      if(valid(focus))choose(focus,ad?openShot:"",result.receipt);
      else if(workshop)await load(true);
      else render(true);
      if(workshop)return result;
      show(result.notice||(options.draw?"生图请求已发送，结果回到卡片里":options.generate?"请求已发送，成片可在即梦选片查看":ad?"已交给 Agent，结果会回到镜头卡":"已交给 Agent，结果会写回这份脚本"));
      return result;
    }catch(e){
      await refresh(true);message(e.message,true);
    }finally{lock(false);await update();}
  }
  function feedback(code=""){
    const target=ad&&typeof code==="string"&&code?"镜 "+code+" · ":"";
    const fields=modal(target+"改写"+pages[stage][0]),note=el("textarea");
    note.rows=4;note.maxLength=3600;note.placeholder="你想怎么改？";
    const focus=stage;
    const draft=noteDraft(read,storage,key("ask",focus),note,()=>{
      send.title=send.textContent=recipient.target?"发给 Agent":"复制任务";
      note.focus();
    });
    const {recipient}=draft;
    const send=button(recipient.target?"发给 Agent":"复制任务",async()=>{
      if(!recipient.check())return message("接收对话已变化，请核对。",true);
      if(!note.value.trim())return;
      draft.save();
      if(await request(focus,"请根据已有内容改写"+pages[focus][0]+"。"+(target?"只改"+target+"保留其余镜头。":"")+"我的要求如下。\n"+note.value.trim()))draft.clear();
    },"primary");
    note.oninput=()=>{send.disabled=!note.value.trim();};
    note.oninput();
    fields.append(note,rowButtons(button("取消",()=>pop.close()),recipient.button,send));note.focus();
  }
  async function next(){
    if(stage==="prompts"){
      if(draft()){
        let edits;
        try{edits=pendingEdits();}catch(e){return message(e.message,true);}
        if(!(await submit(edits)))return;
      }
      return generate();
    }
    const target=nextPage[stage];
    const note=ad?adInstruction(target):target==="execution"?"请根据本集小说式脚本、四类卡片和已有音色参考写执行脚本，按内容分镜头组，保留人物和对白。":
      "请根据执行脚本、卡片和音色参考按组写即梦 AI 脚本。按需选用一张镜头卡引导多景别，或直接用人物与场景，不强制每镜单独制卡或复刻构图。";
    const go=()=>request(target,ad?note:note+"只写这一稿，写好后放回本集。");
    if(saved(key("draft",target))||(ad&&target==="execution"&&saved(key("lines","execution")))||
       (ad&&target==="prompts"&&model.ad.rows.some(r=>saved(key("prompt",r.code)))))return show("下一稿还有本地修改，请先保存。",true);
    if(ad?row()?.states[target]:model.pages[target]){
      if(ad&&target==="execution"){
        const fields=modal("重新整理镜头卡？");
        fields.append(el("p","","已有分组。可以直接查看，或请 Agent 根据创意脚本调整分组和制卡要求，保留已选图片。"),
          rowButtons(button("重新整理",go),button("查看镜头卡",()=>{pop.close();choose(target);},"primary")));
        return;
      }
      const fields=modal("重写"+pages[target][0]+"？");
      fields.append(el("p","","已有这份脚本。你可以打开原稿，或请 Agent 根据现在的内容重新写。"),
        rowButtons(button("打开原稿",()=>{pop.close();choose(target);}),button("重新写",go,"primary")));
    }else go();
  }
  function generate(){
    const limit=model.creditPolicy?.storyVideo;
    if(!Number.isInteger(limit))return message("未取得本轮积分上限，请重新读取。",true);
    const fields=modal(name+" · 即梦视频生成");
    const recipient=draftRecipient(read,()=>{ok.disabled=!recipient.target;});
    const inputs=new Map();
    for(const c of model.materials){
      if(c.disabled||!c.assetId)continue;
      const linked=c.kind!=="voice"&&!!model.usage?.[c.id]?.some(u=>["prompts","plan"].includes(u.origin));
      if(!inputs.has(c.assetId)||linked)inputs.set(c.assetId,{...c,linked});
    }
    if(inputs.size){
      const files=el("div","d-draw-list"),count=el("strong");
      const update=()=>count.textContent="随脚本发送的素材 · 已选 "+files.querySelectorAll("input:checked").length+" / "+inputs.size;
      fields.append(count,files);
      for(const [id,c] of [...inputs].sort((a,b)=>Number(b[1].linked)-Number(a[1].linked))){
        const item=el("label","d-consent"),pick=el("input"),voice=c.kind==="voice";
        pick.type="checkbox";pick.value=id;pick.checked=c.linked;pick.onchange=update;
        const icon=voice?el("small","d-voice-tag","音色"):el("img");
        if(!voice){
          icon.alt="";icon.loading="lazy";
          icon.src="/api/story/thumbnail?"+new URLSearchParams({project:read().project,asset:id});
        }
        item.append(pick,icon,el("span","",c.name));files.append(item);
      }
      update();
    }
    if(row()?.states.prompts==="changed")fields.append(warn("执行稿或卡片有变化，请先核对即梦 AI 脚本。"));
    fields.append(el("p","","将本集即梦 AI 脚本和勾选的素材交给 Agent 提交即梦。整批报价超过 "+limit+" 积分或查不到报价时会暂停。"));
    const ok=button("确认生成",()=>{
      if(!recipient.check())return message("接收对话已变化，请核对。",true);
      const assets=[...fields.querySelectorAll("input:checked")].map(a=>a.value);
      request("prompts","请按本集即梦 AI 脚本生成视频，只使用勾选的参考素材。整批报价不明或超过 "+limit+" 积分请先停下，完成后放回即梦选片。",
        {generate:{assets,permission:"generate-this-episode-with-quoted-total-at-most-100"}});
    },"primary");
    ok.disabled=!recipient.target;
    fields.append(rowButtons(button("取消",()=>pop.close()),recipient.button,ok));
  }
  function seeGroup(id){
    const shot=read().shots.find(s=>s.id===id);
    if(!shot||shot.episode!==name)return;
    const fields=modal(shot.title);
    const t=shot.takes.find(v=>v.id===shot.selected)||shot.takes.find(v=>v.assetId)||shot.takes.at(-1);
    fields.append(el("p","",shot.summary));
    for(const b of shot.beats||[]){
      const block=el("div","d-group-row");
      block.append(el("strong","","镜 "+b.number+"　"+b.action+(b.seconds?" · "+b.seconds+" 秒":"")));
      if(b.sound)block.append(el("p","",b.sound));
      if(b.purpose)block.append(el("p","","用意 · "+b.purpose));
      const segment=t?.segments.find(s=>s.id==="S"+String(b.number).padStart(3,"0"));
      if(segment)block.append(button("提意见",()=>{pop.close();board(name,id,"comment",{segment,takeId:t.id,seconds:segment.start});},"d-ghost"));
      fields.append(block);
    }
    fields.append(rowButtons(button("看执行脚本",()=>{pop.close();choose("execution");}),
      button("去即梦选片",()=>{pop.close();board(name,id,"select");},"primary")));
  }
  function importFile(){
    const file=el("input");file.type="file";file.accept=".md,.txt,.docx,.tsv";
    const currentName=name,currentStage=stage;
    file.onchange=async()=>{
      const doc=file.files[0];
      if(!doc||root.hidden||name!==currentName||stage!==currentStage)return;
      try{
        if(doc.size>24*1024*1024)throw Error("文件过大，请直接复制正文。");
        let raw;
        if(/\.docx$/i.test(doc.name)){
          const response=await fetch("/api/story/drama/docx",{method:"POST",body:doc});
          const result=await response.json();
          if(!response.ok)throw Error(result.detail);
          raw=result.text;
        }else raw=await doc.text();
        if(!raw.trim()||raw.includes("\0")||raw.length>1500000)throw Error("请检查文件内容，或只复制正文。");
        if(root.hidden||name!==currentName||stage!==currentStage)return;
        const fields=modal("打开文稿"),section=el("select");
        for(const [k,entry] of Object.entries(pages))if(!ad||k==="brief")section.add(new Option(entry[0],k));
        section.value=ad?"brief":/任务[^\n]{1,16}镜号[^\n]+开场景别/.test(raw)?"execution":
          /摄影角度[^\n]+叙事目的/.test(raw)?"execution":/^===T\d+[A-Za-z]?===/m.test(raw)?"prompts":
          /台词|对白/.test(doc.name)?"novel":stage;
        const preview=el("p","d-sample",raw.slice(0,180)+(raw.length>180?"…":""));
        const caution=warn("");
        section.onchange=()=>{
          caution.hidden=!saved(key("draft",section.value));
          caution.textContent="这里已有未保存的文字。打开文稿会替换这份草稿。";
        };
        section.onchange();
        const confirm=()=>{pop.close();choose(section.value);localText(raw);render();};
        fields.append(el("strong","",doc.name),preview,label("放在哪一栏",section),caution,
          el("p","","只读入草稿，点保存后才写入工程。"),rowButtons(button("取消",()=>pop.close()),button("读入草稿",confirm,"primary")));
      }catch(e){show(e.message,true);}
    };
    file.click();
  }
  function previewCards(id=""){
    const from=id&&(textView||stage==="prompts")?position():null;
    choose("execution",id,"",false,from);
  }
  function returnToPaper(){
    const from=paperOrigin;
    if(!from||waiting||saving)return;
    choose(from.stage,from.shot,"",from.page==="text");
    restoreScroll(from);
  }
  function backTarget(){
    if(gallery()&&editor?.backTarget){
      const inner=editor.backTarget();
      if(inner)return inner;
    }
    const parent=textView||stage==="prompts"?"execution":stage==="execution"?firstStage():null;
    if(parent)return {label:pages[parent][0],go:()=>{
      choose(parent);
      if(gallery())main.scrollTop=wallTop;
    }};
  }
  function adContext(){
    const activeName=name;
    const ctx={model,name,stage,row,read,el,button,input,label,warn,pop,modal,sheet,api,stamp,openImage,token,
      message,show,submit,request,save,lock,board,choose,importFile,rowButtons,openShot,importFiles,
      feedback,next,previewCards,cardTab,updateBack,viewText:()=>choose("execution","","",true),
      paperBack:paperOrigin?{label:paperOrigin.page==="text"?"文字稿":adPages.prompts[0],go:returnToPaper}:null,
      prepare:()=>request("execution",adInstruction("execution")),
      active:()=>ad&&name===activeName&&!root.hidden&&!saving&&!waiting,
      onSelect:(id,tab)=>{openShot=id;cardTab=tab;round="";remember();},
      library:()=>folder("all"),workshop:(kind,id)=>work.open(kind,id),draw:work.fromWall,
      editCover:code=>{
        const refs=model.plan?.groups.find(g=>g.unit===code)?.cards||[];
        const card=model.materials.find(c=>c.kind==="shot"&&refs.includes(c.id)&&!c.disabled);
        if(card)work.open("shot",card.id);
        else message("这组的用图已经变化，请重新核对。",true);
      },
      saved:(kind,id="")=>saved(key(kind,id)),keep:(kind,id,value)=>{
        storage(key(kind,id),value==null?null:JSON.stringify(value));
        if(!row()&&kind==="draft")keepName(name,!!value);
      },
      imported:async()=>{
        keepName(name,false);stage="execution";textView=false;openShot=round="";remember();
        await refresh(true);await load();
      }};
    return ctx;
  }
  function writing(){
    const tabs=el("div","d-tabs"),head=el("div","d-head d-edition");
    for(const [id,[title]] of Object.entries(pages)){
      if(tabs.childElementCount)tabs.append(el("i","","›"));
      const b=button(title,()=>{if(id!==stage||textView)choose(id);});
      b.dataset.stage=id;b.setAttribute("aria-pressed",String(stage===id));tabs.append(b);
    }
    const upload=button("导入",ad?()=>adImport(adContext()):importFile,"d-ghost d-import",ad?"导入脚本或制作包":"导入 Word、Markdown 或纯文本");
    head.append(tabs,ad?rowButtons(folder.entry,upload):upload);
    sheet.append(head);
    if(ad&&stage!=="brief"){
      editor=gallery()?adWall(adContext()):adPaper(adContext());syncWriting=editor.sync;return;
    }
    const local=draft(),conflict=!!local&&local.base!==text();
    const field=el("textarea","drama-text");
    field.setAttribute("aria-label",pages[stage][0]);
    field.value=local?.value??text();field.maxLength=1500000;
    field.placeholder=pages[stage][1];
    const area=el("div","drama-paper"),bottom=el("div","d-writing"),tools=rowButtons();
    const count=el("small","d-count"),saveButton=button("保存",save,"d-save");
    const edit=button("提意见",feedback,"d-ghost","请 Agent 改写这份脚本");
    const caption=ad?"整理镜头卡":stage==="prompts"?"进入生成":stage==="novel"?"生成执行脚本":"生成即梦 AI 脚本";
    const go=button(caption,next,"primary d-next",ad?"请 Agent 按脚本分组、盘点素材并填写制卡要求，不生成图片或视频":caption);
    if(ad)go.dataset.icon="cards";
    const last=button("",null,"d-last d-ghost","查看 Agent 回复");
    const buttons=rowButtons(edit,saveButton,go);
    if(conflict){
      const warning=warn("工程里有更新，当前保留你的草稿。");
      const details=el("details");
      details.append(el("summary","","查看新稿"),el("p","d-plain",text()||"已移除"));
      warning.append(details,rowButtons(button("用新稿",()=>{storage(key(),null);render();}),
        button("保留我的修改",()=>{const value=field.value;storage(key(),null);localText(value);render();})));
      sheet.append(warning);
    }
    const state=()=>{
      const waitingFor=read().scriptRequests.filter(r=>r.episode===name&&pendingReceipt(r));
      const pending=waitingFor.some(r=>r.stage===stage&&!r.generate);
      field.placeholder=pending?"已交给 Agent，结果会出现在这里。":pages[stage][1];
      const underway=waitingFor.some(r=>stage==="prompts"?r.generate:r.stage===nextPage[stage]);
      const value=field.value.trim(),dirty=value!==text(),canSave=!!value&&dirty&&!conflict;
      saveButton.hidden=!dirty;saveButton.disabled=!canSave;
      go.disabled=conflict||!value||!!underway;
      edit.hidden=!value;edit.disabled=conflict||pending;
      count.textContent=dirty?"未保存":!value?"":row()?.states[stage]==="changed"?"相关内容已改动":"已保存";
      go.textContent=underway?(stage==="prompts"?"已发送生成请求":"已交给 Agent"):caption;
      field.setAttribute("aria-invalid",String(conflict));
    };
    field.oninput=()=>{localText(field.value);state();};
    field.onkeydown=e=>{
      if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==="s"&&!e.isComposing){
        e.preventDefault();if(!saveButton.disabled)save();
      }
    };
    syncWriting=state;
    if(ad)tools.append(el("small","ad-drop-hint","可批量拖入实景图、效果图或参考片"));
    tools.append(count,last);
    if(!ad&&stage!=="novel"&&model.plan&&!local){
      const link=button(row()?.current?"看分镜":"放入分镜",()=>{
        if(row()?.current)board(name);
        else submit([{op:"storyPublish"}],result=>board(name,result.plan.groups[0]?.id));
      },"d-ghost d-map","把本集的镜头组放到本地分镜画布");
      tools.append(link);
      field.addEventListener("input",()=>{link.hidden=!!draft();});
    }
    bottom.append(tools,buttons);area.append(field,bottom);sheet.append(area);
    scriptMentions({field,area,model,el,button,read,accept:card=>{
      const start=field.selectionStart;
      submit([{op:"storyCard",fromReference:card.archive,card:{name:card.name}}],()=>{
        const f=sheet.querySelector("textarea");f?.focus({preventScroll:true});f?.setSelectionRange(start,start);
      });
    }});
  }
  function render(keep=false){
    editor?.dispose();editor=syncWriting=null;
    side();
    sheet.replaceChildren();if(!keep)main.scrollTop=0;
    const ctx={name,stage,model,sheet,el,button,api,read,board,openImage,token,input,label,modal,pop,message,
      filter,rowButtons,submit,choose,show,importAsset,importFiles,work:work.open,libraryKinds:libraryKinds(),update,reopen:(kind,top)=>folder(kind,top),gallery:previewCards};
    sheet.ondragover=sheet.ondragleave=sheet.ondrop=null;
    sheet.classList.remove("d-hover");sheet.classList.toggle("ad-gallery",gallery());
    folder=cardShelf(ctx);
    writing();notices();updateBack();
  }
  return {open,hide,update,backTarget,position,busy:()=>saving,current:()=>name};
}
