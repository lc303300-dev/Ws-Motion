import {portionOfRamp} from "./cut-retime.js";
// Timeline edits stay in one undo step, including multi-track selections.
const round = n => Number(n.toFixed(9));
const layersPath="/compositions/main/layers";
const patch=(path,value)=>({op:"replace",path,value});
const collections = spec => [
  ["layer",layersPath,spec.compositions.main.layers],
  ["audio","/audio/tracks",spec.audio?.tracks||[]],
  ["fx","/adjustments",spec.adjustments||[]]
];

export function entries(spec){
  const result=new Map();
  for(const [kind,,items] of collections(spec)){
    for(const item of items){
      const start=item.in??item.start??0;
      const end=kind==="audio"?round(start+item.dur):item.out??item.end??spec.meta.duration;
      const key=kind+":"+item.id;
      result.set(key,{kind,key,item,start,end});
    }
  }
  return result;
}

function portion(row,a,b){
  const {kind,item,start,end}=row;
  if(kind==="fx")return {...item,start:a,end:b};
  if(kind==="audio"){
    const dur=round(b-a);
    return {...item,start:a,dur,mediaStart:round((item.mediaStart??0)+a-start),
      fadeIn:a===start?Math.min(dur,item.fadeIn??0):0,
      fadeOut:b===end?Math.min(dur,item.fadeOut??0):0};
  }
  const part={...item,in:a,out:b};
  if(item.type==="video"){
    if(item.timeRemap)return portionOfRamp(item,a,b);
    if(item.loop||(item.playbackRate??1)<=0)throw Error("此变速片段请在 Motion 中修剪");
    part.mediaStart=round((item.mediaStart??0)+(a-start)*(item.playbackRate??1));
  }
  return part;
}

function pack(layers,duration){
  const track=layers.filter(l=>l.type==="video"&&l.enabled!==false).sort((a,b)=>(a.in??0)-(b.in??0));
  let cursor=0;
  const positions=new Map();
  for(const l of track){
    const start=l.in??0, end=round(cursor+(l.out??duration)-start);
    if(end>duration+1e-7||l.parent||l.timeRemap||JSON.stringify(l).includes('"k":')||
       layers.some(other=>other.parent===l.id))throw Error("主轨磁吸仅支持独立静态镜头");
    positions.set(l,{...l,in:cursor,out:end});
    cursor=end;
  }
  return layers.map(l=>positions.get(l)??l);
}

export function magneticDrag(spec,ops){
  const layers=spec.compositions.main.layers.slice();
  for(const op of ops){
    const [,index,prop]=op.path.match(/^\/compositions\/main\/layers\/(\d+)\/(in|out|mediaStart)$/);
    layers[index]={...layers[index],[prop]:op.value};
  }
  return [patch(layersPath,pack(layers,spec.meta.duration))];
}

export function editSelection(spec,rows,selection,action,time,magnet){
  const ops=[],after=new Set();
  const playable=l=>l.type==="video"&&l.enabled!==false;
  for(const [kind,path,items] of collections(spec)){
    let changed=false,mainChange=false;
    const updated=[];
    for(const item of items){
      const key=kind+":"+item.id;
      const row=rows.get(key);
      if(!selection.has(key)||!row){updated.push(item);continue;}
      if(action!=="delete" && !(row.start<time&&time<row.end)){
        updated.push(item);continue;
      }
      if(kind==="layer"&&items.some(l=>l.parent===item.id))
        throw Error("有子图层的片段请在 Motion 中编辑");
      if(kind==="layer"&&playable(item))mainChange=true;
      changed=true;
      if(action==="delete")continue;
      if(action!=="left")updated.push(portion(row,row.start,time));
      if(action!=="right"){
        const part=portion(row,time,row.end);
        if(action==="split"){
          const id=crypto.randomUUID();
          part.id=kind==="layer"&&item.type==="text"?"caption-"+id:id;
        }
        updated.push(part);
        after.add(kind+":"+part.id);
      }else after.add(key);
    }
    if(changed)ops.push(patch(path,magnet&&mainChange&&action!=="split"?
      pack(updated,spec.meta.duration):updated));
  }
  if(!ops.length)throw Error(action==="delete"?"请先选中片段":"播放头需位于目标片段内部");
  return {ops,after};
}

