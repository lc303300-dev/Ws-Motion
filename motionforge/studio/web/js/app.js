import { ViewportSocket, api, projectId } from "./ws.js?v=10";
import { reviewMode } from "./review.js?v=35";
import { Gizmo, inverseVector } from "./gizmo.js?v=2";
import { alignDelta, canMove, canvasBox, references } from "./alignment.js";
import { Timeline } from "./timeline.js?v=41";
import { motionNeural } from "./motion-neural.js?v=2";
import { clipNeighbors, cutDesk, cutting } from "./cut.js?v=29";
import { editedValue, inspector, transformAt, transformPatch } from "./inspector.js?v=6";
import { RAMPlayer } from "./ram_player.js?v=6";
import { GPUPlayer, precisionReason } from "./gpu_player.js?v=19";
import { audition } from "./cut-tracks.js";
import { view as cutView, choice } from "./cut-view.js";
import { SourceInspector } from "./media.js?v=6";
import { motionComposer } from "./motion-message.js?v=9";
import { confirmDelete } from "./confirm.js";
import { versionTime } from "./version-time.js";

const $ = id => document.getElementById(id);
const stage = $("stage"), canvas = $("preview"), ctx = canvas.getContext("2d");
const previewEngine = $("preview-engine"), previewQuality = $("preview-quality");
const enginePreference = "motionforge.previewEngine";
const savedEngine = localStorage.getItem(enginePreference);
if (savedEngine === "gpu" || savedEngine === "skia") previewEngine.value = savedEngine;
const isGpu = () => previewEngine.value === "gpu";
const qualityPreference = "motionforge.previewQuality";
const savedQuality = localStorage.getItem(qualityPreference);
if (Array.from(previewQuality.options).some(option => option.value === savedQuality)) previewQuality.value = savedQuality;
else previewQuality.value = "half";
if(cutting){
  choice(previewQuality,"quality");
  choice(previewEngine,"engine");
  previewQuality.title="统一控制主画面、调色与 DLSS 预览画质，不影响导出";
}
const inspectorDom = { content: $("inspector-content"), type: $("layer-type"), warnings: $("font-notice") };
let project, selected = null, time = 0, probe = [], latest = 0, ready = false, lastTimecode = "";
function activeQuality(){
  return previewQuality.disabled?"quarter":previewQuality.value;
}
let selectedAudio = null, comparisonTime = null;
let settle, previewTimer, seekTimer, lastPreview = 0, editing, lastSeek = 0, socket;
let chain = Promise.resolve(), saving = 0, navigating = false;
let cachedRanges = [];
const precache = { timer: null, requestId: null, startFrame: 0 };
// Only settled Skia seeks own these bitmaps. Playback and temporary patches
// have separate lifetimes, and a patch can share the saved revision.
const settledFrames = new Map();
let settledBytes = 0, pendingFull = null;

function dropSettled(key) {
  const entry = settledFrames.get(key);
  if (!entry) return;
  settledBytes -= entry.bytes;
  entry.bitmap.close();
  settledFrames.delete(key);
}

function clearSettled() {
  pendingFull = null;
  for (const key of settledFrames.keys()) dropSettled(key);
}

function keepSettled(key, bitmap, meta) {
  dropSettled(key);
  const bytes = bitmap.width * bitmap.height * 4;
  settledFrames.set(key, { bitmap, meta, bytes });
  settledBytes += bytes;
  while (settledBytes > 64 * 1024 ** 2 || settledFrames.size > 32) {
    dropSettled(settledFrames.keys().next().value);
  }
}

let audioPrefetchTimer = null;

function qualityEdge() {
  const limits = project?.previewQualities?.[activeQuality()];
  if (!limits) return null;
  const { width, height } = project.spec.meta.renderCanvas;
  return Math.max(240, Math.round(Math.min(limits.maxEdge, Math.max(width, height) * limits.scale)));
}

function viewportEdge() {
  if(cutting&&project?.previewQualities?.[activeQuality()]){
    const {scale,maxEdge}=project.previewQualities[activeQuality()];
    const {width,height}=project.spec.meta.renderCanvas;
    return Math.min(maxEdge,Math.max(width,height)*scale);
  }
  const dpr = window.devicePixelRatio || 1;
  return Math.min(2560, Math.max(960, Math.ceil(Math.max(stage.clientWidth, stage.clientHeight) * dpr)));
}

function showSettled(maxEdge, scale, settled) {
  const key = `${project.revision}:${time}:${maxEdge}:${scale}`;
  const entry = settledFrames.get(key);
  if (!entry) return false;
  settledFrames.delete(key);
  settledFrames.set(key, entry);
  latest = 0;
  pendingFull = null;
  draw(entry.bitmap, { ...entry.meta, serverMs: 0 });
  if (settled) schedulePrecache(120);
  return true;
}


function status(message, error = false) {
  $("save-status").textContent = message;
  $("save-status").dataset.error = error;
}

function fitStage() {
  const area = stage.parentElement;
  const sizing = project?.spec.meta.renderCanvas || { width: 16, height: 9 };
  const style = getComputedStyle(area);
  const width = area.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
  const height = area.clientHeight - parseFloat(style.paddingTop) - parseFloat(style.paddingBottom);
  const factor = Math.max(.001, Math.min(width / sizing.width, height / sizing.height));
  stage.style.width = `${sizing.width * factor}px`;
  stage.style.height = `${sizing.height * factor}px`;
  timeline.setTime(time);
}

function main() { return project.spec.compositions.main; }
function selectedIndex(id = selected) { return id == null ? -1 : main().layers.findIndex(layer => layer.id === id); }
function selectedLayer(id = selected) { return main().layers[selectedIndex(id)]; }
function totalFrames() {
  const { fps, duration } = project.spec.meta;
  return Math.ceil(duration * fps - 1e-9);
}

function frameAt(seconds) {
  const end = totalFrames();
  return end <= 0 ? 0 : Math.min(end - 1, Math.max(0, Math.round(seconds * project.spec.meta.fps)));
}

function hasFrame(ranges, index) {
  return ranges.some(([start, stop]) => index >= start && index < stop);
}

function nextUncachedRange(ranges, from, end, chunkSize) {
  let cursor = from;
  for (const [start, stop] of ranges) {
    if (stop <= cursor) continue;
    if (start <= cursor) cursor = stop;
    else break;
  }
  if (cursor >= end) return null;
  const nextCached = ranges.find(([start]) => start > cursor)?.[0] ?? end;
  return [cursor, Math.min(end, cursor + chunkSize, nextCached)];
}

function stopPrecache() {
  clearTimeout(precache.timer);
  precache.timer = null;
  precache.requestId = null;
}

