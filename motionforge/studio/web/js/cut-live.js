import { frameCount } from "./media-time.js";
// Read complete JPEG packets as they arrive. A new seek supersedes the stream.
export function liveFeed(cached,remember,paintCache,exact=false) {
  let job, retryAfter=0, repaint=0;
  function stop(){
    job?.abort();
    job=null;
    retryAfter=0;
  }
  function paint(){
    if(repaint)return;
    repaint=requestAnimationFrame(()=>{repaint=0;paintCache();});
  }
  async function fill(p,index,size,playing,onUnavailable){
    if(job||performance.now()<retryAfter)return;
    const fps=p.spec.meta.fps;
    const end=frameCount(p.spec.meta.duration, fps);
    // Start the next batch before decoder setup at a cut can drain the queue.
    // Leave room in the 300-frame cache for both batches and recently played frames.
    const runway=Math.min(120,Math.ceil(fps*(playing?3.5:1)));
    let start=index;
    while(start<end && cached(start)){
      start++;
      if(start-index>runway)return;
    }
    if(start>=end)return;
    const count=exact?1:Math.min(150,end-start,Math.ceil(fps*4));
    const query=new URLSearchParams({project:p.projectId,revision:p.revision,frame:start,count,size});
    const request=job=new AbortController();
    try{
      const r=await fetch((exact?"/api/cut/preview?":"/api/cut/live?")+query,{signal:request.signal});
      if(!r.ok)throw Error("DLSS 预览暂不可用");
      const reader=r.body.getReader();
      let packet=new Uint8Array(0), received=0;
      while(job===request){
        const {value,done}=await reader.read();
        if(done||job!==request)break;
        if(packet.length){
          const joined=new Uint8Array(packet.length+value.length);
          joined.set(packet);joined.set(value,packet.length);packet=joined;
        }else packet=value;
        let pos=0;
        const view=new DataView(packet.buffer,packet.byteOffset,packet.length);
        while(pos+8<=packet.length){
          const frame=view.getUint32(pos,true), length=view.getUint32(pos+4,true);
          if(length>16000000||frame<start||frame>=start+count)throw Error("预览数据无效");
          if(pos+8+length>packet.length)break;
          if(!cached(frame)){
            const blob=new Blob([packet.subarray(pos+8,pos+8+length)],{type:"image/jpeg"});
            remember(frame,URL.createObjectURL(blob),size);
            paint();
          }
          pos+=8+length;received++;
        }
        packet=packet.subarray(pos);
      }
      if(!received&&job===request)throw Error("无连续增强帧");
    }catch(e){
      if(job===request){
        retryAfter=performance.now()+3000;
        onUnavailable?.();
      }
    }finally{
      if(job===request)job=null;
    }
  }
  return {stop,fill};
}

