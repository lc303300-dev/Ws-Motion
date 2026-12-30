import {icon} from "./actions.js";
import {draftRecipient} from "./conversation.js";

const categories={reference:"项目资料",character:"角色卡",scene:"场景卡",prop:"道具卡",shot:"镜头卡"};
export const seconds=(frames,fps)=>Number((frames/fps).toFixed(3));
export function groupRows(rows){
  const groups=[];
  for(const entry of rows){
    if(entry.mode==="bridge"&&groups.length)groups.at(-1).push(entry);
    else groups.push([entry]);
  }
  return groups;
}
export function adMedia(ctx){
  const {el,button,pop,modal,read,model,openImage,message,rowButtons}=ctx;
  const byId=new Map(model.materials.map(c=>[c.id,c]));
  const url=id=>"/media/"+encodeURIComponent(id)+"?"+new URLSearchParams({project:read().project});
  const thumb=id=>"/api/story/thumbnail?"+new URLSearchParams({project:read().project,asset:id});
  function photo(asset,alt="",full=false){
    const img=el("img");img.alt=alt;img.draggable=false;img.decoding="async";
    if(!full)img.loading="lazy";
    img.src=full?url(asset):thumb(asset);
    img.onerror=()=>{img.onerror=null;if(!full)img.src=url(asset);};
    return img;
  }
  const cards=refs=>refs.map(k=>byId.get(k)||{name:"已移除",disabled:true,id:k});
  const cover=row=>row.mode==="black"?null:cards(row.refs).find(c=>!c.disabled&&!c.medium&&c.assetId);
  function chip(card,preview){
    const image=!card.medium&&!card.disabled&&(card.assetId||(preview&&card.candidates?.at(-1)?.assetId));
    const text=card.name+(image?card.assetId?"":" · 待选":card.disabled?" · 停用":" · 缺图");
    const b=button("",preview||(()=>openImage(url(image),card.name)),"ad-chip",text);
    if(image)b.append(photo(image));
    else{b.dataset.missing="";b.disabled=true;}
    b.append(el("span","ellipsis",text));return b;
  }
  function pick(row,done){
    const area=modal("镜 "+row.code+" · 选择用图");
    pop.dataset.ad="pick";
    const choices=model.materials.filter(c=>!c.medium&&!c.disabled);
    const grid=el("div","ad-pool"),bar=el("div","ad-filters"),selection=el("div","ad-selected");
    const search=el("input");search.type="search";search.placeholder="搜名称或说明";search.setAttribute("aria-label",search.placeholder);
    const tabs=el("div","ad-filters"),picked=[...row.refs];
    let filter="";
    const confirm=icon(button("确定",()=>{
      pop.close();row.refs=picked;done();
    },"primary"),"check");
    function render(){
      for(const b of tabs.children)b.setAttribute("aria-pressed",String(filter===b.dataset.kind));
      selection.replaceChildren();grid.replaceChildren();
      for(const [i,c] of cards(picked).entries()){
        const b=icon(button(c.name+(c.disabled?" · 停用":""),()=>{
          picked.splice(i,1);render();
        },"ad-unpick ellipsis","移除 "+c.name),"close");
        if(c.disabled)b.dataset.missing="";
        selection.append(b);
      }
      const term=search.value.trim().toLowerCase();
      for(const c of choices){
        if((filter&&filter!==c.kind)||(term&&!(c.name+" "+(c.description||"")).toLowerCase().includes(term)))continue;
        const i=picked.indexOf(c.id);
        const b=button("",()=>{
          if(i>=0)picked.splice(i,1);
          else if(picked.length>=32)return message("每镜最多引用 32 张卡。",true);
          else picked.push(c.id);
          const y=grid.scrollTop;render();grid.scrollTop=y;
        },"ad-option",c.name);
        b.setAttribute("aria-pressed",String(i>=0));b.setAttribute("aria-label",c.name);
        b.append(c.assetId?photo(c.assetId):el("span","ad-no-image","待补图"),el("span","ellipsis",c.name));
        if(i>=0)b.append(el("b","",String(i+1)));
        grid.append(b);
      }
      if(!grid.children.length)grid.append(el("p","",choices.length?"没有匹配的卡片。":"先在「素材」里拖入图片，或按脚本整理镜头卡。"));
      confirm.textContent="确定"+(picked.length?" · "+picked.length:"");
      if(!picked.length)selection.append(el("small","","按选择顺序引用，第一张用作分镜预览。"));
    }
    search.oninput=render;
    for(const [kind,label] of Object.entries({"":"全部",...categories})){
      const b=button(label,()=>{filter=kind;render();grid.scrollTop=0;});
      b.dataset.kind=kind;tabs.append(b);
    }
    bar.append(tabs,search);area.append(bar,grid,selection,rowButtons(button("取消",()=>pop.close()),confirm));render();
  }
  return {cards,chip,cover,pick,photo,url};
}

