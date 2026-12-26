import { api } from "./ws.js?v=10";

const make=(tag,text)=>{
  const node=document.createElement(tag);
  if(text!==undefined)node.textContent=text;
  return node;
};
const tables=new Map();
async function table(id){
  if(!tables.has(id)){
    const request=fetch("/api/looks/"+id+"/preview").then(async r=>{
      if(!r.ok)throw Error("无法读取预设");
      const data=new Uint8Array(await r.arrayBuffer());
      if(data.length!==17**3*3)throw Error("预览数据不完整");
      return data;
    }).catch(e=>{tables.delete(id);throw e;});
    tables.set(id,request);
    if(tables.size>160)tables.delete(tables.keys().next().value);
  }
  return tables.get(id);
}

// Trilinear interpolation of the small preview table. The edit uses the original cube.
function paint(canvas,frame,data,amount){
  const pixels=new ImageData(new Uint8ClampedArray(frame.data),frame.width,frame.height);
  const p=pixels.data;
  if(data && amount)for(let i=0;i<p.length;i+=4){
    const r=p[i]*16/255,g=p[i+1]*16/255,b=p[i+2]*16/255;
    const x=Math.min(15,r|0),y=Math.min(15,g|0),z=Math.min(15,b|0);
    const u=r-x,v=g-y,w=b-z;
    for(let c=0;c<3;c++){
      const k=3*(x+17*y+289*z)+c;
      const plane=n=>((1-u)*data[n]+u*data[n+3])*(1-v)+((1-u)*data[n+51]+u*data[n+54])*v;
      p[i+c]+=amount*((1-w)*plane(k)+w*plane(k+867)-p[i+c]);
    }
  }
  canvas.width=frame.width;canvas.height=frame.height;
  canvas.getContext("2d").putImageData(pixels,0,0);
}
function sample(source,width){
  const canvas=make("canvas");
  const ratio=Math.min(width/source.width,width*.7/source.height);
  canvas.width=Math.max(1,Math.round(ratio*source.width));
  canvas.height=Math.max(1,Math.round(ratio*source.height));
  const ctx=canvas.getContext("2d");
  ctx.drawImage(source,0,0,canvas.width,canvas.height);
  return ctx.getImageData(0,0,canvas.width,canvas.height);
}