function schedulePrecache(delay = 80) {
  if (document.hidden || isGpu() || !ready || !project || !socket || !project.previewQualities) return;
  if (ram.session || gizmo.drag || timeline.drag || precache.requestId !== null) return;
  clearTimeout(precache.timer);
  precache.timer = setTimeout(stepPrecache, delay);
}

function stepPrecache() {
  precache.timer = null;
  if (document.hidden || isGpu() || !ready || !project || !socket || !project.previewQualities) return;
  if (ram.session || gizmo.drag || timeline.drag || precache.requestId !== null) return;
  const startFrame = frameAt(time);
  // Only warm a short runway when paused. RAMPlayer streams the rest on demand.
  const lookahead = Math.min(128, Math.ceil(project.spec.meta.fps * 4));
  const end = Math.min(totalFrames(), startFrame + lookahead);
  if (end <= 0 || startFrame >= end) return;
  const quality = activeQuality();
  const chunkSize = quality === "sharp" ? 8 : Math.min(32, Math.max(16, Math.round(project.spec.meta.fps / 2)));
  const next = nextUncachedRange(cachedRanges, startFrame, end, chunkSize);
  if (!next) return;
  precache.startFrame = startFrame;
  precache.requestId = socket.send({
    cmd: "ram_preview", precache: true, frameStart: next[0], frameEnd: next[1], quality, revision: project.revision,
  });
}

document.addEventListener("visibilitychange", () => {
  if (!document.hidden) schedulePrecache(120);
});

function frameTime(t) {
  const { fps, duration } = project.spec.meta;
  return Math.min((Math.ceil(duration * fps - 1e-9) - 1) / fps, Math.max(0, Math.round(t * fps) / fps));
}

function timecode(seconds) {
  const ms = Math.round(seconds * 1000), pad = (n, width = 2) => String(n).padStart(width, "0");
  return `${pad(Math.floor(ms / 3600000))}:${pad(Math.floor(ms / 60000) % 60)}:${pad(Math.floor(ms / 1000) % 60)}.${pad(ms % 1000, 3)}`;
}

function setTime(seconds, scrubbing=false) {
  const next = frameTime(seconds);
  if (next !== time) comparisonTime = null;
  time = next;
  const tc = timecode(time);
  if (tc !== lastTimecode) {
    lastTimecode = tc;
    $("time").textContent = tc;
  }
  if (review.active) { motionAI?.hide(); review.position(time); return; }
  motionAI?.update(project, time, activeQuality(), !!(gpu.session || ram.session), scrubbing);
  desk?.position(time,scrubbing);
  timeline.setTime(time);
}

function qualityLabel(metadata) {
  const scale = metadata.scale;
  if (scale === 1) return "全分辨率";
  if (metadata.settled) return "视口清晰";
  if (scale >= .5) return "半分辨率";
  if (scale >= .25) return "1/4 分辨率";
  return "1/8 分辨率";
}

function draw(image, metadata, playing = false) {
  if (canvas.width !== image.width || canvas.height !== image.height) {
    canvas.width = image.width;
    canvas.height = image.height;
  } else if (metadata.mime === "image/png") ctx.clearRect(0, 0, canvas.width, canvas.height);
  ctx.drawImage(image, 0, 0);
  canvas.dataset.frame = metadata.t;
  canvas.dataset.scale = metadata.scale;
  canvas.dataset.revision = metadata.revision;
  canvas.dataset.serverMs = metadata.serverMs;
  const info = `${metadata.width} × ${metadata.height}  ·  ${playing ? "播放预览" : qualityLabel(metadata)}`;
  if ($("preview-info").textContent !== info) $("preview-info").textContent = info;
  if (playing) { setTime(metadata.t); return; }
  if (review.active) { review.position(metadata.t); return; }
  if (cutting) return;
  probe = metadata.hitBoxes;
  gizmo.update(probe, selected, main().width, main().height);
  if ((metadata.settled || metadata.scale === 1) && !gizmo.drag && document.activeElement?.tagName !== "INPUT"
      && document.activeElement?.tagName !== "TEXTAREA") refreshInspector();
}

function applyGpuFrame(metadata, playing = false) {
  canvas.dataset.frame = metadata.t;
  canvas.dataset.scale = metadata.scale;
  canvas.dataset.revision = metadata.revision;
  canvas.dataset.serverMs = metadata.renderMs;
  const info = `${metadata.width} × ${metadata.height}  ·  ${playing ? "实时 GPU 播放" : `实时 GPU · ${metadata.renderMs} ms`}`;
  if ($("preview-info").textContent !== info) $("preview-info").textContent = info;
  if (playing) { setTime(metadata.t); return; }
  if (review.active) { review.position(metadata.t); return; }
  if (cutting) return;
  probe = metadata.hitBoxes;
  gizmo.update(probe, selected, main().width, main().height);
  if (!gizmo.drag && !timeline.drag && document.activeElement?.tagName !== "INPUT"
      && document.activeElement?.tagName !== "TEXTAREA") refreshInspector();
}

const connectViewport = () => new ViewportSocket({
  frame: async (meta, blob) => {
    if (isGpu()) return;
    if (meta.ram) {
      if (meta.revision === project.revision) {
        ram.accept(meta, blob, meta.quality ?? activeQuality());
      }
      return;
    }
    if (meta.requestId !== latest) return;
    try {
      const bitmap = await createImageBitmap(blob);
      if (!isGpu() && meta.requestId === latest && meta.revision === project.revision) {
        draw(bitmap, meta);
        if ((meta.settled || meta.scale === 1 || pendingFull?.id === meta.requestId) && !ram.session) schedulePrecache(120);
        if (pendingFull?.id === meta.requestId) {
          keepSettled(pendingFull.key, bitmap, meta);
          pendingFull = null;
          return;
        }
      }
      bitmap.close();
    } catch (error) { status(error.message, true); }
  },
  reload: async ({ revision }) => {
    // Our own save may notify the socket before its HTTP response arrives.
    await chain;
    if (project && revision !== project.revision) void load("已同步外部修改");
  },
  done: message => {
    const currentQuality = activeQuality();
    if (message.revision === project.revision && message.quality === currentQuality) {
      cachedRanges = message.ranges;
      timeline.setCachedFrames(message.ranges);
    }
    void ram.done(message);
    if (message.requestId === precache.requestId) {
      precache.requestId = null;
      if (message.revision === project.revision && message.quality === currentQuality
          && hasFrame(cachedRanges, precache.startFrame)) {
        schedulePrecache(20);
      }
    }
  },
  proxyReady: ({ assetId }) => {
    if (isGpu()) gpu.upgradeProxy(assetId);
  },
  status: (message, id) => {
    if (id === undefined) {
      clearSettled();
      latest = 0;
      cachedRanges = [];
      timeline.setCachedFrames([]);
      stopPrecache();
    }
    if (ram.session && (id === undefined || ram.session.requests.has(id))) ram.fail(message);
    else if (id !== undefined && id === precache.requestId) stopPrecache();
    else status(message, true);
  },
});

