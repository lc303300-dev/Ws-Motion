import {receiptLabel} from "./story-receipt.js";
import {stopQueue} from "./story-image-route.js";
// Project-level review and intake. All user decisions flow through the same Studio revision.
import {compare} from "./story-compare.js";
import {saveVersion} from "./story-version.js";
const tabs={overview:"进度",dreamina:"即梦",selections:"选集",images:"生图",videos:"视频",audio:"声音",drama:"短剧",feedback:"意见",deliveries:"交付"};
const reviewTabs=["即梦","选集","意见"];
const tabLabels={进度:"镜头清单",即梦:"原片",选集:"选集",生图:"图片",视频:"视频",声音:"声音",短剧:"剧集素材",意见:"修改意见",交付:"导出成片"};
const sourceStates={recorded:"可核对来源",verified:"文件已核对",changed:"文件已变化",missing:"记录在，文件缺失",unverified:"来源待核",conflict:"分支不符"};
import {sourceUsage} from "./story-source-list.js";
import {reviewScreen} from "./story-screen.js";
export function production({referenceUI,api,read,active,refresh,go,version,openImage,show,el,button,plan,storage,token,confirmation,prepare,changeArea,updateBack}){
  const dialog=document.createElement("dialog");
  dialog.className="production";
  dialog.setAttribute("aria-label","即梦选片");
  dialog.setAttribute("closedby","closerequest");
  dialog.innerHTML=`<header class="prod-top row">
    <nav class="library-nav" id="library-nav" aria-label="素材分类"></nav>
    <button class="prod-focus" title="取消镜头组筛选，看全部原片" hidden data-icon="close"></button>
    <span class="prod-count"></span>
    <div class="row filters">
      <input type="search" aria-label="搜索" placeholder="搜索">
      <button class="new-plan" hidden data-icon="plus">新建镜头</button>
      <button class="batch-start" title="选取画布上的多个镜头，一次交给 Agent 生图" hidden data-icon="image">给镜头配图</button>
      <button class="grid-toggle" hidden data-icon="grid">总览</button>
      <button class="prod-settings" popovertarget="prod-options" aria-label="筛选及项目设置" title="筛选、项目和版本" data-icon="more" data-icon-only>•••</button>
    </div>
  </header>
  <div class="prod-options" id="prod-options" popover="auto">
    <label>项目<select aria-label="视听项目"></select></label>
    <label>版本<select aria-label="工程版本"></select></label>
    <label>进度<select aria-label="进度"><option value="">全部进度</option><option value="pending">待处理</option><option value="generating">生成中</option><option value="ready">已完成</option><option value="failed">失败</option></select></label>
    <label><span>批次</span><select aria-label="批次"></select></label>
    <div class="row"><button class="save-version" disabled data-icon="versions">另存版本</button><button class="reload" data-icon="sync">刷新</button></div>
  </div>
  <div class="production-list"></div><div class="production-status" role="status"></div>`;
  document.body.append(dialog);
  const q=s=>dialog.querySelector(s);
  const [projects,versions,state,batch]=dialog.querySelectorAll("select");
  const nav=q("nav"),body=q(".production-list"),search=q("input"),status=q(".production-status");
  let screen,requestedNote,requestedSource,statusTimer,focusId;
  const all=t=>[...t.takes,...t.resources];
  const names={pending:"待处理",generating:"生成中",ready:"已完成",failed:"失败"};
  let tab="即梦",lib,groups,rows=[],page=12,loading=0,signature="",target,requestBusy=false;
  let revision,checking=false,nextCheck=0,pendingIndex=null,deliveries=[],pinned;
  const pauseMedia=()=>body.querySelectorAll("video,audio").forEach(v=>v.pause());
  const clearMedia=()=>{
    pauseMedia();
    body.querySelectorAll("video,audio").forEach(v=>{v.removeAttribute("src");v.load();});
  };
  const options=(select,items,chosen)=>{
    select.replaceChildren(...items.map(([value,name])=>new Option(name,value)));
    if(items.some(([key])=>key===chosen))select.value=chosen;
  };
  const tag=t=>el("small","prod-tag",t);
  const text=(t,action)=>{
    clearTimeout(statusTimer);status.textContent=t;
    if(action)status.append(button(action.label,()=>{text("");action.click();}));
    if(t)statusTimer=setTimeout(()=>{status.textContent="";},action?7500:3200);
  };
  function navigation(){
    const keys=reviewTabs.includes(tab)?reviewTabs:[tab];
    const area=keys===reviewTabs?"sources":tab==="进度"?"shots":tab;
    dialog.dataset.area=area;
    changeArea(area,Object.keys(tabs).find(key=>tabs[key]===tab),requestedSource);
    dialog.setAttribute("aria-label",area==="sources"?"即梦选片":tabLabels[tab]);
    if(nav.dataset.area!==area){
      nav.dataset.area=area;
      nav.replaceChildren(...keys.map(key=>{
        const btn=button(tabLabels[key],()=>{
          if(groups&&key!==tab&&!screen?.locked()&&!requestBusy)choose(key);
        });
        btn.dataset.key=key;
        return btn;
      }));
    }
    for(const b of nav.children){
      const key=b.dataset.key;
      b.setAttribute("aria-pressed",String(key===tab));
      const count=groups?.[key]?.length||0;
      if((key==="选集"||key==="意见")&&count){
        let badge=b.querySelector("small");
        if(!badge){badge=el("small");b.append(badge);}
        badge.textContent=String(count);
      }else b.querySelector("small")?.remove();
      b.title=tabLabels[key]+(groups?" · "+count+" 项":"");
    }
  }
  const inherited=t=>t.originProject&&t.originProject!==read().project;
  const locate=(s,t,r)=>{
    pauseMedia();
    dialog.close();
    go(s.id,t?.id,r);
  };
  function media(row){
    const {assetId,key,kind}=row;
    if(!assetId&&!key)return el("div","waiting",row.error||names[row.status]||"等待素材");
    const query=new URLSearchParams({project:read().project,...(key?{key}:{asset:assetId})});
    if(key&&row.sourceRevision)query.set("sourceRevision",row.sourceRevision);
    const url=key?"/api/story/history?"+query:
      (kind==="video"?"/media-proxy/":"/media/")+encodeURIComponent(assetId)+"?"+new URLSearchParams({project:read().project});
    const node=el(kind==="image"?"img":kind,"prod-media");
    node.onerror=()=>node.replaceWith(el("div","waiting","素材暂不可用"));
    if(kind==="image"){
      node.loading="lazy";node.alt=row.label||assetId;node.onclick=()=>openImage(url,node.alt);
    }else{
      node.controls=kind==="audio";node.preload="none";node.playsInline=true;
      if(kind==="video"){
        node.poster="/api/story/thumbnail?"+query;
      }
      node.onplay=()=>dialog.querySelectorAll("video,audio").forEach(v=>{if(v!==node)v.pause();});
    }
    node.src=url;
    return node;
  }
  function populate(){
    const data=read(),jobs=[],clips=[],assets=new Set(),mapping=new Map();
    revision=version();
    data.shots.forEach((shot,i)=>{
      for(const t of all(shot)){
        if(t.assetId)assets.add(t.assetId);
        const row={...t,shot,number:i+1,take:t,title:shot.title,tag:t.provider||t.model||"工程"};
        if(t.taskId)mapping.set(t.taskId,row);
        if(t.submitId)mapping.set(t.submitId,row);
        jobs.push(row);
      }
      const take=shot.takes.find(t=>t.id===shot.selected)||shot.takes.find(t=>t.assetId&&t.assetId===shot.clip?.assetId)||
        shot.takes.find(t=>t.assetId)||shot.takes.at(-1);
      const waiting=all(shot).find(t=>t.status==="failed"||t.status==="generating"||t.status==="pending");
      clips.push({...take,shot,number:i+1,take,title:shot.title,status:waiting?.status||take?.status||"pending",
        tag:shot.selected?"已采用":shot.clip?"剪辑中":"待选"});
    });
    const audio=new Map();
    for(const track of lib.tracks){
      if(!audio.has(track.assetId))audio.set(track.assetId,[]);
      audio.get(track.assetId).push(track);
    }
    for(const tracks of audio.values())tracks.sort((a,b)=>a.start-b.start);
    const extra=lib.assets.filter(a=>!assets.has(a.assetId)).map(a=>({...a,title:a.label,tag:"素材库",status:"ready"}));
    const history=[];
    for(const source of lib.history){
      const job=mapping.get(source.taskId);
      if(job)job.receipt=source.key;
      if(job?.assetId)continue;
      if(job){
        Object.assign(job,{kind:"video",key:source.key,sourceRevision:source.sourceRevision,
          status:"ready",tag:"原片已到",prompt:source.prompt,refs:source.refs||job.refs});
      }else history.push({...source,title:source.label,tag:"历史原片",status:"ready"});
    }
    const feedback=[...data.rounds].reverse().map(r=>{
      const shot=data.shots.find(s=>s.id===r.shot);
      const take=shot&&all(shot).find(t=>t.id===r.takeId);
      return {...take,title:shot?.title||r.label||r.shot,shot,take,feedback:r,status:r.state==="received"?"ready":r.state==="failed"&&!r.deliveryUncertain?"failed":"pending",
        tag:receiptLabel(r)};
    });
    // Preserve the local generation order when an original becomes a shot.
    const order=new Map(lib.history.map((r,n)=>[r.key,n]));
    const sources=jobs.filter(j=>j.kind!=="image"&&j.kind!=="audio"&&(j.receipt||(/即梦|dreamina|seedance/i.test(j.provider+" "+j.model)&&
      !(j.shot.unit&&j.status==="pending"&&!j.submitId)))).concat(history);
    sources.sort((a,b)=>(order.get(a.receipt||a.key)??-1)-(order.get(b.receipt||b.key)??-1));
    const usage=sourceUsage(data.shots);
    for(const r of sources){
      r.usage=usage(r);
      r.origins=r.usage.clips.map(n=>String(n).padStart(2,"0")+" "+data.shots[n-1].title).join(" ");
    }
    const drama=clips.filter(x=>x.shot.scene||x.shot.episode||x.shot.characters.length);
    groups={"进度":clips,"即梦":sources,
      "选集":jobs.filter(j=>j.shot.selected===j.id||j.backup).map(j=>({...j,tag:j.shot.selected===j.id?"已采用":"★ 备选"})),
      "生图":jobs.filter(j=>j.kind==="image"||!j.kind&&j.provider==="Agent 生图").concat(extra.filter(j=>j.kind==="image")),
      "视频":jobs.concat(extra).filter(j=>j.kind==="video"||(!j.kind&&j.purpose==="picture"&&j.provider!=="Agent 生图")),
      "声音":jobs.concat(extra).filter(j=>j.kind==="audio"||j.purpose==="audio").map(j=>({...j,tracks:audio.get(j.assetId)})),
      "短剧":drama,"意见":feedback,
      "交付":deliveries.map(v=>({...v,title:v.name,batch:v.branch,tag:v.owner===data.project?"当前分支":"关联分支"}))};
  }
  function choose(key,reset=true){
    if(key!==tab){
      if(key!=="即梦")focusId=null;
      pinned=null;screen?.dispose();screen=null;body.classList.remove("has-screen");
      text("");
    }
    tab=key;page=12;
    navigation();
    search.placeholder=tab==="即梦"?"搜原片、镜号或提示词":"搜索"+tabLabels[key];
    q(".batch-start").hidden=key!=="进度";
    state.hidden=tab==="交付";
    q(".new-plan").hidden=key!=="短剧"&&key!=="进度";
    q(".new-plan").textContent=key==="短剧"?"导入执行表":"新建镜头";
    q(".batch-start").disabled=!read().shots.length;
    if(reset){state.value="";search.value="";text("");}
    const keys=new Set(groups[tab].map(row=>tab==="短剧"?row.shot.episode:row.batch).filter(Boolean));
    options(batch,[["",tab==="短剧"?"全部剧集":tab==="交付"?"全部分支":"全部批次"],...[...keys].map(v=>[v,v])],reset?"":batch.value);
    batch.hidden=!keys.size;
    batch.previousElementSibling.textContent=key==="短剧"?"剧集":key==="交付"?"分支":"批次";
    filter();
  }
  function filter(){
    const focused=focusId&&read().shots.find(s=>s.id===focusId);
    const focus=q(".prod-focus");
    focus.hidden=!focusId;
    dialog.classList.toggle("scoped",!!focusId);
    if(focusId)focus.textContent=(focused?[focused.episode,focused.unit||focused.title].filter(Boolean).join(" · "):"镜头已变化")+" ×";
    focus.onclick=()=>{
      if(requestBusy||screen?.locked())return;
      focusId=null;filter();
    };
    const keyword=search.value.trim().toLowerCase();
    rows=groups[tab].filter(r=>(!focusId||focused&&(!r.shot||r.shot.id===focusId))&&(!state.value||state.value===r.status||
      (tab==="进度"&&all(r.shot).some(t=>t.status===state.value)))&&
      (!batch.value||batch.value===(tab==="短剧"?r.shot.episode:r.batch))&&
      (!keyword||[r.origins,r.number&&String(r.number).padStart(2,"0"),r.title,r.label,r.taskId,r.submitId,r.prompt,r.provider,r.batch,r.shot?.summary,r.shot?.scene,r.shot?.episode,
        r.shot?.characters?.join(" "),r.feedback?.text,r.feedback?.protect,r.feedback?.reply,
        r.shot?.id,r.id,r.assetId,r.tracks?.map(t=>[t.comment,t.id,t.group].join(" ")).join(" ")].join(" ").toLowerCase().includes(keyword)));
    q(".prod-settings").classList.toggle("on",!!(state.value||batch.value));
    if(tab==="即梦"&&groups[tab].length){
      if(!screen){
        clearMedia();body.classList.add("has-screen");
        screen=reviewScreen({referenceUI,dialog,host:body,api,read,active,refresh,version,go,storage,token,el,button,notify:text,plan,confirmation,focus:()=>focusId,updateBack});
      }
      screen.set(rows,requestedNote,requestedSource);requestedNote=requestedSource=null;
      return;
    }
    screen?.dispose();screen=null;body.classList.remove("has-screen");updateBack();
    q(".prod-count").textContent=rows.length+" "+(tab==="生图"?"张":tab==="进度"||tab==="短剧"?"镜":"条");
    clearMedia();body.replaceChildren();body.scrollTop=0;page=12;
    if(tab==="选集"&&rows.length){
      const hand=el("div","batch-report row");
      const kept=rows.filter(r=>r.shot.selected===r.id).length;
      const list=rows.map(r=>({shot:r.shot.id,title:r.shot.title,take:r.id,label:r.label,
        choice:r.shot.selected===r.id?"采用":"备选",assetId:r.assetId,taskId:r.taskId||undefined,
        trim:r.trim||undefined}));
      const data=read();
      hand.append(el("span","","当前结果 · 采用 "+kept+" · 备选 "+(rows.length-kept)),button("复制清单",async()=>{
        if(signature!==read().cursor)return text("工程已变化，请先刷新选集。");
        const message="【画布选集 · 仅供核对】\n"+JSON.stringify({project:data.project,
          version:data.versionName,...revision,items:list},null,2);
        try{
          await navigator.clipboard.writeText(message);
          text("已复制当前筛选的 "+list.length+" 项，含镜头、候选、采用或备选标记及取用范围。");
        }catch{
          const manual=el("textarea");manual.readOnly=true;manual.value=message;hand.replaceChildren(manual);manual.select();
          text("请按 Ctrl+C 复制清单。");
        }
      },"on","按剧情顺序复制全部符合筛选条件的条目，包含尚未展开的结果"));
      body.append(hand);
    }
    if(tab==="生图"||tab==="进度"){
      const visible=new Set(rows.map(r=>r.shot?.id));
      const images=tab==="生图"?rows:groups["生图"].filter(r=>visible.has(r.shot?.id));
      const pending=images.filter(r=>r.provider==="Agent 生图"&&r.status==="pending"&&!inherited(r)&&
        !read().batches.some(b=>b.taskIds.includes(r.taskId)&&(b.state!=="failed"||b.deliveryUncertain)));
      if(pending.length){
        const hand=el("div","batch-report row");
        hand.append(el("span","",pending.length+" 张未投递"),button("复制给 Agent",async()=>{
          const message="【画布生图】请按 knowledge/guides/story-canvas.md 批次流程，核对工程中的画面要求，仅用 Agent 内置生图完成以下待处理任务，按 taskId 用 storyFiles 回填，不切换付费服务。\n"+
            JSON.stringify({project:read().project,tasks:pending.map(r=>({shot:r.shot.id,taskId:r.taskId}))});
          try{await navigator.clipboard.writeText(message);text("已复制，粘贴进同一个对话即可。");}
          catch{
            const manual=el("textarea");manual.readOnly=true;manual.value=message;hand.replaceChildren(manual);manual.select();
            text("无法访问剪贴板，按 Ctrl+C 复制。");
          }
        },"on"));
        body.append(hand);
      }
      for(const r of read().batches.filter(b=>!batch.value||b.batch===batch.value).slice(-3).reverse()){
        const report=el("p","batch-report row",r.batch+" · "+r.taskIds.length+" 张 · "+
          (r.reply||receiptLabel(r)));
        if(r.drawRoute==="codex"){
          const issues=Object.values(r.imageIssues||{});
          if(issues.length)report.append(el("small","error",issues.length+" 张未完成"));
          if(r.state==="queued"){
            const missing=r.waiting==null;
            report.append(el("small","",missing?"队列已中断":r.running.length+" 张生成中 · "+r.waiting+" 张排队"));
            if(r.waiting!==0){
              const stop=button(missing?"结束中断的批次":"停止排队",()=>stopQueue(api,r,stop,text),"",
                missing?"保留已返回的图片，不会重新提交":"停止这批排队，已启动的会继续生成");
              report.append(stop);
            }
          }
        }
        body.append(report);
      }
    }
    if(tab==="短剧"){
      const index=el("div","cast-index");
      const scenes=new Set(),cast=new Set();
      for(const x of groups[tab]){
        if(batch.value&&batch.value!==x.shot.episode)continue;
        if(x.shot.scene)scenes.add(x.shot.scene);
        x.shot.characters.forEach(v=>cast.add(v));
      }
      for(const s of [...cast,...scenes])index.append(button(s,()=>{search.value=s;filter();}));
      body.append(index);
    }
    if(tab==="交付"){
      const data=read();
      const stats=el("div","delivery-facts");
      stats.append(el("strong","","正在编辑 · "+versions.selectedOptions[0]?.textContent),
        el("small","",data.title+"　"+data.duration.toFixed(2)+" 秒"));
      body.append(stats);
    }
    const reference=el("div","prod-reference row");
    body.append(reference);
    updateReference();
    const grid=el("div","prod-grid");
    grid.dataset.tab=tab;
    body.append(grid);
    if(!rows.length){
      const empty=tab==="选集"?"在候选旁点 ☆ 留作备选，或点「采用」。所有入选版本都在这里。":
        tab==="交付"?"未找到匹配的视频交付。这里只查本项目各分支的默认交付目录。":
        tab==="短剧"?"从执行表导入，按剧集、场景和角色查看分镜。也可以直接让 Agent 帮你整理。":
        tab==="进度"&&!read().shots.length?"点「新建镜头」写几行故事，或从短剧执行表开始。":
        tab==="即梦"?"暂时没有即梦结果。新原片到达后会出现在这里。":
        tab==="生图"?"在短剧创作中打开对应的卡片，可按脚本批量生图。":"没有符合条件的内容";
      body.append(el("p","prod-empty",empty));
    }
    const more=button("查看更多",()=>{const n=page;page+=12;add(n);},"prod-more");
    body.append(more);
    function add(offset){
      for(const row of rows.slice(offset,page))grid.append(tab==="交付"?delivery(row):card(row));
      more.hidden=rows.length<=page;
    }
    add(0);
  }
  function updateReference(){
    const bar=body.querySelector(".prod-reference");
    bar.hidden=!pinned;
    bar.replaceChildren();
    if(pinned)bar.append(el("span","","A　"+pinned.label),button("取消对照",()=>{pinned=null;updateReference();}));
    for(const b of body.querySelectorAll(".compare-pin")){
      const same=pinned&&pinned.url===b.dataset.url;
      b.title=b.textContent=same?"已选 A":pinned?"与 A 对比":"选作对照";
      b.setAttribute("aria-pressed",String(!!same));
    }
  }
  function compareButton(controls,source){
    const b=button("",()=>{
      if(!pinned||pinned.url===source.url){
        pinned=pinned?null:source;updateReference();return;
      }
      pauseMedia();
      compare(read().project,pinned,source);
    },"compare-pin");
    b.dataset.url=source.url;
    b.title=b.textContent=pinned?.url===source.url?"已选 A":pinned?"与 A 对比":"选作对照";
    b.setAttribute("aria-pressed",String(pinned?.url===source.url));
    controls.append(b);
  }
  function delivery(r){
    const article=el("article","prod-card prod-body"),head=el("div","row");
    const status=el("small","",sourceStates[r.state]);
    head.append(tag(r.tag),status);
    article.append(head,el("strong","",r.name),el("small","",r.branch+(r.mtime?" · "+new Date(r.mtime*1000).toLocaleString("zh-CN"):"")));
    if(r.fingerprint)article.append(el("p","",["记录的修订 "+r.revision,Number(r.duration.toFixed(4))+" 秒",
      r.timeline&&"时间线 "+Number(r.timeline.start).toFixed(3)+"–"+Number(r.timeline.end).toFixed(3)+" 秒",
      r.width&&r.height&&r.width+"×"+r.height,r.fps&&r.fps+" fps",r.frames&&r.frames+" 帧",
      "BGM "+r.music+" 轨","SFX "+r.effects+" 轨"].filter(Boolean).join(" · ")));
    const buttons=el("div","row"),info=el("p","");
    if(r.preview){
      const video={label:r.branch+" · "+r.name,kind:"video",movie:true,
        url:"/api/story/movie?"+new URLSearchParams({project:read().project,token:r.preview})};
      if(r.state==="recorded")video.locate=async seconds=>{
        const latest=await api("story/deliveries",null,{key:r.key},r.owner);
        const item=latest.items.find(x=>x.owner===r.owner&&x.preview===r.preview);
        if(item?.state!=="verified")throw Error("文件已变化，请刷新交付列表再核对。");
        if(!latest.fingerprint||latest.fingerprint!==item.fingerprint){
          throw Error("这个分支已改过，无法确认现在的剪点。请保留原文件和时间。");
        }
        const t=(item.timeline?.start??0)+Math.min(seconds,Math.max(0,item.duration-1/(item.fps||25)));
        const query=new URLSearchParams({project:r.owner,mode:"cut",t:t.toFixed(6)});
        const clips=item.clips.filter(c=>c.type==="video"&&c.start<=t&&t<c.end);
        if(clips.length===1)query.set("desk",JSON.stringify({selected:["layer:"+clips[0].id]}));
        return "/?"+query;
      };
      buttons.append(button("预览",()=>{pauseMedia();compare(read().project,video);},"on"));
      if(deliveries.length>1)compareButton(buttons,video);
    }
    if(r.state==="recorded"){
      const check=button("核对来源",async()=>{
        check.disabled=true;article.classList.add("checking-source");status.textContent="正在核对文件…";
        try{
          const latest=await api("story/deliveries",null,{key:r.key});
          const item=latest.items[0];
          status.textContent=sourceStates[item?.state]||"记录已变化";
          if(item?.state!=="verified"){info.textContent="无法确认，只保留历史信息。";return;}
          const match=item.owner===read().project&&item.fingerprint===latest.fingerprint;
          const lines=[match?"与正在编辑的工程内容一致。":item.owner===read().project?"当前分支后来有修改。":"来自其他分支，打开后请核对修订。",
            item.passed?"记录的技术质检通过。":"记录的技术质检未通过或未知。",
            ...item.tracks.map(t=>t.group+" · "+t.id+"　"+t.start.toFixed(2)+"–"+t.end.toFixed(2)+" 秒"),
            ...item.clips.filter(c=>c.assetId).map(c=>c.id+" · "+c.assetId+"　"+c.start.toFixed(2)+"–"+c.end.toFixed(2)+" 秒")];
          info.textContent=lines.join("\n");
        }catch(e){info.textContent=e.message;status.textContent="暂时无法核对";}
        finally{check.disabled=false;}
      },"on");
      buttons.append(check);
    }
    if(r.owner!==read().project)buttons.append(button("打开所在分支",()=>selectVersion(r.owner)));
    article.append(buttons,info);return article;
  }
  function card(r){
    const article=el("article","prod-card");
    const s=r.shot,t=r.take;
    const head=el("div","row");
    if(r.feedback||["已采用","★ 备选","原片已到"].includes(r.tag))head.append(tag(r.tag));
    if(!r.feedback&&r.assetId&&r.status!=="ready"&&names[r.status]){
      const status=r.status==="generating"?"生成中 "+(r.progress??0)+"%":names[r.status];
      head.append(el("small","",r.tag==="已采用"?"另有任务"+status:status));
    }
    const detail=el("div","prod-body");
    const caption=[r.number&&String(r.number).padStart(2,"0"),r.title].filter(Boolean).join("　");
    const name=el("strong","",caption);name.title=caption;
    detail.append(name);
    if(head.children.length)detail.append(head);
    const description=[s?.episode,s?.scene,s?.characters.join("、"),r.batch&&r.batch!==r.label&&r.batch,r.label!==r.title&&r.label,r.ratio,
      r.duration&&r.duration.toFixed(2)+" 秒"].filter(Boolean).join(" · ");
    if(!r.feedback){
      const caption=[s?.episode,s?.scene,s?.characters.join("、"),r.batch||r.label!==r.title&&r.label].filter(Boolean).join(" · ");
      if(caption)detail.append(el("small","prod-caption",caption));
      if(description&&description!==caption)detail.append(el("small","prod-meta",description));
    }
    if(r.tracks?.length){
      const list=el("div","track-list");
      for(const track of r.tracks){
        const start=track.start||0;
        const span=start.toFixed(2)+(track.dur?"–"+(start+track.dur).toFixed(2):"")+" 秒";
        const b=button("",()=>{
          pauseMedia();
          const desk=JSON.stringify({selected:["audio:"+track.id]});
          location.assign("/?"+new URLSearchParams({mode:"cut",project:read().project,t:start,desk}));
        },"","在剪辑中选中 "+track.id);
        b.append(el("span","",[track.enabled===false?"已停用":"",track.group,track.comment||track.id].filter(Boolean).join(" · ")),
          el("small","",span+"　定位剪辑 ↗"));
        list.append(b);
      }
      detail.append(list);
    }
    if(r.feedback){
      const f=r.feedback;
      detail.append(el("p","",[f.segment?.title,f.seconds.toFixed(2)+" 秒",f.text].filter(Boolean).join(" · ")));
      if(f.protect)detail.append(el("p","keep","保留 · "+f.protect));
      if(f.edit){
        const around=el("details");
        const cues=["修订 "+f.revision+" · "+f.fingerprint.slice(0,10),
          f.edit.before&&"前镜　"+f.edit.before.title,f.edit.after&&"后镜　"+f.edit.after.title,
          f.edit.sequenceTime!=null?"剪辑　"+f.edit.sequenceTime.toFixed(2)+" 秒":"未确定对应的剪辑时间",
          ...f.edit.tracks.map(v=>(v.atNote?"● ":"")+v.group+" · "+(v.comment||v.id))].filter(Boolean);
        around.append(el("summary","","当时的画面和声音"),el("p","",cues.join("\n")));detail.append(around);
      }
      if(f.reply)detail.append(el("p","answer",f.reply));
    }else if(tab==="进度"||tab==="短剧"){
      if(s.summary)detail.append(el("p","prod-synopsis",s.summary));
      const stats=el("small","",s.takes.length+" 版 · "+s.resources.length+" 份素材 · "+read().rounds.filter(f=>f.shot===s.id).length+" 条意见");
      stats.className="prod-meta";detail.append(stats);
      if(t?.segments?.length){
        const strip=el("div","cast-index");
        for(const [i,part] of t.segments.entries()){
          const b=button("镜 "+(i+1),()=>locate(s,t,{takeId:t.id,segment:part,seconds:part.start,writing:true}));
          b.title=part.title;strip.append(b);
        }
        detail.append(strip);
      }
    }
    if(r.prompt||r.taskId){
      const d=el("details");d.append(el("summary","","提示词与任务"),el("p","",[r.taskId,r.submitId,r.prompt].filter(Boolean).join("\n")));
      detail.append(d);
    }
    if(s?.direction){
      const plan=s.direction,more=el("details");
      more.append(el("summary","","拍摄依据与验收"),el("p","",[
        plan.goal,plan.borrow&&"借用 · "+plan.borrow,plan.exclude&&"不带入 · "+plan.exclude,
        plan.protect&&"保留 · "+plan.protect,plan.evidence,s.route.reason,s.route.review,
        "核对 · "+plan.check].filter(Boolean).join("\n")));
      detail.append(more);
    }
    if(r.error)detail.append(el("small","error",r.error));
    const controls=el("div","row");
    if(inherited(t||{})&&!t.assetId){
      const source=[...versions.options].find(v=>v.value===t.originProject);
      detail.append(el("small","keep","任务来自"+(source?"「"+source.textContent+"」":"其他版本")+"，请在发起版本核对进度。"));
      if(source)controls.append(button("打开原版本",()=>selectVersion(t.originProject)));
    }
    if(r.feedback?.sourceKey){
      controls.append(button("回看原片",()=>{
        if(!groups["即梦"].some(v=>v.key===r.feedback.sourceKey||!v.key&&
           (v.taskId===r.feedback.taskId||v.submitId===r.feedback.taskId)))return text("找不到当时的原片，意见已保留。");
        requestedNote=r.feedback;choose("即梦");
      },"on"));
    }else if(r.key&&s){
      controls.append(button("收取到本镜",()=>attach(r,article),"on"));
    }else if(s){
      controls.append(button(r.feedback?"回看意见":"看这镜",()=>locate(s,t,r.feedback),"on"));
      if(!r.feedback&&t?.assetId){
        if(t.purpose==="picture"&&t.kind==="video"){
          controls.append(button("分镜",()=>locate(s,t,{parts:true,seconds:mediaNode.currentTime||0})));
        }
        controls.append(button("意见",()=>locate(s,t,{takeId:t.id,seconds:mediaNode.currentTime||0,writing:true})));
        if(t.purpose==="picture"&&s.selected!==t.id){
          controls.append(button("采用",()=>pick(s,t)),button(t.backup?"★ 备选":"☆ 备选",()=>pick(s,t,true)));
        }
      }
    }else if(!r.feedback){
      controls.append(button("关联镜头",()=>attach(r,article),"on"));
    }
    const mediaNode=media(r);
    if(["即梦","视频","生图","选集"].includes(tab)&&groups[tab].length>1&&
      (r.kind==="image"||r.kind==="video")&&mediaNode.src){
      compareButton(controls,{kind:r.kind,url:mediaNode.src,label:[caption,r.label].filter(Boolean).join(" · ")});
    }
    if(!r.feedback&&mediaNode.tagName==="VIDEO"){
      const tile=el("div","prod-still");
      const start=button("▶",async()=>{
        try{await mediaNode.play();}catch{text("这条视频暂时无法播放");}
      },"","播放 "+caption);
      mediaNode.addEventListener("play",()=>{start.hidden=true;mediaNode.controls=true;});
      mediaNode.addEventListener("ended",()=>{start.hidden=false;mediaNode.controls=false;});
      mediaNode.addEventListener("error",()=>start.remove());
      tile.append(mediaNode,start);article.append(tile);
    }else if(!r.feedback)article.append(mediaNode);
    // Keep a single line of actions and one disclosure for shot-specific information.
    const more=el("details","prod-details");
    const extra=el("div","row");
    for(const b of [...controls.children]){
      if(["分镜","☆ 备选","★ 备选"].includes(b.textContent)||b.classList.contains("compare-pin"))extra.append(b);
    }
    more.append(el("summary","","更多"));
    if(extra.children.length)more.append(extra);
    more.append(...detail.querySelectorAll(":scope>details,:scope>.cast-index,:scope>.prod-meta"));
    if(controls.children.length)detail.append(controls);
    if(more.children.length>1)detail.append(more);
    article.append(detail);
    return article;
  }
  async function pick(s,t,backup=false){
    if(requestBusy)return;
    requestBusy=true;
    const payload={...revision,shot:s.id,takeId:t.id,op:backup?"storyBackup":"storyPick"};
    if(backup)payload.backup=!t.backup;
    try{
      await api("story",{...payload,dryRun:true});
      await api("story",{...payload,dryRun:false});
      await refresh(true);
      if(signature!==read().cursor)redraw();
      text(backup?(t.backup?"已取消备选。":"已加入选集，保留原来的采用决定。"):"已采用「"+s.title+"」的 "+(t.label||t.id)+"，未替换剪辑。");
    }catch(e){text(e.message);}finally{requestBusy=false;}
  }
  function attach(r,article){
    if(!read().shots.length)return text("请先让 Agent 建立镜头。");
    const area=el("div","prod-attach");
    const shot=el("select"),purpose=el("select");
    options(shot,read().shots.map((s,i)=>[s.id,(i+1)+" · "+s.title]),r.shot?.id||target||active());
    options(purpose,r.kind==="audio"?[["audio","声音"]]:[["picture","画面候选"],["reference","参考资料"]],r.purpose||(r.kind==="image"?"reference":"picture"));
    if(r.shot)shot.disabled=purpose.disabled=true;
    shot.setAttribute("aria-label","关联到镜头");purpose.setAttribute("aria-label","素材用途");
    async function confirm(parts){
      if(requestBusy)return;
      const seconds=article.querySelector("video")?.currentTime||0;
      pauseMedia();
      requestBusy=true;
      for(const node of area.children)node.disabled=true;
      const payload={...revision,shot:shot.value,purpose:purpose.value,key:r.key,assetId:r.assetId,
        sourceRevision:r.sourceRevision};
      try{
        const trial=await api("story/attach",{...payload,dryRun:true});
        await api("story/attach",{...payload,dryRun:false});
        target=payload.shot;await refresh(true);
        if(!dialog.open)return;
        dialog.close();show("已加入镜头，未改动剪辑");
        go(target,trial.takeId,parts?{parts:true,seconds}:null);
      }catch(e){text(e.message);}finally{
        requestBusy=false;
        for(const node of area.children)node.disabled=false;
        if(r.shot)shot.disabled=purpose.disabled=true;
      }
    }
    area.append(shot,purpose,button("确认关联",()=>confirm(false),"primary"));
    if(r.kind==="video"){
      const parts=button("关联并分镜",()=>confirm(true));
      purpose.onchange=()=>{parts.hidden=purpose.value!=="picture";};
      purpose.onchange();area.append(parts);
    }
    area.append(button("取消",()=>area.remove()));
    article.querySelector(".prod-attach")?.remove();article.append(area);
  }
  function selectVersion(id,shot){
    const production=Object.keys(tabs).find(k=>tabs[k]===tab);
    const query=new URLSearchParams({mode:"story",project:id,production});
    if(shot)query.set("shot",shot);
    location.assign("/?"+query);
  }
  function redraw(automatic=false){
    if(!dialog.open||!lib)return;
    if(!screen&&automatic&&(body.querySelector(".prod-attach,details[open],.checking-source")||
       [...body.querySelectorAll("video,audio")].some(v=>!v.paused||v.currentTime>0))){
      text("新结果已到。点「刷新」查看，当前画面会保留到刷新时。");
      return;
    }
    if(pendingIndex){lib=pendingIndex;pendingIndex=null;}
    signature=read().cursor;
    const y=body.scrollTop,limit=page;
    populate();choose(tab,false);
    while(page<limit&&page<rows.length)body.querySelector(".prod-more").click();
    body.scrollTop=y;
  }
  async function load(){
    const seq=++loading;
    text("正在读取…");
    try{
      const [index,projectList,outputs]=await Promise.all([api("story/library"),api("projects"),api("story/deliveries")]);
      if(seq!==loading||!dialog.open)return;
      deliveries=outputs.items;
      text("");
      const data=read();
      const current=projectList.projects.find(p=>p.versions.some(v=>v.id===data.project));
      options(projects,projectList.projects.map(p=>[p.id,p.title]),current?.id);
      options(versions,(current?.versions||[]).map(v=>[v.id,v.name]),data.project);
      q(".save-version").disabled=!current||data.project===".";
      projects.onchange=()=>{
        const p=projectList.projects.find(row=>row.id===projects.value);
        selectVersion(p.versions.some(v=>v.id===p.id)?p.id:p.versions[0].id);
      };
      versions.onchange=()=>selectVersion(versions.value,active());
      nextCheck=Date.now()+6500;pendingIndex=null;
      if(lib){lib=index;redraw();}
      else{lib=index;signature=data.cursor;populate();choose(tab);}
    }catch(e){text(e.message);}
  }
  async function pulse(){
    if(!dialog.open||!lib||checking||Date.now()<nextCheck||requestBusy)return;
    const seq=loading;
    checking=true;nextCheck=Date.now()+6500;
    try{
      const index=await api("story/library",null,{since:pendingIndex?.cursor||lib.cursor});
      if(seq!==loading||!dialog.open||index.unchanged)return;
      pendingIndex=index;
      redraw(true);
    }catch{if(dialog.open)text("素材更新暂时中断，稍后自动重试。");}
    finally{checking=false;}
  }
  function backTarget(){
    return screen?.backTarget()||{label:"分镜画布",go:()=>dialog.close()};
  }
  dialog.oncancel=e=>{if(screen?.locked()||requestBusy)e.preventDefault();};
  q(".save-version").onclick=()=>{
    if(requestBusy)return;
    q(".prod-options").hidePopover();
    pauseMedia();
    saveVersion({api,source:read(),open:id=>selectVersion(id,active())});
  };
  q(".reload").onclick=()=>{q(".prod-options").hidePopover();refresh(true).then(load);};
  q(".new-plan").onclick=()=>{
    pauseMedia();
    const drama=tab==="短剧";
    plan(drama,first=>{
      target=first;
      choose(drama?"短剧":"进度");
      const i=rows.findIndex(r=>r.shot.id===first);
      while(i>=page&&page<rows.length)body.querySelector(".prod-more").click();
      if(i>=0)body.querySelectorAll(".prod-card")[i]?.scrollIntoView({block:"nearest"});
      text("已添加到画布，未改动剪辑。");
    });
  };
  search.oninput=state.onchange=batch.onchange=()=>{
    if(screen?.locked()||requestBusy)return;
    if(groups)filter();
    if(state.value||batch.value)text("筛选中 · "+[state.value&&names[state.value],batch.value].filter(Boolean).join(" · "));
  };
  dialog.onclose=()=>{
    if(dialog.open)return;
    ++loading;screen?.dispose();screen=null;body.classList.remove("has-screen");clearMedia();
    q(".prod-options").hidePopover();
    body.replaceChildren();groups=lib=pendingIndex=pinned=requestedNote=null;
    changeArea(null);
    q(".save-version").disabled=true;
    text("");
  };
  function open(key="即梦",note=null,source=null,shot=null){
    if(!read()||requestBusy||screen?.locked())return;
    const next=Object.hasOwn(tabs,key)?tabs[key]:Object.values(tabs).includes(key)?key:"即梦";
    requestedNote=note;requestedSource=source;
    if(dialog.open){
      if(!groups){
        tab=next;focusId=shot;navigation();return;
      }
      if(next===tab&&!shot&&!note&&!source&&!focusId)return;
      q(".prod-options").hidePopover();
      focusId=shot;choose(next);
      return;
    }
    prepare();tab=next;
    target=active();focusId=shot;
    q(".prod-focus").hidden=true;dialog.classList.toggle("scoped",!!focusId);
    search.value="";state.value="";
    q(".batch-start").hidden=q(".new-plan").hidden=true;
    q(".prod-count").textContent="";
    dialog.show();navigation();dialog.focus({preventScroll:true});load();
  }
  return {
    open,backTarget,notify:text,locked:()=>requestBusy||!!screen?.locked(),
    update(){
      if(!dialog.open||!lib||signature===read().cursor)return;
      if(lib.fingerprint!==read().fingerprint)nextCheck=0;
      redraw(true);
    },
    pulse,pauseMedia,
    dialog
  };
}
