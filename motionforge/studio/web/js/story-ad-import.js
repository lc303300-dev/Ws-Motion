import {icon} from "./actions.js";

// A script can only resolve files selected by the author in this picker. Never fetch its paths.
function findScript(files){
  if(files.length===1)return files[0];
  for(const name of ["视频脚本.json","剪辑点.csv","视频脚本.md"]){
    const found=files.filter(f=>f.name===name);
    if(found.length===1)return found[0];
    if(found.length>1)throw Error("这里有多个制作包，请只选择其中一份的文件夹。");
  }
  throw Error("没有找到视频脚本或剪辑点表。可以改用「分镜文件」单独打开导演稿。");
}
function matchFiles(script,files,sources){
  const folder=script.webkitRelativePath?.split("/").slice(0,-1)||[];
  if(/^06[_-]时间线$/u.test(folder.at(-1)))folder.pop();
  const paths=new Map(files.filter(f=>f.webkitRelativePath).map(f=>[f.webkitRelativePath,f]));
  const matches=[];
  for(const source of sources){
    const file=paths.get([...folder,source.path].join("/"));
    if(file)matches.push({file,slot:source.id});
  }
  return matches;
}
export function adImport(ctx){
  const {model,name,draft,stamp,el,button,modal,pop,api,read,label,rowButtons,message,lock}=ctx;
  const fields=modal("导入到「"+name+"」");
  pop.dataset.ad="import";
  const area=el("div","ad-import");
  const ready=()=>pop.open&&fields.isConnected&&ctx.active();
  const fps=el("input");fps.type="number";fps.min=1;fps.max=240;fps.step="any";fps.value=model.ad.fps;
  let source,number=0;
  const confirm=async({text,rate,matched})=>{
    if(!ready())return;
    const params=new URLSearchParams({...stamp,project:read().project,episode:name,kind:"reference",production:"ad",purpose:"pack"});
    const files=matched.map(({file,slot})=>({slot,size:file.size,name:file.name}));
    const header=JSON.stringify({text,fps:rate,files})+"\n";
    lock(true);message("正在写入分镜和用图…");
    try{
      const body=new Blob([header,...matched.map(v=>v.file)],{type:"application/octet-stream"});
      const response=await fetch("/api/story/drama/import?"+params,{method:"POST",body});
      const info=await response.json();
      if(!response.ok)throw Error(typeof info.detail==="string"?info.detail:"导入未完成，请检查文件。");
      pop.close();
      await ctx.imported();
      ctx.show("已导入分镜和 "+info.added.length+" 张图"+(info.skipped.length?"，另有 "+info.skipped.length+" 张图片损坏或格式不符":"。"),!!info.skipped.length);
    }catch(e){message(e.message,true);}
    finally{lock(false);}
  };
  async function preview(){
    const task=++number;
    if(!source||!ready())return;
    try{
      message("");area.replaceChildren(el("p","","正在读取镜号、时间和用图…"));
      const script=findScript(source);
      if(script.size>16*1024*1024)throw Error("脚本过大，请选择制作包里的视频脚本或剪辑点表。");
      const text=await script.text(),rate=Number(fps.value);
      if(!(rate>0&&rate<=240))throw Error("请填写 1 到 240 之间的帧率。");
      const {plan,files,frames}=await api("story/ad/read",{text,fps:rate});
      if(!ready()||task!==number)return;
      const matched=matchFiles(script,source,files);
      const count=plan.rows.filter(r=>r.mode==="video").length,left=files.length-matched.length;
      const size=matched.reduce((total,item)=>total+item.file.size,0);
      const summary=[plan.rows.length+" 镜",count+" 组视频",Number((frames/plan.fps).toFixed(3))+" 秒",plan.fps+" fps",plan.shotRatio].filter(Boolean);
      area.replaceChildren(el("strong","",script.name),el("p","",summary.join(" · ")));
      if(files.length)area.append(el("p","","已匹配 "+matched.length+" / "+files.length+" 张图"+(left?"，缺图会留下同名空卡，之后可批量拖入。":"。")));
      const extra=el("details");
      extra.append(el("summary","","核对镜号和文件"));
      const list=el("div","ad-import-list");
      const paths=new Map(files.map(v=>[v.id,v.path]));
      for(const r of plan.rows)list.append(el("p","",[r.code,r.title,r.frames+" 帧",...r.refs.map(k=>paths.get(k))].join(" · ")));
      extra.append(list);area.append(extra);
      if(size>1024**3)throw Error("引用的图片合计超过 1 GB。请先选择分镜文件导入，再分批补图。");
      const ok=icon(button("导入分镜",()=>confirm({text,rate,matched}),"primary"),"upload");
      area.append(rowButtons(button("取消",()=>pop.close()),ok));
    }catch(e){
      if(ready()&&task===number){area.replaceChildren();message(e.message,true);}
    }
  }
  fps.onchange=preview;
  fps.oninput=()=>{number++;area.replaceChildren();};
  const pick=folder=>{
    const input=el("input");input.type="file";input.hidden=true;
    if(folder)input.webkitdirectory=true;else input.accept=".md,.txt,.json,.csv";
    input.onchange=()=>{if(input.files.length&&ready()){source=Array.from(input.files);preview();}};
    fields.append(input);input.click();
  };
  const script=icon(button("创意稿",ctx.importFile,"d-ghost","Word、Markdown 或纯文本"),"script");
  const single=icon(button("分镜文件",()=>pick(false),"d-ghost","带镜号和时间的导演稿、剪辑点表或视频脚本"),"slate");
  const folder=icon(button("制作包文件夹",()=>pick(true),"primary","视频脚本与引用图片一起导入"),"folder");
  const occupied=!!(draft||model.ad.rows.length);
  single.disabled=folder.disabled=occupied;
  fields.append(rowButtons(script,single,folder));
  if(occupied)fields.append(el("p","","已有分镜或分镜草稿，导入另一份请先新建广告片。创意稿可以单独打开。"));
  else fields.append(el("p","","只有文稿可选「创意稿」。有镜号和时间的导演稿、CSV 或 JSON 可直接排成分镜。制作包只导入脚本引用的图片。"),
    label("源帧率（脚本内有帧率时以脚本为准）",fps),area);
}
