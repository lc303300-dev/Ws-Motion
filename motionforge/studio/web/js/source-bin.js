import { projectId } from "./ws.js?v=9";
import { binFolders } from "./bin-folders.js?v=4";
import { confirmDelete } from "./confirm.js";

const $ = id => document.getElementById(id);
const fixed = t => t.toFixed(3);
const mediaTypes = {
  video: ["视频", "M5 5h9a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2ZM16 10l5-3v10l-5-3"],
  image: ["图片", "M5 3h14a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2ZM3 17l5-5 4 4 4-5 5 6M15 7.5a1.5 1.5 0 1 1-3 0 1.5 1.5 0 1 1 3 0"],
  audio: ["音频", "M3 10v4m4.5-8v12M12 3v18m4.5-13v8M21 10v4"]
};
function url(row, args = {}) {
  const params = new URLSearchParams({stamp:row.stamp, ...args});
  if (projectId !== null) params.set("project",projectId);
  return "/api/sources/" + row.id + "?" + params;
}

// Source marks stay independent of the composition and its playhead.
export function sourceBin(api, pause) {
  const library = $("cut-library"), dialog = $("source-preview"), video = $("source-video");
  const image = $("source-frame"), slider = $("source-position"), use = $("source-use");
  const playback = $("source-play"), intervalLabel = $("source-range");
  function setPlaying(playing) {
    const label = playing ? "暂停" : "播放";
    playback.title = label+" (空格)";
    playback.setAttribute("aria-label",label);
    playback.querySelector("path").setAttribute("d",playing ? "M6 5h4v14H6zM14 5h4v14h-4z" : "M7 4.5 19 12 7 19.5Z");
  }
  const marks = new Map(), chip = $("source-selection");
  let source, mark, base = 0, timer, request = 0, selection = "";
  const rate = () => source.fps || 100;
  const seconds = () => mark.frame / rate();
  const range = () => fixed(mark.start/rate()) + " – " + fixed(Math.min(source.duration,mark.end/rate())) + " s";
  function display() {
    slider.value = mark.frame;
    $("source-clock").textContent = fixed(seconds()) + " / " + fixed(source.duration) + " s";
    intervalLabel.hidden = mark.start===0 && mark.end===Number(slider.max)+1;
    if (!intervalLabel.hidden) intervalLabel.textContent = "选段 " + range();
  }
  function stop() {
    request++;
    clearTimeout(timer);
    video.onended = video.ontimeupdate = null;
    video.pause();
    video.removeAttribute("src");
    video.load();
    video.hidden = true;
    image.hidden = source?.kind === "audio";
    setPlaying(false);
  }
  function seek(frame,delay = 0) {
    stop();
    mark.frame = Math.max(0,Math.min(Number(slider.max),Math.round(frame)));
    display();
    if (source.kind === "video") {
      timer = setTimeout(() => { image.src = url(source,{t:seconds()}); },delay);
    }
  }
  async function play() {
    if (!video.hidden) { seek(mark.frame); return; }
    clearTimeout(timer);
    const token = ++request;
    const audio = source.kind === "audio";
    base = audio ? 0 : seconds();
    video.src = audio ? url(source) : url(source,{t:base,play:true});
    if (audio) video.currentTime = seconds();
    video.hidden = false;
    image.hidden = true;
    setPlaying(true);
    video.ontimeupdate = () => {
      mark.frame = Math.min(Number(slider.max),Math.floor((base+video.currentTime)*rate()));
      display();
    };
    video.onended = () => {
      const next = Math.round((base + 8)*rate());
      if (audio || next > Number(slider.max)) seek(Number(slider.max));
      else { seek(next); void play(); }
    };
    try { await video.play(); }
    catch {
      if (token !== request) return;
      seek(mark.frame);
      intervalLabel.hidden = false;
      intervalLabel.textContent = "播放失败，可拖动查看原帧";
    }
  }
  function open(row) {
    pause();
    source = row;
    const total = Math.max(1,Math.ceil((row.duration || 0)*rate()-1e-6));
    if (!marks.has(row.id)) marks.set(row.id,{frame:0,start:0,end:total});
    mark = marks.get(row.id);
    $("source-name").textContent = row.name;
    $("source-name").title = row.relative;
    $("source-rate").textContent = row.fps ? Number(row.fps.toFixed(2))+" fps" : "";
    slider.max = total-1;
    slider.step = 1;
    stop();
    image.removeAttribute("src");
    const still = row.kind === "image";
    for (const el of [slider,$("source-clock"),dialog.querySelector(".source-transport"),$("source-reset")]) el.hidden = still;
    intervalLabel.hidden = true;
    use.title = still ? "图片交给 Agent" : "选段交给 Agent";
    use.setAttribute("aria-label",use.title);
    if (still) image.src = url(row);
    else seek(mark.frame);
    dialog.showModal();
  }
  $("source-close").onclick = () => dialog.close();
  dialog.onclose = stop;
  slider.oninput = () => seek(Number(slider.value),80);
  $("source-minus").onclick = () => seek(mark.frame-1);
  $("source-plus").onclick = () => seek(mark.frame+1);
  playback.onclick = play;
  $("source-reset").onclick = () => { mark.start = 0; mark.end = Number(slider.max)+1; seek(0); };
  dialog.onkeydown = e => {
    if (source.kind === "image") return;
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.code==="KeyI" || e.code==="KeyO") {
      e.preventDefault();
      if (e.code==="KeyI") {
        mark.start = mark.frame;
        if (mark.end <= mark.start) mark.end = Number(slider.max)+1;
      } else {
        mark.end = mark.frame+1;
        if (mark.start >= mark.end) mark.start = 0;
      }
      display();
      return;
    }
    const id = {ArrowLeft:"minus",ArrowRight:"plus",Space:"play"}[e.code];
    if (id) { e.preventDefault(); $("source-"+id).click(); }
  };
  use.onclick = () => {
    const interval = source.duration ? " · " + range() : "";
    selection = "候选素材 " + source.relative + interval + (source.duration ? "（不含出点）" : "");
    chip.textContent = source.name + interval + " ×";
    chip.dataset.key = source.id;
    chip.hidden = false;
    dialog.close();
  };
  chip.onclick = () => { selection = ""; chip.hidden = true; };
  const folders = binFolders(api,library,url,(rows,removed) => {
      for (const row of rows) {
        const b = document.createElement("button"), art = document.createElement("div");
        b.className = "bin-item";
        b.title = row.relative;
        b.draggable = !removed && !row.unavailable;
        b.ondragstart = e => {
          const mark = marks.get(row.id);
          e.dataTransfer.effectAllowed = "copyMove";
          e.dataTransfer.setData("application/x-motion-bin",row.id);
          if (row.kind !== "video") return;
          e.dataTransfer.setData("application/x-motion-source",JSON.stringify({key:row.id,name:row.name,
            start:mark ? mark.start/row.fps : 0, end:mark ? Math.min(row.duration,mark.end/row.fps) : row.duration}));
        };
        b.disabled = !!row.unavailable || removed;
        art.className = "bin-art";
        if (row.unavailable || row.kind === "audio") art.textContent = row.unavailable ? "无法预览" : "音频";
        else {
          const img = new Image();
          img.draggable = false;
          img.alt = "";
          img.loading = "lazy";
          img.src = url(row,{thumb:true});
          art.append(img);
        }
        if (row.assetIds?.length) {
          const badge = document.createElement("span");
          badge.className = "bin-in-use";
          badge.textContent = "使用中";
          art.append(badge);
        }
        const [type, path] = mediaTypes[row.kind];
        const stamp = document.createElement("small");
        stamp.className = "bin-type";
        stamp.title = type;
        if (row.duration)
          stamp.textContent = Math.floor(row.duration/60) + ":" + String(Math.floor(row.duration%60)).padStart(2,"0");
        stamp.insertAdjacentHTML("beforeend", `<svg viewBox="0 0 24 24" role="img" aria-label="${type}"><path d="${path}"/></svg>`);
        art.append(stamp);
        const name = document.createElement("span"), folder = document.createElement("small");
        name.textContent = row.name;
        folder.textContent = row.relative.split("/").slice(0,-1).join("/") || "素材";
        b.append(art,name,folder);
        b.onclick = () => open(row);
        const tile = document.createElement("div"), action = document.createElement("button");
        tile.className = "bin-media";
        action.type = "button";
        action.className = removed ? "bin-action restore" : "bin-action";
        action.setAttribute("aria-label",(removed ? "恢复素材 " : "删除素材 ")+row.name);
        action.title = removed ? "恢复至 "+(row.folder || "全部素材") : "从本工程各版本的素材库移除，保留原文件和时间线";
        action.innerHTML = '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="' +
          (removed ? "M4 4v6h6M4 10a9 9 0 1 1 2 8" : "M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M10 10v7m4-7v7") + '"/></svg>';
        action.onclick = () => {
          if (removed) return folders.membership(row.id,true);
          confirmDelete(`从素材库移除「${row.relative}」？本工程所有版本都会同步移除。原文件和时间线片段将保留，可在「已移除」中恢复。`, async () => {
            if (await folders.membership(row.id,false) && chip.dataset.key===row.id) chip.click();
          });
        };
        tile.append(b,action);
        library.append(tile);
      }
  });
  return {selection: () => selection,file:folders.file,sync:folders.sync};
}
