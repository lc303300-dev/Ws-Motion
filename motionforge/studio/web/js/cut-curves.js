const colors={rgb:"#e9edf5",r:"#ff777c",g:"#68dba4",b:"#70abff"};
const clamp=(v,a=0,b=1)=>Math.max(a,Math.min(b,v));
const line=()=>[[0,0],[1,1]];

export function curveEditor(grade,state,preview,commit,cancel) {
  const box=document.createElement("details");
  box.className="cut-curves";
  box.innerHTML=`<summary>曲线</summary>
    <div class="curve-tools"><button type="button" data-icon="reset">重置通道</button></div>
    <canvas width="600" height="316" aria-label="调色曲线"></canvas>
    <div class="curve-info"><span>点击加点 · 右键删除</span><output></output></div>`;
  box.open=state.open;
  box.ontoggle=()=>{
    if(box.open&&!state.open) {
      const scroll=box.closest(".cut-scroll");
      if(scroll) {
        const bounds=scroll.getBoundingClientRect(),rect=box.getBoundingClientRect();
        if(rect.bottom>bounds.bottom){
          const top=rect.height<=bounds.height?rect.top:tools.getBoundingClientRect().top-5;
          scroll.scrollTop+=top-bounds.top;
        }
      }
    }
    state.open=box.open;
  };
  const tools=box.querySelector(".curve-tools"),reset=tools.firstElementChild;
  const canvas=box.querySelector("canvas"),ctx=canvas.getContext("2d"),out=box.querySelector("output");
  const curves=structuredClone(grade?.curves||{});
  let points,drag=null;
  function select(channel) {
    state.channel=channel;
    points=curves[channel]||line();
    for(const b of tools.querySelectorAll("[data-channel]"))
      b.setAttribute("aria-pressed",String(b.dataset.channel===channel));
    draw();
  }
  for(const [channel,color] of Object.entries(colors)) {
    const b=document.createElement("button");
    b.type="button";b.dataset.channel=channel;b.textContent=channel.toUpperCase();
    b.style.color=color;b.onclick=()=>select(channel);tools.insertBefore(b,reset);
  }
  function draw(index=-1) {
    const X=x=>16+x*568,Y=y=>300-y*284;
    ctx.clearRect(0,0,600,316);
    ctx.beginPath();
    for(let i=0;i<=4;i++){
      ctx.moveTo(X(i/4),16);ctx.lineTo(X(i/4),300);
      ctx.moveTo(16,Y(i/4));ctx.lineTo(584,Y(i/4));
    }
    ctx.moveTo(16,300);ctx.lineTo(584,16);
    ctx.strokeStyle="#383d46";ctx.lineWidth=2;ctx.stroke();
    // Same Hermite tangents as cut_color.apply_curves, in Bezier form.
    const slopes=points.slice(1).map(([x,y],i)=>(y-points[i][1])/(x-points[i][0]));
    const tangent=points.map((_,i)=>{
      const a=slopes[i-1],b=slopes[i];
      if(i===0)return b;
      if(i===slopes.length)return a;
      return a*b>0?2*a*b/(a+b):0;
    });
    ctx.beginPath();ctx.moveTo(X(0),Y(points[0][1]));
    for(let i=1;i<points.length;i++){
      const [x,y]=points[i],[u,v]=points[i-1],d=(x-u)/3;
      ctx.bezierCurveTo(X(u+d),Y(v+d*tangent[i-1]),X(x-d),Y(y-d*tangent[i]),X(x),Y(y));
    }
    ctx.strokeStyle=colors[state.channel];ctx.lineWidth=4;ctx.stroke();
    points.forEach(([x,y],i)=>{
      ctx.beginPath();ctx.arc(X(x),Y(y),i===index?11:8,0,2*Math.PI);
      ctx.fillStyle=i===index?ctx.strokeStyle:"#17191d";ctx.fill();ctx.stroke();
    });
    out.value=index<0?"输入 / 输出":points[index].map(v=>Math.round(v*255)).join(" / ");
    reset.disabled=!curves[state.channel]&&points.length===2&&points.every(([x,y])=>x===y);
  }
  function snapshot(){
    if(points.every(([x,y])=>x===y))delete curves[state.channel];
    else curves[state.channel]=points;
    return structuredClone(curves);
  }
  function save(){const value=snapshot();points=value[state.channel]||line();draw();commit(value);}
  reset.onclick=()=>{points=line();save();};
  function coords(e){
    const r=canvas.getBoundingClientRect();
    return [clamp(((e.clientX-r.left)*600/r.width-16)/568),clamp((300-(e.clientY-r.top)*316/r.height)/284)];
  }
  function hit(x,y){
    return points.findIndex(([u,v])=>Math.hypot((x-u)*568,(y-v)*284)<20);
  }
  canvas.oncontextmenu=e=>{
    e.preventDefault();
    const i=hit(...coords(e));
    if(!drag&&i>0&&i<points.length-1){points.splice(i,1);save();}
  };
  canvas.onpointerdown=e=>{
    if(e.button!==0||drag)return;
    const [x,y]=coords(e),before=structuredClone(points);
    let i=hit(x,y);
    if(i<0){
      if(points.length>=16||points.some(([u])=>Math.abs(u-x)<1/255))return;
      i=points.findIndex(([u])=>u>x);
      points.splice(i,0,[x,y]);preview(snapshot());
    }
    drag={id:e.pointerId,i,before};
    canvas.setPointerCapture(e.pointerId);draw(i);
  };
  canvas.onpointermove=e=>{
    if(drag?.id!==e.pointerId)return;
    const [x,y]=coords(e),i=drag.i;
    const left=points[i-1],right=points[i+1];
    points[i]=[left&&right?clamp(x,left[0]+1/255,right[0]-1/255):points[i][0],y];
    draw(i);preview(snapshot());
  };
  canvas.onpointerup=e=>{
    if(drag?.id!==e.pointerId)return;
    const changed=JSON.stringify(points)!==JSON.stringify(drag.before);
    drag=null;
    if(changed)save();else {cancel();draw();}
  };
  canvas.onlostpointercapture=e=>{
    if(drag?.id!==e.pointerId)return;
    points=drag.before;drag=null;snapshot();cancel();draw();
  };
  select(state.channel);
  return box;
}
