import {pendingReceipt as active} from "./story-receipt.js";
import {noteDraft} from "./conversation.js";
import {cliPermission,imageAccess,routeLabel,stopQueue,useCli} from "./story-image-route.js";
// The library shows accepted versions. This desk keeps guides and drafts separate from them.
const typeInfo={
  character:["角色卡","角色照片","角色名","年龄、造型、服装、神态，也可以只写文字…"],
  scene:["场景卡","项目效果图","地点名称","空间、时段、氛围，哪些结构必须保持不变…"],
  shot:["镜头卡","构图参考","镜头名","人物在做什么？写下景别、机位和画面重点…"],
  prop:["道具卡","道具参考","道具名","形状、材质、颜色、使用痕迹…"]
};
const imageTypes=".png,.jpg,.jpeg,.webp,.gif,.bmp";
const standard=["16:9","9:16","3:4","4:3","1:1","2:3","3:2","21:9"];
const layouts={
  three:{label:"横版三联 · 16:9",src:"/static/character-template.png"},
  seven:{label:"竖版七视图 · 3:4",src:"/static/character-template-seven.png"}
};
const layoutOf=c=>c.recipe?.template==="seven"?"seven":"three";
const title=kind=>kind==="reference"?"项目资料":typeInfo[kind][0];
const recipe=c=>({imageId:(c.recipe?c.recipe.imageId:c.assetId)||null,links:[...(c.recipe?.links||[])],
  ...(c.kind==="character"&&layoutOf(c)==="seven"?{template:"seven"}:{})});
const form=c=>({id:c.id,kind:c.kind,name:c.name,description:c.description||"",recipe:recipe(c)});
const savedPart=c=>JSON.stringify([form(c),c.assetId||null]);
const blank=r=>!r.base&&!r.card.name.trim()&&!r.card.description.trim()&&!r.card.recipe.imageId&&!r.card.recipe.links.length;
const dirty=r=>r.base?savedPart(r.card)!==r.base:!blank(r);

const keyName=(project,ep,kind)=>"mf.card-workshop."+JSON.stringify([project,ep,kind]);

