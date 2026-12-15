import { ViewportSocket, api, projectId } from "./ws.js?v=8";
import { Gizmo } from "./gizmo.js";
import { Timeline } from "./timeline.js?v=5";
import { editedValue, inspector, transformAt, transformPatch } from "./inspector.js?v=4";
import { RAMPlayer } from "./ram_player.js?v=3";
import { GPUPlayer, precisionReason } from "./gpu_player.js?v=6";
import { SourceInspector } from "./media.js?v=2";
import { neuralPanel } from "./neural.js?v=1";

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
const inspectorDom = { content: $("inspector-content"), type: $("layer-type"), warnings: $("font-notice") };
let project, selected = null, time = 0, probe = [], latest = 0, ready = false;
let selectedAudio = null;
let settle, previewTimer, seekTimer, lastPreview = 0, exportTimer, editing, lastSeek = 0, socket;
let chain = Promise.resolve();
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

function viewportEdge() {
  const dpr = window.devicePixelRatio || 1;
  return Math.min(2560, Math.max(960, Math.ceil(Math.max(stage.clientWidth, stage.clientHeight) * dpr)));
}

function showSettled(maxEdge, settled) {
  const key = `${project.revision}:${time}:${maxEdge}`;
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

const exportFormat = $("format"), exportOptions = $("export-options"), exportSettings = $("export-settings");
const exportButton = $("export"), exportStatus = $("export-status"), exportMessage = $("export-message");
const exportEta = $("export-eta"), exportProgress = $("export-progress");
const cancelExport = $("cancel-export");
let activeExportJobId, cancelRequest;
let displayedExportPath;
const exportPreference = "motionforge.exportOptions";
let exportPreferences = {};
let legacyExportAvailable = true;
try { exportPreferences = JSON.parse(localStorage.getItem(exportPreference)) || {}; } catch {}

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
  if (isGpu() || !ready || !project || !socket || !project.previewQualities) return;
  if (ram.session || gizmo.drag || timeline.drag || precache.requestId !== null) return;
  clearTimeout(precache.timer);
  precache.timer = setTimeout(stepPrecache, delay);
}

function stepPrecache() {
  precache.timer = null;
  if (isGpu() || !ready || !project || !socket || !project.previewQualities) return;
  if (ram.session || gizmo.drag || timeline.drag || precache.requestId !== null) return;
  const end = totalFrames();
  const startFrame = frameAt(time);
  if (end <= 0 || startFrame >= end) return;
  const quality = previewQuality.disabled ? "quarter" : previewQuality.value;
  const chunkSize = quality === "sharp" ? 8 : 16;
  const next = nextUncachedRange(cachedRanges, startFrame, end, chunkSize);
  if (!next) return;
  precache.startFrame = startFrame;
  precache.requestId = socket.send({
    cmd: "ram_preview", precache: true, frameStart: next[0], frameEnd: next[1], quality, revision: project.revision,
  });
}

function frameTime(t) {
  const { fps, duration } = project.spec.meta;
  return Math.min((Math.ceil(duration * fps - 1e-9) - 1) / fps, Math.max(0, Math.round(t * fps) / fps));
}

function timecode(seconds) {
  const ms = Math.round(seconds * 1000), pad = (n, width = 2) => String(n).padStart(width, "0");
  return `${pad(Math.floor(ms / 3600000))}:${pad(Math.floor(ms / 60000) % 60)}:${pad(Math.floor(ms / 1000) % 60)}.${pad(ms % 1000, 3)}`;
}

function setTime(seconds) {
  time = frameTime(seconds);
  $("time").textContent = timecode(time);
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
        ram.accept(meta, blob, meta.quality ?? (previewQuality.disabled ? "quarter" : previewQuality.value));
      }
      return;
    }
    if (meta.requestId !== latest) return;
    try {
      const bitmap = await createImageBitmap(blob);
      if (!isGpu() && meta.requestId === latest && meta.revision === project.revision) {
        draw(bitmap, meta);
        if ((meta.settled || meta.scale === 1) && !ram.session) schedulePrecache(120);
        if (meta.settled && pendingFull?.id === meta.requestId) {
          keepSettled(pendingFull.key, bitmap, meta);
          pendingFull = null;
          return;
        }
      }
      bitmap.close();
    } catch (error) { status(error.message, true); }
  },
  reload: ({ revision }) => {
    if (project && revision !== project.revision) void load("已同步外部修改");
  },
  done: message => {
    const currentQuality = previewQuality.disabled ? "quarter" : previewQuality.value;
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
  status: (message, id) => {
    if (id === undefined) {
      clearSettled();
      latest = 0;
      cachedRanges = [];
      timeline.setCachedFrames([]);
      stopPrecache();
    }
    if (ram.session && (id === undefined || id === ram.session.request?.id)) ram.fail(message);
    else if (id !== undefined && id === precache.requestId) stopPrecache();
    else status(message, true);
  },
});

