import {icon} from "./actions.js";
import {pendingReceipt as busy} from "./story-receipt.js";
import {adMedia,confirmAdGeneration,groupRows,seconds} from "./story-ad-media.js";
import {inspectCard,editGroup} from "./story-ad-card.js";
import {adBoardButton} from "./story-ad-script.js";

// One visible card represents a creative sequence. Its individual cuts need no separate artwork.
const byCode=(rows,key)=>rows.find(g=>g.some(r=>r.code===key));
export function adWall(ctx){
  const {model,name,read,sheet,el,button,rowButtons,openShot,modal,pop,message,submit,request}=ctx;
  const media=adMedia(ctx),ad=model.ad,groups=groupRows(ad.rows),fps=ad.fps;
  const current=read().shots.find(s=>s.episode===name&&s.id===openShot)?.unit||openShot;
  let focus=byCode(groups,current),tab=ctx.cardTab,timer=0,clearView=()=>{},gridTop=0,playTop=0;
  const mark=(title,handler,symbol,cls="",tip=title)=>icon(button(title,handler,cls,tip),symbol);
  const mini=(symbol,title,handler)=>icon(button("",handler,"ad-mini",title),symbol,true);
  const duration=g=>seconds(g.reduce((n,r)=>n+r.frames,0),fps);
  const plan=g=>model.plan?.groups.find(v=>v.unit===g[0].code);
  const linked=g=>media.cards(plan(g)?.cards||[...new Set(g.flatMap(r=>r.refs))]);
  const keyImage=g=>linked(g).find(c=>c.kind==="shot"&&!c.disabled);
  const picture=g=>{
    if(g[0].mode==="black")return {};
    const card=keyImage(g)||linked(g).find(c=>c.assetId&&!c.disabled&&!c.medium);
    return {card,image:card?.assetId||card?.candidates?.at(-1)?.assetId,chosen:!!card?.assetId};
  };
  const tasks=()=>read().scriptRequests.filter(r=>r.episode===name);
  const requests=()=>tasks().filter(busy);
  const art=()=>model.materials.filter(c=>c.kind==="shot"&&!c.disabled);
  const prepared=()=>new Set(groups.filter(g=>g[0].mode==="video").map(g=>keyImage(g)?.id).filter(Boolean));
  const picked=new Set();
  const header=el("div","ad-top"),content=el("div","ad-content");
  const ratio=model.shotRatio||read().cardRatio||(read().portrait?"9:16":"16:9");
  sheet.style.setProperty("--ad-aspect",ratio.replace(":","/"));sheet.dataset.orientation=Number(ratio.split(":")[0])<Number(ratio.split(":")[1])?"portrait":"landscape";
  sheet.append(header,content);
  const tools={...ctx,media,mark,mini,groups,duration,linked,keyImage,plan,picture,select,play,deliver,generate,requests,tasks};
  let dirty=()=>[],refresh=()=>{};
  const pending=()=>dirty();
  function drop(target){
    const files=e=>Array.from(e.dataTransfer?.types||[]).includes("Files");
    target.ondragover=e=>{if(files(e)){e.preventDefault();e.stopPropagation();target.classList.add("ad-hover");}};
    target.ondragleave=e=>{if(!target.contains(e.relatedTarget))target.classList.remove("ad-hover");};
    target.ondrop=e=>{
      target.classList.remove("ad-hover");if(!files(e))return;
      e.preventDefault();e.stopPropagation();upload(Array.from(e.dataTransfer.files));
    };
  }
  async function upload(files){
    if(!files.length)return;
    if(ctx.saved("lines","execution"))return message("文字稿还有未保存的修改，请先核对。",true);
    files.sort((a,b)=>a.name.localeCompare(b.name,"zh-CN",{numeric:true}));
    await ctx.importFiles("shot",files,{purpose:"wall"});
  }
  function pickImages(){
    const picker=el("input");picker.type="file";picker.multiple=true;picker.accept=".png,.jpg,.jpeg,.webp,.gif,.bmp";
    picker.onchange=()=>upload(Array.from(picker.files));picker.click();
  }
  function select(g,section="review"){
    const previous=focus;
    if(!previous)gridTop=sheet.parentElement.scrollTop;
    stop();focus=g;tab=section;
    ctx.onSelect(g?.[0].code||"",section);draw();
    if(!g&&previous){
      sheet.parentElement.scrollTop=gridTop;
      const tile=content.querySelectorAll(".ad-tile")[groups.indexOf(previous)];
      tile?.scrollIntoView({block:"nearest"});tile?.focus({preventScroll:true});
    }else sheet.parentElement.scrollTop=0;
  }
  function generate(g){
    const card=g&&keyImage(g);
    if(card)return ctx.draw([card.id]);
    if(!g){
      if(picked.size)return ctx.draw([...prepared()].filter(id=>picked.has(id)));
      return ctx.workshop("shot");
    }
    const code=g[0].code;
    const area=modal("制作镜头卡");
    area.append(el("p","","把这组用图作为制卡参考，整组共用一张镜头卡。选定图片后可以再加其他即梦参考。"),
      rowButtons(button("取消",()=>pop.close()),mark("制作镜头卡",()=>submit([{op:"storyAd",createShots:[code]}],
        ()=>ctx.editCover(code)),"cards","primary")));
  }
  function deliver(g){
    let edits;
    try{edits=pending();}catch(e){return message(e.message,true);}
    if(edits.length)return submit(edits,()=>sheet.querySelector(".ad-deliver")?.click());
    const video=(model.plan?.groups||[]).filter(v=>v.mode==="video");
    if(!video.length)return message("当前只有后期画面，没有需要生成的视频。");
    confirmAdGeneration({...ctx,planPrompts:()=>{
      const requested=g?"只处理第 "+g[0].code+" 组。":"补齐未写或需要核对的组，其余保留。";
      request("prompts",requested+"核对各组要交给即梦的图片，按主镜号写提示词。让镜头卡引导美感、人物和空间，按内容设计景别转换与动作，不机械复刻。后期字幕和标识留给剪辑。只写提示词，不生成。");
    }},g?.[0].code);
  }
  function status(g){
    const {card,image,chosen}=picture(g),r=g[0],value=plan(g);
    if(r.mode==="black")return "黑场";
    if(r.mode==="edit")return "剪辑";
    if(card&&requests().some(r=>r.draw?.includes(card.id)))return "生成中";
    if(image&&!chosen)return "待选";
    if(value?.missing.length)return card?.kind==="shot"&&!chosen?"待做图":"待补图";
    if(value?.stale)return "待核对";
    if(card&&(model.earlierImages?.[card.id]||[]).includes(card.assetId))return "旧版";
    return "";
  }
  function tile(g,onPick){
    const r=g[0],{card,image}=picture(g),b=button("",()=>select(g),"ad-tile",r.title);
    const title=r.title.replace(new RegExp("^(?:镜头?|[sS])?"+r.code+"[.、_\\s-]+","i"),"")||r.title;
    b.dataset.code=r.code;b.setAttribute("aria-label","镜 "+r.code+" · "+r.title);
    const frame=el("span","ad-poster");
    if(image)frame.append(media.photo(image,card.name));
    else if(r.mode==="black")frame.classList.add("black");
    else{
      const fallback=el("span","ad-description",r.action||card?.description||r.title);
      frame.append(fallback);
    }
    const state=el("span","ad-tag",status(g));
    const bar=el("span","ad-bar");
    bar.append(el("span","ad-number",r.code),el("strong","ellipsis",title),el("small","",duration(g)+"s"));
    frame.append(state);b.append(frame,bar);
    const wrapper=el("article","ad-unit"),cover=r.mode==="video"&&keyImage(g);
    wrapper.append(b);
    if(cover){
      const box=el("input","ad-pick-image");box.type="checkbox";box.value=cover.id;box.checked=picked.has(cover.id);
      box.setAttribute("aria-label","选择镜 "+r.code+" 生图");box.title="勾选后批量生成镜头卡";
      box.onchange=()=>{if(box.checked)picked.add(cover.id);else picked.delete(cover.id);onPick();};
      wrapper.append(box);
    }
    return wrapper;
  }
  function add(){
    const area=modal("添加镜头卡");
    const text=el("textarea");text.placeholder="描述这组画面，也可以直接导入已有的镜头图。";text.setAttribute("aria-label","画面要求");text.rows=4;text.maxLength=4000;
    const ok=mark("添加",()=>{
      if(!text.value.trim())return;
      const codes=new Set(ad.rows.map(r=>r.code));
      let i=1;while(codes.has(String(i).padStart(2,"0")))i++;
      const code=String(i).padStart(2,"0"),id="card-"+ctx.token();
      const title=text.value.trim().split(/\r?\n/)[0].slice(0,32);
      const card={kind:"shot",name:code+" "+title,id,description:text.value.trim(),recipe:{links:[]}};
      const row={title,code,frames:Math.max(1,Math.round(3*fps)),action:card.description,refs:[id]};
      submit([{op:"storyCard",card},{op:"storyAd",rows:[...ad.rows,row]}]);
    },"plus","primary");
    ok.disabled=true;text.oninput=()=>{ok.disabled=!text.value.trim();};
    area.append(text,rowButtons(mark("导入图片",()=>{pop.close();pickImages();},"image","d-ghost"),el("span","ad-space"),ok));
    text.focus();
  }
  function emptyWall(last){
    const local=ctx.saved("draft","brief"),brief=local?.value??model.pages.brief?.text;
    const area=el("section","ad-blank"),title=el("h2"),note=el("p");
    const prepare=mark("整理镜头卡",ctx.prepare,"cards","primary d-next","按脚本分组并列出用图要求，不生成媒体");
    const actions=rowButtons(prepare);
    const other=rowButtons(mark("手动添加",add,"plus","d-ghost"),mark("导入镜头图",pickImages,"image","d-ghost"));
    if(ctx.saved("lines","execution"))actions.append(mark("核对文字草稿",ctx.viewText,"script","ad-issue ad-script"));
    if(art().length)other.append(mark("已有 "+art().length+" 张镜头卡",ctx.library,"folder","d-ghost"));
    area.append(title,note,actions,last,other);content.append(area);drop(area);
    refresh=()=>{
      const waiting=requests().some(r=>r.stage==="execution");
      title.textContent=waiting?"正在整理镜头卡":brief?"按创意脚本整理镜头卡":"从创意脚本开始";
      note.textContent=waiting?"Agent 会把分组和用图要求写到这里。":local?"创意脚本还有本地修改，请从左上角返回核对。":
        brief?"根据画面和拍法分组，可复用镜头卡，也可以直接用已有素材。":"从左上角返回创意脚本，写下想拍的内容，或导入已有脚本。";
      prepare.hidden=!brief||!!local||waiting;
      actions.hidden=prepare.hidden&&actions.childElementCount===1;
      other.hidden=waiting;
    };
  }
  function showGrid(){
    const last=button("",null,"d-last d-ghost","查看 Agent 回复");
    if(!groups.length){emptyWall(last);return;}
    const left=el("div","ad-nav"),right=rowButtons(),grid=el("div","ad-grid");
    const draft=!!ctx.saved("lines","execution");
    const words=mark(draft?"文字稿 · 未保存":"文字稿",ctx.viewText,"script","d-ghost ad-script","按脚本顺序集中修改画面和动作");
    if(draft)words.classList.add("ad-issue");
    const total=el("small","ad-total",groups.length+" 组 · "+seconds(ad.rows.reduce((n,v)=>n+v.frames,0),fps)+" 秒");
    left.append(total,words,last);
    header.append(left,right);
    const start=mark("连播",()=>play(),"play","d-ghost ad-play","按卡片时长原位连播");
    const draw=mark("生成镜头卡",()=>generate(),"spark","ad-generate","批量做图和选版本");
    const hasPrompts=!!model.plan?.prompts||ad.rows.some(r=>ctx.saved("prompt",r.code));
    const caption=hasPrompts?"查看即梦 AI 脚本":"生成即梦 AI 脚本";
    const next=mark(caption,hasPrompts?()=>ctx.choose("prompts"):ctx.next,"magic","primary d-next","按视频组查看或编写即梦提示词");
    const unpick=mini("close","取消选择",()=>{picked.clear();onPick();});
    right.append(start);
    if(!draft)right.append(adBoardButton(ctx));
    right.append(unpick);
    if(prepared().size||art().length)right.append(draw);
    if(groups.some(g=>g[0].mode==="video"))right.append(next);
    function onPick(){
      const count=picked.size;
      draw.textContent=count?"生成 "+count+" 张":"生成镜头卡";
      unpick.hidden=!count;grid.classList.toggle("ad-selecting",!!count);
      for(const box of grid.querySelectorAll(".ad-pick-image"))box.checked=picked.has(box.value);
    }
    for(const group of groups)grid.append(tile(group,onPick));
    onPick();
    const more=mark("添加镜头卡",add,"plus","ad-add-card","添加一组画面，或将已有图片拖到这里");
    grid.append(more);content.append(grid);drop(content);
    refresh=()=>{
      const waiting=!hasPrompts&&requests().some(r=>r.stage==="execution"||r.stage==="prompts");
      next.textContent=waiting?"已交给 Agent":caption;next.disabled=waiting||draft;
      for(const [i,b] of grid.querySelectorAll(".ad-tag").entries())b.textContent=status(groups[i]);
    };
  }
  function stop(){
    if(timer)cancelAnimationFrame(timer);timer=0;
    sheet.classList.remove("ad-playing");
  }
  function play(first){
    const startAt=Math.max(0,groups.indexOf(first));
    playTop=sheet.parentElement.scrollTop;
    clearView();refresh=()=>{};dirty=()=>[];
    sheet.classList.add("ad-playing");sheet.parentElement.scrollTop=0;
    const screen=el("div","ad-screen"),clock=el("b","ad-clock"),caption=el("span","ad-subtitle");
    header.replaceChildren(clock,mark("停止",endPlayback,"stop","ad-stop"));
    content.replaceChildren(screen);screen.onclick=endPlayback;
    const begin=performance.now();
    let i=startAt,offset=0,index=-1;
    const length=g=>g.reduce((n,v)=>n+v.frames,0);
    function tick(t){
      const elapsed=Math.floor((t-begin)*fps/1000);
      while(i<groups.length&&elapsed>=offset+length(groups[i]))offset+=length(groups[i++]);
      if(i>=groups.length)return endPlayback();
      const g=groups[i];
      if(index!==i){
        index=i;
        const {image,card}=picture(g);screen.replaceChildren();
        if(image)screen.append(media.photo(image,card.name,true));
        else if(g[0].mode!=="black")screen.append(el("span","ad-fallback",g[0].action||g[0].title));
        screen.append(caption);
        for(const item of groups.slice(i+1,i+3)){
          const {image}=picture(item);if(image)media.photo(image,"",true);
        }
      }
      let pos=elapsed-offset;
      for(const r of g){
        if(pos<r.frames){
          clock.textContent="镜 "+r.code+"　"+seconds(elapsed,fps).toFixed(1)+" 秒";caption.textContent=r.caption||"";break;
        }
        pos-=r.frames;
      }
      timer=requestAnimationFrame(tick);
    }
    timer=requestAnimationFrame(tick);
    ctx.updateBack();
  }
  function endPlayback(){
    stop();draw();sheet.parentElement.scrollTop=playTop;ctx.updateBack();
  }
  function backTarget(){
    if(timer)return {label:focus?"镜头详情":"镜头卡",go:endPlayback};
    if(focus)return ctx.paperBack||{label:"镜头卡",go:()=>select()};
  }
  function draw(){
    clearView();dirty=()=>[];refresh=()=>{};
    header.replaceChildren();content.replaceChildren();content.ondrop=content.ondragover=content.ondragleave=null;
    if(!focus)showGrid();
    else{
      const view=inspectCard({...tools,header,content,focus,tab,edit:()=>editGroup(tools,focus)});
      clearView=view.dispose;dirty=view.pending;refresh=view.sync;
    }
    refresh();
  }
  function keys(e){
    if(pop.open||document.querySelector("dialog[open]")||e.isComposing)return;
    if(timer&&e.key==="Escape"){endPlayback();return;}
    if(!focus||timer||e.target.matches("textarea,input,select"))return;
    if(e.key==="Escape")backTarget()?.go();
    if(["ArrowLeft","ArrowRight"].includes(e.key)){
      const next=groups[groups.indexOf(focus)+(e.key==="ArrowRight"?1:-1)];
      if(next)select(next,tab);
    }
  }
  document.addEventListener("keydown",keys);draw();
  return {pending,backTarget,sync:()=>refresh(),hasRows:()=>!!groups.length,dispose:()=>{
    stop();clearView();document.removeEventListener("keydown",keys);
  }};
}
