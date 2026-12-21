import { projectId } from "./ws.js?v=9";

const $ = id => document.getElementById(id);
const fixed = t => t.toFixed(3);
function url(row, args = {}) {
  const params = new URLSearchParams({stamp:row.stamp, ...args});
  if (projectId !== null) params.set("project",projectId);
  return "/api/sources/" + row.id + "?" + params;
}

// Bin membership and source marks are independent of the composition and its playhead.
export function sourceBin(api, pause) {
  const library = $("cut-library"), dialog = $("source-preview"), video = $("source-video");
  const image = $("source-frame"), slider = $("source-position"), use = $("source-use");
  const marks = new Map(), chip = $("source-selection");
  let rows = [], source, mark, base = 0, timer, request = 0, selection = "";
  const rate = () => source.fps || 100;
  const seconds = () => mark.frame / rate();
  const range = () => fixed(mark.start/rate()) + " – " + fixed(Math.min(source.duration,mark.end/rate())) + " s";
  function display() {
    slider.value = mark.frame;
    $("source-clock").textContent = fixed(seconds()) + " / " + fixed(source.duration) + " s";
    $("source-range").textContent = "源片区间  " + range() + "　·　" + (source.fps ? source.fps.toFixed(2) + " fps" : "音频");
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
    $("source-play").textContent = "播放";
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
    $("source-play").textContent = "暂停";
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
      $("source-range").textContent = "播放失败，可拖动查看原帧";
    }
  }
  function open(row) {
    pause();
    source = row;
    const total = Math.max(1,Math.ceil((row.duration || 0)*rate()-1e-6));
    if (!marks.has(row.id)) marks.set(row.id,{frame:0,start:0,end:total});
    mark = marks.get(row.id);
    $("source-name").textContent = row.relative;
    slider.max = total-1;
    slider.step = 1;
    stop();
    image.removeAttribute("src");
    const still = row.kind === "image";
    for (const el of [slider,...dialog.querySelectorAll("footer > :not(#source-use)"),$("source-range")]) el.hidden = still;
    if (still) image.src = url(row);
    else seek(mark.frame);
    dialog.showModal();
  }
  $("source-close").onclick = () => dialog.close();
  dialog.onclose = stop;
  slider.oninput = () => seek(Number(slider.value),80);
  $("source-minus").onclick = () => seek(mark.frame-1);
  $("source-plus").onclick = () => seek(mark.frame+1);
  $("source-play").onclick = play;
  $("source-in").onclick = () => {
    mark.start = mark.frame;
    if (mark.end <= mark.start) mark.end = Number(slider.max)+1;
    display();
  };
  $("source-out").onclick = () => {
    mark.end = mark.frame+1;
    if (mark.start >= mark.end) mark.start = 0;
    display();
  };
  $("source-reset").onclick = () => { mark.start = 0; mark.end = Number(slider.max)+1; display(); };
  dialog.onkeydown = e => {
    if (source.kind === "image") return;
    const id = {KeyI:"in",KeyO:"out",ArrowLeft:"minus",ArrowRight:"plus",Space:"play"}[e.code];
    if (id) { e.preventDefault(); $("source-"+id).click(); }
  };
  use.onclick = () => {
    const interval = source.duration ? " · " + range() : "";
    selection = "候选素材 " + source.relative + interval + (source.duration ? "（不含出点）" : "");
    chip.textContent = source.name + interval + " ×";
    chip.hidden = false;
    dialog.close();
  };
  chip.onclick = () => { selection = ""; chip.hidden = true; };
  async function refresh() {
    $("source-refresh").disabled = true;
    try {
      rows = await api("sources");
      library.replaceChildren();
      $("source-total").textContent = rows.length + " 项";
      if (!rows.length) library.textContent = "本项目尚未配置源素材，或目录为空";
      for (const row of rows) {
        const b = document.createElement("button"), art = document.createElement("div");
        b.className = "bin-item";
        b.title = row.relative;
        b.draggable = row.kind==="video" && !row.unavailable;
        b.ondragstart = e => {
          const mark = marks.get(row.id);
          e.dataTransfer.effectAllowed = "copy";
          e.dataTransfer.setData("application/x-motion-source",JSON.stringify({key:row.id,name:row.name,
            start:mark ? mark.start/row.fps : 0, end:mark ? Math.min(row.duration,mark.end/row.fps) : row.duration}));
        };
        b.disabled = !!row.unavailable;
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
        if (row.duration) {
          const stamp = document.createElement("small");
          stamp.textContent = Math.floor(row.duration/60) + ":" + String(Math.floor(row.duration%60)).padStart(2,"0");
          art.append(stamp);
        }
        const name = document.createElement("span"), folder = document.createElement("small");
        name.textContent = row.name;
        folder.textContent = row.relative.split("/").slice(0,-1).join("/") || "素材";
        b.append(art,name,folder);
        b.onclick = () => open(row);
        library.append(b);
      }
    } catch (error) {
      rows = [];
      library.textContent = error.message;
      $("source-total").textContent = "";
    } finally { $("source-refresh").disabled = false; }
  }
  $("source-refresh").onclick = refresh;
  void refresh();
  return {selection: () => selection,file:id=>rows.find(row=>row.id===id)?.name};
}
