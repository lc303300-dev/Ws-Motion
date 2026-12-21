// The filmstrip gives every cut equal space. The ruler below uses true edit time.
export function shotAxis({shots, assets, query, jump, tc}) {
  const $ = id => document.getElementById(id);
  const strip = $("strip"), axis = $("axis"), toggle = $("axis-toggle");
  const range = $("all-time"), ruler = $("ruler"), cuts = $("cuts");
  const frames = shots.map(s => ({
    start:Math.ceil(s.start*25-1e-6), end:Math.ceil(s.end*25-1e-6)
  }));
  const stop = Math.max(...frames.map(f=>f.end));
  let current = -1, dragging = false;
  range.min = 0;
  range.max = stop-1;
  $("length").textContent = tc(stop);
  const cards = shots.map((shot,i)=>{
    const {start,end} = frames[i];
    const card = document.createElement("button");
    card.type = "button";
    card.className = "shot-card";
    card.tabIndex = -1;
    const name = String(i+1).padStart(2,"0");
    card.setAttribute("aria-label","镜头 "+name+" "+shot.title);
    const title = name+"　"+shot.title+"　"+tc(start)+" – "+tc(end);
    const image = new Image();
    image.alt = "";
    image.loading = "lazy";
    image.decoding = "async";
    image.onload = ()=>card.classList.remove("unavailable");
    image.onerror = ()=>card.classList.add("unavailable");
    const no = document.createElement("span"), time = document.createElement("span");
    no.textContent=name;time.textContent=tc(start).slice(0,5);
    card.append(image,no,time);
    card.onclick = e=>{
      const rect=card.getBoundingClientRect();
      const x=e.detail ? (e.clientX-rect.left)/rect.width : .5;
      jump(i,Math.max(start,Math.min(end-1,start+Math.floor(x*(end-start)))));
    };
    card.onkeydown=e=>{
      const target={ArrowLeft:i-1,ArrowRight:i+1,Home:0,End:shots.length-1}[e.key];
      if(target===undefined || !frames[target])return;
      e.preventDefault();
      cards[target].card.focus({preventScroll:true});
      jump(target,Math.floor((frames[target].start+frames[target].end)/2));
    };
    strip.append(card);
    const segment=document.createElement("span");
    segment.style.left=start/stop*100+"%";
    segment.style.width=(end-start)/stop*100+"%";
    cuts.append(segment);
    return {card,image,segment,title};
  });
  function update(saved) {
    cards.forEach(({card,image,title},i)=>{
      const key=shots[i].key;
      const signature=JSON.stringify(saved[key]);
      const dirty=JSON.stringify(assets[key].mix)!==signature;
      card.classList.toggle("dirty",dirty);
      card.title=title+(dirty?"　• 配方未保存，缩略图显示已保存版本":"");
      if(image.dataset.signature!==signature){
        image.dataset.signature=signature;
        image.src="/api/grade/shot?"+query+"&shot="+i+"&mix="+encodeURIComponent(Object.values(saved[key]).join("-"));
      }
    });
  }
  function locate(){
    if(current<0 || axis.hidden)return;
    const el=cards[current].card;
    strip.scrollLeft=el.offsetLeft-(strip.clientWidth-el.offsetWidth)/2;
  }
  function sync(i,frame) {
    const {card,segment}=cards[i];
    const {start,end}=frames[i];
    range.value=frame;
    range.setAttribute("aria-valuetext","镜头 "+(i+1)+"　"+tc(frame));
    ruler.style.setProperty("--pos",100*frame/stop+"%");
    card.style.setProperty("--frame",100*(frame-start+.5)/(end-start)+"%");
    if(current===i)return;
    if(current>=0){
      const old=cards[current];
      old.card.removeAttribute("aria-current");
      old.card.tabIndex=-1;
      old.segment.classList.remove("selected");
    }
    card.setAttribute("aria-current","true");
    card.tabIndex=0;
    segment.classList.add("selected");
    const first=current<0;
    current=i;
    if(first || card.offsetLeft<strip.scrollLeft ||
       card.offsetLeft+card.offsetWidth>strip.scrollLeft+strip.clientWidth)locate();
  }
  function scrub(){
    const frame=Number(range.value);
    let i=frames.findIndex(f=>f.start<=frame&&frame<f.end);
    if(i<0){
      // Titles and gaps have no plate. Snap to the nearest editable video frame.
      const distance=f=>Math.max(0,f.start-frame,frame-f.end+1);
      i=frames.reduce((best,f,j)=>distance(f)<distance(frames[best])?j:best,0);
    }
    jump(i,Math.max(frames[i].start,Math.min(frames[i].end-1,frame)),dragging?150:60);
  }
  function frameUnderPointer(e){
    const r=range.getBoundingClientRect();
    return Math.min(stop-1,Math.max(0,Math.floor((e.clientX-r.left)/r.width*stop)));
  }
  function seekPointer(e){
    range.value=frameUnderPointer(e);
    scrub();
  }
  range.onpointerdown=e=>{
    if(e.button!==0 || !e.isPrimary)return;
    e.preventDefault();
    range.focus({preventScroll:true});
    range.setPointerCapture(e.pointerId);
    dragging=true;
    seekPointer(e);
  };
  range.oninput=scrub;
  range.onlostpointercapture=()=>{dragging=false;};
  range.onpointermove=e=>{
    range.title=tc(frameUnderPointer(e));
    if(dragging && range.hasPointerCapture(e.pointerId))seekPointer(e);
  };
  strip.addEventListener("wheel",e=>{
    if(e.ctrlKey || e.shiftKey || Math.abs(e.deltaX)>=Math.abs(e.deltaY))return;
    const old=strip.scrollLeft;
    strip.scrollLeft+=e.deltaY*(e.deltaMode===1?22:1);
    if(old!==strip.scrollLeft)e.preventDefault();
  },{passive:false});
  $("locate").onclick=locate;
  toggle.onclick=()=>{
    axis.hidden=!axis.hidden;
    toggle.setAttribute("aria-expanded",String(!axis.hidden));
    $("desk").classList.toggle("axis-hidden",axis.hidden);
    locate();
  };
  new ResizeObserver(locate).observe(strip);
  return {sync,update};
}