function seek(seconds, settled = true) {
  if (!project) return;
  stopPrecache();
  setTime(seconds,!settled);
  clearTimeout(settle);
  clearTimeout(seekTimer);
  if (isGpu()) {
    gpu.seek(time, settled);
    return;
  }
  latest = 0;
  const qEdge = qualityEdge();
  const fullScale = activeQuality() !== "sharp" && qEdge !== null ? .5 : 1;
  const fullEdge = fullScale === 1 ? viewportEdge() : qEdge;
  if (showSettled(fullEdge, fullScale, settled)) return;
  const send = () => {
    lastSeek = performance.now();
    latest = socket.send({ cmd: "seek", t: time, scale: .5, maxEdge: qEdge ?? (cutting ? viewportEdge() : undefined), revision: project.revision });
  };
  if (settled) settle = setTimeout(() => renderFull(), 32);
  else if (performance.now() - lastSeek >= 37) send();
  else seekTimer = setTimeout(send, 37 - (performance.now() - lastSeek));
}

function renderFull() {
  if (isGpu()) {
    gpu.renderFrame(time, { playing: false });
    return;
  }
  const qEdge = qualityEdge();
  const scale = activeQuality() !== "sharp" && qEdge !== null ? .5 : 1;
  const maxEdge = scale === 1 ? viewportEdge() : qEdge;
  if (showSettled(maxEdge, scale, true)) return;
  latest = socket.send({ cmd: "seek", t: time, scale, maxEdge, revision: project.revision });
  pendingFull = { id: latest, key: `${project.revision}:${time}:${maxEdge}:${scale}` };
}

function patchTransform(id, changes) {
  const index = selectedIndex(id);
  return transformPatch(main().layers[index], index, time, project.spec.meta.fps, changes, $("edit-scope").value === "all");
}

let picking = false, refId = "", alignOwner = null, nudge = null;
const targetMenu = $("align-to"), pickButton = $("pick-ref");
const snap = $("snap");
snap.checked = localStorage.getItem("motionforge.snap") !== "off";
snap.onchange = () => localStorage.setItem("motionforge.snap", snap.checked ? "on" : "off");
function activeBox() {
  if (ram.session || gpu.session || canvas.dataset.revision !== String(project.revision)
      || Math.abs(Number(canvas.dataset.frame) - time) > .5 / project.spec.meta.fps) return;
  return probe.find(box => box.id === selected);
}

function setReference(id, pick = false) {
  refId = id;
  picking = pick;
  gizmo.reference = id;
  pickButton.setAttribute("aria-pressed", String(pick));
  $("gizmo").classList.toggle("picking", pick);
  targetMenu.value = id;
  $("center-both").textContent = id ? "与参考元素居中" : "画布居中";
  $("gizmo").querySelectorAll("polygon").forEach(el => el.classList.toggle("reference", el.dataset.layer === id));
}

function alignmentPanel() {
  if (selected !== alignOwner) {
    alignOwner = selected;
    setReference("");
    $("edit-scope").value = "all";
  }
  const layer = selectedLayer();
  $("alignment").hidden = !layer || layer.type === "null";
  if ($("alignment").hidden) return;
  const box = activeBox(), valid = canMove(box);
  const others = references(main().layers, probe, selected);
  const names = new Map();
  for (const other of others) names.set(other.name, (names.get(other.name) ?? 0) + 1);
  const items = [new Option("画布", "")];
  for (const other of others) {
    const name = other.name && names.get(other.name) > 1 ? other.name + " · " + other.id : other.name || other.id;
    items.push(new Option(name, other.id));
  }
  if (refId && !others.some(item => item.id === refId)) items.push(new Option("参考元素不在当前帧", refId));
  targetMenu.replaceChildren(...items);
  setReference(refId, valid && picking);
  const missing = refId && !others.some(item => item.id === refId);
  pickButton.disabled = !valid || !others.length;
  for (const button of $("alignment").querySelectorAll("[data-align]")) button.disabled = !valid || !!missing || picking;
  $("align-note").textContent = !box ? "请停在元素可见的画面" : !valid ? "父级缩放为零，无法移动"
    : picking ? "点击参考元素，Esc 取消" : missing ? "请重新选择参考元素" : "";
  $("motion-scope").hidden = !["x","y","scale","rotation"].some(key => layer.transform?.[key]?.k);
}

function shiftBox(box, dx, dy) {
  if (!canMove(box) || (!dx && !dy)) return;
  const [x, y] = inverseVector(box.parentMatrix, dx, dy);
  const before = transformAt(selectedLayer(), time);
  const changed = {};
  if (Math.abs(x) > 1e-8) changed.x = before.x + x;
  if (Math.abs(y) > 1e-8) changed.y = before.y + y;
  if (Object.keys(changed).length) void commit(patchTransform(selected, changed));
}

targetMenu.onchange = () => { setReference(targetMenu.value); alignmentPanel(); };
pickButton.onclick = () => { setReference(refId, !picking); alignmentPanel(); };
$("alignment").onclick = event => {
  const command = event.target.closest("[data-align]")?.dataset.align;
  if (!command) return;
  const box = activeBox(), target = refId ? probe.find(item => item.id === refId) : canvasBox(main());
  if (!target || !canMove(box)) return;
  shiftBox(box, ...alignDelta(box, target, command));
  $("gizmo").focus({ preventScroll: true });
};
function motionContext() {
  const { clip, audio } = selectedClip();
  return [project.projectId || projectId, timecode(time), clip && (audio ? "音轨" : "图层"),
    clip?.group, clip?.name || clip?.comment, clip?.id, clip?.assetId ?? clip?.sourceInk?.assetId].filter(Boolean).join(" · ");
}

