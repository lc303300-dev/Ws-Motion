import { stripArt } from "./strip.js?v=3";
import { valueAt } from "./timeline_eval.js?v=2";

export const cutting = new URLSearchParams(location.search).get("mode") === "cut";
document.body.classList.toggle("cutting", cutting);
// Motion uses the same timeline module but needs no bin or live enhancement pipeline.
const [binModule, effects] = cutting ? await Promise.all([
  import("./source-bin.js?v=6"), import("./cut-effects.js?v=15")
]) : [];
const $ = id => document.getElementById(id);
const sec = t => t.toFixed(2);
const span = x => sec(x.start) + " – " + sec(x.end) + " s";
const active = (x, t) => x.start <= t && t < x.end;
const overlaps = (a, b) => a.start < b.end && a.end > b.start;
const label = x => x.layer.text || x.layer.comment || x.layer.name || x.layer.id;
const node = (tag, cls, text) => {
  const el = document.createElement(tag);
  el.className = cls;
  if (text != null) el.textContent = text;
  return el;
};
const atFrame = (t, fps) => Math.ceil(t * fps - 1e-8) / fps;
const indexes = new WeakMap();

// All navigation, including gaps and the end card, uses the same half-open spans.
function index(spec) {
  if (indexes.has(spec)) return indexes.get(spec);
  const duration = spec.meta.duration;
  const layers = spec.compositions.main.layers.map((layer, i) => ({
    layer, i, start: layer.in ?? 0, end: Math.min(duration, layer.out ?? duration)
  })).filter(x => (x.layer.enabled !== false || ["video","text"].includes(x.layer.type)) && x.start < x.end);
  const video = layers.filter(x => ["video","precomp"].includes(x.layer.type));
  const images = layers.filter(x => x.layer.type === "image");
  // A caption shade or title plate must never fill an empty section of the video lane.
  const plates = video.length||Object.values(spec.assets||{}).some(a=>a.sourceKey)?
    [...video.filter(x=>x.layer.enabled!==false),...video.filter(x=>x.layer.enabled===false)]:images;
  const cuts = [...new Set([0, duration, ...plates.flatMap(x => [x.start, x.end])])].sort((a,b) => a-b);
  const shots = [];
  for (const [i,start] of cuts.slice(0,-1).entries()) {
    const item = plates.find(x => active(x,start));
    if (shots.length && shots.at(-1).item === item) shots.at(-1).end = cuts[i+1];
    else shots.push({item, start, end: cuts[i+1], layer: item?.layer ?? {
      name: "主画面空隙",
      id: "main@" + start
    }});
  }
  const audio = (spec.audio?.tracks || []).map((layer,i) => ({
    layer, i, start: layer.start ?? 0, end: Math.min(duration, (layer.start ?? 0) + layer.dur)
  })).filter(x => x.start < x.end);
  const captions = layers.filter(({layer}) => layer.type === "text" &&
    (/字幕|caption/i.test(layer.group || "") || /^(sub\d|caption)/i.test(layer.id))).sort((a,b) => a.start-b.start);
  const graphics = layers.filter(x => x.layer.type === "text" && !captions.includes(x));
  const data = {shots, clips:shots.filter(x=>x.item), audio, captions, graphics, layers};
  indexes.set(spec, data);
  return data;
}

export function cutRows(timeline, fragment) {
  const {clips, audio, captions} = index(timeline.project);
  const fps = timeline.project.meta.fps;
  function lane(title, entries, cls) {
    const row = node("div","timeline-row cut-row " + cls);
    const track = node("div","timeline-track");
    row.append(node("div","timeline-label",title),track);
    for (const x of entries) {
      const {layer,start,end} = x;
      const shot = node("button", "cut-block");
      shot.title = label(x) + " · " + span(x);
      shot.setAttribute("aria-label",shot.title);
      shot.dataset.seek = atFrame(start, fps);
      shot.dataset.id = layer.id;
      if(cls!=="picture" || layer.type==="video")
        shot.dataset.entry=(cls==="sound"||cls==="music"?"audio:":"layer:")+layer.id;
      shot.style.left = timeline.percent(start) + "%";
      shot.style.width = timeline.percent(end-start) + "%";
      if (layer.enabled === false) shot.classList.add("muted");
      if (cls === "picture" || cls === "sound" || cls === "music")
        stripArt(shot,timeline.assets[layer.assetId],layer,end-start,start);
      const speed=layer.timeRemap?"曲线 · ":(layer.playbackRate??1)!==1?Number(layer.playbackRate.toFixed(2))+"× · ":"";
      shot.append(node("span","cut-text",speed+label(x)));
      if(cls==="picture")timeline.audioShots.push({shot,start,end});
      track.append(shot);
    }
    fragment.append(row);
  }
  // Stack overlapping clips without changing the project's tracks.
  function stack(title, entries, cls) {
    const rows = [];
    for (const x of [...entries].sort((a,b) => a.start-b.start)) {
      const row = rows.find(r => r.at(-1).end <= x.start);
      if (row) row.push(x);
      else rows.push([x]);
    }
    rows.forEach((r,i) => lane(title + (rows.length > 1 ? " " + (i+1) : ""),r,cls));
  }
  effects.effectRows(timeline, fragment);
  stack("字幕", captions, "captions");
  lane("主画面", clips, "picture");
  stack("对白 / 音效",audio.filter(x => x.layer.group !== "BGM"),"sound");
  stack("配乐",audio.filter(x => x.layer.group === "BGM"),"music");
  // Title graphics stay in the composition, search and shot context only.
}



