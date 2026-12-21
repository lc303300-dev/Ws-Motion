// Points represent normalized output time and instantaneous source seconds per second.
// Integrate each linear speed ramp into a cubic timeRemap segment. Skia, the GPU
// player and export already evaluate these absolute timeline -> source keys.
const round=n=>Number(n.toFixed(9));
const close=(a,b)=>Math.abs(a-b)<1e-6;
export const average=points=>points.slice(1).reduce((sum,[x,v],i)=>{
  const [x0,v0]=points[i];
  return sum+(x-x0)*(v+v0)/2;
},0);

export function timedLayer(layer,start,end,source,points){
  const next={...layer,in:start,out:end};
  delete next.timeRemap;
  if(points.length===2&&close(points[0][1],points[1][1])){
    next.mediaStart=round(source);
    next.playbackRate=round(points[0][1]);
    return next;
  }
  delete next.mediaStart;
  delete next.playbackRate;
  const len=end-start;
  let v=source;
  next.timeRemap={k:points.map(([x,speed],i)=>{
    const key={t:round(start+x*len),v:round(v)};
    if(i+1<points.length){
      const [x2,speed2]=points[i+1],mean=(speed+speed2)/2;
      key.ease="cubic(0.333333333,"+round(speed/(3*mean))+",0.666666667,"+round(1-speed2/(3*mean))+")";
      v+=(x2-x)*len*mean;
    }
    return key;
  })};
  return next;
}

export function speedPoints(layer){
  const rate=layer.playbackRate??1;
  if(layer.loop||rate<=0)return null;
  if(!layer.timeRemap)return [[0,rate],[1,rate]];
  const {k,loop}=layer.timeRemap,first=layer.in??0,last=layer.out;
  if(loop||k.length<2||!close(k[0].t,first)||!close(k.at(-1).t,last))return null;
  const points=[];
  let right;
  for(let i=0;i<k.length-1;i++){
    const a=k[i],b=k[i+1],mean=(b.v-a.v)/(b.t-a.t);
    if(!a.ease?.startsWith("cubic(0.333333333,")||mean<=0)return null;
    const [,y1,x2,y2]=a.ease.slice(6,-1).split(",").map(Number);
    const left=mean*3*y1;
    if(!close(x2,2/3)||left<=0||(i&&Math.abs(left-right)>.0001))return null;
    right=mean*3*(1-y2);
    if(right<=0||Math.abs((left+right)/2-mean)>.0001)return null;
    points.push([(a.t-first)/(last-first),left]);
  }
  points.push([1,right]);
  return points;
}

export function portionOfRamp(layer,a,b){
  const points=speedPoints(layer);
  if(!points)throw Error("此时间重映射请在 Motion 中修剪");
  const start=layer.in??0,len=layer.out-start;
  const x1=(a-start)/len,x2=(b-start)/len;
  function sample(x){
    const i=Math.max(1,points.findIndex(([u])=>u>=x));
    const [u,v]=points[i-1],[w,z]=points[i];
    return v+(z-v)*(x-u)/(w-u);
  }
  const range=(l,r)=>[[l,sample(l)],...points.filter(([x])=>x>l+1e-8&&x<r-1e-8),[r,sample(r)]]
    .map(([x,v])=>[(x-l)/(r-l),v]);
  const offset=x1>0?(a-start)*average(range(0,x1)):0;
  return timedLayer(layer,a,b,layer.timeRemap.k[0].v+offset,range(x1,x2));
}