const gizmo = new Gizmo($("gizmo"), {
  pick: (id, event) => {
    $("gizmo").focus({ preventScroll: true });
    if (!selected || !(picking || (event.shiftKey && id && id !== selected))) return false;
    if (references(main().layers, probe, selected).some(box => box.id === id)) setReference(id);
    else setReference(refId);
    alignmentPanel();
    return true;
  },
  targets: id => {
    if (!snap.checked) return [];
    const others = references(main().layers, probe, id);
    return refId ? others.filter(item => item.id === refId) : [canvasBox(main()), ...others];
  },
  cancel: () => {
    clearTimeout(previewTimer);
    gpu.clearOverrides();
    renderFull();
  },
  select: id => select(id, false, true),
  transform: id => transformAt(selectedLayer(id), time),
  preview: (id, change) => {
    stopPrecache();
    if (ram.session || gpu.session) stop();
    motionAI?.hide();
    if (isGpu()) {
      gpu.setOverride(id, change);
      gpu.renderFrame(time, { playing: false });
      return;
    }
    if (performance.now() - lastPreview < 100) return;
    lastPreview = performance.now();
    clearTimeout(previewTimer);
    previewTimer = setTimeout(() => {
      if (gizmo.drag) latest = socket.send({ cmd: "preview_patch", t: time, scale: .5, revision: project.revision,
        operations: patchTransform(id, change) });
    }, 20);
  },
  commit: (id, changes) => {
    clearTimeout(previewTimer);
    gpu.clearOverrides();
    void commit(patchTransform(id, changes));
  },
  edit: id => inlineEdit(id),
});

const timeline = new Timeline($("timeline"), {
  select, seek: (t, settled) => { if (ram.session || gpu.session) stop(); seek(t, settled); },
  selectAudio,
  commit: operations => {
    if (ram.session || gpu.session) stop();
    void commit(operations);
  },
});
const desk = cutting ? cutDesk(api, (t,keepView=false) => {
  timeline.callbacks.seek(t, true);
  if(!keepView)timeline.setZoom(timeline.zoom);
}, (ops, revision) => {
  if (ram.session || gpu.session) stop();
  return commit(ops, "spec/patch", {revision});
}, () => { if (ram.session || gpu.session) stop(); }, () => renderFull(), pos => {
  if(ram.session || gpu.session)return;
  if(pos==null){seek(time);return;}
  clearTimeout(settle);
  clearTimeout(seekTimer);
  if(isGpu())gpu.seek(pos, false);
  else latest=socket.send({cmd:"seek",t:pos,scale:.5,maxEdge:viewportEdge(),revision:project.revision});
}) : null;
$("story-mode").onclick = async () => {
  if (!ready) return;
  await prepareNavigation();
  const url = new URL(workspaceURL("/"), location.href);
  url.searchParams.set("mode","story");
  const picked = desk?.messageTarget();
  const layer = cutting ? (picked?.kind==="layer" && picked.clipId) : selected;
  if (layer) url.searchParams.set("layer",layer);
  location.assign(url);
};
$("motion-mode").onclick = $("cut-mode").onclick = async event => {
  if ((event.currentTarget.id === "cut-mode") === cutting || !ready) return;
  await prepareNavigation();
  const url = new URL(location.href);
  if (cutting) url.searchParams.delete("mode");
  else url.searchParams.set("mode", "cut");
  url.searchParams.set("t", time);
  url.searchParams.set("zoom", timeline.zoom);
  location.assign(url);
};
const sourceInspector = new SourceInspector({
  status, time: () => time,
  import: request => queueEdit(() => request(project.revision), { rethrow: true, message: "已导入素材" }),
});
const gpu = new GPUPlayer(canvas, {
  onFrame: (metadata, playing) => applyGpuFrame(metadata, playing),
  onStatus: note => { $("ram-status").textContent = note; },
  onEnd: t => {
    $("play").textContent = "▶";$("play").dataset.icon="play";$("play").setAttribute("aria-label","播放预览");
    $("gizmo").style.visibility = "";
    setTime(t);
  },
});
const ram = new RAMPlayer((bitmap, metadata) => draw(bitmap, metadata, true), note => {
  $("ram-status").textContent = note;
}, (t, error) => {
  $("play").textContent = "▶";$("play").dataset.icon="play";$("play").setAttribute("aria-label","播放预览");
  $("gizmo").style.visibility = "";
  seek(t);
  if (error) status(error, true);
});

const motionAI = cutting ? null : motionNeural($("motion-ai"), timeline.neuralCache);
if (motionAI) $("motion-ai").onchange = () => setTime(time);

function stop() {
  ram.stop();
  gpu.stop({ keepFrame: true });
  $("play").textContent = "▶";$("play").dataset.icon="play";$("play").setAttribute("aria-label","播放预览");
  $("gizmo").style.visibility = "";
  seek(time);
}

function select(id, keepTimeline = false, keepGizmo = false) {
  if (!project) return;
  if (id === selected && selectedAudio === null) {
    if (id && !keepTimeline) timeline.reveal(id);
    return;
  }
  selectedAudio = null;
  selected = id;
  $("inspector-scroll").scrollTop = 0;
  canvas.dataset.selected = selected || "";
  if (!keepTimeline) timeline.reveal(selected);
  else timeline.setSelection(selected);
  if (!keepGizmo) gizmo.update(probe, selected, main().width, main().height);
  else {
    gizmo.selection = selected;
    gizmo.draw(null, [], true);
  }
  refreshInspector();
}

stage.parentElement.addEventListener("pointerdown", event => {
  if (event.button === 0 && (event.target === event.currentTarget || event.target === stage)) {
    select(null);
  }
});

function selectAudio(id) {
  selected = null;
  selectedAudio = id;
  $("inspector-scroll").scrollTop = 0;
  canvas.dataset.selected = "";
  timeline.setSelection(null, id);
  gizmo.update(probe, null, main().width, main().height);
  refreshInspector();
}

function selectedClip() {
  const audio = selectedAudio !== null;
  const list = audio ? project.spec.audio?.tracks ?? [] : main().layers;
  const id = audio ? selectedAudio : selected;
  const index = list.findIndex(clip => clip.id === id);
  const path = audio ? "/audio/tracks" : "/compositions/main/layers";
  return { audio, list, index, clip: list[index], path };
}

const composer = motionComposer(api, desk?.copyContext ?? motionContext, () => {
  if (desk) return { fingerprint: project.fingerprint, seconds: time, ...desk.messageTarget() };
  const { clip, audio } = selectedClip();
  return { fingerprint: project.fingerprint, seconds: time, clipId: clip?.id ?? null,
    kind: !clip ? "canvas" : audio ? "audio" : "layer" };
});

