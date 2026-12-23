// Compute from the original interval so a single fast pointer event can
// reach the limit, and reversing direction never accumulates rounding error.
export function dragBounds(d, spec, effects, length) {
  const {duration,fps}=spec.meta;
  const {start,end,part,fx,l}=d;
  const frame=1/fps;
  let left=0,right=duration;
  function neighbor(a,b,roll) {
    if(b<=start)left=Math.max(left,roll&&b===start?a+frame:b);
    if(a>=end)right=Math.min(right,roll&&a===end?b-frame:a);
  }
  if(fx){
    for(const x of effects)if(x.kind===fx.kind&&x.id!==fx.id)neighbor(x.start,x.end,false);
  }else{
    for(const x of spec.compositions.main.layers){
      if(x===l||x.type!=="video"||x.enabled===false)continue;
      const roll=part!=="body"&&!x.timeRemap&&!x.loop&&(x.playbackRate??1)>0;
      neighbor(x.in??0,x.out??duration,roll);
    }
    const rate=l.playbackRate??1,media=l.mediaStart??0;
    if(part==="start")left=Math.max(left,start-media/rate);
    if(part==="end")right=Math.min(right,length==null?end:start+(length-media)/rate);
  }
  const min=part==="end"?start+frame-end:left-start;
  const max=part==="start"?end-frame-start:right-end;
  return [Math.min(0,Math.ceil(min*fps-1e-7)/fps),Math.max(0,Math.floor(max*fps+1e-7)/fps)];
}
