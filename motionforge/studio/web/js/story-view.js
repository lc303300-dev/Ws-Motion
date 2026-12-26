// All view coordinates are local to the plane. The film strip never reflows on expansion.
export function camera(plane, world, scaleLabel) {
  let x=0,y=0,z=1, drag, pinch, timer;
  const pointers = new Map();
  const size = () => [plane.clientWidth,plane.clientHeight];
  let last=size();
  const limit = value => Math.min(2.4,Math.max(.025,value));
  const point = e => [e.clientX-plane.getBoundingClientRect().left,e.clientY-plane.getBoundingClientRect().top];
  function paint(smooth=false) {
    last=size();
    clearTimeout(timer);
    world.classList.toggle("smooth",smooth);
    if(smooth) timer=setTimeout(()=>world.classList.remove("smooth"),300);
    world.style.transform="translate("+x+"px,"+y+"px) scale("+z+")";
    world.classList.toggle("overview",z<.5);
    plane.style.backgroundPosition=x+"px "+y+"px";
    const screen=world.querySelector(".in-reel");
    if(screen){
      const left=x+screen.offsetLeft*z, right=left+screen.offsetWidth*z;
      plane.style.setProperty("--left-shade",Math.max(0,left)+"px");
      plane.style.setProperty("--right-shade",Math.max(0,last[0]-right)+"px");
    }
    scaleLabel.textContent=Math.round(z*100)+"%";
  }
  function zoom(value, [px,py]=size().map(v=>v/2)) {
    const next=limit(value);
    x=px-(px-x)*next/z;
    y=py-(py-y)*next/z;
    z=next;
    paint();
  }
  function center(col,mode="normal",smooth=true) {
    if(!col)return;
    const [w,h]=size();
    const top=0;
    const foot=col.querySelector(".lower");
    const height=col.offsetHeight;
    const deck=foot.firstChild.offsetHeight;
    const extra=6+Math.min(foot.offsetHeight,mode==="notes"?Math.min(deck,340):
      mode==="normal"?Math.min(deck,184):deck+148);
    const available=Math.max(160,h-142);
    z=limit(Math.min(mode==="notes"?1.45:mode==="normal"?1:1.12,(w-26)/col.offsetWidth,available/(top+height+extra)));
    x=w/2-(col.offsetLeft+col.offsetWidth/2)*z;
    y=(h-(height+extra-top)*z)/2;
    paint(smooth);
  }
  // The shelf and open panels differ per shot. Never let them shift the viewing position.
  function cut(col,height=col.offsetHeight) {
    const [w,h]=size();
    z=limit(Math.min(Math.max(1,z),(w-26)/col.offsetWidth,Math.max(160,h-142)/height));
    x=w/2-(col.offsetLeft+col.offsetWidth/2)*z;
    y=(h-height*z)/2;
    paint(false);
  }
  function fit(smooth=true) {
    const [w,h]=size();
    const cols=[...world.children];
    if(!cols.length)return;
    const top=0;
    const bottom=Math.max(...cols.map(c=>c.offsetHeight+c.querySelector(".lower").offsetHeight+10));
    const width=world.offsetWidth;
    z=limit(Math.min(1.2,(w-48)/width,(h-148)/(top+bottom)));
    x=(w-width*z)/2;
    y=(h-(bottom-top)*z)/2;
    paint(smooth);
  }
  function begin(col) {
    center(col,"normal",false);
    const [w]=size();
    x=Math.min(x,Math.max(14,(w-3*col.offsetWidth-128)/2));
    paint();
  }
  plane.addEventListener("wheel",e=>{
    if(e.target.closest("textarea,.history,.prompt,.refs,.ref-choices,.ref-pins,select"))return;
    e.preventDefault();
    if(e.shiftKey || Math.abs(e.deltaX)>Math.abs(e.deltaY)){
      x-=e.deltaX||e.deltaY;
      paint();
    }else zoom(z*Math.exp(-Math.max(-200,Math.min(200,e.deltaY*(e.deltaMode?16:1)))*.0016),point(e));
  },{passive:false});
  function pair() {
    const [[a,b],[c,d]]=[...pointers.values()];
    return [(a+c)/2,(b+d)/2,Math.max(1,Math.hypot(c-a,d-b))];
  }
  plane.onpointerdown=e=>{
    if(e.button!==0&&e.button!==1)return;
    if(!e.button&&e.target.closest("button,textarea,select,video,.history,.prompt,.refs,.ref-choices,.ref-pins,img"))return;
    if(e.pointerType==="mouse"&&e.target.closest(".col")&&!e.button)return;
    const p=point(e);
    plane.setPointerCapture(e.pointerId);
    pointers.set(e.pointerId,p);
    drag=p;
    if(pointers.size===2)pinch=pair();
    plane.classList.add("drag");
  };
  plane.onpointermove=e=>{
    if(!pointers.has(e.pointerId))return;
    const p=point(e);
    pointers.set(e.pointerId,p);
    if(pointers.size===2){
      const next=pair();
      x+=next[0]-pinch[0];y+=next[1]-pinch[1];
      zoom(z*next[2]/pinch[2],next);
      pinch=next;
    }else if(pointers.size===1){
      x+=p[0]-drag[0];y+=p[1]-drag[1];paint();drag=p;
    }
  };
  plane.onlostpointercapture=plane.onpointercancel=e=>{
    if(!pointers.delete(e.pointerId))return;
    drag=[...pointers.values()][0];
    if(pointers.size===2)pinch=pair();
    if(!pointers.size)plane.classList.remove("drag");
  };
  new ResizeObserver(()=>{
    const next=size();
    const current=world.querySelector(".active");
    if(current&&next[0]!==last[0]&&next[0]<=660&&last[0]>next[0]){
      if(current.classList.contains("in-reel"))return cut(current);
      const notes=current.querySelector(".panel:not([hidden]) textarea");
      return center(current,notes?"notes":"normal",false);
    }
    x+=(next[0]-last[0])/2;y+=(next[1]-last[1])/2;
    last=next;paint();
  }).observe(plane);
  return {fit,center,cut,begin,zoom,scale:()=>z,step:f=>zoom(z*f),shift:dx=>{if(dx){x+=dx*z;paint();}}};
}
