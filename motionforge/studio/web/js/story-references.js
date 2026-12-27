// A displayed version owns its media, references and submission. Never borrow from another take.
function group(take){
  if(take?.submissions?.length)return take.submissions;
  if(take?.compositeRefs?.length)return [{label:"后期合成",composite:true,refs:take.compositeRefs}];
  const verified=!!(take?.submitId&&take.prompt&&/即梦|dreamina|seedance/i.test(take.provider));
  return [{label:take?.label||"",taskId:verified?take.submitId:"",prompt:take?.prompt,refs:take?.refs||[]}];
}
const labels={audio:"音频",image:"图片",video:"视频"};
const identity=r=>r.assetId||r.key||r.nodeId;
const label=(r,n)=>r.missing?"素材 "+n:r.label||labels[r.kind]+n;
const same=(a,b)=>identity(a)===identity(b);
export function mediaReferences({el,button,read,openImage,show,compose,stopSequence,editPrompt}){
  const path=r=>(r.key?"/api/story/reference?"+new URLSearchParams({key:r.key,project:read().project}):
    "/media/"+encodeURIComponent(r.assetId)+"?"+new URLSearchParams({project:read().project}));
  const index=c=>Math.min(c.group||0,group(c.take).length-1);
  const entry=c=>group(c.take)[index(c)];
  function items(c){
    const cards=read().referenceCards||[];
    return entry(c).refs.map((r,i)=>{
      const card=cards.find(a=>(r.key?!a.replaced&&a.id==="linked-"+r.key:r.assetId&&a.assetId===r.assetId)
        &&(!c.shot.episode||a.episode===c.shot.episode));
      const replaced=!!(card?.replaced||card&&r.originalAssetId&&r.originalAssetId!==card.assetId);
      return {...r,label:!replaced&&card?.name||label(r,i+1),sourceName:r.label,
        disabled:card?.disabled||replaced,replaced,n:i+1};
    });
  }
  function open(r){
    if(r.missing)return show("这条提交记录保留了引用编号，但找不到可核对的原文件。",true);
    stopSequence();
    document.querySelectorAll("audio,video").forEach(a=>a.pause());
    if(r.kind==="image")return openImage(path(r),r.label);
    const dialog=document.getElementById("viewer"),player=el(r.kind==="video"?"video":"audio");
    player.src=path(r);player.controls=true;player.playsInline=true;
    player.onerror=()=>show("暂时无法播放 "+r.label,true);
    dialog.querySelector("div").replaceChildren(player,el("p","",r.label));
    dialog.showModal();player.play().catch(()=>{});
  }
  function thumb(r,mini=false){
    const tag=el("span","ref-icon "+(r.kind||"missing"));
    if(["image","video"].includes(r.kind)&&!r.missing){
      const img=el("img");img.alt="";img.loading="lazy";img.draggable=false;
      const file=r.key?{reference:r.key}:{asset:r.assetId};
      img.src="/api/story/thumbnail?"+new URLSearchParams({project:read().project,...file});
      img.onerror=()=>{img.onerror=null;if(r.kind==="image")img.src=path(r);else img.remove();};
      tag.append(img);
      if(r.kind==="video")tag.append(el("span","ref-play","▶"));
    }else if(r.kind==="audio"){
      const wave=el("span","ref-wave");
      for(const h of [6,14,20,10,16,6]){const line=el("i");line.style.height=h+"px";wave.append(line);}
      tag.append(wave);
      if(!mini&&r.duration)tag.append(el("small","",Number(r.duration.toFixed(1))+"s"));
    }else tag.textContent=r.missing?"?":"▶";
    return tag;
  }
  function chip(r){
    const b=button("",()=>open(r),"ref-chip",r.label+(r.disabled?" · 已停用":""));
    b.append(thumb(r,true),el("span","ellipsis","@"+r.label));
    if(r.disabled)b.classList.add("retired");
    return b;
  }
  function rail(c){
    if(c.refTake!==c.take?.id){c.group=0;c.refTake=c.take?.id;}
    const list=items(c),meta=entry(c);
    const sig=JSON.stringify([c.take?.id,index(c),list,meta.taskId,meta.composite]);
    if(c.railKey===sig)return;
    c.railKey=sig;c.refs.replaceChildren();
    for(const r of list){
      const caption=[r.n,r.label,r.disabled?"已停用":"",r.missing?r.nodeId:""].filter(Boolean).join(" · ");
      const b=button("",()=>open(r),"ref-tile",caption);
      b.setAttribute("aria-label",caption);
      b.append(thumb(r),el("span","ref-number",String(r.n)));
      if(r.disabled)b.append(el("small","ref-old",r.replaced?(r.kind==="audio"?"旧音色":"旧图"):"已停用"));
      c.refs.append(b);
    }
    c.refs.setAttribute("aria-label",meta.taskId?"本版提交素材":"本版参考素材");
    if(!list.length)c.refs.append(el("span","empty-refs",meta.taskId?"未记录引用素材":"暂无参考素材"));
    c.shelf.classList.toggle("no-refs",!list.length);
    const multi=group(c.take).length>1;
    c.subButton.hidden=!multi;
    if(multi){
      c.subButton.replaceChildren(...group(c.take).map((r,i)=>new Option("原片 "+(i+1)+" · "+r.label,i)));
      c.subButton.value=index(c);c.subButton.title=meta.label;
    }
    c.refs.scrollLeft=0;
  }
  function tokens(target,raw,refs){
    const byName=new Map(),numbers={image:0,audio:0,video:0};
    function alias(t,r){
      if(!t)return;
      if(byName.has(t)&&!same(byName.get(t)||{},r))byName.set(t,null);
      else byName.set(t,r);
    }
    for(const r of refs){
      for(const sign of ["@","＠"]){
        for(const name of new Set([r.label,r.sourceName].filter(Boolean))){
          alias(sign+name,r);alias(sign+name.replace(/\.[^./\\]{1,5}$/,""),r);
        }
        if(r.nodeId)alias(sign+r.nodeId,r);
      }
      if(r.nodeId)alias("{{node:"+r.nodeId+"}}",r);
      if(labels[r.kind]){
        const count=++numbers[r.kind],kind=labels[r.kind];
        for(const sign of ["@","＠"])for(const word of [kind,kind[0]]){
          alias(sign+word+count,r);alias(sign+word+" "+count,r);
        }
      }
    }
    const tags=[...byName.keys()].filter(t=>byName.get(t)).sort((a,b)=>b.length-a.length);
    if(!tags.length){target.textContent=raw;return;}
    const rx=new RegExp(tags.map(s=>s.replace(/[.*+?^$()|[\]\\]/g,"\\$&")).join("|"),"g");
    let last=0;
    for(const m of raw.matchAll(rx)){
      const end=m.index+m[0].length;
      if(/\d$/.test(m[0])&&/\d/.test(raw[end]||""))continue;
      target.append(raw.slice(last,m.index),chip(byName.get(m[0])));last=end;
    }
    target.append(raw.slice(last));
  }
  function prompt(c,details){
    const meta=entry(c),refs=items(c);
    const header=el("div","ref-origin");
    const has=!!meta.prompt;
    const source=meta.taskId?"即梦提交原文":meta.composite?"后期合成":has?"工程稿 · 未核实提交":"未找到即梦提交记录";
    const origin=el("small","",source);
    if(meta.taskId){origin.title="即梦任务 "+meta.taskId;origin.classList.add("submitted");}
    header.append(origin);
    if(editPrompt&&c.shot.ad?.mode==="video"&&c.take?.status==="pending"&&!c.take.submitId&&!c.take.assetId){
      header.append(button("@ 编辑提示词",()=>editPrompt(c.shot),"ref-copy","在本组即梦提示词中引用图片"));
    }
    const text=el("div","prompt");
    if(has){
      const copy=button("复制原文",async()=>{
        try{await navigator.clipboard.writeText(meta.prompt);show("已复制原文，保留提交时的引用标记");}
        catch{const box=el("textarea");box.readOnly=true;box.value=meta.prompt;text.replaceChildren(box);box.select();}
      },"ref-copy");
      header.append(copy);tokens(text,meta.prompt,refs);
    }else if(meta.composite)text.textContent="这段由静帧和后期动效合成，没有独立的即梦视频提示词。";
    else if(meta.taskId)text.textContent="已保留任务编号，未记录提交原文。";
    else text.hidden=true;
    c.panel.replaceChildren(header,text);
    if(details){
      const info=el("details","ref-details");
      info.append(el("summary","","拍摄信息"),el("div","prompt",details));c.panel.append(info);
    }
  }
  function resources(c){
    const cards=(read().referenceCards||[]).filter(r=>!c.shot.episode||r.episode===c.shot.episode);
    const off=new Set(cards.filter(r=>r.disabled).map(r=>r.assetId));
    for(const r of cards)if(!r.disabled)off.delete(r.assetId);
    const options=[],seen=new Set();
    const add=r=>{
      const key=identity(r);
      if(r.disabled||r.missing||!key||off.has(key)||seen.has(key))return;
      seen.add(key);
      if(r.originalAssetId)seen.add(r.originalAssetId);
      options.push(r);
    };
    if(c.forTake===c.take?.id)items(c).forEach(add);
    for(const r of c.shot.resources)if(r.assetId)add({...r,label:r.label||r.id});
    for(const r of cards){
      if(!r.assetId||r.disabled)continue;
      add({...r,label:r.name});
    }
    return options;
  }
  function review(c,actions){
    const field=c.field,draft=c.draft;
    const choices=el("div","ref-choices"),pins=el("div","ref-pins");
    choices.hidden=true;field.after(choices,pins);
    const menu=button("@",()=>{if(choices.hidden)pick(true);else choices.hidden=true;},"ref-at","引用图片、视频或音色");
    actions.prepend(menu);
    function redraw(){
      const available=resources(c);
      draft.mentions=(draft.mentions||[]).filter(r=>field.value.includes(r.token));
      pins.replaceChildren();
      for(const link of draft.mentions){
        const ref=available.find(r=>identity(r)===link.key);
        if(ref)pins.append(chip(ref));
        else pins.append(el("small","error",link.token+" 已停用或变更"));
      }
    }
    let selected=-1;
    function pick(explicit=false){
      const start=field.selectionStart;
      const search=field.value.slice(Math.max(0,start-100),start).match(/[@＠]([^@＠\r\n，。！？：；]{0,96})$/u);
      if(!search&&!explicit){choices.hidden=true;return;}
      const term=(search?.[1]||"").toLowerCase();
      const options=resources(c).filter(r=>[r.label,labels[r.kind]].join(" ").toLowerCase().includes(term));
      choices.replaceChildren();choices.hidden=false;selected=-1;
      if(!options.length){
        if(!explicit&&term){choices.hidden=true;return;}
        choices.append(el("small","","暂无匹配的素材，可先在短剧创作中添加。"));
      }
      choices.scrollTop=0;
      for(const ref of options){
        const b=button("",()=>{
          const token="@"+ref.label;
          if(draft.mentions.length>=32)return show("一次最多引用 32 份素材",true);
          field.setRangeText(token+" ",search?start-search[0].length:start,field.selectionEnd,"end");
          if(!draft.mentions.some(m=>m.key===identity(ref)))draft.mentions.push({token,key:identity(ref)});
          choices.hidden=true;field.focus({preventScroll:true});field.oninput();
        },"ref-option",ref.label);
        b.append(thumb(ref,true),el("span","ellipsis",ref.label));
        if(ref.episode)b.append(el("small","",ref.episode));
        b.onmousedown=e=>e.preventDefault();choices.append(b);
      }
    }
    field.addEventListener("input",e=>{if(!e.isComposing)pick();});
    field.addEventListener("compositionend",()=>pick());
    field.addEventListener("keydown",e=>{
      if(e.isComposing||choices.hidden)return;
      const buttons=choices.querySelectorAll("button");
      if(e.key==="Escape")choices.hidden=true;
      else if((e.key==="ArrowDown"||e.key==="ArrowUp")&&buttons.length){
        const d=e.key==="ArrowUp"?-1:1;
        selected=selected<0?(d===1?0:buttons.length-1):(selected+d+buttons.length)%buttons.length;
        buttons.forEach((b,i)=>b.classList.toggle("on",i===selected));
        choices.scrollTop=buttons[selected].offsetTop-choices.offsetTop;
      }else if(e.key==="Enter"&&buttons.length&&!e.ctrlKey&&!e.metaKey)buttons[Math.max(0,selected)].click();
      else return;
      e.preventDefault();e.stopImmediatePropagation();
    },true);
    c.panel.addEventListener("focusout",e=>{
      if(!c.panel.contains(e.relatedTarget))choices.hidden=true;
    },{once:true});
    c.redrawMentions=redraw;
    c.openReferences=()=>{field.focus({preventScroll:true});pick(true);};
    redraw();
  }
  function add(c){
    if(c.mode!=="notes")compose(c);
    c.openReferences?.();
  }
  function original(row){
    const source=row.submissions?.[0]||row;
    const refs=(source.refs||[]).map((r,i)=>({...r,label:label(r,i+1),n:i+1}));
    const preview=el("div","ref-preview"),text=el("p");
    if(refs.length){
      const strip=el("div","ref-pins");
      for(const r of refs)strip.append(chip(r));
      preview.append(strip);
    }
    if(source.prompt)tokens(text,source.prompt,refs);else text.textContent="未记录提示词";
    preview.append(text);
    return preview;
  }
  return {rail,prompt,review,add,original};
}
