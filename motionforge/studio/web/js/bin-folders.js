import {action as styleAction} from "./actions.js";
import {projectId} from "./ws.js?v=9";
import {releaseStrip, stripArt} from "./strip.js?v=3";

const $ = id => document.getElementById(id);
const binType = "application/x-motion-bin";
const originals = new Map();
export const binAsset = key => originals.get(key);

function button(text, click) {
  const el = document.createElement("button");
  el.type = "button";
  el.textContent = text;
  el.onclick = click;
  return styleAction(el,text);
}

// Capture drag handles synchronously. Chromium exposes directory entries in batches.
async function collect(entries, prefix="", files=[]) {
  for (const entry of entries) {
    if (entry.isFile) {
      files.push([await new Promise((ok, fail) => entry.file(ok, fail)), prefix]);
    } else if (entry.isDirectory) {
      const reader = entry.createReader();
      for (;;) {
        const batch = await new Promise((ok,fail) => reader.readEntries(ok,fail));
        if (!batch.length) break;
        await collect(batch, prefix + entry.name + "/", files);
      }
    }
  }
  return files;
}

export function binFolders(api, library, url, draw) {
  const panel = library.closest(".cut-bin"), path = $("bin-path"), message = $("bin-message");
  const dialog = $("bin-dialog"), name = $("bin-name"), stop = $("bin-stop");
  let folders = [], rows = [], removed = [], folder = "", busy = false, request, cancelled = false, highlight;
  let trash = false, refreshId=0, mediaSignature;
  function info(text, error=false) {
    message.classList.toggle("error",error);
    message.textContent = text;
  }
  function clear() {
    highlight?.classList.remove("bin-over");
    highlight = null;
  }
  function preview(art, items) {
    const samples = items.filter(row => !row.unavailable && row.kind !== "audio").slice(0,4);
    art.setAttribute("aria-hidden","true");
    if (samples.length) {
      art.dataset.count = samples.length;
      for (const row of samples) {
        const img = new Image();
        img.loading = "lazy";
        img.alt = "";
        img.draggable = false;
        img.onerror = () => {
          img.remove();
          art.dataset.count = art.childElementCount;
          if (!art.childElementCount) art.textContent = "暂无预览";
        };
        img.src = url(row,{thumb:true});
        art.append(img);
      }
      return;
    }
    const audio = items.find(row => row.kind === "audio" && !row.unavailable && row.duration);
    if (audio) {
      art.textContent = "音频";
      stripArt(art,{type:"audio",url:url(audio),src:audio.src},{},audio.duration);
    } else art.textContent = items.length ? "暂无预览" : "空";
  }
  function render(next, showRemoved=false) {
    folder = next;
    trash = showRemoved && removed.length > 0;
    const prefix = folder ? folder+"/" : "";
    const visible = trash ? removed : rows.filter(x => x.folder === folder);
    const children = trash ? [] : folders.filter(f => f.startsWith(prefix) && !f.slice(prefix.length).includes("/"));
    $("source-total").textContent = (trash || folder ? visible.length : rows.length) + " 项";
    path.replaceChildren();
    function crumb(label, target) {
      const el = button(label,() => render(target));
      el.dataset.icon = "folder";
      delete el.dataset.iconOnly;
      el.dataset.folder = target;
      el.title = target || "素材根目录";
      path.append(el);
    }
    if(trash){
      const back=button("素材库",()=>render(folder));
      back.dataset.icon="back";
      back.title="返回素材库";
      back.setAttribute("aria-label",back.title);
      path.append(back);
    }else crumb("全部素材","");
    let current = "";
    for (const piece of !trash && folder ? folder.split("/") : []) {
      current = current ? current+"/"+piece : piece;
      path.append("›");
      crumb(piece,current);
    }
    if (removed.length) {
      const toggle = button("已移除 "+removed.length, () => render(folder,true));
      toggle.className = "bin-trash";
      toggle.setAttribute("aria-pressed",String(trash));
      toggle.disabled = trash;
      toggle.title = trash ? "已移除的素材" : "查看并恢复已移除素材";
      path.append(toggle);
    }
    path.scrollLeft = trash ? 0 : path.scrollWidth;
    releaseStrip(library);
    library.replaceChildren();
    library.scrollTop = 0;
    for (const child of children) {
      const tile = document.createElement("div");
      tile.className = "bin-folder";
      tile.dataset.folder = child;
      const open = button("",() => render(child));
      open.className = "bin-item";
      open.title = child;
      const items = rows.filter(x => x.folder===child || x.folder.startsWith(child+"/"));
      open.innerHTML = '<div class="bin-art"></div><span></span><small></small>';
      preview(open.firstElementChild,items);
      open.querySelector("span").textContent = child.slice(prefix.length);
      open.querySelector("small").textContent = items.length+" 项";
      const more = button("···", () => edit(child));
      more.title = "重命名或删除空文件夹";
      more.className = "folder-more";
      tile.oncontextmenu = e => { e.preventDefault(); edit(child); };
      tile.append(open,more);
      library.append(tile);
    }
    draw(visible,trash);
    if (!library.childElementCount) {
      const empty = button("拖入素材或点击导入", () => $("bin-files").click());
      empty.className = "bin-empty";
      library.append(empty);
    }
  }
  async function refresh(next=folder, showRemoved=trash) {
    const id=++refreshId;
    $("source-refresh").disabled = true;
    try {
      const data = await api("source-bin");
      if(id!==refreshId)return;
      ({folders, items: rows, removed=[]} = data);
      originals.clear();
      for (const row of [...rows,...removed]) if (row.src && row.kind==="video" && !row.unavailable) {
        originals.set(row.id,{id:row.id,type:"video",src:row.src,fps:row.fps,duration:row.duration,url:url(row,{raw:true})});
      }
      render(folders.includes(next) ? next : "",showRemoved);
    } catch (e) { if(id===refreshId)info(e.message,true); }
    finally { if(id===refreshId)$("source-refresh").disabled = false; }
  }
  async function change(command) {
    if (busy) return false;
    busy = true;
    try {
      const scroll = library.scrollTop;
      await api("source-bin",command);
      info(command.op==="remove" ? "已移除，原文件和时间线保留" : command.op==="restore" ? "已恢复素材" : "已更新素材库");
      await refresh();
      library.scrollTop = scroll;
      return true;
    } catch(e) { info(e.message,true); return false; }
    finally { busy = false; }
  }
  function edit(child) {
    if (busy || dialog.open) return;
    const parent = folder;
    $("bin-title").textContent = child ? "管理文件夹" : "新建文件夹";
    $("bin-delete").hidden = !child;
    name.value = child ? child.split("/").at(-1) : "新建文件夹";
    dialog.returnValue = "cancel";
    dialog.onclose = () => {
      if (dialog.returnValue==="delete") void change({op:"delete",folder:child});
      if (dialog.returnValue==="save") void change({op:child?"rename":"create",folder:child||parent,name:name.value.trim()});
    };
    dialog.showModal();
    name.select();
  }
  name.onkeydown = e => {
    if (e.key==="Enter" && !e.isComposing) { e.preventDefault();dialog.close("save"); }
  };
  function upload(file, target, label) {
    return new Promise((resolve,reject) => {
      const query = new URLSearchParams({filename:file.name,folder:target});
      if (projectId !== null) query.set("project",projectId);
      const xhr = request = new XMLHttpRequest();
      xhr.open("POST","/api/source-bin/import?"+query);
      xhr.setRequestHeader("Content-Type","application/octet-stream");
      xhr.responseType = "json";
      xhr.upload.onprogress = e => info(label+" · "+Math.floor(e.loaded/Math.max(1,file.size)*100)+"%");
      xhr.onload = () => xhr.status===200 ? resolve(xhr.response) : reject(Error(xhr.response?.detail || "导入失败"));
      xhr.onabort = xhr.onerror = () => reject(Error("上传中断"));
      xhr.send(file);
    });
  }
  async function importBatch(input, target) {
    if (busy) return;
    busy = true;
    cancelled = false;
    stop.hidden = false;
    $("bin-import").disabled = $("bin-mkdir").disabled = $("bin-directory-open").disabled = true;
    let added=0, duplicate=0;
    const errors=[];
    info("正在读取素材…");
    try {
      const files = await input;
      if (!files.length) throw Error("没有找到文件");
      for (const [i,[file,sub]] of files.entries()) {
        if (cancelled) break;
        const label = (i+1)+"/"+files.length+" "+file.name;
        const dest = [target,sub.replace(/\/$/,"")].filter(Boolean).join("/");
        try {
          if (!/\.(mp4|mov|m4v|webm|mkv|avi|mxf|mts|wav|mp3|m4a|aac|flac|ogg|opus|aiff?|png|jpe?g|webp|bmp|gif|tiff)$/i.test(file.name)) throw Error("不支持此格式");
          info(label);
          const result = await upload(file,dest,label);
          if (result.duplicate) duplicate++; else added++;
        } catch(e) { if (!cancelled) errors.push(file.name+" · "+e.message); }
      }
    } catch(e) { errors.push(e.message); }
    finally {
      stop.hidden = true;
      request = null;
      message.title = errors.join("\n");
      info([cancelled?"已取消":"", "导入 "+added+" 项",duplicate?"重复 "+duplicate+" 项":"",
        errors.length?"跳过 "+errors.length+" 项 · "+errors[0]:""].filter(Boolean).join(" · "),!!errors.length);
      await refresh(target,false);
      busy = false;
      $("bin-import").disabled = $("bin-mkdir").disabled = $("bin-directory-open").disabled = false;
    }
  }
  stop.onclick = () => { cancelled=true;request?.abort(); };
  $("bin-import").onclick = () => $("bin-files").click();
  $("bin-directory-open").onclick = () => $("bin-directory").click();
  $("bin-mkdir").onclick = () => edit();
  $("source-refresh").onclick = () => refresh();
  for (const input of [$("bin-files"),$("bin-directory")]) input.onchange = () => {
    const files = Array.from(input.files, f => [f,f.webkitRelativePath?.split("/").slice(0,-1).join("/") || ""]);
    input.value = "";
    if (files.length) void importBatch(files,folder);
  };
  panel.addEventListener("dragover", e => {
    const external = e.dataTransfer.types.includes("Files");
    if (!external && !e.dataTransfer.types.includes(binType)) return;
    e.preventDefault();
    clear();
    if (busy) return;
    highlight = e.target.closest("[data-folder]") || (external ? library : null);
    highlight?.classList.add("bin-over");
    e.dataTransfer.dropEffect = highlight ? external?"copy":"move" : "none";
  });
  panel.addEventListener("dragleave", e => {if (!panel.contains(e.relatedTarget)) clear();});
  document.addEventListener("dragend",clear);
  panel.addEventListener("drop", e => {
    clear();
    e.preventDefault();
    if (busy) return;
    const target = e.target.closest("[data-folder]")?.dataset.folder;
    const dt = e.dataTransfer;
    if (dt.types.includes("Files")) {
      const entries = Array.from(dt.items, item=>item.webkitGetAsEntry?.()).filter(Boolean);
      void importBatch(entries.length ? collect(entries) : Array.from(dt.files,f=>[f,""]),target ?? folder);
    } else if (target !== undefined && target !== folder && dt.types.includes(binType)) {
      void change({op:"move",key:dt.getData(binType),folder:target});
    }
  });
  function sync(spec) {
    const ids=new Set(), seen=new Set();
    function visit(cid) {
      if(seen.has(cid))return;
      seen.add(cid);
      for(const layer of spec.compositions[cid].layers) {
        if(layer.type==="video"||layer.type==="image")ids.add(layer.assetId);
        if(layer.type==="precomp")visit(layer.compId);
      }
    }
    visit("main");
    for(const track of spec.audio?.tracks||[])ids.add(track.assetId);
    const signature=JSON.stringify([...ids].map(id=>[id,spec.assets[id].src,spec.assets[id].sourceKey]));
    if(signature===mediaSignature)return;
    mediaSignature=signature;
    void refresh();
  }
  return {sync,file:id=>[...rows,...removed].find(row=>row.id===id||row.assetIds?.includes(id))?.name,
    membership:(key,restore)=>change({op:restore?"restore":"remove",key})};
}