function seek(seconds, settled = true) {
  if (!project) return;
  stopPrecache();
  setTime(seconds);
  clearTimeout(settle);
  clearTimeout(seekTimer);
  if (isGpu()) {
    gpu.seek(time);
    return;
  }
  latest = 0;
  if (showSettled(viewportEdge(), settled)) return;
  const send = () => {
    lastSeek = performance.now();
    latest = socket.send({ cmd: "seek", t: time, scale: .5, revision: project.revision });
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
  const maxEdge = viewportEdge();
  if (showSettled(maxEdge, true)) return;
  latest = socket.send({ cmd: "seek", t: time, scale: 1, maxEdge, revision: project.revision });
  pendingFull = { id: latest, key: `${project.revision}:${time}:${maxEdge}` };
}

function patchTransform(id, changes) {
  const index = selectedIndex(id);
  return transformPatch(main().layers[index], index, time, project.spec.meta.fps, changes);
}

const gizmo = new Gizmo($("gizmo"), {
  select: id => select(id, false, true),
  transform: id => transformAt(selectedLayer(id), time),
  preview: (id, change) => {
    stopPrecache();
    if (ram.session || gpu.session) stop();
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
const sourceInspector = new SourceInspector({
  status, time: () => time, confirm: confirmDelete,
  commit: (operations, revision, selection, rethrow) => commit(operations, "spec/patch", { revision, selection, rethrow }),
  import: request => queueEdit(() => request(project.revision), { rethrow: true, message: "已导入素材" }),
});
const gpu = new GPUPlayer(canvas, {
  onFrame: (metadata, playing) => applyGpuFrame(metadata, playing),
  onStatus: note => { $("ram-status").textContent = note; },
  onEnd: t => {
    $("play").textContent = "▶";
    $("gizmo").style.visibility = "";
    setTime(t);
  },
});
const ram = new RAMPlayer((bitmap, metadata) => draw(bitmap, metadata, true), note => {
  $("ram-status").textContent = note;
}, (t, error) => {
  $("play").textContent = "▶";
  $("gizmo").style.visibility = "";
  seek(t);
  if (error) status(error, true);
});

function stop() {
  ram.stop();
  gpu.stop({ keepFrame: true });
  $("play").textContent = "▶";
  $("gizmo").style.visibility = "";
  seek(time);
}

function select(id, keepTimeline = false, keepGizmo = false) {
  if (!project || (id === selected && selectedAudio === null)) return;
  selectedAudio = null;
  selected = id;
  canvas.dataset.selected = selected || "";
  if (!keepTimeline) timeline.update(project.spec, selected);
  else timeline.setSelection(selected);
  if (!keepGizmo) gizmo.update(probe, selected, main().width, main().height);
  else {
    gizmo.selection = selected;
    $("gizmo").querySelectorAll("polygon").forEach(el => el.classList.toggle("selected", el.dataset.layer === selected));
  }
  refreshInspector();
}

function selectAudio(id) {
  selected = null;
  selectedAudio = id;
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

const clipActions = $("clip-actions");
function updateClipActions({ clip, list, index, audio }) {
  clipActions.hidden = !clip;
  for (const button of clipActions.querySelectorAll("button")) {
    const action = button.dataset.action;
    button.disabled = !clip || (action === "raise" && (audio || index === list.length - 1))
      || (action === "lower" && (audio || index === 0));
    if (action === "raise" || action === "lower") button.hidden = audio;
    if (action === "toggle") button.textContent = audio ? (clip?.enabled === false ? "取消静音" : "静音")
      : (clip?.enabled === false ? "显示" : "隐藏");
  }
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
  } else {
    const target = index + (action === "raise" ? 1 : -1);
    if (audio || target < 0 || target >= list.length) return;
    operation = { op: "move", from: address, path: `${path}/${target}` };
  }
  void commit([operation], "spec/patch", { revision, selection });
}

$("rename-cancel").onclick = () => $("rename-dialog").close();
clipActions.onclick = event => {
  if (event.target.dataset.action) editClip(event.target.dataset.action);
};

const neural = neuralPanel({ api, commit, projectId, stop: () => { if (ram.session || gpu.session) stop(); },
  current: () => ({ layer: selectedLayer(), index: selectedIndex(), project, time }) });
function refreshInspector() {
  const selection = selectedClip();
  updateClipActions(selection);
  neural.update(selection.audio ? null : selection.clip, project.spec);
  sourceInspector.update(project, selection.clip?.assetId ?? selection.clip?.sourceInk?.assetId);
  inspector(inspectorDom, selectedLayer(), selectedIndex(), time, project.spec.meta.duration, project.fontWarnings, {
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
  previewQuality.disabled = !data.previewQualities;
  const reason = data.precisionReason || precisionReason(data.spec);
  const gpuOption = previewEngine.querySelector('option[value="gpu"]');
  gpuOption.disabled = !!reason;
  gpuOption.textContent = reason ? `实时 GPU（${reason}需精校）` : "实时 GPU";
  previewEngine.value = reason ? "skia" : localStorage.getItem(enginePreference) === "skia" ? "skia" : "gpu";
  if (!isGpu()) gpu.pauseAllVideos();
  gpu.setProject(isGpu() ? project : null);
  gpu.setQuality(previewQuality.disabled ? "quarter" : previewQuality.value);
  socket ??= connectViewport();
  const threeURL = () => {
    const args = new URLSearchParams({ project: project.projectId ?? projectId ?? ".", t: time });
    const layer = selectedLayer();
    if (layer?.id.startsWith("three-")) args.set("scene", layer.id.slice(6));
    $("three-link").href = `/3d?${args}`;
  };
  $("three-link").onclick = threeURL;
  threeURL();
  $("reference-link").href = `/references?${new URLSearchParams({ project: data.projectId ?? projectId ?? "." })}`;
  $("settings-link").href = `/settings?${new URLSearchParams({ project: data.projectId ?? projectId ?? "." })}`;
  ready = true;
  if (selected && !selectedLayer()) selected = null;
  if (selectedAudio !== null && !selectedClip().clip) selectedAudio = null;
  canvas.dataset.selected = selected || "";
  $("project-name").textContent = project.spec.meta.title || "MotionForge";
  $("duration").textContent = `/ ${timecode(project.spec.meta.duration)}`;
  $("frame-rate").textContent = `${project.spec.meta.fps} fps`;
  $("undo").disabled = !data.canUndo;
  $("redo").disabled = !data.canRedo;
  legacyExportAvailable = data.aeExportSupported !== false;
  const dimensions = project.spec.meta.renderCanvas;
  $("resolution").options[0].textContent = `项目分辨率 · ${dimensions.width} × ${dimensions.height}`;
  timeline.update(project.spec, selected, selectedAudio);
  fitStage();
  refreshInspector();
  status(data.externalError ?? message, !!data.externalError);
  renderExportList(data.exports ?? []);
  setTime(time);
  renderFull();
}

async function load(message = "已保存") {
  if (ram.session || gpu.session) stop();
  try { hydrate(await api("project"), message); }
  catch (error) { status(error.message, true); }
}

function queueEdit(request, { selection, rethrow = false, message = "已保存" } = {}) {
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
  chain = pending.catch(() => {});
  return pending;
}

function commit(operation, path = "spec/patch", { revision = project.revision, ...options } = {}) {
  return queueEdit(() => api(path, operation ? { revision, operations: operation } : { revision: project.revision }), options);
}

function startPlayback(position) {
  stopPrecache();
  clearTimeout(settle);
  clearTimeout(seekTimer);
  latest = 0;
  $("play").textContent = "❚❚";
  $("gizmo").style.visibility = "hidden";
  if (isGpu()) {
    gpu.setQuality(previewQuality.disabled ? "quarter" : previewQuality.value);
    gpu.play(position);
    return;
  }
  ram.begin(command => socket.send({ ...command, revision: project.revision }), project, position,
    previewQuality.disabled ? "quarter" : previewQuality.value);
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
      gpu.setQuality(previewQuality.disabled ? "quarter" : previewQuality.value);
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
  if (isGpu()) {
    gpu.setQuality(previewQuality.value);
    return;
  }
  stopPrecache();
  cachedRanges = [];
  timeline.setCachedFrames([]);
  if (ram.session) startPlayback(time);
  else schedulePrecache(120);
});
$("undo").addEventListener("click", () => void commit(null, "undo"));
$("redo").addEventListener("click", () => void commit(null, "redo"));
function savedExportOptions(format) {
  const saved = exportPreferences[format] || {};
  const resolution = Array.from($("resolution").options).some(option => option.value === saved.resolution)
    ? saved.resolution : "native";
  const options = { resolution };
  if (format === "mp4") options.bitrateMbps = Number.isFinite(saved.bitrateMbps) ? saved.bitrateMbps : 25;
  if (format === "aep") options.engine = legacyExportAvailable && saved.engine === "legacy" ? "legacy" : "direct";
  return options;
}

function loadExportOptions() {
  const format = exportFormat.value;
  const options = savedExportOptions(format);
  const bitrate = $("export-bitrate"), engine = $("export-engine");
  $("export-options-title").textContent = `${format.toUpperCase()} 导出设置`;
  for (const field of exportOptions.querySelectorAll("[data-export-for]")) field.hidden = field.dataset.exportFor !== format;
  $("resolution").value = options.resolution;
  bitrate.value = options.bitrateMbps ?? 25;
  bitrate.disabled = format !== "mp4";
  engine.options[1].disabled = !legacyExportAvailable;
  engine.value = options.engine ?? "direct";
}

exportOptions.addEventListener("beforetoggle", event => {
  const opening = event.newState === "open";
  exportSettings.setAttribute("aria-expanded", opening);
  if (!opening) return;
  loadExportOptions();
  const anchor = exportSettings.getBoundingClientRect();
  exportOptions.style.top = `${anchor.bottom + 8}px`;
  const right = Math.min(innerWidth - anchor.right, innerWidth - 286);
  exportOptions.style.right = `${Math.max(8, right)}px`;
});
exportFormat.addEventListener("change", () => {
  if (exportOptions.matches(":popover-open")) loadExportOptions();
});
$("export-options-form").addEventListener("submit", event => {
  event.preventDefault();
  const format = exportFormat.value;
  const options = { resolution: $("resolution").value };
  if (format === "mp4") options.bitrateMbps = $("export-bitrate").valueAsNumber;
  if (format === "aep") options.engine = $("export-engine").value;
  exportPreferences[format] = options;
  try { localStorage.setItem(exportPreference, JSON.stringify(exportPreferences)); } catch {}
  exportOptions.hidePopover();
});
function renderExportList(items) {
  const list = $("export-list");
  if (!items || items.length === 0) {
    const empty = document.createElement("p");
    empty.className = "empty";
    empty.textContent = "暂无导出文件。";
    list.replaceChildren(empty);
    return;
  }
  const nodes = items.map(item => {
    const row = document.createElement("div");
    row.className = "export-item";
    const badge = document.createElement("span");
    badge.className = "export-badge";
    badge.textContent = item.format.toUpperCase();
    const name = document.createElement("span");
    name.className = "export-name";
    name.textContent = item.engine === "legacy" ? `${item.name}（旧版）` : item.name;
    name.title = item.path;
    const actions = document.createElement("div");
    actions.className = "export-actions";
    const openFile = document.createElement("button");
    openFile.type = "button";
    openFile.className = "export-action export-open-file";
    openFile.title = "打开文件";
    openFile.setAttribute("aria-label", "打开文件");
    openFile.innerHTML = `<svg viewBox="0 0 20 20" width="13" height="13" aria-hidden="true"><path d="M11.5 3.5h5v5M16 4l-7 7M14.5 11.5v3.5A1.5 1.5 0 0 1 13 16.5H5A1.5 1.5 0 0 1 3.5 15V7A1.5 1.5 0 0 1 5 5.5h3.5" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></svg>`;
    openFile.addEventListener("click", async () => {
      openFile.disabled = true;
      try {
        const res = await api("exports/open", { relPath: item.relPath, action: "file" });
        if (res.isolatedDesktop) status("当前服务运行在沙箱会话中，请在本机终端启动 Studio 后调起系统播放器", true);
      }
      catch (error) { status(error.message, true); }
      finally { openFile.disabled = false; }
    });
    const openFolder = document.createElement("button");
    openFolder.type = "button";
    openFolder.className = "export-action export-open-folder";
    openFolder.title = "打开所在文件夹";
    openFolder.setAttribute("aria-label", "打开所在文件夹");
    openFolder.innerHTML = `<svg viewBox="0 0 20 20" width="13" height="13" aria-hidden="true"><path d="M2.5 5.5A1.5 1.5 0 0 1 4 4h4l1.5 2H16a1.5 1.5 0 0 1 1.5 1.5v7A1.5 1.5 0 0 1 16 16H4a1.5 1.5 0 0 1-1.5-1.5v-9Z" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"/></svg>`;
    openFolder.addEventListener("click", async () => {
      openFolder.disabled = true;
      try {
        const res = await api("exports/open", { relPath: item.relPath, action: "folder" });
        if (res.isolatedDesktop) status("当前服务运行在沙箱会话中，请在本机终端启动 Studio 后打开资源管理器", true);
      }
      catch (error) { status(error.message, true); }
      finally { openFolder.disabled = false; }
    });
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "export-action export-delete";
    remove.title = "删除导出文件";
    remove.setAttribute("aria-label", `删除导出文件 ${name.textContent}`);
    remove.innerHTML = `<svg viewBox="0 0 20 20" width="13" height="13" aria-hidden="true"><path d="M3.5 5.5h13m-9-2.5h5m2.5 2.5-.7 11h-8.6l-.7-11m3 3v5m4-5v5" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></svg>`;
    remove.addEventListener("click", () => confirmDelete(
      `删除导出文件「${name.textContent}」？文件可在项目交付目录的 .trash 中找回。`,
      async () => {
        const result = await api("exports/delete", { relPath: item.relPath, mtime: item.mtime });
        renderExportList(result.exports);
        if (displayedExportPath === item.path) {
          displayedExportPath = undefined;
          exportStatus.hidden = true;
        }
        status("已移入导出回收目录");
      },
      () => void api("exports").then(result => renderExportList(result.exports)).catch(() => {}),
    ));
    actions.append(openFile, openFolder, remove);
    row.append(badge, name, actions);
    return row;
  });
  list.replaceChildren(...nodes);
}

function showExportStatus(message, error = false) {
  exportStatus.hidden = false;
  exportStatus.dataset.error = error;
  if (exportMessage.textContent !== message) exportMessage.textContent = message;
  exportProgress.hidden = true;
  exportEta.hidden = true;
  cancelExport.hidden = true;
}

function remaining(seconds) {
  if (seconds == null) return "预计时间计算中";
  if (seconds < 60) return `预计剩余 ${seconds} 秒`;
  const minutes = Math.floor(seconds / 60);
  return `预计剩余 ${minutes} 分 ${seconds % 60} 秒`;
}

const exportLabels = {
  queued: "排队中", rendering: "正在渲染", finalizing: "正在写入视频",
  verifying: "正在质检", packaging: "正在整理 AE 素材", building: "正在构建 AE",
  "writing-aep": "正在写入 AEP", "checking-aep": "正在校验 AEP", "sampling-ae": "AE 正在渲染样帧",
  comparing: "正在对帧",
};

function showExportJob(info) {
  const terminal = ["done", "failed", "cancelled"].includes(info.status);
  exportButton.disabled = !terminal;
  if (terminal) {
    activeExportJobId = undefined;
    displayedExportPath = info.render?.aep || info.render?.output;
    if (info.status === "cancelled") {
      showExportStatus("导出已取消");
      return false;
    }
    const baked = info.render?.bakedLayers?.length;
    const result = info.verification?.kind === "structure"
      ? (baked ? `AEP 已导出 · ${baked} 个图层已转换为 PNG 序列 · ` : "AEP 已导出 · 结构校验通过 · ")
      : info.status === "done" ? "质检通过 · " : "质检发现差异 · ";
    const notice = info.warning && info.render?.aep ? `AE 工程已导出 · 对帧未通过 · ${info.warning} · `
      : info.warning ? `${info.warning} · ` : result;
    showExportStatus(info.error || notice
      + (info.render?.aep || info.render?.output || "查看导出报告"), info.status === "failed");
    return false;
  }
  activeExportJobId = info.jobId;
  const phase = info.phase || info.status;
  const percent = Math.floor(info.progress * 100);
  exportStatus.hidden = false;
  exportStatus.dataset.error = false;
  const cancelling = info.status === "cancelling";
  const publishing = info.status === "publishing";
  const message = cancelling ? "正在取消导出…" : publishing ? "正在保存导出文件…"
    : `${exportLabels[phase] || phase} · ${percent}%`;
  if (exportMessage.textContent !== message) exportMessage.textContent = message;
  exportProgress.hidden = false;
  if (cancelling || publishing || info.status === "queued" || (!info.measuring && !info.progress)) exportProgress.removeAttribute("value");
  else exportProgress.value = info.progress;
  exportEta.hidden = cancelling || publishing;
  exportEta.textContent = info.status === "queued" ? "等待开始" : remaining(info.etaSeconds);
  cancelExport.hidden = publishing;
  cancelExport.disabled = cancelling || cancelRequest === info.jobId;
  return true;
}

async function followExport(jobId) {
  try {
    const info = await api(`export/${jobId}`);
    if (activeExportJobId !== jobId) return;
    if (showExportJob(info)) {
      exportTimer = setTimeout(() => void followExport(jobId), 400);
      return;
    }
    try { renderExportList((await api("exports")).exports); } catch {}
  } catch (error) {
    if (activeExportJobId !== jobId) return;
    if (error.status === 404) {
      activeExportJobId = undefined;
      exportButton.disabled = false;
      showExportStatus("导出任务状态已不可用。", true);
    } else {
      exportEta.hidden = false;
      exportEta.textContent = "正在重新连接";
      exportTimer = setTimeout(() => void followExport(jobId), 1000);
    }
  }
}

async function resumeExport() {
  exportButton.disabled = true;
  displayedExportPath = undefined;
  try {
    const { job } = await api("export/latest");
    if (job && showExportJob(job)) {
      if (exportsBody.hidden) setExportsCollapsed(false);
      void followExport(job.jobId);
      return;
    }
  } catch {}
  exportButton.disabled = false;
}

cancelExport.addEventListener("click", async () => {
  const jobId = activeExportJobId;
  if (!jobId || cancelRequest === jobId) return;
  cancelRequest = jobId;
  cancelExport.disabled = true;
  try {
    await api(`export/${jobId}/cancel`, {});
  } catch (error) {
    status(`取消导出失败：${error.message}`, true);
  } finally {
    cancelRequest = undefined;
  }
});

exportButton.addEventListener("click", async () => {
  if (!project || !exportFormat.reportValidity()) return;
  exportButton.disabled = true;
  if (exportsBody.hidden) setExportsCollapsed(false);
  showExportStatus("正在提交导出…");
  try {
    const format = exportFormat.value;
    const { jobId } = await api("export", { format, revision: project.revision, ...savedExportOptions(format) });
    activeExportJobId = jobId;
    clearTimeout(exportTimer);
    void followExport(jobId);
  } catch (error) {
    showExportStatus(error.message, true);
    exportButton.disabled = false;
  }
});

window.addEventListener("keydown", event => {
  if (!project || event.target.closest?.("input,textarea,select,dialog,[contenteditable]")) return;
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

const projectsToggle = $("toggle-projects"), projectsList = $("project-list");
function setProjectsCollapsed(collapsed) {
  projectsToggle.closest(".workspace").dataset.projectsCollapsed = String(collapsed);
  projectsToggle.setAttribute("aria-expanded", String(!collapsed));
  const label = collapsed ? "展开项目列表" : "折叠项目列表";
  projectsToggle.setAttribute("aria-label", label);
  projectsToggle.title = label;
  $("projects-heading").hidden = collapsed;
  projectsList.hidden = collapsed;
}

function confirmDelete(prompt, remove, refreshOnError) {
  const dialog = $("confirm-dialog");
  const message = $("confirm-message");
  const errorBox = $("confirm-error");
  const cancel = $("confirm-cancel");
  const confirm = $("confirm-ok");
  message.textContent = prompt;
  errorBox.hidden = true;
  errorBox.textContent = "";
  cancel.disabled = false;
  confirm.disabled = false;
  confirm.textContent = "确认删除";
  const close = () => { if (dialog.open) dialog.close(); };
  cancel.onclick = close;
  dialog.onclick = event => { if (event.target === dialog && !confirm.disabled) close(); };
  dialog.oncancel = event => { if (confirm.disabled) event.preventDefault(); };
  confirm.onclick = async () => {
    cancel.disabled = true;
    confirm.disabled = true;
    confirm.textContent = "正在删除…";
    errorBox.hidden = true;
    try {
      await remove();
      close();
    } catch (error) {
      errorBox.textContent = error.message;
      errorBox.hidden = false;
      status(error.message, true);
      cancel.disabled = false;
      confirm.disabled = false;
      confirm.textContent = "确认删除";
      refreshOnError?.();
    }
  };
  dialog.showModal();
}

function confirmDeleteProject(item, active) {
  confirmDelete(`确定要删除项目「${item.title}」（${item.folder}）吗？此操作将永久移除该任务目录及其工程与素材文件，无法恢复。`,
    async () => {
      const result = await api("projects/delete", { projectId: item.id });
      if (item.id === active) {
        location.assign(result.nextProjectId ? `/?${new URLSearchParams({ project: result.nextProjectId })}` : "/");
        return;
      }
      status("已删除项目");
      await loadProjects();
    });
}

async function loadProjects() {
  try {
    const { initial, projects } = await api("projects");
    const active = projectId ?? initial;
    projectsList.replaceChildren(...projects.map(item => {
      const row = document.createElement("div");
      row.className = "project-item";
      if (item.id === active) row.setAttribute("aria-current", "page");
      const link = document.createElement("a");
      link.className = "project-link";
      link.href = `/?${new URLSearchParams({ project: item.id })}`;
      link.title = `${item.title} · ${item.folder}`;
      const label = document.createElement("span"), folder = document.createElement("span");
      label.textContent = item.title;
      folder.className = "minor";
      folder.textContent = item.archived ? `${item.folder} · 归档` : item.folder;
      link.append(label, folder);
      link.addEventListener("click", async event => {
        if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
        event.preventDefault();
        if (item.id === active) return;
        editing?.blur();
        await chain;
        location.assign(link.href);
      });
      row.append(link);
      if (!item.canDelete) return row;
      const del = document.createElement("button");
      del.type = "button";
      del.className = "project-delete";
      del.title = "删除项目";
      del.setAttribute("aria-label", `删除项目 ${item.title}`);
      del.innerHTML = `<svg viewBox="0 0 20 20" width="13" height="13" aria-hidden="true"><path d="M4.5 6h11M8 6V4.5a1 1 0 0 1 1-1h2a1 1 0 0 1 1 1V6m-5.5 0 .7 9a1 1 0 0 0 1 .9h3.6a1 1 0 0 0 1-.9l.7-9" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></svg>`;
      del.addEventListener("click", event => {
        event.preventDefault();
        event.stopPropagation();
        confirmDeleteProject(item, active);
      });
      row.append(del);
      return row;
    }));
  } catch (error) {
    projectsList.querySelector(".empty").textContent = error.message;
  }
}

const projectsPreference = "motionforge.projectsCollapsed";
setProjectsCollapsed(localStorage.getItem(projectsPreference) === "true");
projectsToggle.addEventListener("click", () => {
  const collapsed = projectsToggle.getAttribute("aria-expanded") === "true";
  setProjectsCollapsed(collapsed);
  localStorage.setItem(projectsPreference, String(collapsed));
});
const exportsToggle = $("toggle-exports"), exportsBody = $("exports-body");
function setExportsCollapsed(collapsed) {
  exportsToggle.setAttribute("aria-expanded", String(!collapsed));
  const label = collapsed ? "展开导出列表" : "折叠导出列表";
  exportsToggle.setAttribute("aria-label", label);
  exportsToggle.title = label;
  exportsBody.hidden = collapsed;
}
const exportsPreference = "motionforge.exportsCollapsed";
setExportsCollapsed(localStorage.getItem(exportsPreference) === "true");
exportsToggle.addEventListener("click", () => {
  const collapsed = exportsToggle.getAttribute("aria-expanded") === "true";
  setExportsCollapsed(collapsed);
  localStorage.setItem(exportsPreference, String(collapsed));
});
void loadProjects();
void load();
void resumeExport();