export function cardWorkshop(ctx){
  const {pop,el,button,modal,read,episode,api,submit,request,importFiles,storage,token,openImage,message,back,canPlan}=ctx;
  let state,ui,overlay;
  const kind=()=>state.kind;
  const ad=()=>episode().production==="ad";
  const subjects=()=>["character","scene","shot","prop"];
  const links=()=>ad()?({scene:["reference"],prop:["reference"],shot:["reference","character","scene","prop"]}[kind()]||[]):
    kind()==="shot"?["character","scene","prop"]:[];
  const shared=()=>kind()==="scene"||(ad()&&kind()==="shot");
  const slot=()=>typeInfo[kind()][1];
  const project=()=>read().project;
  const savedKey=()=>keyName(project(),episode().name,kind());
  const requests=()=>read().scriptRequests.filter(r=>r.episode===episode().name);
  const rows=()=>state.rows;
  const imageURL=(id,small=false,archive="")=>{
    const q=new URLSearchParams({project:project()});
    if(archive)q.set(small?"reference":"key",archive);
    else if(small)q.set("asset",id);
    return (small?"/api/story/thumbnail":archive?"/api/story/reference":"/media/"+encodeURIComponent(id))+"?"+q;
  };
  function image(id,name="",archive=""){
    const img=el("img");img.draggable=false;img.alt=name;img.loading="lazy";
    img.src=imageURL(id,true,archive);
    img.onerror=()=>{img.onerror=null;img.src=imageURL(id,false,archive);};
    return img;
  }
  function preview(id,name,archive=""){
    const b=button("",()=>openImage(imageURL(id,false,archive),name),"cw-preview",name);
    b.append(image(id,name,archive));b.setAttribute("aria-label","放大 "+name);return b;
  }
  function textInput(value,label,cls=""){
    const input=el("input",cls);input.value=value;input.placeholder=label;input.autocomplete="off";
    input.maxLength=512;input.setAttribute("aria-label",label);return input;
  }
  function checkbox(caption,checked=false){
    const box=el("input");box.type="checkbox";box.checked=checked;box.setAttribute("aria-label",caption);return box;
  }
  function empty(){
    const card=form({id:"card-"+token(),kind:kind(),name:""});
    if(kind()==="character"&&state.nextLayout==="seven")card.recipe.template="seven";
    return {card,base:null,checked:true};
  }
  function open(next,jump=null,top=0){
    if(!subjects().includes(next))return;
    state={kind:next,top,from:pop.open?pop.dataset.folder:null,rows:[],term:"",scroll:0,loaded:false,nextLayout:"three"};
    rebuild(true);
    if(jump){
      if(ad()){
        for(const r of rows())r.checked=r.card.id===jump;
        update();
      }
      focusRow(jump);
    }
  }
  // Reuse the same validation, reference order, routes and explicit confirmation as the full editor.
  function fromWall(ids){
    open("shot",ids.length===1?ids[0]:null);
    const desired=new Set(ids);
    for(const r of rows())r.checked=desired.has(r.card.id);
    update();
    if(selected().length!==desired.size||ui.draw.disabled||rows().some(dirty)||changedRatio()){
      const issue=rows().find(r=>r.checked&&missing(r));
      if(issue){focusRow(issue.card.id);message("「"+issue.card.name+"」"+missing(issue)+"，请先核对。",true);}
      return;
    }
    confirmDraw();
  }
  function rebuild(first=false){
    const before=new Map(rows().map(r=>[r.card.id,r]));
    const ep=episode(),library=ep.materials.concat(ep.archived||[]);
    state.lookup=new Map(library.map(c=>[c.id,c]));
    let local={};
    try{local=JSON.parse(storage(savedKey())||"{}");}catch{}
    const drafts=new Map((local.drafts||[]).map(d=>[d.card.id,d]));
    const all=[];
    for(const item of ep.materials){
      if(item.kind!==kind()||item.disabled)continue;
      const old=drafts.get(item.id),base=savedPart(item);
      const row={card:{...item,...form(item)},base,lastTask:before.get(item.id)?.lastTask,checked:before.get(item.id)?.checked??(!item.assetId&&!item.candidates?.length)};
      if(old){
        if(old.base!==base)row.conflict=true;
        row.card={...row.card,...form(old.card)};drafts.delete(item.id);
      }
      all.push(row);
    }
    for(const d of drafts.values()){
      all.push({card:form(d.card),base:d.base,checked:before.get(d.card.id)?.checked??true,conflict:!!d.base});
    }
    state.rows=all;
    if(!all.length)all.push(empty());
    state.ratio=local.ratio||ep.shotRatio||read().cardRatio||(read().portrait?"9:16":"16:9");
    state.originalRatio=ep.shotRatio||read().cardRatio||(read().portrait?"9:16":"16:9");
    if(!first&&ui)state.scroll=ui.grid.scrollTop;
    render();
  }
  const changedRatio=()=>kind()==="shot"&&state.ratio!==state.originalRatio;
  function cache(){
    const drafts=rows().filter(dirty).map(r=>({base:r.base,card:form(r.card)}));
    const ratio=changedRatio()?state.ratio:null;
    storage(savedKey(),drafts.length||ratio?JSON.stringify({drafts,ratio}):null);
  }
  function newEdits(){
    const list=[],archiveKeys=new Set();
    if(rows().some(r=>r.conflict))throw Error("有一行在别处改过。请先处理标橙的草稿。");
    for(const r of rows()){
      if(!dirty(r))continue;
      const card=form(r.card);
      card.name=card.name.trim();card.description=card.description.trim();
      if(!card.name){
        if(r.base)throw Error("请填写名称");
        const prefix=typeInfo[kind()][2].replace(/名称$|名$/,"")||"卡片";
        let i=rows().indexOf(r)+1;
        while(rows().some(a=>a!==r&&a.card.name===prefix+" "+i))i++;
        card.name=prefix+" "+i;
      }
      for(const key of card.recipe.links){
        const item=state.lookup.get(key);
        if(item?.archive&&!archiveKeys.has(key)){
          archiveKeys.add(key);list.push({op:"storyCard",fromReference:item.archive,card:{name:item.name}});
        }
      }
      list.push({op:"storyCard",card});
    }
    if(changedRatio())list.push({op:"storyLook",shotRatio:state.ratio});
    return list;
  }
  async function save(feedback=false){
    let edits;
    try{edits=newEdits();}catch(e){message(e.message,true);return false;}
    if(!edits.length)return true;
    if(edits.length>128){message("本次改动超过 128 项，请分批保存。",true);return false;}
    const ok=await submit(edits,null,true);
    if(!ok)return false;
    storage(savedKey(),null);
    rebuild();
    if(feedback)message(ad()?"已保存到广告片":"已保存到本集");
    return true;
  }
  function focusRow(id,focus=false){
    const target=rows().find(r=>r.card.id===id);
    if(!target?.node)return;
    target.node.scrollIntoView({block:"nearest",inline:"nearest"});
    if(focus)target.name.focus({preventScroll:true});
    target.node.classList.add("cw-here");
    setTimeout(()=>target.node?.classList.remove("cw-here"),1800);
  }
  function reload(){
    if(!pop.open||!pop.dataset.work)return;
    const field=document.activeElement,row=field?.closest(".cw-row");
    const position=row?[row.dataset.id,field.className,field.selectionStart,field.selectionEnd]:null;
    const searching=field===ui.search;
    rebuild();
    if(searching)ui.search.focus({preventScroll:true});
    if(position){
      const [id,cls,start,end]=position;
      const target=rows().find(r=>r.card.id===id);
      const next=cls==="cw-name"?target?.name:cls==="cw-brief"?target?.brief:null;
      if(next){next.focus({preventScroll:true});next.setSelectionRange(start,end);}
    }
  }
  function pickFiles(multiple,handler){
    const file=el("input");file.type="file";file.accept=imageTypes;file.multiple=multiple;
    file.onchange=()=>{if(file.files.length)handler(Array.from(file.files));};file.click();
  }
  function drop(zone,apply){
    const has=e=>!overlay&&Array.from(e.dataTransfer?.types||[]).includes("Files");
    const clear=()=>zone.classList.remove("cw-drag");
    zone.ondragover=e=>{
      if(!has(e))return;
      e.preventDefault();e.stopPropagation();e.dataTransfer.dropEffect="copy";zone.classList.add("cw-drag");
    };
    zone.ondragleave=e=>{if(!zone.contains(e.relatedTarget))clear();};
    zone.ondrop=e=>{
      clear();pop.classList.remove("cw-drag");if(!has(e))return;
      e.preventDefault();e.stopPropagation();apply(Array.from(e.dataTransfer.files));
    };
  }
  async function upload(files,purpose="guide",row=null){
    if(!files.length||overlay)return;
    if((row||purpose==="style")&&files.length!==1)return message("这里放一张图。批量添加请拖到表格空白处。",true);
    const id=row&&!blank(row)?row.card.id:null;
    if(row&&!row.base&&!row.card.name.trim()&&!blank(row)){
      row.card.name=row.name.value=files[0].name.replace(/\.[^.]+$/,"");cache();
    }
    if(!await save())return;
    const existing=new Set(rows().filter(r=>r.base).map(r=>r.card.id));
    const preferred=row?layoutOf(row.card):state.nextLayout;
    const answer=await importFiles(kind(),files,{purpose,...(id?{card:id}:{})});
    if(!answer)return;
    state.term="";
    const added=new Set(answer.added);
    for(const r of rows())if(added.has(r.card.id))r.checked=true;
    rebuild();
    if(kind()==="character"&&preferred==="seven"){
      for(const r of rows())if(added.has(r.card.id)&&!existing.has(r.card.id))r.card.recipe.template=preferred;
      cache();update();
    }
    if(purpose==="guide"&&answer.added.length)focusRow(answer.added.at(-1));
    if(answer.warning)message(answer.warning,true);
  }
  function closeOverlay(){
    if(!overlay)return false;
    overlay.access?.close();
    const origin=overlay.origin;overlay.node.remove();overlay=null;
    ui.body.inert=false;ui.header.inert=false;
    if(origin?.isConnected)origin.focus({preventScroll:true});
    return true;
  }
  function sheet(caption,cls=""){
    closeOverlay();
    const shade=el("div","cw-shade"),node=el("section","cw-sheet "+cls),bar=el("div","cw-top");
    node.setAttribute("role","dialog");node.setAttribute("aria-label",caption);
    const close=button("×",closeOverlay,"d-dismiss","关闭");close.setAttribute("aria-label","关闭");
    bar.append(el("h3","",caption),close);
    node.append(bar);shade.append(node);
    overlay={node:shade,origin:document.activeElement};
    ui.body.inert=true;ui.header.inert=true;pop.append(shade);close.focus({preventScroll:true});
    shade.onclick=e=>{if(e.target===shade)closeOverlay();};
    return node;
  }
  function editLinks(r=null){
    const node=sheet(r?"选择"+title(kind())+"用到的资料":"从原片加入本集"+title(kind()),"cw-picker");
    const terms=el("div","cw-tabs"),search=textInput("","搜索名称","cw-search"),grid=el("div","cw-pool");
    const picked=new Set(r?.card.recipe.links||[]);
    const choices=[...state.lookup.values()].filter(c=>r?links().includes(c.kind)&&!c.disabled&&!c.medium:
      c.archive&&c.kind===kind());
    let category="";
    const buttons=el("div","cw-bottom");
    const done=button("确定",async()=>{
      closeOverlay();
      if(r){r.card.recipe.links=[...picked];refreshLinks(r);touch(r);return;}
      const edits=choices.filter(c=>picked.has(c.id)).map(c=>({op:"storyCard",fromReference:c.archive,card:{name:c.name}}));
      if(!edits.length||!await save())return;
      if(await submit(edits,null,true)){
        state.term="";rebuild();
        for(const row of rows())if(picked.has(row.card.id))row.checked=true;
        update();focusRow([...picked][0]);
        message("已加入 "+edits.length+" 张原片素材，可直接作为参考。");
      }
    },"primary");
    function updateCount(){
      const limit=r?32:128;
      done.disabled=picked.size>limit||!r&&!picked.size;
      done.textContent=picked.size>limit?"最多 "+limit+" 张":(r?"确定":"加入本集")+" · "+picked.size;
    }
    function draw(){
      const term=search.value.trim().toLowerCase();grid.replaceChildren();
      for(const tab of terms.querySelectorAll("button"))tab.setAttribute("aria-pressed",String(tab.dataset.kind===category));
      for(const c of choices){
        if(category&&c.kind!==category||!c.name.toLowerCase().includes(term))continue;
        const opt=button("",()=>{
          if(picked.has(c.id))picked.delete(c.id);else picked.add(c.id);
          opt.setAttribute("aria-pressed",String(picked.has(c.id)));updateCount();
        },"cw-option",c.name);
        opt.dataset.id=c.id;opt.setAttribute("aria-pressed",String(picked.has(c.id)));
        if(c.assetId||c.archive)opt.append(image(c.assetId,c.name,c.archive));
        else opt.append(el("span","cw-wait","待选图"));
        opt.append(el("span","ellipsis",c.name),el("small","",title(c.kind)+(c.archive?" · 加入本集":"")));
        grid.append(opt);
      }
      if(!grid.childElementCount)grid.append(el("p","cw-hint",term?"没有匹配的卡":"请先在对应资源库添加，或用脚本整理四类卡。"));
    }
    if(r)for(const cat of ["",...links()]){
      const b=button(cat?title(cat):"全部",()=>{category=cat;draw();},"d-ghost");b.dataset.kind=cat;terms.append(b);
    }
    if(!r)terms.append(el("small","","只加入勾选的图片，保留原片。"));
    search.oninput=draw;terms.append(search);
    buttons.append(button("清空",()=>{picked.clear();draw();updateCount();},"d-muted"),done);
    node.append(terms,grid,buttons);draw();updateCount();
  }
  function refreshLinks(r){
    if(!r.links)return;
    r.links.replaceChildren();
    for(const id of r.card.recipe.links){
      const c=state.lookup.get(id),ok=c&&!c.disabled&&(c.assetId||c.archive);
      const name=c?.name||"已移除";
      const tag=button("",()=>{
        r.card.recipe.links=r.card.recipe.links.filter(k=>k!==id);refreshLinks(r);touch(r);
      },"cw-chip"+(ok?"":" bad"),"取消引用 "+name);
      if(c?.assetId||c?.archive)tag.append(image(c.assetId,"",c.archive));
      tag.append(el("span","ellipsis",name+(c?.disabled?" · 停用":ok?"":" · 待选")),el("span","","×"));
      r.links.append(tag);
    }
    const pick=button(r.card.recipe.links.length?"＋":"选卡",()=>editLinks(r),"cw-add-link","选择角色、场景、道具");
    r.links.append(pick);
  }
  function chooseResult(r){
    const c=r.card;
    const node=sheet("选用「"+c.name+"」的图片","cw-results");
    const grid=el("div","cw-pool"),seen=new Set();
    for(const assetId of [c.assetId,...(c.candidates||[]).map(a=>a.assetId).reverse()]){
      if(!assetId||seen.has(assetId))continue;
      seen.add(assetId);
      const item=el("div","cw-version");
      item.append(preview(assetId,c.name));
      const current=assetId===c.assetId;
      const previous=episode().earlierImages?.[c.id]?.includes(assetId)||dirty(r)||changedRatio();
      const use=button(current?"当前采用":previous?"仍用这张":"用这张",async()=>{
        closeOverlay();
        if(!await save())return;
        const latest=episode().materials.find(x=>x.id===c.id);
        if(latest?.disabled||!latest?.candidates?.some(a=>a.assetId===assetId)){
          message("候选有更新，请重新选择",true);return;
        }
        if(await submit([{op:"storyCard",card:{id:c.id,assetId}}],null,true)){
          rebuild();message("已采用这张，原版本保留");
        }
      },current?"d-muted":"primary");
      if(previous)item.append(el("small","cw-warning","按之前的要求或参考生成"));
      use.disabled=current;item.append(use);grid.append(item);
    }
    node.append(grid);
  }
  function paintResult(r){
    const c=r.card,node=r.result,candidates=c.candidates||[];
    const last=candidates.at(-1)?.assetId;
    const current=c.assetId||last;
    const n=new Set(candidates.map(v=>v.assetId).filter(a=>a!==c.assetId)).size;
    node.replaceChildren();
    if(current){
      const b=button("",()=>chooseResult(r),"cw-output","查看 "+c.name+" 的图片");
      b.append(image(current,c.name),el("span","",n?n+" 张可选":"已采用"));node.append(b);
    }else node.append(el("span","cw-none","待生成"));
    r.badge=el("small","cw-status");node.append(r.badge);
  }
  function touch(r){
    r.checked=true;r.box.checked=true;cache();update();
  }
  function addRow(r,i){
    const c=r.card;
    const row=el("article","cw-row");row.dataset.id=c.id;r.node=row;
    const name=textInput(c.name,typeInfo[kind()][2],"cw-name"),namePart=el("div","cw-identity");
    name.setAttribute("aria-label",typeInfo[kind()][2]+" "+(i+1));r.name=name;
    const box=checkbox("选择第 "+(i+1)+" 行",r.checked);r.box=box;
    box.onchange=()=>{r.checked=box.checked;update();};
    const index=el("label","cw-index");index.append(box,el("small","",String(i+1).padStart(2,"0")));
    namePart.append(name);
    if(kind()==="character"){
      r.layout=el("small","cw-layout-note","七视图");
      namePart.append(r.layout);
    }
    const functional=el("div","cw-guide"),desc=el("textarea","cw-brief");
    desc.value=c.description;desc.rows=3;desc.maxLength=8000;desc.placeholder=typeInfo[kind()][3];
    desc.setAttribute("aria-label","生成要求 "+(i+1));r.brief=desc;
    name.oninput=()=>{c.name=name.value;touch(r);};
    desc.oninput=()=>{c.description=desc.value;touch(r);};
    function showGuide(){
      functional.replaceChildren();
      const imgId=c.recipe.imageId;
      const choose=()=>pickFiles(false,files=>upload(files,"guide",r));
      if(imgId){
        functional.append(preview(imgId,slot()),button("×",()=>{
          c.recipe.imageId=null;showGuide();touch(r);
        },"cw-clear","移除"+slot()),button("换图",choose,"cw-swap","更换"+slot()));
      }else{
        const add=button("",choose,"cw-empty","拖入或选择"+slot());
        add.append(el("span","","＋"),el("small","","拖入"+slot()));functional.append(add);
      }
    }
    showGuide();drop(functional,files=>upload(files,"guide",r));
    row.append(index,namePart,functional);
    if(links().length){
      r.links=el("div","cw-links");refreshLinks(r);row.append(r.links);
    }
    r.result=el("div","cw-result");paintResult(r);row.append(desc,r.result);
    if(!r.base&&!r.conflict){
      namePart.append(button("移除此行",()=>{
        state.rows=rows().filter(a=>a!==r);cache();render();
      },"cw-remove","移除未保存的行"));
    }
    if(r.conflict){
      row.classList.add("cw-conflict");
      namePart.append(button("丢弃这行草稿",()=>{
        state.rows=rows().filter(a=>a!==r);cache();rebuild();
      },"cw-discard","恢复工程里最新的内容"));
    }
    ui.grid.append(row);
  }
  function missing(r){
    if(r.conflict)return "草稿冲突";
    if(r.card.recipe.links.some(id=>{const c=state.lookup.get(id);return !c||c.disabled;}))return "有卡已停用";
    if(r.card.recipe.links.some(id=>{const c=state.lookup.get(id);return !c.assetId&&!c.archive;}))return "参考待选图";
    if(!dirty(r)&&episode().inputWarnings?.[r.card.id])return "参考有变化";
    return "";
  }
  function selected(){
    return rows().filter(r=>r.checked&&!r.busy&&!blank(r));
  }
  function filter(){
    const term=state.term.trim().toLowerCase();
    let visible=0;
    for(const r of rows()){
      const c=r.card;
      const words=[c.name,c.description,...c.recipe.links.map(id=>state.lookup.get(id)?.name)];
      r.node.hidden=!!term&&!words.join(" ").toLowerCase().includes(term);
      if(!r.node.hidden)visible++;
    }
    ui.noRows.hidden=visible>0;update();
  }
  function update(){
    const group=selected(),visible=rows().filter(r=>!r.node.hidden&&!r.busy);
    if(ui.layout)syncLayout();
    ui.all.checked=visible.length>0&&visible.every(r=>r.checked);
    ui.all.indeterminate=!ui.all.checked&&visible.some(r=>r.checked);
    ui.save.hidden=!rows().some(dirty)&&!changedRatio();
    for(const row of rows()){
      if(row.layout)row.layout.hidden=layoutOf(row.card)!=="seven";
      row.node.classList.toggle("cw-picked",row.checked&&!row.busy);
      row.box.checked=row.checked&&!row.busy;
      const issue=missing(row);
      const previous=episode().earlierImages?.[row.card.id]||[];
      const old=previous.includes(row.card.assetId||row.card.candidates?.at(-1)?.assetId);
      row.badge.classList.toggle("cw-warning",!!issue||old||!!row.problem);
      row.badge.textContent=row.busy?(row.running?"正在生成":"已排队"):issue||row.status||(old?"旧要求生成":"");
      row.badge.title=row.problem||episode().inputWarnings?.[row.card.id]||"";
    }
    const hidden=group.filter(r=>r.node.hidden).length;
    ui.summary.textContent="已选 "+group.length+" / "+rows().filter(r=>!blank(r)).length+
      (hidden?"（含未显示的 "+hidden+" 行）":"");
    ui.draw.disabled=!group.length||group.length>128||group.some(missing);
    ui.draw.textContent=!group.length?"生成":group.length>128?"每批最多 128 张":group.some(missing)?"先核对参考":"生成 "+group.length+" 张";
  }
  function progress(){
    if(!pop.dataset.work||!ui)return;
    const log=requests().reverse(),plan=log.find(r=>r.prepare?.includes(kind()));
    const byCard=new Map();
    for(const round of log)for(const [i,id] of (round.draw||[]).entries()){
      if(!byCard.has(id))byCard.set(id,{round,task:round.taskIds?.[i]});
    }
    let working=0,running=0,done=0,failed=0;
    for(const r of rows()){
      const {round,task}=byCard.get(r.card.id)||{};
      const finished=!!task&&r.card.candidates?.some(c=>c.taskId===task);
      if(finished)done++;
      r.problem=!finished&&round?.imageIssues?.[task]||"";
      r.busy=active(round)&&!finished&&!r.problem;
      r.running=r.busy&&round.running?.includes(task);
      if(r.running)running++;
      if(r.busy)working++;
      if(finished||r.busy){
        if(r.lastTask!==task)r.checked=false;
        r.lastTask=task;
      }
      r.box.disabled=r.busy;
      r.status=round&&!finished&&!r.busy?(r.problem||(round.deliveryUncertain?"待确认送达":round.state==="failed"?"未送达":"未返回")):"";
      if(r.status)failed++;
    }
    const current=log.find(r=>r.drawRoute==="codex"&&active(r)&&r.waiting!==0&&r.draw.some(id=>state.lookup.get(id)?.kind===kind()));
    if(ui.current?.id!==current?.id)ui.stop.disabled=false;
    ui.current=current;
    ui.stop.hidden=!current;
    ui.stop.title=current?(current.waiting?"停止这批剩余 "+current.waiting+" 张的排队，已启动的会继续生成":"清理中断的排队记录"):"";
    ui.plan.disabled=active(plan);
    ui.plan.textContent=active(plan)?"整理中…":"按脚本建卡";
    ui.progress.textContent=active(plan)?"Agent 正在按脚本整理":working||done||failed?
      [running?running+" 张生成中":"",working>running?(working-running)+" 张排队中":"",done?done+" 张已返回":"",failed?failed+" 张未返回":""].filter(Boolean).join(" · "):"";
    ui.progress.title=log.find(r=>r.reply&&(r.prepare?.length||r.draw?.length))?.reply||"";
    if(plan?.state==="received"&&plan.reply&&!working&&!done&&!failed)ui.progress.textContent="已回复 · "+plan.reply;
    update();
  }
  function prepare(){
    const node=sheet("按脚本建卡");
    if(!canPlan()){
      const script=button(ad()?"创意脚本":"小说式脚本",()=>{closeOverlay();ctx.writeScript();},"d-muted cw-back");
      script.dataset.icon="back";
      script.setAttribute("aria-label","返回"+script.textContent);
      node.querySelector(".cw-top").prepend(script);
      node.append(el("p","",ad()?"请先写创意脚本或添加分镜。":"请先在本集写下故事、执行脚本或即梦 AI 脚本，哪一份都可以。"));
      return;
    }
    const single=title(kind()),note=el("textarea","cw-note");
    note.rows=2;note.placeholder="补充要求（可选）";note.maxLength=1800;
    const draft=noteDraft(read,storage,savedKey()+".prepare",note,updateButtons);
    const {recipient}=draft;
    node.append(el("p","",ad()?"根据脚本整理人物、实景、道具和镜头卡。原图够用时直接引用，不重复建卡。这一步不生图。":"Agent 读取本集脚本，按角色、地点、镜头或道具逐行填好要求，保留已有内容。这一步不生图。"),note);
    async function go(kinds){
      if(!recipient.check()||!recipient.target)return updateButtons();
      const text=(ad()?"请从广告片创意和分镜按需整理，同一镜头卡可以指导整段多景别画面，原图够用时不要重复生成场景。整理":"请从本集脚本整理")+kinds.map(title).join("、")+"，各建一行并填写要求，沿用已有卡。只整理，不生图。";
      if(!await save())return;
      if(!recipient.check())return updateButtons();
      closeOverlay();
      draft.save();
      const result=await request("materials",text+"\n"+note.value.trim(),{prepare:{kinds}});
      if(result){draft.clear();rebuild();message(result.notice||"已交给 Agent，整理好的行会出现在这里。");}
    }
    const buttons=el("div","cw-bottom");
    const all=button("整理四类卡",()=>go(subjects()),"d-ghost");
    const one=button("只整理"+single,()=>go([kind()]),"primary");
    function updateButtons(){
      all.disabled=one.disabled=!recipient.check()||!recipient.target;
    }
    buttons.append(recipient.button,all,one);
    updateButtons();
    node.append(buttons);
  }
  async function confirmDraw(){
    const group=selected();
    if(!group.length||group.some(missing)||group.length>128)return;
    const ids=group.map(r=>r.card.id);
    if(!await save())return;
    const ready=rows().filter(r=>ids.includes(r.card.id));
    if(ready.length!==ids.length||ready.some(r=>r.busy||missing(r))){
      message("有参考或任务状态已变化，请先核对所选的行。",true);return;
    }
    const node=sheet("生成 "+ids.length+" 张"+title(kind()),"cw-confirm"),parallel=useCli(ids.length);
    const access=overlay.access=imageAccess(read().project,explain);
    const note=el("textarea","cw-note"),mode=el("select"),help=el("p","cw-info");
    const aspect=kind()==="character"?[...new Set(ready.map(r=>layouts[layoutOf(r.card)].label))].join("、"):
      kind()==="prop"?"1:1":kind()==="shot"||ad()?state.ratio:"16:9";
    const previewList=el("div","cw-order");
    for(const r of ready){
      const c=r.card,line=el("div","cw-line");
      const photos=el("span","cw-mini");
      if(kind()==="character"){
        const template=el("img"),layout=layouts[layoutOf(c)];
        template.src=layout.src;template.alt=template.title=layout.label;photos.append(template);
      }
      if(c.recipe.imageId)photos.append(image(c.recipe.imageId,slot()));
      if(shared()&&episode().sceneStyleId)photos.append(image(episode().sceneStyleId,"全局风格"));
      for(const k of c.recipe.links){
        const linked=state.lookup.get(k);photos.append(image(linked.assetId,linked.name,linked.archive));
      }
      line.append(el("span","",c.name),photos.childElementCount?photos:el("small","","纯文字"));previewList.append(line);
    }
    note.maxLength=2000;note.rows=2;note.placeholder="本批共同要求（可选）";
    const draft=noteDraft(read,storage,savedKey()+".draw."+JSON.stringify(ids),note,explain);
    const {recipient}=draft;
    mode.setAttribute("aria-label","生图方式");mode.add(new Option(routeLabel(ids.length,read().imageConcurrency),parallel?"codex":"builtin"));
    const alt=new Option("即梦并发 · WsMedia · 付费","wsmedia");
    alt.disabled=true;mode.add(alt);
    const limit=episode().creditPolicy?.paidImages;
    let wsmedia;
    api("story/drama/routes").then(data=>{wsmedia=!!data.wsmedia&&Number.isInteger(limit);explain();})
      .catch(()=>{alt.text="即梦并发 · 暂不可用";});
    const footer=el("div","cw-bottom"),ok=button("确认生成",async()=>{
      const paid=mode.value==="wsmedia";
      if(ok.disabled)return;
      if((paid||!parallel)&&(!recipient.check()||!recipient.target))return explain();
      if(paid&&alt.disabled)return;
      const draw={cards:ids,note:note.value.trim(),permission:paid?"wsmedia-dreamina-explicit-paid-max-100":parallel?cliPermission:"builtin-images-only"};
      closeOverlay();
      const text="请为本轮选定的 "+ids.length+" 张"+title(kind())+"各生成一张候选，按卡回填，保留原图。"+
        (paid?"确认使用付费的 WsMedia 即梦并发，整批报价不明或超过 "+limit+" 积分暂停。":parallel?"由 Studio 用 Codex CLI 执行，请勿重复提交。":"只用当前对话的内置生图，使用当前可用的最佳图像模型和最高画质。");
      draft.save();
      const answer=await request("materials",text+"\n"+draw.note,{draw});
      if(answer){draft.clear();rebuild();message(answer.notice||"已发送 "+ids.length+" 张，生成结果会回到对应行。");}
    },"primary");
    function explain(){
      const paid=mode.value==="wsmedia";
      const linked=recipient.check()&&!!recipient.target;
      const blocked=access.check(parallel&&!paid);
      recipient.setActive(!parallel||wsmedia);
      ok.disabled=!!blocked||((paid||!parallel)&&!linked);
      alt.disabled=!wsmedia||!linked;
      if(wsmedia!==undefined)alt.text=!Number.isInteger(limit)?"即梦并发 · 请重新读取积分上限":!wsmedia?"即梦并发 · 请先在设置启用即梦图片":
        !linked?"即梦并发 · 请先连接 Agent":"即梦并发 · WsMedia · 付费";
      help.textContent=paid?"将脚本要求和所选图片交给即梦，最多 10 路并发。整批报价不清楚或超过 "+limit+" 积分时暂停。":
        blocked||(parallel?"使用 ChatGPT 额度，内置生图按最高可用画质逐张返回。":"使用当前对话的内置生图，保留原图。");
      ok.textContent=paid?"确认使用即梦积分生成":"确认生成 "+ids.length+" 张";
      help.classList.toggle("cw-warning",paid);
    }
    mode.onchange=explain;explain();
    footer.append(button("取消",closeOverlay,"d-muted"),access.link,recipient.button,ok);
    node.append(el("p","",aspect+" · 每行一张候选，选用后才替换原卡。"),previewList,note,mode,help,footer);
  }
  function layoutRows(){
    return rows().filter(r=>r.checked&&!r.busy&&!r.conflict);
  }
  function syncLayout(){
    const target=layoutRows(),values=new Set(target.map(r=>layoutOf(r.card)));
    const key=values.size>1?"mixed":values.values().next().value||state.nextLayout;
    ui.layout.value=key;
    ui.layoutLabel.textContent=target.length?"所选模板":"新行模板";
    ui.sample.hidden=key==="mixed";
    if(layouts[key]&&ui.sample.getAttribute("src")!==layouts[key].src)ui.sample.src=layouts[key].src;
  }
  function toolbar(){
    const bar=el("div","cw-bar"),guide=el("div","cw-general");
    if(kind()==="character"){
      const sample=el("img","cw-sample"),layout=el("select","cw-layout");
      sample.alt="";sample.draggable=false;
      layout.setAttribute("aria-label","角色模板");
      for(const [key,value] of Object.entries(layouts))layout.add(new Option(value.label,key));
      const mixed=new Option("多种模板","mixed");mixed.disabled=true;mixed.hidden=true;layout.add(mixed);
      layout.onchange=()=>{
        if(!Object.hasOwn(layouts,layout.value))return;
        state.nextLayout=layout.value;
        for(const r of layoutRows()){
          if(layout.value==="seven")r.card.recipe.template="seven";
          else delete r.card.recipe.template;
        }
        cache();update();
      };
      ui.layout=layout;ui.sample=sample;ui.layoutLabel=el("span");
      guide.append(ui.layoutLabel,layout,sample);
    }else if(shared()&&kind()!=="shot"){
      const id=episode().sceneStyleId;
      const style=button(id?"更换全局风格":"全局风格参考",()=>pickFiles(false,files=>upload(files,"style")),"cw-style",ad()?"场景、概念和镜头卡共用一张风格图":"给本集场景共用一张风格图");
      if(id)guide.append(preview(id,"全局风格"));
      guide.append(style);drop(guide,files=>upload(files,"style"));
      if(id)guide.append(button("移除",async()=>{
        if(await save()&&await submit([{op:"storyLook",sceneStyleId:null}],null,true))rebuild();
      },"d-muted"));
      guide.append(el("small","",ad()?state.ratio+" · 全片共用":"16:9 · 本集场景共用"));
    }else if(kind()==="shot"){
      const ratio=el("select","cw-ratio");ratio.setAttribute("aria-label","镜头画幅");
      for(const value of standard)ratio.add(new Option(value,value));
      ratio.value=state.ratio;ratio.onchange=()=>{state.ratio=ratio.value;cache();update();};
      guide.append(el("span","","画幅"),ratio);
      if(ad()&&episode().sceneStyleId)guide.append(preview(episode().sceneStyleId,"全局风格"));
      guide.append(el("small","",ad()?"全片共用画幅":"可用人物、场景和道具组合画面"));
    }else guide.append(el("span","","1:1 · 单件道具设定"));
    const search=textInput(state.term,"搜索"+title(kind()),"cw-search");search.type="search";
    ui.search=search;
    const multi=button("批量导入参考图",()=>pickFiles(true,files=>upload(files)),"d-ghost","拖入多张参考图，按文件名匹配或新增");
    search.oninput=()=>{state.term=search.value;ui.grid.scrollTop=0;filter();};
    bar.append(guide,search);
    if(episode().archived?.some(c=>c.kind===kind()))bar.append(button("从原片选",()=>editLinks(),"d-ghost cw-archive","加入原片中用到的"+title(kind())));
    bar.append(multi);
    return bar;
  }
  function render(){
    overlay?.access?.close();
    overlay=null;
    const body=modal("生成"+title(kind())),header=pop.querySelector(".d-head");
    pop.dataset.work=kind();
    if(links().length)pop.dataset.links="";
    const parent=ad()?(state.from||kind()!=="shot"?"素材":"镜头卡"):"资源库";
    const goBack=button(parent,async()=>{if(await save())back(kind(),state.top,state.from);},"d-muted cw-back","保存修改并返回"+parent);
    goBack.dataset.icon="back";goBack.setAttribute("aria-label","返回"+parent);
    header.prepend(goBack);
    const plan=button("按脚本建卡",prepare,"d-ghost cw-plan");
    header.insertBefore(plan,header.lastChild);
    const add=button("添加一行",()=>{
      state.term="";ui.search.value="";
      const r=empty();rows().push(r);addRow(r,rows().length-1);filter();focusRow(r.card.id,true);
    },"cw-add");
    header.insertBefore(add,header.lastChild);
    const grid=el("div","cw-grid"),labels=el("div","cw-head"),all=checkbox("全选当前列表");
    const footer=el("div","cw-footer"),noRows=el("p","cw-hint","暂无匹配的卡片"),summary=el("small","cw-summary");
    const status=el("small","cw-progress");
    const keep=button("保存",()=>save(true),"cw-save"),draw=button("生成",confirmDraw,"primary cw-draw");
    const stop=button("停止排队",()=>stopQueue(api,ui.current,stop,message),"d-muted cw-stop");
    ui={body,header,grid,noRows,summary,progress:status,all,plan,save:keep,draw,stop};
    const bar=toolbar();
    const mark=select=>{
      for(const r of rows())if(!r.busy&&!r.node.hidden)r.checked=select(r);
      update();
    };
    all.onchange=()=>mark(()=>all.checked);
    const index=el("label","cw-index");index.append(all);
    labels.append(index,el("span","","名称"),el("span","",slot()+" · 可选"));
    if(links().length)labels.append(el("span","","引用卡片"));
    labels.append(el("span","","生成要求"),el("span","","结果"));
    grid.append(labels,noRows);rows().forEach(addRow);
    footer.append(button("仅选缺图",()=>mark(r=>!r.card.assetId&&!r.card.candidates?.length&&!missing(r)),"d-ghost"),
      summary,status,stop,keep,draw);
    body.append(bar,grid,footer);drop(pop,files=>upload(files));
    filter();progress();grid.scrollTop=state.scroll;
    const count=rows().filter(r=>r.conflict).length;
    if(count)message("有 "+count+" 行已在别处更改。请复制要保留的文字后丢弃这行草稿。",true);
  }
  return {open,fromWall,reload,progress,canRefresh:()=>!overlay,escape:closeOverlay};
}