export function openLooks(project,caption,apply,initial=1){
  const dialog=make("dialog");
  dialog.className="look-library";
  dialog.setAttribute("aria-label","LUT 预设库");
  dialog.innerHTML=`
    <header><strong>LUT 预设库</strong><input type="search" placeholder="搜索名称或风格" aria-label="搜索预设">
    <button data-manage aria-expanded="false" data-icon="upload">导入 .cube</button>
    <button class="quiet" data-close aria-label="关闭预设库" data-icon="close" data-icon-only title="关闭">✕</button></header>
    <div class="look-import" hidden>
      <label>导入到 <select aria-label="导入分组"></select></label>
      <button data-new data-icon="plus">新建组</button><button data-import data-icon="folder">选择文件</button>
    </div>
    <form hidden><input maxlength="32" placeholder="输入分组名称" aria-label="分组名称" required>
    <button data-icon="plus">创建</button><button type="button" data-cancel data-icon="close">取消</button></form>
    <div class="look-body"><nav aria-label="预设分组"></nav><section>
      <div class="look-focus"><canvas></canvas><div><strong data-name>当前画面</strong>
      <small data-info></small><label>强度 <output></output><input type="range" min="0" max="100" aria-label="预设强度"></label>
      <button data-compare data-icon="compare">按住对比</button></div></div>
      <div class="look-grid"></div>
    </section></div>
    <footer><span role="status"></span><button data-use data-icon="adopt" disabled></button></footer>`;
  document.body.append(dialog);
  const q=s=>dialog.querySelector(s), status=q("footer span"), grid=q(".look-grid");
  const search=q('[type=search]'),strength=q('[type=range]'),use=q("[data-use]");
  const source=document.getElementById("preview");
  const portrait=source.width<source.height;
  grid.classList.toggle("portrait",portrait);
  const full=sample(source,640), small=sample(source,portrait?330:220);
  const favorites=new Set(JSON.parse(localStorage.getItem("motionforge.looks.favorites")||"[]"));
  let data,group=null,chosen,shown,ready,locked=false,observer;
  const favoriteGroup=Symbol();
  strength.value=Math.round(initial*100);
  use.textContent=caption;
  const report=e=>status.textContent=e.message;
  function lock(flag){
    locked=flag;
    for(const node of dialog.querySelectorAll("header input, [data-manage], .look-import, form, .look-body"))node.inert=flag;
    q("[data-close]").disabled=flag && !!data;
    syncControls();
  }
  function syncControls(){
    strength.disabled=compare.disabled=!chosen;
    use.disabled=locked||!chosen||chosen!==ready;
    q("[data-manage]").disabled=!data;
  }
  async function show(item){
    shown=item;ready=null;syncControls();
    q("output").textContent=strength.value+"%";
    q("[data-name]").textContent=q("[data-name]").title=item?.name||"当前画面";
    q("[data-info]").textContent=!item?"当前帧模拟预览":item.source==="slay"?
      "slay · CC BY 4.0 · 使用请署名 slay — slaycamera.com":item.source==="t3mujinpack"?
      "t3mujinpack · MIT · sRGB 适配版":item.group+" · 用户导入";
    try{
      const lut=item?await table(item.id):null;
      if(shown!==item)return;
      paint(q("canvas"),full,lut,+strength.value/100);
      ready=item;syncControls();
    }catch(e){
      if(shown===item){paint(q("canvas"),full,null,0);report(e);}
    }
  }
  function render(){
    if(!dialog.open)return;
    const nav=q("nav");
    nav.replaceChildren();
    const matches=(i,g)=>g===null|| (g===favoriteGroup?favorites.has(i.id):i.group===g);
    function category(g,text){
      const button=make("button",text);
      if(g!==favoriteGroup)button.dataset.icon=g===null?"palette":"folder";
      button.append(make("small",data.items.filter(i=>matches(i,g)).length));
      button.setAttribute("aria-pressed",String(group===g));
      button.onclick=()=>{group=g;search.value="";render();};
      nav.append(button);
    }
    category(null,"全部预设");category(favoriteGroup,"★ 我的收藏");
    nav.append(make("small","社区精选"));
    for(const g of new Set(data.items.map(i=>i.group)))if(!data.groups.includes(g))category(g,g);
    nav.append(make("small","个人分组"));
    for(const g of data.groups)category(g,g);
    grid.replaceChildren();grid.scrollTop=0;
    observer?.disconnect();
    observer=new IntersectionObserver(entries=>{
      for(const entry of entries)if(entry.isIntersecting){
        const canvas=entry.target;observer.unobserve(canvas);
        table(canvas.dataset.id).then(lut=>paint(canvas,small,lut,1)).catch(report);
      }
    },{root:grid,rootMargin:"100px"});
    for(const item of data.items){
      if(!matches(item,group)||![item.name,item.group,item.source].join(" ").toLowerCase().includes(search.value.trim().toLowerCase()))continue;
      const card=make("article"), pick=make("button"), canvas=make("canvas");
      canvas.dataset.id=item.id;
      pick.append(canvas,make("span",item.name));pick.title=item.name;
      pick.setAttribute("aria-pressed",String(item===chosen));
      pick.onclick=()=>{
        chosen=item;status.textContent="";show(item);
        for(const b of grid.querySelectorAll("article>button:first-child"))b.setAttribute("aria-pressed",String(b===pick));
      };
      const star=make("button",favorites.has(item.id)?"★":"☆");
      star.setAttribute("aria-label","收藏 "+item.name);
      star.setAttribute("aria-pressed",String(favorites.has(item.id)));
      star.onclick=()=>{
        if(favorites.has(item.id))favorites.delete(item.id);else favorites.add(item.id);
        localStorage.setItem("motionforge.looks.favorites",JSON.stringify([...favorites]));
        const scroll=grid.scrollTop;render();grid.scrollTop=scroll;
      };
      card.append(pick,star);grid.append(card);observer.observe(canvas);
    }
    if(!grid.childElementCount)grid.append(make("p",search.value?"没有匹配的预设":group===favoriteGroup?"点击预设上的星标收藏":"本组暂无预设，可批量导入 .cube"));
    if(chosen && !grid.querySelector("article>button:first-child[aria-pressed=true]")){
      chosen=null;show(null);
    }
    syncControls();
    status.textContent="";status.title="";
  }
  const targetGroup=q(".look-import select"),manage=q("[data-manage]");
  async function refresh(){
    data=await api("looks");
    targetGroup.replaceChildren(...data.groups.map(name=>new Option(name,name)));
    if(data.groups.includes(group))targetGroup.value=group;
    chosen=null;show(null);render();
  }
  manage.onclick=()=>{
    const bar=q(".look-import");
    bar.hidden=!bar.hidden;
    manage.setAttribute("aria-expanded",String(!bar.hidden));
    if(bar.hidden)q("form").hidden=true;
    else if(data.groups.includes(group))targetGroup.value=group;
  };
  q("[data-new]").onclick=()=>{q("form").hidden=false;q("form input").focus();};
  q("[data-cancel]").onclick=()=>q("form").hidden=true;
  q("form").onsubmit=async e=>{
    e.preventDefault();if(locked)return;
    lock(true);
    try{
      group=(await api("looks/group",{name:q("form input").value})).group;
      q("form").hidden=true;q("form").reset();search.value="";await refresh();
    }catch(e){report(e);}finally{lock(false);}
  };
  q("[data-import]").onclick=()=>{
    const input=make("input");input.type="file";input.accept=".cube";input.multiple=true;
    const target=targetGroup.value;
    input.onchange=async()=>{
      let added=0,skipped=0;
      const errors=[];lock(true);
      try{
        for(const file of input.files){
          status.textContent="正在导入 "+file.name;
          try{
            const res=await fetch("/api/looks/import?"+new URLSearchParams({group:target,name:file.name}),{method:"POST",body:file});
            const result=await res.json();
            if(!res.ok)throw Error(result.detail);
            if(result.duplicate)skipped++;else added++;
          }catch(e){errors.push(file.name+" "+e.message);}
        }
        group=target;search.value="";await refresh();
        status.textContent="已导入 "+added+" 款 · 重复 "+skipped+" 款"+(errors.length?" · 失败 "+errors.length+" 款 "+errors[0]:"");
        status.title=errors.join("\n");
      }catch(e){report(e);}finally{lock(false);}
    };
    input.click();
  };
  use.onclick=async()=>{
    if(use.disabled||!chosen||locked)return;
    lock(true);
    try{
      const result=await api("looks/"+chosen.id+"/apply",{},project.projectId);
      await apply(result.path,+strength.value/100);
      dialog.close();
    }catch(e){report(e);}finally{lock(false);}
  };
  search.oninput=()=>{if(data)render();};
  strength.oninput=()=>show(chosen);
  const compare=q("[data-compare]");
  compare.onpointerdown=e=>{compare.setPointerCapture(e.pointerId);show(null);};
  compare.onlostpointercapture=()=>show(chosen);
  compare.onkeydown=e=>{
    if(e.key===" "||e.key==="Enter"){e.preventDefault();if(!e.repeat)show(null);}
  };
  compare.onkeyup=e=>{if(e.key===" "||e.key==="Enter")show(chosen);};
  compare.onblur=()=>{if(!shown && chosen)show(chosen);};
  dialog.oncancel=e=>{if(locked && data)e.preventDefault();};
  q("[data-close]").onclick=()=>dialog.close();
  dialog.onclose=()=>{observer?.disconnect();dialog.remove();};
  dialog.showModal();show(null);lock(true);
  status.textContent="正在加载预设…";
  refresh().catch(report).finally(()=>lock(false));
}
