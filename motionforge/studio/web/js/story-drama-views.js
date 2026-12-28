// Drama keeps its five folders. Advertising uses the same library behind one entry.
import {pendingReceipt} from "./story-receipt.js";
const types={
  all:["全部素材"],
  reference:["项目资料","M2 6a2 2 0 0 1 2-2h6l2 3h8a2 2 0 0 1 2 2v10H2Z M2 10h20","资料名","点明要保留的项目细节，或记录参考片的时间码和运镜…"],
  character:["角色卡","M16 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0 M4 21a8 7 0 0 1 16 0","姓名","外貌、衣着和人物特点…"],
  scene:["场景卡","M3 4h18v16H3z M3 16l5-5 5 5 3-3 5 5 M17 8a1.4 1.4 0 1 1-2.8 0 1.4 1.4 0 1 1 2.8 0","场景名","地点、空间和光线…"],
  shot:["镜头卡","M3 4h5 M3 4v5 M21 4h-5 M21 4v5 M3 20h5 M3 20v-5 M21 20h-5 M21 20v-5 M16 12a4 4 0 1 1-8 0 4 4 0 0 1 8 0","镜头名","这镜要拍什么，镜头怎么走…"],
  prop:["道具卡","M3 7l9-5 9 5v10l-9 5-9-5z M3 7l9 5 9-5 M12 12v10 M7 5l10 5","道具名","造型、材质和细节…"],
  voice:["音色参考","M3 10v4 M7.5 6v12 M12 2v20 M16.5 8v8 M21 10v4","音色名","适合哪个角色、如何说话…"],
};
const videos=".mp4,.mov,.m4v,.webm,.mkv,.avi";
const format=kind=>kind==="reference"?format("scene")+","+videos:kind==="voice"?".wav,.mp3,.m4a,.aac,.flac,.ogg,.opus,.aiff,.aif":".png,.jpg,.jpeg,.webp,.bmp,.gif";
function icon(path){
  const svg=document.createElementNS("http://www.w3.org/2000/svg","svg");
  svg.setAttribute("viewBox","0 0 24 24");svg.setAttribute("aria-hidden","true");
  const mark=document.createElementNS(svg.namespaceURI,"path");
  mark.setAttribute("d",path);svg.append(mark);return svg;
}
export function cardShelf(ctx){
  const {model,sheet,el,button,api,read,openImage,token,input,label,modal,pop,rowButtons,
    submit,importAsset,importFiles,message,work}=ctx;
  function progress(){
    const latest=new Map();
    for(const r of read().scriptRequests){
      if(r.episode!==model.name)continue;
      for(const [i,id] of (r.draw||[]).entries())latest.set(id,{r,task:r.taskIds?.[i]});
    }
    const byId=new Map(cards.map(c=>[c.id,c]));
    for(const box of pop.querySelectorAll(".d-file")){
      const id=box.dataset.id,{r,task}=latest.get(id)||{},card=byId.get(id);
      const badge=box.querySelector(".d-busy");
      if(!badge)continue;
      const returned=task&&card?.candidates?.some(item=>item.taskId===task);
      const problem=!returned&&r?.imageIssues?.[task];
      const active=!returned&&pendingReceipt(r);
      badge.hidden=!problem&&!active;
      badge.classList.toggle("cw-warning",!!problem);
      badge.title=problem||"";
      badge.textContent=problem?"本轮未返回":active?(r.running&&!r.running.includes(task)&&r.drawRoute==="codex"?"等待生成":"生成中…"):"";
    }
  }
  const cards=model.materials.concat(model.archived||[]).filter(c=>Object.hasOwn(types,c.kind));
  const historic=id=>id.startsWith("linked-")&&model.archived?.some(r=>r.id===id);
  const url=id=>historic(id)?"/api/story/reference?"+new URLSearchParams({key:id.slice(7),project:read().project}):"/media/"+encodeURIComponent(id)+"?"+new URLSearchParams({project:read().project});
  function photo(id,alt,zoom=true){
    const img=el("img");img.alt=alt;img.loading="lazy";img.draggable=false;
    const file=historic(id)?{reference:id.slice(7)}:{asset:id};
    img.src="/api/story/thumbnail?"+new URLSearchParams({project:read().project,...file});
    img.onerror=()=>{img.onerror=null;img.src=url(id);};
    if(zoom){
      img.tabIndex=0;img.onclick=()=>openImage(url(id),alt);
      img.onkeydown=e=>{if(e.key==="Enter")img.click();};
    }
    return img;
  }
  function audio(id,name){
    const player=el("audio");player.controls=true;player.preload="none";player.src=url(id);
    player.setAttribute("aria-label","试听 "+name);
    player.onplay=()=>document.querySelectorAll("audio,video").forEach(a=>{if(a!==player)a.pause();});
    player.onerror=()=>{if(player.isConnected)message("浏览器暂时无法播放这段音频，原文件已保留。",true);};
    return player;
  }
  function video(id,name){
    const player=el("video");player.controls=player.playsInline=true;player.preload="metadata";
    player.src="/media-proxy/"+encodeURIComponent(id)+"?"+new URLSearchParams({project:read().project});
    player.setAttribute("aria-label","参考片 "+name);
    player.onplay=()=>document.querySelectorAll("audio,video").forEach(a=>{if(a!==player)a.pause();});
    return player;
  }
  const uploadFiles=(kind,files)=>kind==="all"?importFiles("reference",files,{purpose:"materials"}):importFiles(kind,files);
  function drop(target,kind,open=false){
    const hasFiles=e=>Array.from(e.dataTransfer?.types||[]).includes("Files");
    const clear=()=>target.classList.remove("d-hover");
    target.ondragover=e=>{
      if(!hasFiles(e))return;
      e.preventDefault();e.dataTransfer.dropEffect="copy";target.classList.add("d-hover");
    };
    target.ondragleave=e=>{if(!target.contains(e.relatedTarget))clear();};
    target.ondrop=e=>{
      clear();if(!hasFiles(e))return;
      e.preventDefault();e.stopPropagation();
      if(open)browse(kind);
      uploadFiles(kind,Array.from(e.dataTransfer.files));
    };
  }
  const usage=card=>model.usage?.[card.id]||[];
  const inUse=card=>usage(card).some(u=>u.origin!=="previous");
  const conflict=card=>usage(card).some(u=>u.origin==="replaced"||card.disabled&&u.origin!=="previous");
  const status=card=>card.disabled?"off":inUse(card)?"used":"idle";
  const ad=model.production==="ad";
  const outdated=card=>conflict(card)||!!model.earlierImages?.[card.id]?.includes(card.assetId);
  if(ad){
    const warnings=cards.filter(outdated).length;
    const entry=button("素材",()=>browse("all"),"d-ghost ad-assets","管理素材 · 可批量拖入实景图、效果图和参考片");
    entry.dataset.icon="folder";
    if(cards.length)entry.append(el("small",warnings?"attention":"",warnings?warnings+" 处旧引用":String(cards.length)));
    drop(entry,"all",true);
    browse.entry=entry;
    if(ctx.stage==="brief")drop(sheet,"all",true);
  }else{
    const strip=el("div","d-shelf");
    for(const kind of ctx.libraryKinds)strip.append(folderTile(kind));
    sheet.append(strip);
  }
  function folderTile(kind){
    const [title,path]=types[kind];
    const list=cards.filter(c=>c.kind===kind);
    const tile=button("",()=>browse(kind),"d-tile","打开"+title+" · 可直接拖入"+(kind==="voice"?"声音":kind==="reference"?"图片或参考视频":"图片"));
    drop(tile,kind,true);
    tile.dataset.kind=kind;tile.setAttribute("aria-label",title+(list.length?" "+list.length:""));
    const cover=el("span","d-cover");
    const images=list.filter(c=>!c.disabled&&!c.medium).map(c=>c.assetId||(c.archive?c.id:null)||c.candidates?.at(-1)?.assetId).filter(Boolean);
    if(kind!=="voice"&&images.length)cover.append(photo(images.at(-1),"",false));
    else cover.append(icon(path));
    const label=el("span","d-caption");label.append(el("span","",title));
    if(list.length){
      const warnings=list.filter(conflict).length;
      const count=list.filter(c=>status(c)==="used").length+" / "+list.length;
      const stats=el("small","",warnings?warnings+" 处旧引用":count+" 使用中");
      if(warnings){
        tile.classList.add("d-conflict");
        tile.title+=" · "+warnings+" 张卡仍引用旧素材";
        tile.setAttribute("aria-label",title+" "+list.length+"，"+stats.textContent);
      }
      stats.dataset.count=warnings?"旧引用 "+warnings:count;label.append(stats);
    }
    tile.append(cover,label,el("span","d-tile-add","›"));
    return tile;
  }
  function edit(kind,item={}){
    const [title,,caption,placeholder]=types[kind],voice=kind==="voice",film=item.medium==="video",type=voice?"音频":film?"视频":"图片";
    const from=pop.dataset.folder||kind,top=pop.querySelector(".d-files")?.scrollTop;
    const fields=modal((item.id?"编辑":"添加")+title),name=input(item.name||"",caption,512),desc=el("textarea");
    const parent=ad?"素材":"资源库";
    const back=button(parent,()=>browse(from,top),"d-muted d-folder-back","取消编辑并返回"+parent);
    back.dataset.icon="back";back.setAttribute("aria-label","返回"+parent);
    pop.querySelector(".d-head").prepend(back);
    desc.value=item.description||"";desc.maxLength=8000;desc.rows=4;
    desc.placeholder=placeholder;desc.setAttribute("aria-label","说明");
    const file=el("input"),media=el("select"),preview=el("div","d-preview");
    media.setAttribute("aria-label","已有"+type);
    file.type="file";file.hidden=true;file.accept=film?videos:format(kind==="reference"?"scene":kind);
    const options=el("div","d-source");
    media.add(new Option("不选"+type,""));
    if(item.assetId)media.add(new Option("当前"+type,item.assetId,true,true));
    function sync(){
      preview.querySelector("audio,video")?.pause();
      preview.replaceChildren(...(media.value?[(voice?audio:film?video:photo)(media.value,name.value)]:[]));
    }
    sync();
    media.onchange=()=>{
      if(media.value&&!name.value)name.value=media.selectedOptions[0].text.replace(/\.[^.]+$/,"");
      sync();check();
    };
    const add=button("从电脑添加",()=>file.click(),"d-ghost","导入"+type+"到工程");
    file.onchange=async()=>{
      const raw=file.files[0];if(!raw)return;
      file.value="";
      if(!file.accept.split(",").some(ext=>raw.name.toLowerCase().endsWith(ext)))return message("请选择"+type+"文件。",true);
      const record=await importAsset(raw);
      if(record){
        media.add(new Option(record.label,record.assetId,true,true));
        if(!name.value)name.value=raw.name.replace(/\.[^.]+$/,"");
        sync();check();
      }
    };
    api("story/library").then(data=>{
      for(const a of data.assets)if(a.kind===(voice?"audio":film?"video":"image")&&a.assetId!==item.assetId){
        media.add(new Option(a.label,a.assetId));
      }
      if(media.length>1&&!item.assetId)media.options[0].textContent="从项目选"+type+"…";
    }).catch(()=>{media.options[0].textContent="暂不选"+type;});
    options.append(media,add,file);
    const id=item.id||"card-"+token();
    const save=button("保存"+title,()=>{
      const card={id,kind,name:name.value.trim(),description:desc.value.trim(),assetId:media.value||null};
      submit([{op:"storyCard",card}],()=>ctx.reopen(from,item.id?top:Infinity),true);
    },"primary");
    const check=()=>save.disabled=!name.value.trim();name.oninput=check;check();
    const controls=rowButtons(save);
    if(item.id)controls.prepend(button("移除",()=>{
      if(confirm("移除「"+item.name+"」？已导入的素材仍会保留。"))submit([{op:"storyRemoveCard",id:item.id}],()=>ctx.reopen(from,top),true);
    },"d-muted"));
    fields.append(label(caption,name),desc,preview,options,controls);name.focus();
  }
  function patch(card,changes,top){
    const edit=card.archive?{op:"storyCard",fromReference:card.archive,card:{name:card.name,...changes}}:
      {op:"storyCard",card:{id:card.id,...changes}};
    submit([edit],()=>ctx.reopen(card.kind,top),true);
  }
  function links(card,box,grid){
    const line=el("div","d-file-usage"),all=usage(card);
    const live=all.filter(u=>u.origin!=="previous");
    const list=el("div","d-uses");
    list.hidden=true;
    const seen=new Set(live.map(u=>u.label));
    const subtitle=[...seen].slice(0,2).join("、")+(seen.size>2?" 等 "+seen.size+" 处":"");
    const replaced=live.some(u=>u.origin==="replaced");
    const summary=card.disabled?(live.length?"已停用 · 仍被引用":"已停用"):
      replaced?(card.kind==="voice"?"旧音色仍在用":"旧图仍在用"):live.length?subtitle:all.length?"仅旧版用过":"未使用";
    const lookup=button(summary,()=>{list.hidden=!list.hidden;},"d-used",
      all.map(u=>[u.episode,u.title||u.label,u.version,u.origin==="previous"?"旧版":u.origin==="replaced"?(card.kind==="voice"?"旧音色":"旧图"):""].filter(Boolean).join(" · ")).join("\n")||summary);
    lookup.disabled=!all.length;
    const toggle=button(card.disabled?"恢复":"停用",()=>{
      const top=grid.scrollTop;
      patch(card,{disabled:!card.disabled},top);
    },"d-disable",card.disabled?"重新允许 Agent 使用":"保留原件，排除后续 Agent 任务");
    for(const u of all){
      const title=[u.episode!==model.name&&u.episode,u.title||u.label,u.version,u.origin==="previous"?"旧版":u.origin==="replaced"?(card.kind==="voice"?"旧音色":"旧图"):""].filter(Boolean).join(" · ");
      if(u.shot)list.append(button(title,()=>{pop.close();ctx.board(u.episode,u.shot,"prompt",u);}));
      else if(u.origin==="shotCard"){
        const kind=cards.find(c=>c.id===u.card)?.kind||"shot";
        list.append(button(types[kind][0]+" · "+u.label,()=>work(kind,u.card)));
      }
      else if(u.origin==="plan")list.append(el("small","",u.label+" · 计划使用"));
      else list.append(button(title,()=>{pop.close();ctx.choose(u.origin,u.code);}));
    }
    lookup.dataset.icon=all.length?"link":"blank";
    toggle.dataset.icon=card.disabled?"see":"hide";
    toggle.dataset.iconOnly="";toggle.setAttribute("aria-label",toggle.textContent+" "+card.name);
    line.append(lookup,toggle);box.append(line,list);
    box.dataset.used=status(card);box.classList.toggle("d-retired",!!card.disabled);
    box.classList.toggle("d-conflict",conflict(card));
  }
  function filters(kind,bar,grid,items){
    const group=el("div","d-filter"),search=el("input");
    const current=ctx.filter;
    search.type="search";search.placeholder="搜索"+types[kind][0];search.value=current.term;
    search.setAttribute("aria-label",search.placeholder);search.className="d-search";
    const empty=el("small","d-nothing","没有匹配的素材");grid.append(empty);
    const files=[...grid.querySelectorAll(".d-file")];
    function filter(){
      let n=0;
      const term=search.value.trim().toLowerCase();
      current.term=search.value;
      for(const [i,box] of files.entries()){
        const card=items[i];
        const words=[card.name,types[card.kind][0],card.description,...usage(card).map(u=>u.label+" "+(u.title||""))];
        const skip=current.key==="old"?!outdated(card):current.key!=="all"&&current.key!==box.dataset.used;
        box.hidden=skip||!words.join(" ").toLowerCase().includes(term);
        if(box.hidden)box.querySelector("audio,video")?.pause();
        else n++;
      }
      for(const b of group.children)b.setAttribute("aria-pressed",String(b.dataset.key===current.key));
      empty.hidden=!!n;
    }
    const options=[["all","全部"],["used","使用中"],["idle","未使用"],["off","已停用"]];
    if(ad&&(items.some(outdated)||current.key==="old"))options.splice(1,0,["old","旧引用"]);
    for(const [key,caption] of options){
      const count=key==="all"?items.length:items.filter(c=>key==="old"?outdated(c):status(c)===key).length;
      const b=button(caption,()=>{current.key=key;filter();grid.scrollTop=0;});
      if(key==="idle")b.dataset.icon="blank";
      b.dataset.key=key;b.append(el("small","",String(count)));group.append(b);
    }
    search.oninput=filter;filter();bar.prepend(group);
    pop.querySelector(".d-head").insertBefore(search,pop.querySelector(".d-head .d-upload"));
  }
  function filename(card){
    const title=button(card.name,null,"d-filename",card.name+" · 双击改名");
    function rename(){
      if(pop.querySelector(".d-rename"))return;
      const field=input(card.name,"修改名称",512);
      field.className="d-rename";title.replaceWith(field);
      field.focus();field.select();
      let done=false;
      function finish(cancel){
        if(done)return;
        done=true;
        const value=field.value.trim(),top=pop.querySelector(".d-files")?.scrollTop;
        field.replaceWith(title);
        if(cancel||!value||value===card.name)return;
        patch(card,{name:value},top);
      }
      field.onkeydown=e=>{
        if(e.isComposing)return;
        if(e.key==="Enter"||e.key==="Escape"){
          e.preventDefault();e.stopPropagation();finish(e.key==="Escape");
        }
      };
      field.onblur=()=>finish(false);
    }
    title.ondblclick=rename;
    title.onkeydown=e=>{if(e.key==="F2"||e.key==="Enter"){e.preventDefault();rename();}};
    return title;
  }
  function browse(kind,top=0){
    const all=ad&&kind==="all",voice=kind==="voice",list=cards.filter(c=>all||c.kind===kind);
    const check=ad?outdated:conflict;
    list.sort((a,b)=>Number(check(b))-Number(check(a)));
    if(!pop.open||ctx.filter.kind!==kind||top===Infinity)Object.assign(ctx.filter,{key:"all",term:"",kind});
    const [title,path]=types[kind],fields=modal(title);
    pop.dataset.folder=kind;
    const label=pop.querySelector("h2");
    if(ad){
      const select=el("select","ad-folders");
      select.setAttribute("aria-label","素材分类");
      for(const k of ["all","reference","character","scene","prop","shot"]){
        const n=k==="all"?cards.length:cards.filter(c=>c.kind===k).length;
        select.add(new Option(types[k][0]+" · "+n,k));
      }
      select.value=kind;
      select.onchange=()=>browse(select.value);
      label.replaceChildren(select);
    }else{
      label.prepend(icon("M3 6a2 2 0 0 1 2-2h5l2 3h7a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"));
      label.append(el("small","",String(list.length)));
    }
    const input=el("input"),bar=el("div","d-folder-bar"),grid=el("div","d-files");
    const target=all?"reference":kind,reference=target==="reference",what=voice?"音频":reference?"文件":"图片";
    input.type="file";input.hidden=true;input.multiple=true;input.accept=format(target);
    input.onchange=()=>{const files=[...input.files];input.value="";uploadFiles(kind,files);};
    const upload=button("选择"+what,()=>input.click(),voice||reference?"primary d-upload":"d-ghost d-upload","可一次选择多个文件");
    const head=pop.querySelector(".d-head");
    head.insertBefore(upload,head.lastChild);
    if(!voice&&!reference)head.lastChild.before(button("生成",()=>work(kind,null,grid.scrollTop),"primary d-work","填写要求或按脚本生成一张或多张"+title));
    else bar.append(button("从项目选",()=>edit(target),"d-ghost"));
    if(ad&&kind==="shot"&&model.ad?.rows.length){
      const preview=button("预览",()=>{pop.close();ctx.gallery();},"d-ghost ad-preview-all","按脚本顺序查看整片镜头卡");
      preview.dataset.icon="grid";bar.append(preview);
    }
    bar.append(input);
    bar.classList.add("d-folder-actions");
    fields.append(bar,grid);drop(pop,kind);
    if(!list.length){
      const zone=button("",()=>input.click(),"d-drop","选择多个"+what);
      zone.append(icon(path||types.reference[1]),el("strong","",reference?"拖入项目原图或参考片":"将"+what+"拖到这里"),el("small","",reference?"可批量拖入实景图、效果图和参考片。参考片只供分析，不随分镜提交。":"可一次拖入多个文件，也可以点击选择"));
      grid.append(zone);
    }
    for(const card of list){
      const box=el("article","d-file"),head=el("div","d-file-head");
      const more=card.archive?button("＋",()=>patch(card,{},grid.scrollTop),"d-more","把原片参考「"+card.name+"」加入本集"):
        button("•••",()=>edit(card.kind,card),"d-more","编辑或移除 "+card.name);
      more.setAttribute("aria-label",more.title);
      head.append(filename(card),more);
      box.dataset.id=card.id;
      if(voice)box.append(head);
      const incoming=!voice&&!card.disabled&&!card.assetId&&!card.archive&&card.candidates?.at(-1)?.assetId;
      if(card.assetId||card.archive)box.append(voice?audio(card.assetId,card.name):card.medium?video(card.assetId,card.name):photo(card.assetId||card.id,card.name));
      else if(incoming){
        const cover=el("div","d-incoming");
        cover.append(photo(incoming,card.name+" · 待选"),el("span","","待选"));
        box.append(cover);
      }else{
        const create=!voice&&card.kind!=="reference"&&!card.disabled;
        const placeholder=button("",()=>create?work(card.kind,card.id,grid.scrollTop):edit(card.kind,card),"d-blank",create?"生成"+types[card.kind][0]:"编辑"+types[card.kind][0]);
        placeholder.append(icon(types[card.kind][1]));
        if(ad)placeholder.append(el("span","",create?"待生成":"待补图"));
        box.append(placeholder);
      }
      if(!voice)box.append(head);
      if(all||card.description)box.title=[all&&types[card.kind][0],card.description].filter(Boolean).join(" · ");
      links(card,box,grid);
      const earlier=model.earlierImages?.[card.id]||[];
      if(earlier.includes(card.assetId))box.append(el("small","cw-warning","当前图片沿用旧要求"));
      if(!voice)box.append(el("small","d-busy"));
      const pick=assetId=>{
        const top=grid.scrollTop;
        submit([{op:"storyCard",card:{id:card.id,assetId}}],()=>ctx.reopen(kind,top),true);
      };
      if(incoming){
        const old=earlier.includes(incoming);
        if(old)box.append(el("small","cw-warning","旧要求生成"));
        box.append(button(old?"仍用这张":"用这张",()=>pick(incoming),"d-take","采用「"+card.name+"」的这张图"));
      }
      const candidates=el("div","d-candidates"),seen=new Set([card.assetId,incoming]);
      for(const item of (card.candidates||[]).slice().reverse()){
        if(seen.has(item.assetId))continue;
        seen.add(item.assetId);
        const unit=el("div");
        const thumbnail=voice?audio(item.assetId,card.name+" 旧音色"):card.medium?video(item.assetId,card.name):photo(item.assetId,card.name+" 候选");
        const linked=usage(card).filter(u=>u.assetId===item.assetId);
        if(linked.length){
          const shots=[...new Set(linked.map(u=>u.label))];
          unit.append(el("small","d-old-label",shots[0]+(shots.length>1?" 等 "+shots.length+" 处":"")));
        }
        const use=()=>pick(item.assetId);
        const old=earlier.includes(item.assetId);
        if(old)unit.append(el("small","cw-warning","旧要求生成"));
        unit.append(thumbnail,button(voice||card.medium?"用这段":old?"仍用这张":"用这张",use));candidates.append(unit);
      }
      if(candidates.childElementCount&&!card.disabled){
        const versions=el("details","d-versions");
        const waiting=(card.candidates||[]).some(a=>a.assetId!==card.assetId&&!a.taskId.startsWith("ref-"));
        const caption=conflict(card)?"查看旧版":waiting?"查看候选图":"其他版本";
        const summary=el("summary","",caption+" · "+candidates.childElementCount);
        summary.dataset.icon="layers";
        versions.append(summary,candidates);
        versions.open=!card.assetId&&!incoming;
        versions.ontoggle=()=>{if(!versions.open)versions.querySelectorAll("audio").forEach(a=>a.pause());};
        box.append(versions);
      }
      grid.append(box);
    }
    if(list.length){
      filters(kind,bar,grid,list);progress();
      const hint=all?"拖入图片可补齐同名空卡，其余文件存为项目资料":"拖入"+what+"添加";
      fields.append(el("small","d-drop-hint",hint+" · 双击名称修改 · 点引用看镜头"+(list.some(c=>c.archive)?" · ＋ 将原片素材加入本集":"")));
    }
    grid.scrollTop=top===Infinity?grid.scrollHeight:top;
  }
  browse.progress=progress;
  return browse;
}