export function cutDesk(api, jump, commit, pause, redraw, skim) {
  let project, data, fps, t = 0, current, evidence, matches = [], lastKey;
  const detail = $("cut-detail"), bin = binModule.sourceBin(api, pause);
  function updateCopy() {
    $("cut-copy").hidden = !$("cut-selection").textContent && $("source-selection").hidden &&
      !$("cut-note").value.trim();
  }
  const watch = new MutationObserver(updateCopy);
  watch.observe($("cut-selection"), {childList:true});
  watch.observe($("source-selection"), {attributes:true,attributeFilter:["hidden"]});
  $("cut-note").addEventListener("input", updateCopy);
  const fx = effects.effectDesk(api,commit,pause,redraw,jump,skim);
  const tc = s => {
    const n = Math.round(s * fps), rate = Math.round(fps);
    return [Math.floor(n/rate/60),Math.floor(n/rate)%60,n%rate].map(x => String(x).padStart(2,"0")).join(":");
  };
  const go = s => jump(atFrame(s,fps));
  const source = x => {
    const keys=x.layer.timeRemap?.k;
    if(keys?.length)return {file:bin.file(project.spec.assets[x.layer.assetId]?.sourceKey||x.layer.assetId)||x.layer.assetId,
      sourceIn:keys[0].v,sourceOut:keys.at(-1).v,speed:"曲线"};
    const local = bin.file(x.layer.assetId);
    if (local && !x.layer.loop) {
      const sourceIn=x.layer.mediaStart??0, speed=x.layer.playbackRate??1;
      return {file:local,sourceIn,speed,sourceOut:sourceIn+(x.end-x.start)*speed};
    }
    return evidence.sources[x.layer.id];
  };
  const camera = x => {
    const row = source(x);
    return row ? row.file + " · " + sec(row.sourceIn) + " – " + sec(row.sourceOut) + " s · " + (x.layer.timeRemap?"曲线变速":row.speed+"×") : "原片时间未知";
  };
  const sourceTime = x => source(x) ? sec(x.layer.timeRemap?valueAt(x.layer.timeRemap,t):source(x).sourceIn + (t-x.start)*source(x).speed) + " s" : "";
  const relevant = items => items.filter(x => overlaps(x,current));
  const cues = () => evidence.cues.filter(c => c.time != null && active(current,c.time));
  function search() {
    const q = $("cut-search").value.trim().toLowerCase();
    const times = new Set();
    const match = (s,text) => {
      if (q && s != null && text.toLowerCase().includes(q)) times.add(atFrame(s,fps));
    };
    for (const x of data.shots) match(x.start,[x.layer.id,label(x),source(x)?.file].join(" "));
    for (const x of [...data.captions,...data.graphics,...data.audio]) match(x.start,label(x));
    for (const c of evidence.cues) match(c.time,c.phrase);
    matches = [...times].sort((a,b) => a-b);
    $("cut-count").textContent = q ? matches.length + " 处" : data.clips.length + " 段";
    $("cut-find").disabled = !matches.length;
  }
  $("cut-search").oninput = search;
  $("cut-search").onkeydown = e => { if (e.key === "Enter") $("cut-find").click(); };
  $("cut-find").onclick = () => go(matches.find(s => s > t) ?? matches[0]);
  const prev=()=>data.clips.findLast(x=>x.start<current.start);
  const next=()=>data.clips.find(x=>x.start>current.start);
  $("cut-prev").onclick = () => go(prev().start);
  $("cut-next").onclick = () => go(next().start);
  function populate() {
    const script = $("cut-script"), list = script.querySelector("div");
    list.replaceChildren();
    script.hidden = !evidence.cues.length;
    script.querySelector("summary").textContent = "脚本 · " + ["命中","取舍","缺失"].map(k =>
      k + " " + evidence.cues.filter(c => c.status === k).length).join(" · ");
    for (const c of evidence.cues) {
      const b = node(c.time == null ? "div" : "button","bin-item",c.status + " · " + c.phrase);
      b.append(node("small","",c.group + " · " + c.note));
      if (c.time != null) b.onclick = () => go(c.time);
      list.append(b);
    }
  }
  function describe() {
    const i = data.clips.indexOf(current);
    $("cut-prev").disabled = !prev();
    $("cut-next").disabled = !next();
    $("cut-index").textContent = (i<0?"—":i+1) + " / " + data.clips.length;
    detail.replaceChildren();
    const section = (title,text) => {
      detail.append(node("h4","",title),node("div","",text));
    };
    for (const x of data.captions.filter(x => active(x,t))) {
      const b = node("button","line-edit",label(x) + "　✎");
      b.onclick = () => {
        const value = window.prompt("修改当前字幕（保存到当前版本）",x.layer.text);
        if (value?.trim() && value !== x.layer.text) commit([{op:"replace",path:"/compositions/main/layers/"+x.i+"/text",value}],project.revision);
      };
      detail.append(node("h4","","当前字幕"),b);
    }
    if (cues().length) section("本镜脚本",cues().map(c => c.phrase).join(" · "));
    for (const x of data.audio.filter(x => active(x,t))) {
      const line = node("label","gain");
      const input = node("input","");
      input.type = "number";
      input.min = -60; input.max = 12; input.step = "any";
      input.value = x.layer.gainDb ?? 0;
      input.title = "整条音频增益（dB）";
      input.onchange = () => {
        if (!input.value || !input.checkValidity()) { input.value = x.layer.gainDb ?? 0; return; }
        commit([{op:"add",path:"/audio/tracks/"+x.i+"/gainDb",value:Number(input.value)}],project.revision);
      };
      line.append(node("span","",(x.layer.enabled === false ? "已停用 · " : "") + label(x)),input," dB");
      detail.append(line);
    }
  }
  function position(seconds,scrubbing=false) {
    if (!data) return;
    t = seconds;
    current = data.shots.find(x => active(x,t)) ?? data.shots.at(-1);
    fx.update(project,current,t,data.shots,scrubbing);
    const key = [current.start,...data.captions.filter(x => active(x,t)).map(x => x.layer.id),
      ...data.audio.filter(x => active(x,t)).map(x => x.layer.id)].join("|");
    if (lastKey !== key) { lastKey = key; describe(); }
  }
  $("cut-copy").onclick = async () => {
    const url = new URL(location.href);
    url.searchParams.set("project",project.projectId);
    url.searchParams.set("t",sec(t));
    const items = entries => relevant(entries).map(x => x.layer.id + " " + label(x) + " (" + span(x) + ")").join("；") || "无";
    const selected = [...document.querySelectorAll(".cut-selected[data-entry]")].map(b => b.dataset.entry);
    const text = [project.projectTitle + " · " + project.projectId + " · " + project.versionName, $("cut-scope").value, $("cut-note").value.trim(), bin.selection(),
      selected.length ? "选中片段 " + selected.join("、") : "",
      "播放头 " + current.layer.id + " " + label(current) + " · " + span(current) + " · " + tc(t) + " F" + Math.round(t*fps) + " @" + fps,
      camera(current) + " " + sourceTime(current),
      cues().length ? "脚本 " + cues().map(c => c.phrase).join("、") : "",
      ...relevant(evidence.clips).map(x => "对白 " + x.id + " " + sec(x.at) + "–" + sec(x.to) + " s"),
      "字幕 " + items(data.captions), "声音 " + items(data.audio),
      "图文 " + items(data.graphics), ...evidence.warnings,url.href].filter(Boolean).join("\n");
    try {
      await navigator.clipboard.writeText(text);
      $("cut-copy").textContent = "已复制";
      setTimeout(() => $("cut-copy").textContent = "复制给 Agent",1600);
    } catch { window.prompt("复制镜头信息",text); }
  };
  async function load(p,seconds) {
    project = p;
    fps = p.spec.meta.fps;
    data = index(p.spec);
    evidence = {sources:{},clips:[],cues:[],warnings:[]};
    $("cut-copy").disabled = true;
    $("cut-warning").textContent = "正在核对镜头表…";
    lastKey = null;
    position(seconds);
    try {
      const result = await api("editorial");
      if (project !== p) return;
      if (result.revision !== p.revision) throw Error();
      evidence = result;
    } catch {
      if (project !== p) return;
      evidence.warnings.push("核对信息不可用，请刷新。");
    }
    $("cut-warning").textContent = evidence.warnings.join(" ");
    $("cut-copy").disabled = false;
    populate();
    search();
    describe();
    position(t);
  }
  return {position,load,agent:fx.agent,hidePreview:fx.hide,toggleGrade:fx.toggleGrade};
}