export function confirmAdGeneration(ctx,unit){
  const {name,model,pop,modal,el,button,read,rowButtons,request,row,submit}=ctx;
  const limit=model.creditPolicy?.storyVideo;
  if(!Number.isInteger(limit))return ctx.message("未取得本轮积分上限，请重新读取。",true);
  if(ctx.saved("lines","execution"))return ctx.message("文字稿有未保存的修改，请先回到镜头卡核对。",true);
  const area=modal("即梦视频 · 选择镜头组");
  pop.dataset.ad="generate";
  const recipient=draftRecipient(read,sync);
  const videos=(model.plan?.groups||[]).filter(g=>g.mode==="video");
  const existing=read().shots.filter(s=>s.episode===name);
  const list=el("div","ad-checklist"),selected=new Set(),items=[];
  const count=el("strong"),all=button("全选可生成",()=>{
    const every=items.every(b=>b.checked);
    for(const b of items){b.checked=!every;b.onchange();}
  },"d-ghost");
  const chosen=()=>videos.filter(g=>selected.has(g.unit));
  const batch=ctx.input(model.batch||"初稿","画布批次",120);
  const prior=new Set(existing.flatMap(s=>s.takes.map(t=>t.id)));
  const fresh=()=>{
    let i=2;while(prior.has("第 "+i+" 版"))i++;
    batch.value="第 "+i+" 版";sync();
  };
  const info=el("small");
  const ok=button("确认生成",async()=>{
    if(!recipient.check()||!recipient.target)return sync();
    const groups=chosen(),units=groups.map(g=>g.unit);
    const assets=[...new Set(groups.flatMap(g=>g.refs.map(r=>r.assetId)))];
    if(!row()?.current||batch.value.trim()!==model.batch){
      const result=await submit([{op:"storyPublish",batch:batch.value.trim()}],null,true);
      if(!result)return;
      if(!recipient.check())return sync();
    }
    request("prompts","只生成勾选的广告片镜头组 "+units.join("、")+"。使用各组已核对的原文和用图，衔接动作并入前镜，保留后期字幕和标识给剪辑。总价不明或超过 "+limit+" 积分时暂停，结果回到即梦选片。",
      {generate:{units,assets,permission:"generate-this-episode-with-quoted-total-at-most-100"}});
  },"primary");
  function sync(){
    const total=chosen().reduce((n,g)=>n+g.end-g.start,0);
    count.textContent=selected.size+" / "+videos.length+" 组 · "+seconds(total,model.plan.fps)+" 秒";
    const key=batch.value.trim();
    const occupied=existing.filter(s=>selected.has(s.unit)&&s.takes.some(t=>t.id===key&&(t.assetId||t.submitId||t.status!=="pending")));
    info.textContent=occupied.length?"已提交或已完成，请新建批次保留原版。":"确认后同步到分镜画布。整批报价不明或超过 "+limit+" 积分会暂停。";
    ok.disabled=!recipient.check()||!recipient.target||!key||!!occupied.length||!selected.size;
    all.disabled=!items.length;all.textContent=items.length&&items.every(b=>b.checked)?"取消全选":"全选可生成";
  }
  for(const g of videos){
    const item=el("label"),check=el("input"),desc=el("div");
    const status=[ctx.saved("prompt",g.unit)&&"提示词未保存",!g.prompt&&"缺提示词",...g.missing,g.stale&&"待核对"].filter(Boolean);
    check.type="checkbox";check.value=g.unit;check.checked=(g.unit===unit||(!unit&&videos.length===1))&&!status.length;
    check.disabled=!!status.length;check.setAttribute("aria-label",g.title);
    check.onchange=()=>{if(check.checked)selected.add(g.unit);else selected.delete(g.unit);sync();};
    if(!check.disabled)items.push(check);
    if(check.checked)selected.add(g.unit);
    desc.append(el("b","",g.title+(g.codes.length>1?"（接 "+g.codes.slice(1).join("、")+"）":"")),
      el("small",status.length?"ad-issue":"",status.join(" · ")||g.refs.map(r=>r.label).join(" · ")||"仅文字"));
    item.append(check,desc,el("small","",Number(g.seconds.toFixed(3))+" 秒"));list.append(item);
  }
  batch.oninput=sync;
  const line=rowButtons(ctx.label("批次",batch),icon(button("新批次",fresh,"d-ghost"),"plus"));
  const compose=icon(button("让 Agent 写提示词",ctx.planPrompts,"d-ghost"),"magic");
  compose.hidden=!videos.some(v=>(!unit||v.unit===unit)&&(!v.prompt||v.stale));
  const publish=icon(button(row()?.current?"看分镜":"放入分镜",()=>{
    const visit=()=>{pop.close();ctx.board(name,unit?name+"/"+unit:"");};
    if(row()?.current&&batch.value.trim()===model.batch)visit();
    else submit([{op:"storyPublish",batch:batch.value.trim()}],visit);
  },"d-ghost"),"board");
  area.append(rowButtons(count,all),list);
  if(existing.length)area.append(line);
  area.append(info,rowButtons(publish,compose,recipient.button,ok));sync();
}