const clipActions = $("clip-actions");
const clipToggle = clipActions.querySelector('[data-action="toggle"]');
function updateClipActions({ clip, audio }) {
  clipActions.hidden = !clip;
  if (!clip) return;
  const off = clip.enabled === false;
  const label = audio ? (off ? "取消静音" : "静音") : (off ? "显示" : "隐藏");
  clipToggle.title = label;
  clipToggle.setAttribute("aria-label", label);
  const sound = "M3 9v6h4l6 5V4L7 9z";
  const eye = "M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12zM15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0";
  clipToggle.querySelector("path").setAttribute("d", audio
    ? sound + (off ? "M17 10l5 5m0-5-5 5" : "M16 8q4 4 0 8M19 5q6 7 0 14")
    : off ? "M3 3l18 18M9 5.5Q16 3 22 12l-2.5 3M5 8l-3 4q6 9 14 6" : eye);
}

function editClip(action) {
  const { clip, audio, list, index, path } = selectedClip();
  if (!clip) return;
  const revision = project.revision, address = `${path}/${index}`;
  const nameField = audio ? "comment" : "name";
  const name = clip[nameField] || clip.id;
  if (action === "rename") {
    const dialog = $("rename-dialog"), input = $("rename-value");
    input.value = name;
    $("rename-title").textContent = audio ? "重命名音轨" : "重命名图层";
    $("rename-form").onsubmit = event => {
      event.preventDefault();
      const value = input.value.trim();
      if (!value) { input.focus(); return; }
      dialog.close();
      if (value !== name) void commit([{ op: "add", path: `${address}/${nameField}`, value }], "spec/patch", { revision });
    };
    dialog.showModal();
    input.select();
    return;
  }
  let operation, selection;
  if (action === "duplicate") {
    const id = crypto.randomUUID();
    operation = { op: "add", path: `${path}/${index + 1}`, value: { ...clip, id, [nameField]: `${name} 副本` } };
    selection = { id, audio };
  } else if (action === "remove") {
    const child = !audio && list.find(layer => layer.parent === clip.id);
    if (child) { status(`「${name}」是「${child.name || child.id}」的父图层，请先处理子图层。`, true); return; }
    operation = { op: "remove", path: address };
  } else if (action === "toggle") {
    operation = { op: "add", path: `${address}/enabled`, value: clip.enabled === false };
  } else return;
  void commit([operation], "spec/patch", { revision, selection });
}

$("rename-cancel").onclick = () => $("rename-dialog").close();
clipActions.onclick = event => {
  const button = event.target.closest("button[data-action]");
  if (button) editClip(button.dataset.action);
};

function refreshInspector() {
  const selection = selectedClip();
  alignmentPanel();
  updateClipActions(selection);
  sourceInspector.update(project, selection.clip?.assetId ?? selection.clip?.sourceInk?.assetId);
  inspector(inspectorDom, selectedLayer(), time, project.fontWarnings, {
    audio: (field, value) => void commit([{ op: "add", path: selection.path + "/" + selection.index + "/" + field, value }]),
    field: (field, value) => void fieldPatch(selected, field, value),
    numeric: (field, original, value) =>
      void fieldPatch(selected, field, editedValue(original, time, project.spec.meta.fps, value)),
    transform: changed => void commit(patchTransform(selected, changed)),
  }, selection.audio ? selection.clip : undefined);
}

function fieldPatch(id, field, value) {
  const index = selectedIndex(id);
  return commit([{ op: "add", path: `/compositions/main/layers/${index}/${field}`, value }]);
}

function inlineEdit(id) {
  if (editing || selectedLayer(id)?.type !== "text") return;
  select(id);
  const layer = selectedLayer(id), range = stage.getBoundingClientRect();
  const box = probe.find(item => item.id === id);
  if (!box) return;
  const matrix = $("gizmo").getScreenCTM();
  const points = box.vertices.map(([x, y]) => new DOMPoint(x, y).matrixTransform(matrix));
  const xs = points.map(p => p.x), ys = points.map(p => p.y);
  const textarea = document.createElement("textarea");
  textarea.className = "inline-editor";
  textarea.setAttribute("aria-label", "编辑画布文字");
  textarea.value = layer.text;
  Object.assign(textarea.style, { left: `${Math.max(0, Math.min(...xs) - range.left)}px`,
    top: `${Math.max(0, Math.min(...ys) - range.top)}px`,
    width: `${Math.min(range.width, Math.max(175, Math.max(...xs) - Math.min(...xs) + 20))}px`,
    height: `${Math.min(range.height, Math.max(60, Math.max(...ys) - Math.min(...ys) + 10))}px` });
  const close = save => {
    if (editing !== textarea) return;
    editing = null;
    const text = textarea.value;
    textarea.remove();
    if (save && text !== layer.text) void fieldPatch(id, "text", text);
  };
  textarea.addEventListener("blur", () => close(true));
  textarea.addEventListener("keydown", event => {
    if (event.key === "Escape" || (event.key === "Enter" && (event.ctrlKey || event.metaKey))) {
      event.preventDefault(); close(event.key !== "Escape");
    }
  });
  editing = textarea;
  stage.append(textarea);
  textarea.focus();
  textarea.select();
}

