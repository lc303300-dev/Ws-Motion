import { videoSeekTime } from "./media-time.js";
// Each cut refers to the original recording. No preview or split rewrites media.
export function segmentEditor({take,url,at,detect,save,comment,local=false,inline=null}){
  const panel=document.createElement(inline?"section":"dialog");
  panel.className="segment-editor";
  panel.setAttribute("aria-label","组内分镜");
  panel.innerHTML=`<header class="row"><strong>分镜</strong><small></small><button aria-label="取消分镜" title="取消" data-icon="close" data-icon-only>×</button></header>
    <div class="parts" aria-label="选一镜"></div>
    <div class="adjust" hidden>
      <div class="row marks"><button data-icon="cut">在此切分</button><button data-icon="merge">合并前镜</button><button data-icon="auto">自动识别</button></div>
      <div class="row detail"><label>镜头名 <input maxlength="200"></label><label>起点 <input type="number" step=".01" min="0"></label><label>终点 <input type="number" step=".01" min="0"></label></div>
    </div>
    <p role="status"></p>
    <footer class="row"><button class="fine" aria-expanded="false" data-icon="tune">微调</button><button data-icon="adopt">只用此镜</button><span></span>
    <button data-icon="save">保存分镜</button><button class="primary" data-icon="message">对这镜提意见</button></footer>`;
  const [close,split,merge,auto,fine,use,keep,write]=panel.querySelectorAll("button");
  if(local)keep.textContent="暂存分镜";
  const [name,start,end]=panel.querySelectorAll("input");
  const adjust=panel.querySelector(".adjust");
  const video=inline?.video||document.createElement("video");
  const parts=panel.querySelector(".parts"),message=panel.querySelector("p");
  const meter=panel.querySelector("small"),text=panel.querySelector("footer span");
  const buttons=[auto,split,merge,use,keep,write];
  let dead=false,saving=false;
  const events=new AbortController();
  const listen=(event,fn)=>video.addEventListener(event,fn,{signal:events.signal});
  function finish(){
    if(dead||saving)return;
    dead=true;events.abort();video.pause();
    if(!inline){panel.close();video.removeAttribute("src");video.load();}
    panel.remove();
    inline?.closed();
  }
  function setAdjust(show){
    adjust.hidden=!show;
    fine.setAttribute("aria-expanded",String(show));
    fine.textContent=show?"收起":"微调";
  }
  fine.onclick=()=>setAdjust(adjust.hidden);
  function updateUse(){
    const part=segments[index],only=trim&&trim.start===part?.start&&trim.end===part?.end;
    use.textContent=only?"用整段":"只用此镜";
    use.setAttribute("aria-pressed",String(!!only));
    use.hidden=segments.length===1&&!trim;
    text.textContent=trim?"取用 "+trim.start+"–"+trim.end+" 秒":"";
  }
  const id=()=>crypto.randomUUID();
  const original=take.segments||[];
  let segments=structuredClone(original),trim=take.trim&&{...take.trim},index=0,duration=0,locked=false,dirty=false;
  const round=n=>Math.round(n*1e6)/1e6;
  function lock(value){
    locked=value;
    buttons.forEach(b=>b.disabled=value);
    for(const node of [name,start,end])node.disabled=value;
    if(!value){merge.disabled=!index;start.disabled=!index;end.disabled=index===segments.length-1;}
  }
  function select(i,seek=true){
    index=i;
    const part=segments[i];
    if(!part)return;
    if(seek){video.pause();video.currentTime = videoSeekTime(part.start,take.fps);}
    if(name.value!==part.title)name.value=part.title;
    start.value=part.start;end.value=part.end;
    for(const [k,button] of [...parts.children].entries())button.setAttribute("aria-pressed",String(i===k));
    updateUse();
    lock(locked);
  }
  function draw(i=0,seek=true){
    parts.replaceChildren();
    for(const [n,s] of segments.entries()){
      const b=document.createElement("button");
      b.title=s.title+"　"+s.start+"–"+s.end+" 秒";
      b.textContent=s.title+"　"+Number((s.end-s.start).toFixed(2))+"s";
      b.style.flexGrow=s.end-s.start;
      b.onclick=()=>{if(!locked)select(n);};
      parts.append(b);
    }
    select(i,seek);
  }
  function create(cuts){
    const points=[0,...cuts.filter(n=>n>0&&n<duration),duration];
    segments=points.slice(1).map((end,i)=>({id:id(),title:"镜头 "+(i+1),start:points[i],end}));
  }
  function indexAt(time){
    const found=segments.findIndex(s=>time>=s.start&&time<s.end);
    return found>=0?found:time>=duration?segments.length-1:0;
  }
  function changed(){
    dirty=true;
    message.textContent="";confirmDetect=false;
  }
  function ready(){
    duration=round(video.duration);
    if(!Number.isFinite(duration)||duration<=0)return;
    if(!segments.length)create([]);
    const t=Math.min(at||0,duration);
    if(Math.abs(video.currentTime-t)>.0001)video.currentTime = videoSeekTime(t,take.fps);
    lock(false);
    draw(indexAt(t),false);
    meter.textContent=t.toFixed(2)+" / "+duration.toFixed(2)+" 秒";
    if(!original.length&&!trim){
      if(duration<=90)auto.click();
      else{
        message.textContent="长视频可在播放头处手动切分。";setAdjust(true);
      }
    }
  }
  listen("timeupdate",()=>{
    meter.textContent=video.currentTime.toFixed(2)+" / "+duration.toFixed(2)+" 秒";
    if(locked||panel.querySelector("input:focus"))return;
    const i=segments.findIndex(s=>video.currentTime>=s.start&&video.currentTime<s.end);
    if(i!==index&&i>=0)select(i,false);
  });
  listen("error",()=>{message.textContent="视频无法读取。";});
  name.oninput=()=>{segments[index].title=name.value;changed();draw(index,false);name.focus();};
  function boundary(i,value){
    if(!i||i>=segments.length)return;
    const n=round(value);
    if(!Number.isFinite(n)||n<=segments[i-1].start||n>=segments[i].end){
      select(index,false);message.textContent="切点必须在相邻两镜之间。";return;
    }
    if(trim?.start===segments[i].start)trim.start=n;
    if(trim?.end===segments[i-1].end)trim.end=n;
    segments[i-1].end=segments[i].start=n;changed();draw(index);
  }
  start.onchange=()=>boundary(index,start.valueAsNumber);
  end.onchange=()=>boundary(index+1,end.valueAsNumber);
  split.onclick=()=>{
    const cut=round(video.currentTime),i=segments.findIndex(s=>cut>s.start&&cut<s.end);
    if(i<0||segments.length>=160||Math.min(cut-segments[i].start,segments[i].end-cut)<1/(take.fps||25)-.00001){
      message.textContent="请在镜头内部选一个切点，前后至少各留一帧。";return;
    }
    const part=segments[i];
    segments.splice(i+1,0,{id:id(),start:cut,end:part.end,title:"镜头 "+(i+2)});
    part.end=cut;changed();draw(i+1);
  };
  merge.onclick=()=>{segments[index-1].end=segments[index].end;segments.splice(index,1);changed();draw(index-1);};
  use.onclick=()=>{
    const {start,end}=segments[index];
    trim=trim&&trim.start===start&&trim.end===end?null:{start,end};
    changed();select(index,false);
  };
  let confirmDetect=false;
  auto.onclick=async()=>{
    if(!confirmDetect&&(original.length||dirty||trim)){
      confirmDetect=true;
      message.textContent="重新识别会重置当前分镜和取用范围。再次点击「自动识别」继续。";
      return;
    }
    confirmDetect=false;
    video.pause();lock(true);message.textContent="正在识别镜头…";
    try{
      const result=await detect();
      if(dead)return;
      const cuts=result.cuts.filter(n=>n>0&&n<duration);
      if(cuts.length){
        trim=null;create(cuts);draw(indexAt(video.currentTime),false);changed();
        message.textContent="";
      }else{
        message.textContent="没有发现明显切点，可以在需要的位置手动切分。";
        setAdjust(true);
      }
    }catch(e){
      if(!dead){message.textContent=e.message;setAdjust(true);}
    }finally{if(!dead)lock(false);}
  };
  async function commit(note){
    if(dead||locked)return;
    video.pause();lock(true);
    const segment=segments[index],seconds=round(video.currentTime);
    saving=true;close.disabled=true;
    inline?.lock(true);
    try{
      if(segments.some(s=>!s.title.trim()))throw Error("请为每一镜填写名称。");
      if(dirty||!original.length)await save(segments,trim);
    }catch(e){
      message.textContent=e.message;lock(false);return;
    }finally{
      saving=false;close.disabled=false;inline?.lock(false);
    }
    finish();
    if(note)comment(segment,seconds>=segment.start&&seconds<segment.end?seconds:segment.start);
  }
  keep.onclick=()=>commit(false);write.onclick=()=>commit(true);
  close.onclick=finish;
  lock(true);
  if(inline){
    inline.host.append(panel);
    if(video.readyState>=1)ready();
    else if(video.error)message.textContent="视频无法读取。";
    else listen("loadedmetadata",ready);
  }else{
    video.controls=video.playsInline=true;
    panel.querySelector("header").after(video);
    document.body.append(panel);
    panel.oncancel=e=>{e.preventDefault();finish();};
    panel.onclose=finish;
    panel.showModal();
    listen("loadedmetadata",ready);
    video.src=url;
  }
  return finish;
}