// The editor stays plain text. Show a small project picker only while the author is typing @.
export function scriptMentions({field,area,model,el,button,read,accept,toolbar,attached=[]}){
  const popup=el("div","d-mentions");
  popup.hidden=true;area.append(popup);
  const all=model.materials.concat(model.archived||[]);
  const order=new Map(attached.map((id,i)=>[id,i]));
  const rank=c=>order.get(c.id)??attached.length;
  const cards=all.filter(c=>!c.disabled).sort((a,b)=>rank(a)-rank(b));
  const names=new Map();
  for(const c of all)names.set(c.name,(names.get(c.name)||0)+1);
  let current=-1;
  function hide(){popup.hidden=true;popup.replaceChildren();current=-1;}
  function refresh(explicit=false){
    hide();
    const pos=field.selectionStart;
    const partial=field.value.slice(Math.max(0,pos-100),pos).match(/[@＠]([^@＠\r\n，。！？：；]{0,96})$/u);
    if(!explicit&&(!partial||field.selectionEnd!==pos))return;
    const term=explicit?"":partial[1].toLowerCase();
    const start=explicit?pos-Number(/[@＠]$/.test(field.value.slice(0,pos))):pos-partial[0].length;
    const end=field.selectionEnd;
    const matches=cards.filter(c=>(c.name+" "+types[c.kind][0]).toLowerCase().includes(term));
    if(!matches.length){
      if(explicit){popup.append(el("small","","暂无图片，请先添加素材"));popup.hidden=false;}
      return;
    }
    for(const c of matches){
      const duplicate=names.get(c.name)>1;
      const opt=button("",()=>{
        hide();
        if(duplicate)return;
        field.setRangeText("@"+c.name+" ",start,end,"end");
        field.oninput();field.focus({preventScroll:true});
        if(c.archive)accept(c);
      },"d-mention",duplicate?"同名素材，请先双击其中一个名称改名":c.name);
      opt.onmousedown=e=>e.preventDefault();
      opt.disabled=duplicate;
      if(c.kind!=="voice"&&!c.medium&&(c.assetId||c.archive)){
        const photo=el("img");
        photo.alt="";photo.loading="lazy";
        photo.src="/api/story/thumbnail?"+new URLSearchParams({project:read().project,
          ...(c.archive?{reference:c.archive}:{asset:c.assetId})});
        opt.append(photo);
      }else opt.append(icon(types[c.kind][1]));
      const hint=order.has(c.id)?"本组 "+(rank(c)+1):types[c.kind][0];
      opt.append(el("span","ellipsis",c.name),el("small","",duplicate?"同名，先改名":hint));
      popup.append(opt);
    }
    popup.hidden=false;popup.scrollTop=0;
  }
  field.addEventListener("input",e=>{if(!e.isComposing)refresh();});
  if(toolbar){
    const at=button("@",()=>{
      if(!popup.hidden)return hide();
      field.focus({preventScroll:true});refresh(true);
    },"ad-mention-button","在光标处引用图片");
    at.setAttribute("aria-label","引用图片");
    at.onmousedown=e=>e.preventDefault();
    toolbar.append(at);
  }
  field.addEventListener("compositionend",()=>refresh());
  field.addEventListener("click",hide);
  field.addEventListener("blur",hide);
  field.addEventListener("keydown",e=>{
    if(e.isComposing||popup.hidden)return;
    const list=[...popup.querySelectorAll("button:enabled")];
    if(e.key==="Escape")hide();
    else if(list.length&&["ArrowUp","ArrowDown"].includes(e.key)){
      const step=e.key==="ArrowDown"?1:-1;
      current=current===-1?(step===1?0:list.length-1):(current+step+list.length)%list.length;
      list.forEach((b,i)=>b.classList.toggle("on",i===current));
      popup.scrollTop=Math.max(0,list[current].offsetTop-popup.clientHeight/2);
    }else if(list.length&&e.key==="Enter"&&current!==-1)list[current].click();
    else return;
    e.preventDefault();e.stopPropagation();
  });
}