function hydrate(data, message) {
  clearSettled();
  if (data.revision !== project?.revision) {
    stopPrecache();
    if (ram.session || gpu.session) stop();
    cachedRanges = [];
    timeline.setCachedFrames([]);
  }
  project = data;
  composer.connect(data.projectId);
  $("story-mode").disabled = false;
  for (const id of ["motion-mode","cut-mode"]) {
    $(id).disabled = false;
    $(id).setAttribute("aria-pressed", String((id === "cut-mode") === cutting));
  }
  previewQuality.disabled = !data.previewQualities;
  const reason = data.precisionReason || precisionReason(data.spec);
  const gpuOption = previewEngine.querySelector('option[value="gpu"]');
  gpuOption.disabled = !!reason;
  gpuOption.textContent = reason ? `实时 GPU（${reason}需精校）` : "实时 GPU";
  const engine = ["gpu","skia"].includes(cutView.engine) ? previewEngine.value : localStorage.getItem(enginePreference);
  previewEngine.value = reason || engine === "skia" ? "skia" : "gpu";
  if (!isGpu()) gpu.pauseAllVideos();
  socket ??= connectViewport();
  $("grade-link").hidden = cutting || !data.gradeProject;
  $("grade-link").onclick = $("grade-link").hidden ? null : async () => {
    await prepareNavigation();
    location.assign("/grade?" + new URLSearchParams({project: data.gradeProject, t: time.toFixed(2)}));
  };
  $("reference-link").href = `/references?${new URLSearchParams({ project: data.projectId ?? projectId ?? "." })}`;
  $("settings-link").href = `/settings?${new URLSearchParams({ project: data.projectId ?? projectId ?? "." })}`;
  const initial = !ready;
  const resume = initial && history.state?.studio;
  if (initial) {
    const at = Number(new URLSearchParams(location.search).get("t"));
    const layer = new URLSearchParams(location.search).get("layer");
    if (!cutting && layer && selectedLayer(layer)) selected = layer;
    try { localStorage.setItem("motionforge.lastVersion." + data.groupId, data.projectId); } catch {}
    if (Number.isFinite(at) && at >= 0) {
      time = frameTime(at);
      comparisonTime = at;
    }
  }
  $("library-link").href = "/projects?" + new URLSearchParams({ project: data.projectId });
  $("versions-link").disabled = data.projectId === ".";
  $("current-version").textContent = data.versionName;
  $("versions-link").title = "当前版本 · " + data.versionName + " · 打开版本管理";
  $("version-create").disabled = !!data.externalError || data.projectId === ".";
  if (resume && resume.projectId === project.projectId) {
    selected = resume.selected;
    selectedAudio = resume.audio;
    time = frameTime(resume.time);
    comparisonTime = resume.comparisonTime ?? null;
  }
  // Start decoders and the grading monitor at the restored playhead, not at frame zero.
  desk?.load(data, time);
  gpu.setProject(isGpu() ? project : null, time);
  gpu.setQuality(activeQuality());
  ready = true;
  if (selected && !selectedLayer()) selected = null;
  if (selectedAudio !== null && !selectedClip().clip) selectedAudio = null;
  canvas.dataset.selected = selected || "";
  const projectTitle = project.projectTitle || project.spec.meta.title || "MotionForge";
  document.title = projectTitle + " · " + data.versionName;
  $("duration").textContent = `/ ${timecode(project.spec.meta.duration)}`;
  $("frame-rate").textContent = `${project.spec.meta.fps} fps`;
  $("undo").disabled = !data.canUndo;
  $("redo").disabled = !data.canRedo;
  $("export-link").disabled = !!data.externalError;
  $("review-link").disabled = false;
  timeline.update(project.spec, selected, selectedAudio, project.assets);
  if (initial) {
    const args = new URLSearchParams(location.search);
    if (!cutting && ["view-cut", "view-audio", "view-layers"].includes(args.get("view"))) timeline.view(args.get("view"));
    timeline.setTime(time);
    if (Number(args.get("zoom")) > 1) timeline.setZoom(Number(args.get("zoom")));
  }
  if (resume && resume.projectId === project.projectId) {
    timeline.view(resume.view);
    timeline.setTime(time);
    timeline.setZoom(resume.zoom);
    history.replaceState(null, "");
  }
  review.hydrate(initial);
  fitStage();
  if (!cutting) refreshInspector();
  status(data.externalError ?? message, !!data.externalError);
  setTime(time);
  renderFull();
  clearTimeout(audioPrefetchTimer);
  audioPrefetchTimer = setTimeout(() => {
    if (project) void ram.prefetchAudio(project);
  }, 150);
}

async function load(message = "已保存") {
  if (ram.session || gpu.session) stop();
  try { hydrate(await api("project"), message); }
  catch (error) { status(error.message, true); }
}

function queueEdit(request, { selection, rethrow = false, message = "已保存" } = {}) {
  saving++;
  const pending = chain.then(async () => {
    status("正在保存…");
    try {
      const data = await request();
      const next = selection ?? data.importedClip;
      if (next) {
        selected = next.audio ? null : next.id;
        selectedAudio = next.audio ? next.id : null;
      }
      hydrate(data, message);
    } catch (error) {
      if (error.status === 409) await load();
      status(error.message, true);
      if (rethrow) throw error;
    }
  });
  chain = pending.catch(() => {}).finally(() => saving--);
  return pending;
}

function commit(operation, path = "spec/patch", { revision = project.revision, ...options } = {}) {
  return queueEdit(() => api(path, operation ? { revision, operations: operation } : { revision: project.revision }), options);
}

function startPlayback(position) {
  desk?.hidePreview();
  const mix=cutting?audition(project):project;
  stopPrecache();
  clearTimeout(settle);
  clearTimeout(seekTimer);
  latest = 0;
  $("play").textContent = "❚❚";$("play").dataset.icon="pause";$("play").setAttribute("aria-label","暂停预览");
  $("gizmo").style.visibility = "hidden";
  if (isGpu()) {
    gpu.setQuality(activeQuality());
    gpu.play(position,mix);
    return;
  }
  ram.begin(command => socket.send({ ...command, revision: project.revision }), mix, position,
    activeQuality());
}

$("play").addEventListener("click", () => {
  if (!ready) return;
  if (ram.session || gpu.session) { stop(); return; }
  const last = frameTime(project.spec.meta.duration);
  startPlayback(time >= last ? 0 : time);
});
previewEngine.addEventListener("change", () => {
  clearSettled();
  localStorage.setItem(enginePreference, previewEngine.value);
  stopPrecache();
  if (ram.session || gpu.session) stop();
  if (isGpu()) {
    if (project) {
      gpu.setProject(project);
      gpu.setQuality(activeQuality());
      gpu.seek(time);
    }
  } else {
    gpu.pauseAllVideos();
    gpu.setProject(null);
    cachedRanges = [];
    timeline.setCachedFrames([]);
    if (project) renderFull();
  }
});
previewQuality.addEventListener("change", () => {
  localStorage.setItem(qualityPreference, previewQuality.value);
  if (project && motionAI) setTime(time);
  if (isGpu()) {
    gpu.setQuality(activeQuality());
    return;
  }
  stopPrecache();
  cachedRanges = [];
  timeline.setCachedFrames([]);
  if (ram.session) startPlayback(time);
  else { renderFull(); schedulePrecache(120); }
});
$("undo").addEventListener("click", () => void commit(null, "undo"));
$("redo").addEventListener("click", () => void commit(null, "redo"));
async function prepareNavigation() {
  if (ram.session || gpu.session) stop();
  editing?.blur();
  finishNudge();
  await chain;
  if (!ready) return;
  history.replaceState({ studio: editorState() }, "");
}

function editorState() {
  const view = timeline.audioOnly ? "view-audio" : timeline.cut ? "view-cut" : "view-layers";
  return { projectId: project.projectId, time, comparisonTime, selected, audio: selectedAudio,
    view, zoom: timeline.zoom };
}

const review = reviewMode({
  clipNeighbors,
  api, timecode, frameAt, totalFrames, editorState, prepareNavigation,
  project: () => project, time: () => time, playing: () => !!(ram.session || gpu.session),
  displayed: () => canvas.dataset.revision === String(project.revision) ? Number(canvas.dataset.frame) : NaN,
  pause: () => { if (ram.session || gpu.session) stop(); },
  seek, load,
  resize: () => {
    fitStage();
    if (!review.active) {
      timeline.setZoom(timeline.zoom);
      refreshInspector();
    }
    seek(time);
  },
});

