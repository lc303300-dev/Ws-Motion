// Decode a short queue in advance. A cached JPEG isn't a presentable frame yet.
export function playbackSurface(canvas,cached){
  const ctx=canvas.getContext("2d",{alpha:false});
  const warm=new Set();
  let last=-1,segment=null,recovering=false;
  function prepare(frame){
    const entry=cached(frame);
    if(!entry||warm.has(entry))return;
    const img=new Image();
    warm.add(entry);
    img.src=entry.url;
    img.decode().then(()=>{
      if(warm.has(entry))entry.image=img;
    }).catch(()=>warm.delete(entry));
  }
  function prime(frame){
    for(const e of warm){
      if(e.index<frame-1||e.index>frame+5||cached(e.index)!==e){
        warm.delete(e);e.image=null;
      }
    }
    for(let i=0;i<=5;i++)prepare(frame+i);
  }
  function clear(){
    canvas.hidden=true;
    last=-1;segment=null;recovering=false;
  }
  function draw(frame,shot,lastFrame,fps){
    prime(frame);
    const entry=cached(frame);
    if(!canvas.hidden&&frame===last&&shot===segment)return true;
    if(!entry?.image){
      // A single late decode may repeat one frame, never across a cut.
      if(shot===segment&&frame===last+1&&!canvas.hidden)return true;
      canvas.hidden=true;
      recovering=true;
      return false;
    }
    if(canvas.hidden){
      // After starvation require a continuous runway, not isolated hits.
      const ahead=Math.min(lastFrame-frame,Math.ceil(fps*(recovering ? .72 : .2)));
      for(let i=1;i<ahead;i++){
        const upcoming=cached(frame+i);
        if(!upcoming||(i<=2&&!upcoming.image))return false;
      }
    }
    const img=entry.image;
    if(canvas.width!==img.naturalWidth||canvas.height!==img.naturalHeight){
      canvas.width=img.naturalWidth;canvas.height=img.naturalHeight;
    }
    ctx.drawImage(img,0,0);
    canvas.hidden=false;
    canvas.dataset.frame=frame;
    last=frame;segment=shot;recovering=false;
    return true;
  }
  return {prepare,prime,clear,draw,holds:frame=>!canvas.hidden&&last===frame};
}
