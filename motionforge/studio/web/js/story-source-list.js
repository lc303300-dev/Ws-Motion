// A receipt can be used in several edited clips. It does not make a take an adopted version.
const number=n=>String(n).padStart(2,"0");
export function sourceUsage(shots){
  const entries=new Map();
  function add(key,at){
    if(!key)return;
    if(!entries.has(key))entries.set(key,new Set());
    entries.get(key).add(at);
  }
  shots.forEach((shot,i)=>{
    const asset=shot.clip?.assetId;
    if(!asset)return;
    add("asset:"+asset,i+1);
    for(const take of shot.takes){
      if(take.assetId!==asset)continue;
      for(const sub of take.submissions||[]){
        if(sub.sourceKey)add("receipt:"+sub.sourceKey,i+1);
        if(sub.taskId)add("job:"+sub.taskId,i+1);
      }
    }
  });
  return r=>{
    const keys=[r.assetId&&"asset:"+r.assetId,(r.key||r.receipt)&&"receipt:"+ (r.key||r.receipt),
      r.taskId&&"job:"+r.taskId,r.submitId&&"job:"+r.submitId];
    const clips=[...new Set(keys.flatMap(k=>[...(entries.get(k)||[])]))].sort((a,b)=>a-b);
    const picked=!!(r.shot?.selected&&r.shot.selected===r.id);
    return {clips,picked,used:picked||clips.length>0,order:r.number||clips[0]||Infinity};
  };
}
function describe(r,{clips,picked}){
  const labels=[];
  if(picked)labels.push("已采用");
  else if(r.backup)labels.push("★ 备选");
  if(clips.length)labels.push((r.assetId?"剪辑":"剪辑来源")+" "+clips.map(number).join("、"));
  if(r.number&&!clips.includes(r.number))labels.push("镜头 "+number(r.number));
  if(!r.assetId&&!r.key)labels.push(r.status==="generating"?"生成中":r.status==="failed"?"未完成":"等待生成");
  else if(r.duration>0)labels.push(+r.duration.toFixed(2)+" 秒");
  else if(!clips.length&&r.stamp){
    const d=new Date(r.stamp*1000);
    labels.push((d.getMonth()+1)+"月"+d.getDate()+"日 "+number(d.getHours())+":"+number(d.getMinutes()));
  }
  if(!labels.length)labels.push("待选");
  return labels.join(" · ");
}