$("export-link").onclick = async () => {
  if (!ready) return;
  await prepareNavigation();
  if (!project.externalError) location.assign(workspaceURL("/export"));
};

function workspaceURL(path) {
  const state = editorState();
  return path + "?" + new URLSearchParams({project:project.projectId, t:state.time,
    view:state.view, zoom:state.zoom, ...(cutting ? {mode:"cut"} : {})});
}
for (const id of ["library-link","reference-link","settings-link"]) $(id).onclick = async event => {
  if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  if (!ready) return;
  event.preventDefault();
  await prepareNavigation();
  location.assign(workspaceURL($(id).pathname));
};

function finishNudge() {
  if (!nudge) return;
  const { box, id, dx, dy, at, revision, timer } = nudge;
  nudge = null;
  clearTimeout(timer);
  gizmo.draw();
  if (id === selected && at === time && revision === project.revision) shiftBox(box, dx, dy);
}
window.addEventListener("keyup", event => {
  if (!nudge || !event.key.startsWith("Arrow")) return;
  clearTimeout(nudge.timer);
  nudge.timer = setTimeout(finishNudge, 130);
});
window.addEventListener("blur", finishNudge);
window.addEventListener("pointerdown", finishNudge, true);
window.addEventListener("keydown", event => {
  if (!project || review.active || event.target.closest?.("input,textarea,select,dialog,[contenteditable]")) return;
  if (event.key === "Escape") {
    if (nudge) { clearTimeout(nudge.timer); nudge = null; gizmo.draw(); }
    gizmo.cancel();
    setReference("");
    alignmentPanel();
    return;
  }
  if (event.target === $("gizmo") && selected && event.key.startsWith("Arrow") && !gizmo.drag) {
    const box = activeBox();
    if (!canMove(box)) return;
    event.preventDefault();
    const step = event.shiftKey ? 10 : 1;
    nudge ??= { id: selected, at: time, revision: project.revision, box, dx: 0, dy: 0 };
    nudge.dx += step * ((event.key === "ArrowRight") - (event.key === "ArrowLeft"));
    nudge.dy += step * ((event.key === "ArrowDown") - (event.key === "ArrowUp"));
    const { dx, dy } = nudge;
    gizmo.draw({ ...box, vertices: box.vertices.map(([x, y]) => [x + dx, y + dy]),
      anchor: [box.anchor[0] + dx, box.anchor[1] + dy] });
    clearTimeout(nudge.timer);
    nudge.timer = setTimeout(finishNudge, 450);
    return;
  }
  if (nudge) finishNudge();
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "z") {
    event.preventDefault(); $(event.shiftKey ? "redo" : "undo").click();
  } else if (event.target.closest?.("button,a")) return;
  else if (event.key === "Delete" || event.key === "F2" || ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "d")) {
    if (!selectedClip().clip) return;
    event.preventDefault();
    editClip({ Delete: "remove", F2: "rename" }[event.key] ?? "duplicate");
  } else if (event.code === "Space") { event.preventDefault(); $("play").click(); }
  else if (event.code === "ArrowLeft" || event.code === "ArrowRight") {
    event.preventDefault(); seek(time + (event.code === "ArrowRight" ? 1 : -1) / project.spec.meta.fps);
  }
});

new ResizeObserver(fitStage).observe(stage.parentElement);
const resizeGrip = $("sequence-resize"), workspace = resizeGrip.closest(".workspace");
function sizeTimeline(px) {
  const height = Math.min(Math.max(175, px), Math.max(175, workspace.clientHeight - 300));
  workspace.style.setProperty("--timeline-height", height + "px");
  resizeGrip.setAttribute("aria-valuenow", String(Math.round(height)));
  timeline.setTime(time);
}
resizeGrip.onpointerdown = event => {
  if (event.button === 0) resizeGrip.setPointerCapture(event.pointerId);
};
resizeGrip.onpointermove = event => {
  if (resizeGrip.hasPointerCapture(event.pointerId)) sizeTimeline(workspace.getBoundingClientRect().bottom - event.clientY);
};
resizeGrip.ondblclick = () => workspace.style.removeProperty("--timeline-height");
resizeGrip.onkeydown = event => {
  if (!["ArrowUp","ArrowDown"].includes(event.key)) return;
  event.preventDefault();
  sizeTimeline(resizeGrip.parentElement.offsetHeight + (event.key === "ArrowUp" ? 24 : -24));
};

const versionsDialog = $("versions-dialog"), versionForm = $("version-form");
function versionError(message) {
  $("version-error").textContent = message;
  $("version-error").hidden = !message;
}
const manager = $("versions");
let versionRequest = 0;
$("versions-link").onclick = () => {
  if (!ready || manager.open) return;
  if (ram.session || gpu.session) stop();
  $("version-count").textContent = "";
  $("version-list").textContent = "正在读取版本…";
  manager.showModal();
  void loadVersions();
};
$("manager-close").onclick = () => manager.close();
manager.onclick = event => {
  if (event.target !== manager) return;
  const box = manager.getBoundingClientRect();
  if (event.clientX < box.left || event.clientX > box.right ||
      event.clientY < box.top || event.clientY > box.bottom) manager.close();
};
function revealVersion() {
  const list = $("version-list"), current = list.querySelector("[aria-current]");
  if (!current || !list.clientHeight) return;
  const offset = current.getBoundingClientRect().top - list.getBoundingClientRect().top;
  if (offset < 0 || offset + current.offsetHeight > list.clientHeight) list.scrollTop += offset - 6;
}
async function openVersion(id, replace = false) {
  if (id === project.projectId) { manager.close(); return; }
  await prepareNavigation();
  versionsDialog.close();
  manager.close();
  const view = timeline.audioOnly ? "view-audio" : timeline.cut ? "view-cut" : "view-layers";
  const url = "/?" + new URLSearchParams({ project: id, t: comparisonTime ?? time, view, zoom: timeline.zoom,
    ...(cutting ? {mode: "cut"} : {}) });
  navigating = true;
  if (replace) location.replace(url);
  else location.assign(url);
}
async function removeVersion(item) {
  await prepareNavigation();
  const current = item.id === project.projectId;
  const prompt = "删除版本「" + item.name + "」？" + (current ? "删除后将切回主版本。" : "") +
    "可以从版本列表底部的「已删除」恢复。素材、导出文件和其他版本都会保留。";
  confirmDelete(prompt, async () => {
    const result = await api("versions/delete", { versionId: item.id });
    if (current) await openVersion(result.nextProjectId, true);
    else await loadVersions();
  }, loadVersions);
}

