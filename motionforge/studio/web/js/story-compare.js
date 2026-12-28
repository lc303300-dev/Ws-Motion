import { videoSeekTime } from "./media-time.js";
// Two original sources, one clock. A still remains fixed next to a moving shot.
export function compare(project,first,second,seconds=0){
  const dialog=document.createElement("dialog");
  const heading=second?"同步对比":"成片预览";
  dialog.className="comparison"+(second?"":" solo");
  dialog.setAttribute("aria-label",heading);
  dialog.innerHTML='<div class="row"><strong></strong><button autofocus data-icon="close" data-icon-only title="关闭" aria-label="关闭">关闭</button></div><section></section>'+
    '<footer class="row"><button disabled data-icon="play">播放</button><input type="range" min="0" max="0" step="0.01" value="0" aria-label="对比播放位置"><output></output></footer>'+
    '<div class="row sound-switch"><small></small></div>';
  dialog.querySelector("strong").textContent=heading;
  document.body.append(dialog);
  const [close,play]=dialog.querySelectorAll("button");
  const range=dialog.querySelector("input"),time=dialog.querySelector("output");
  const sound=dialog.querySelector(".sound-switch"),videos=[];
  let tick,live=false,unavailable=false;
  function pause(){
    live=false;
    cancelAnimationFrame(tick);
    for(const v of videos)v.pause();
    play.textContent="播放";play.dataset.icon="play";
  }
  function seek(value,scrub=true){
    const at=Math.min(value,Number(range.max));
    time.value=at.toFixed(2)+" 秒";
    range.value=at;
    for(const v of videos)if(scrub||Math.abs(v.currentTime-at)>.09)v.currentTime = videoSeekTime(at);
  }
  function sync(){
    if(!live)return;
    const at=videos[0].currentTime;
    seek(at,false);
    if(at>=Number(range.max)||videos.some(v=>v.ended))pause();
    else tick=requestAnimationFrame(sync);
  }
  for(const [i,t] of [first,second].filter(Boolean).entries()){
    const figure=document.createElement("figure");
    const caption=document.createElement("figcaption");
    caption.title=caption.textContent=(second?(i?"B　":"A　"):"")+(t.label||t.id);
    const isVideo=t.kind==="video";
    const node=document.createElement(isVideo?"video":"img");
    if(isVideo){
      node.muted=true;node.playsInline=true;
      node.onloadedmetadata=()=>{
        if(!unavailable&&videos.every(v=>Number.isFinite(v.duration))){
          range.max=Math.min(...videos.map(v=>v.duration));
          const lengths=videos.map(v=>v.duration.toFixed(2)).join(" / ");
          sound.querySelector("small").textContent=lengths+(videos.length===2?" 秒 · 从片头对齐，到较短一版结束":" 秒");
          seek(seconds);
          play.disabled=false;
        }
      };
      videos.push(node);
    }
    node.onerror=()=>{
      unavailable=true;pause();play.disabled=true;
      sound.querySelector("small").textContent="无法播放此文件。请刷新后检查文件和编码。";
      sound.hidden=false;
    };
    node.src=t.url||(isVideo?"/media-proxy/":"/media/")+encodeURIComponent(t.assetId)+"?"+new URLSearchParams({project});
    figure.append(caption,node);dialog.querySelector("section").append(figure);
  }
  dialog.querySelector("footer").hidden=!videos.length;
  sound.hidden=!videos.length;
  if(videos.length&&first.movie){
    const listen=index=>{
      videos.forEach(v=>{v.muted=true;});
      if(videos[index])videos[index].muted=false;
      for(const btn of sound.querySelectorAll("button"))btn.setAttribute("aria-pressed",String(+btn.value===index));
    };
    for(const [i,text] of (videos.length===2?["听 A","听 B","静音"]:["听原声","静音"]).entries()){
      const btn=document.createElement("button");
      btn.textContent=text;btn.value=String(i);btn.dataset.icon="audio";
      btn.onclick=()=>listen(i);
      sound.append(btn);
    }
    listen(0);
    if(!second&&first.locate){
      const jump=document.createElement("button"),status=sound.querySelector("small");
      jump.textContent="定位剪辑";jump.dataset.icon="target";
      jump.title="核对文件和工程后，打开对应分支的暂停位置";
      jump.onclick=async()=>{
        if(play.disabled||jump.disabled)return;
        pause();
        jump.disabled=play.disabled=range.disabled=true;
        status.textContent="正在核对文件和工程…";
        try{
          const url=await first.locate(videos[0].currentTime);
          if(dialog.open)location.assign(url);
        }catch(e){
          status.textContent=e.message;
          jump.disabled=play.disabled=range.disabled=false;
        }
      };
      sound.append(jump);
    }
  }
  play.onclick=async()=>{
    if(live)return pause();
    if(Number(range.value)>=Number(range.max)-.03)seek(0);
    live=true;play.textContent="暂停";play.dataset.icon="pause";
    try{await Promise.all(videos.map(v=>v.play()));sync();}
    catch{pause();time.value="播放失败";}
  };
  range.oninput=()=>{pause();seek(Number(range.value));};
  close.onclick=()=>dialog.close();
  dialog.onclose=()=>{
    pause();
    for(const v of videos){v.onerror=null;v.removeAttribute("src");v.load();}
    dialog.remove();
  };
  dialog.showModal();
}
