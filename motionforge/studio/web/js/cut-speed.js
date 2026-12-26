import {average,speedPoints,timedLayer} from "./cut-retime.js";
import presets from "./cut-presets.json" with {type:"json"};

const clamp=(v,a,b)=>Math.max(a,Math.min(v,b));
const approx=n=>Number(n.toFixed(6));
const scale=(points,f)=>points.map(([x,v])=>[x,v*f]);
const flat=v=>[[0,v],[1,v]];
const path=(points,w,h,limit)=>points.map(([x,v],i)=>
  (i?"L":"M")+(x*w)+" "+(h*(1-Math.log2(v)/limit)/2)).join(" ");
function preview(name,points){
  let p=path(points,54,36,2.5);
  if(name==="无")p="M15 6L39 30 M27 1a17 17 0 1 0 .01 0";
  if(name==="自定义")p="M5 6H49 M5 18H49 M5 30H49 M16 3v6 M38 15v6 M24 27v6";
  return '<svg viewBox="-5 -4 64 44" aria-hidden="true"><path d="'+p+'"/></svg>';
}

export function speedPanel(host,spec,shot,save){
  const l=shot.layer,original=l.type==="video"&&speedPoints(l);
  if(!original||!shot.item||l.enabled===false||shot.start!==(l.in??0)||shot.end!==(l.out??spec.meta.duration)){
    host.append("请选择完整的正向视频片段。");
    return;
  }
  const src=l.timeRemap?.k[0].v??l.mediaStart??0;
  const oldLength=shot.end-shot.start,sourceLength=average(original)*oldLength;
  const {fps,duration}=spec.meta;
  const available=spec.assets[l.assetId]?.duration;
  const limit=Math.min(duration,...spec.compositions.main.layers.filter(x=>x!==l&&x.type==="video"&&
    x.enabled!==false&&(x.in??0)>=shot.end).map(x=>x.in));
  const panel=document.createElement("div");
  panel.className="speed-panel";
  panel.innerHTML=`
    <nav><button data-mode="regular" data-icon="speed">常规变速</button><button data-mode="curve" data-icon="speed">曲线变速</button></nav>
    <div class="speed-regular">
      <label>倍率<input aria-label="变速倍率" type="range" min="-3.32" max="3.32" step=".01">
      <input aria-label="输入倍率" type="number" min=".1" max="10" step=".01">×</label>
    </div>
    <div class="speed-curve">
      <div class="speed-presets"></div>
      <svg class="speed-graph" viewBox="-8 -8 276 122" aria-label="变速曲线，拖动控制点调整，双击添加，右键删除"></svg>
      <div class="speed-point">
        <span>控制点</span><input type="number" min=".1" max="10" step=".05" aria-label="控制点倍率">×
        <button title="在较宽的间隔中添加控制点" data-icon="plus" data-icon-only aria-label="放大">＋</button><button title="删除当前控制点" data-icon="minus" data-icon-only aria-label="缩小">−</button>
      </div>
    </div>
    <label class="speed-length">时长 <small></small><i>→</i><input type="number" min="0.01" step=".01" aria-label="变速后时长">秒</label>
    <label class="speed-lock" title="勾选后保持片段时长，改变使用的原片范围"><input type="checkbox">固定片段时长</label>
    <p role="status"></p>
    <footer><button data-icon="reset">重置</button><button class="primary" data-icon="speed">应用变速</button></footer>`;
  host.append(panel);
  const q=sel=>panel.querySelector(sel);
  const graph=q(".speed-graph"),grid=q(".speed-presets"),lock=q(".speed-lock input");
  const range=q("input[type=range]"),number=q(".speed-regular input[type=number]"),durationBox=q(".speed-length input");
  const point=q(".speed-point input"),minus=q(".speed-point button:last-child"),plus=q(".speed-point button");
  const apply=q(".primary"),status=q("p");
  let curve=!!l.timeRemap,points=original.map(x=>x.slice()),selected=0,drag,next;
  const named=()=>Object.entries(presets).find(([name,p])=>name!=="自定义"&&points.length===p.length&&p.every(([x,v],i)=>
    Math.abs(x-points[i][0])<.00001&&Math.abs(v/average(p)-points[i][1]/average(points))<.0001))?.[0]??"自定义";
  let preset=named();
  function mode(useCurve){
    curve=useCurve;
    lock.checked=curve;
    q(".speed-regular").hidden=curve;
    q(".speed-curve").hidden=!curve;
    for(const b of panel.querySelectorAll("nav button"))b.setAttribute("aria-pressed",String(curve===(b.dataset.mode==="curve")));
    update();
  }
  for(const b of panel.querySelectorAll("nav button"))b.onclick=()=>mode(b.dataset.mode==="curve");
  for(const [name,p] of Object.entries(presets)){
    const b=document.createElement("button");
    b.dataset.preset=name;
    b.innerHTML=preview(name,p)+"<span>"+name+"</span>";
    b.onclick=()=>{
      preset=name;
      if(name!=="自定义"||points.length===2)
        points=scale(p,(name==="无"?1:average(original))/average(p));
      selected=0;update();
    };
    grid.append(b);
  }
  q(".speed-length small").textContent=oldLength.toFixed(2)+" s";
  const bound=Math.log2(10);
  function plot(){
    graph.innerHTML='<path class="speed-grid" d="M0 26H260 M0 53H260 M0 80H260"/>'+
      '<path d="'+path(points,260,106,bound)+'"/>'+points.map(([x,v],i)=>
        '<circle data-point="'+i+'" cx="'+260*x+'" cy="'+53*(1-Math.log2(v)/bound)+'" r="'+
        (i===selected?5:4)+'"><title>'+v.toFixed(2)+'×</title></circle>').join("");
    q(".speed-point span").textContent="位置 "+Math.round(points[selected][0]*100)+"%";
    if(document.activeElement!==point)point.value=approx(points[selected][1]).toFixed(2);
    minus.disabled=selected===0||selected===points.length-1;
    plus.disabled=points.length>=16;
    for(const b of grid.children)b.setAttribute("aria-pressed",String(b.dataset.preset===preset));
  }
  function update(){
    if(curve)plot();
    const mean=average(points);
    range.value=Math.log2(mean);
    if(document.activeElement!==number)number.value=mean.toFixed(3);
    const length=lock.checked?oldLength:Math.max(1,Math.round(sourceLength/mean*fps))/fps;
    const out=approx(shot.start+length);
    if(document.activeElement!==durationBox)durationBox.value=length.toFixed(3);
    const used=lock.checked||!curve?mean*length:sourceLength;
    const actual=curve?scale(points,used/(mean*length)):flat(used/length);
    const issue=out>limit+1e-7?"后方空位不足。请先腾出空间，或勾选固定片段时长。":
      src+used-(lock.checked?0:mean/fps/2)>(available??src+sourceLength)+1e-7?"原片剩余长度不足，请降低速度。":
      actual.some(([,v])=>v<.099999||v>10.00001)?"速度超出 0.1× 至 10×。":"";
    status.textContent=issue||("平均 "+(used/length).toFixed(2)+"×  ·  "+(out<shot.end-1e-7?
      "后方留空 "+(shot.end-out).toFixed(2)+" 秒":"后续镜头不移动"));
    status.classList.toggle("invalid",!!issue);
    apply.disabled=!!issue;
    next=issue?null:timedLayer(l,shot.start,out,src,actual);
  }
  function setRate(v){
    if(Number.isFinite(v)&&v>0)points=flat(clamp(v,.1,10));
    selected=0;preset="无";update();
  }
  range.oninput=()=>setRate(Number((2**Number(range.value)).toFixed(2)));
  number.onchange=()=>{setRate(+number.value);number.value=average(points).toFixed(3);};
  durationBox.onchange=()=>{
    if(+durationBox.value>0){
      lock.checked=false;
      const length=Math.max(1,Math.round(+durationBox.value*fps))/fps;
      points=scale(points,sourceLength/(length*average(points)));
      durationBox.value=length.toFixed(3);
    }
    update();
  };
  lock.onchange=update;
  point.onchange=()=>{
    points[selected][1]=clamp(+point.value,.1,10);
    point.value=points[selected][1];preset="自定义";update();
  };
  function coordinates(e){
    const pos=new DOMPoint(e.clientX,e.clientY).matrixTransform(graph.getScreenCTM().inverse());
    return [clamp(pos.x/260,0,1),clamp(Math.round(2**(bound*(1-pos.y/53))*100)/100,.1,10)];
  }
  graph.onpointerdown=e=>{
    if(e.button!==0||!e.target.hasAttribute("data-point"))return;
    e.preventDefault();
    selected=+e.target.dataset.point;
    drag=e.pointerId;
    graph.setPointerCapture(drag);
    update();
  };
  graph.onpointermove=e=>{
    if(drag!==e.pointerId||!e.buttons)return;
    const [x,v]=coordinates(e);
    if(selected>0&&selected<points.length-1)
      points[selected][0]=clamp(x,points[selected-1][0]+.025,points[selected+1][0]-.025);
    points[selected][1]=v;preset="自定义";update();
  };
  graph.onpointerup=graph.onpointercancel=()=>{drag=null;};
  function add(x,v){
    const i=points.findIndex(([u])=>u>x);
    if(points.length>=16||i<=0||x-points[i-1][0]<.025||points[i][0]-x<.025)return;
    points.splice(i,0,[x,v]);selected=i;preset="自定义";update();
  }
  graph.ondblclick=e=>add(...coordinates(e));
  plus.onclick=()=>{
    let j=1;
    for(let i=2;i<points.length;i++)if(points[i][0]-points[i-1][0]>points[j][0]-points[j-1][0])j=i;
    add(...points[j].map((v,k)=>(v+points[j-1][k])/2));
  };
  minus.onclick=()=>{
    if(selected===0||selected===points.length-1)return;
    points.splice(selected,1);selected--;preset="自定义";update();
  };
  graph.oncontextmenu=e=>{
    e.preventDefault();
    if(!e.target.hasAttribute("data-point"))return;
    selected=+e.target.dataset.point;minus.onclick();
  };
  q("footer button").onclick=()=>{
    points=flat(1);preset="无";selected=0;lock.checked=curve;update();
  };
  apply.onclick=()=>{if(next){apply.disabled=true;save(next);}};
  mode(curve);
}