function versionLabel(item) {
  const label = document.createElement("span");
  label.className = "version-label";
  label.append(item.name);
  const stamp = versionTime(item);
  if (stamp) {
    const time = document.createElement("time");
    time.dateTime = new Date(item.mtime * 1000).toISOString();
    time.title = "最后更新 · 本地时间";
    time.textContent = stamp;
    label.append(time);
  }
  return label;
}

function versionRow(item) {
  const row = document.createElement("div");
  row.className = "version-row";
  const open = document.createElement("button");
  open.className = "version-open";
  open.type = "button";
  open.title = item.name + " · " + item.taskId;
  const tags = [];
  if (item.id === project.projectId) {
    row.setAttribute("aria-current", "true");
    tags.push("当前版本");
  }
  if (item.archived) tags.push("已归档");
  open.append(versionLabel(item));
  if (tags.length) {
    const note = document.createElement("small");
    note.textContent = tags.join(" · ");
    open.append(note);
  }
  open.onclick = () => openVersion(item.id);
  row.append(open);
  if (item.canDelete) {
    const remove = document.createElement("button");
    remove.className = "quiet version-delete";
    remove.type = "button";
    remove.title = "删除版本";
    remove.setAttribute("aria-label", "删除版本 " + item.name);
    remove.innerHTML = '<svg viewBox="0 0 20 20" width="15" height="15" aria-hidden="true"><path d="M3 5h14M8 5V3h4v2m-7 0 1 12h8l1-12M8 8l.4 6m3.6-6-.4 6" stroke="currentColor" stroke-width="1.5" fill="none" stroke-linecap="round" stroke-linejoin="round"/></svg>';
    remove.onclick = () => removeVersion(item);
    row.append(remove);
  }
  return row;
}
function deletedVersions(items, expanded) {
  const details = document.createElement("details");
  details.open = expanded;
  const summary = document.createElement("summary");
  summary.textContent = "已删除（" + items.length + "）";
  details.append(summary);
  for (const item of items) {
    const row = document.createElement("div"), label = document.createElement("span");
    row.className = "version-row";
    label.className = "version-removed";
    label.append(versionLabel(item));
    const restore = document.createElement("button");
    restore.type = "button";
    restore.className = "quiet version-restore";
    restore.textContent = "恢复";
    restore.dataset.icon = "reset";
    restore.setAttribute("aria-label", "恢复版本 " + item.name);
    restore.onclick = async () => {
      restore.disabled = true;
      try {
        await api("versions/restore", { versionId: item.id });
        await loadVersions();
        status("已恢复版本「" + item.name + "」");
      } catch (error) {
        restore.disabled = false;
        status(error.message, true);
      }
    };
    row.append(label, restore);
    details.append(row);
  }
  return details;
}
async function loadVersions() {
  if (!manager.open) return;
  const request = ++versionRequest;
  const list = $("version-list");
  try {
    await chain;
    if (!manager.open || request !== versionRequest) return;
    const data = await api("versions");
    if (!manager.open || request !== versionRequest) return;
    $("version-count").textContent = data.versions.length;
    const expanded = !!list.querySelector("details[open]");
    list.replaceChildren(...data.versions.map(versionRow));
    if (data.deleted?.length) list.append(deletedVersions(data.deleted, expanded));
    revealVersion();
  } catch (error) {
    if (manager.open && request === versionRequest) list.textContent = error.message;
  }
}
$("versions-close").onclick = () => versionsDialog.close();
$("version-create").onclick = async () => {
  await prepareNavigation();
  if (!manager.open || versionsDialog.open || project.externalError) return;
  versionError("");
  versionForm.reset();
  versionsDialog.showModal();
  $("version-name").focus();
};
document.addEventListener("visibilitychange", () => {
  if (!document.hidden && manager.open) void loadVersions();
});
versionForm.onsubmit = async event => {
  event.preventDefault();
  const button = versionForm.querySelector("button");
  if (button.disabled) return;
  button.disabled = $("versions-close").disabled = true;
  versionsDialog.oncancel = event => event.preventDefault();
  versionError("");
  try {
    const name = $("version-name").value.trim();
    const result = await api("versions", { revision: project.revision, name });
    await openVersion(result.id);
  } catch (error) {
    versionError(error.message);
  } finally {
    button.disabled = $("versions-close").disabled = false;
    versionsDialog.oncancel = null;
  }
};
import { connectAgent } from "./agent.js";
let pointerDown = false;
addEventListener("pointerdown", () => pointerDown = true, true);
for (const name of ["pointerup","pointercancel","blur"])
  addEventListener(name, () => pointerDown = false, true);

connectAgent(() => {
  if (!ready || !project) return null;
  const {projectId, revision, fingerprint} = project;
  const fps = project.spec.meta.fps;
  const {editing, ...details} = desk?.agent.state() ?? {
    selected:selectedAudio != null ? ["audio:"+selectedAudio] : selected ? ["layer:"+selected] : [],
    tool:"select", panel:"motion"
  };
  const focus = document.activeElement;
  const busy = !!(review.active || editing || saving || navigating || pointerDown || gizmo.drag || timeline.drag ||
    document.querySelector("dialog[open]") || focus?.isContentEditable ||
    focus?.matches("textarea,select,input:not([type=button]):not([type=checkbox])"));
  return {projectId, revision, fingerprint, mode:cutting?"cut":"motion", fps,
    frame:Math.round(time*fps), zoom:timeline.zoom, playing:!!(gpu.session || ram.session),
    focused:document.hasFocus(), busy, ...details};
}, async ({op,value}) => {
  const {duration,fps} = project.spec.meta;
  switch (op) {
    case "verify": break;
    case "seek":
      if (value < 0 || value >= Math.ceil(duration*fps)) throw Error("frame outside timeline");
      timeline.callbacks.seek(value/fps,true);
      break;
    case "panel":
    case "select":
      if (!desk) throw Error("cut mode required");
      desk.agent[op](value);
      break;
    case "zoom": timeline.setZoom(value); break;
    case "pause": stop(); break;
    case "play":
      if (!gpu.session && !ram.session) startPlayback(time);
      for (let i=0; i<60; ++i) {
        const session = gpu.session || ram.session;
        if (!session) throw Error("playback failed or ended");
        if (session.clockStart != null) return;
        await new Promise(done => setTimeout(done,50));
      }
      throw Error("playback not confirmed");
    case "refresh":
      if (ram.session || gpu.session) stop();
      hydrate(await api("project"), "已同步外部修改");
      break;
    default: throw Error("unsupported command");
  }
});
void load();