export function sourceList({root,el,button,id,label,ready,picture,thumb,focus,read,change,choose,open}){
  const side=el("aside","source-list");
  side.setAttribute("aria-label","即梦选片列表");
  const tools=el("div","source-filters"),strip=el("div","screen-strip");
  const variants=el("div","source-variants");
  const filters=[],nodes=new Map();
  let mode="all",sort="shot",info=new Map(),rows=[];
  for(const [value,caption] of [["all","全部"],["new","待选"],["used","已用"]]){
    const chip=button(caption,()=>{
      if(value===mode||root.getAttribute("aria-busy")==="true")return;
      mode=value;change();
    });
    chip.dataset.icon=({all:"list",new:"clock",used:"adopt"})[value];
    filters.push({value,caption,chip});tools.append(chip);
  }
  const order=el("select","source-sort");
  order.setAttribute("aria-label","原片排序");
  order.append(new Option("按镜头","shot"),new Option("最新","date"));
  order.onchange=()=>{sort=order.value;change();};
  tools.append(order);
  strip.setAttribute("aria-label","上下键切换，空格播放或暂停");
  side.append(tools,strip);
  root.prepend(side);
  root.querySelector(".screen-info").prepend(variants);
  function arrange(items,reset){
    if(reset)mode="all";
    info=new Map(items.map(r=>[id(r),r.usage]));
    const used=items.reduce((n,r)=>n+Number(info.get(id(r)).used),0);
    for(const {value,caption,chip} of filters){
      const count=value==="all"?items.length:value==="used"?used:items.length-used;
      chip.textContent=caption+" "+count;
      chip.setAttribute("aria-pressed",String(value===mode));
    }
    rows=items.filter(r=>mode==="all"||info.get(id(r)).used===(mode==="used"));
    if(sort==="shot"){
      const group=focus(),number=group?read().shots.findIndex(v=>v.id===group)+1:0;
      const rank=r=>{
        if(!number)return r.usage.order;
        if(r.usage.picked&&r.shot?.id===group)return -3;
        if(r.shot?.id===group)return -2;
        return r.usage.clips.includes(number)?-1:0;
      };
      rows.sort((a,b)=>rank(a)-rank(b));
    }
    return rows;
  }
  function sync(){
    const keep=new Set(rows.map(id));
    for(const [key,item] of nodes)if(!keep.has(key)){item.line.remove();nodes.delete(key);}
    rows.forEach((r,i)=>{
      const key=id(r),data=info.get(key);
      let entry=nodes.get(key);
      if(!entry){
        const line=el("div","source-row"),preview=el("button","screen-thumb"),desc=el("span","source-label");
        const name=el("strong"),state=el("small"),take=button("",null,"source-use");
        preview.type="button";desc.append(name,state);line.append(preview,take);
        entry={line,preview,desc,name,state,take};nodes.set(key,entry);
      }
      const {line,preview,desc,name,state,take}=entry;
      thumb(r,i,false,preview);
      if(!desc.isConnected)preview.append(desc);
      name.textContent=label(r);
      state.textContent=describe(r,data);
      preview.title=label(r)+" · "+state.textContent;
      preview.setAttribute("aria-label",preview.title);
      take.hidden=!ready(r)||!picture(r);
      take.disabled=data.picked;
      take.dataset.icon=data.picked?"check":r.shot||focus()?"adopt":"choose";
      take.toggleAttribute("data-icon-only",!!data.picked);
      take.textContent=data.picked?"✓":r.shot||focus()?"采用":"选用";
      take.title=data.picked?"已采用":r.shot?"采用到「"+r.shot.title+"」":focus()?"采用到当前镜头":"选择放入的镜头";
      take.setAttribute("aria-label",take.title+" · "+label(r));
      take.onclick=()=>choose(r,take);
      line.classList.toggle("used",data.used);
      if(strip.children[i]!==line)strip.insertBefore(line,strip.children[i]||null);
    });
  }
  function mark(current,busy){
    root.setAttribute("aria-busy",String(busy));order.disabled=busy;
    for(const [key,entry] of nodes){
      const on=key===id(current);
      entry.line.classList.toggle("current",on);
      entry.preview.setAttribute("aria-pressed",String(on));
    }
    const versions=current?.shot&&picture(current)?rows.filter(r=>r.shot?.id===current.shot.id&&picture(r)):[];
    variants.hidden=versions.length<2;
    if(variants.hidden){variants.replaceChildren();return;}
    variants.replaceChildren(el("small","",number(current.number)+" · "+current.shot.title));
    versions.forEach((r,i)=>{
      const btn=button("版本 "+(i+1),()=>open(r),"",label(r));
      btn.dataset.icon=r.shot.selected===r.id?"adopt":"layers";
      btn.setAttribute("aria-pressed",String(id(r)===id(current)));
      variants.append(btn);
    });
    variants.querySelector('[aria-pressed=true]')?.scrollIntoView({block:"nearest",inline:"nearest"});
  }
  function reveal(r){
    const item=nodes.get(id(r))?.line;
    if(!item||!strip.clientHeight)return;
    const first=item.offsetTop,last=first+item.offsetHeight;
    if(first<strip.scrollTop)strip.scrollTop=first;
    else if(last>strip.scrollTop+strip.clientHeight)strip.scrollTop=last-strip.clientHeight;
  }
  return {arrange,sync,mark,reveal,strip,offset:r=>nodes.get(id(r))?.line.offsetTop};
}
