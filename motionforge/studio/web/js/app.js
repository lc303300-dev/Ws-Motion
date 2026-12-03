import { ViewportSocket, api } from "./ws.js";
import { Gizmo } from "./gizmo.js";
import { Timeline } from "./timeline.js";
import { inspector, transformAt, transformPatch } from "./inspector.js";
import { RAMPlayer } from "./ram_player.js";

const $ = id => document.getElementById(id);
const stage = $("stage"), canvas = $("preview"), ctx = canvas.getContext("2d");
const inspectorDom = { content: $("inspector-content"), type: $("layer-type"), warnings: $("font-notice") };
let project, selected = null, time = 0, probe = [], latest = 0, ready = false;
let settle, previewTimer, seekTimer, lastPreview = 0, exportTimer, editing, lastSeek = 0;
let chain = Promise.resolve();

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

function draw(image, metadata, playing = false) {
  if (canvas.width !== image.width || canvas.height !== image.height) {
    canvas.width = image.width;
    canvas.height = image.height;
  } else ctx.clearRect(0, 0, canvas.width, canvas.height);
  ctx.drawImage(image, 0, 0);
  canvas.dataset.frame = metadata.t;
  canvas.dataset.scale = metadata.scale;
  canvas.dataset.revision = metadata.revision;
  canvas.dataset.serverMs = metadata.serverMs;
  $("preview-info").textContent = `${metadata.width} × ${metadata.height}  ·  ${metadata.scale === 1 ? "全分辨率" : "半分辨率"}`;
  if (playing) { setTime(metadata.t); return; }
  probe = metadata.hitBoxes;
  gizmo.update(probe, selected, main().width, main().height);
  if (metadata.scale === 1 && !gizmo.drag && document.activeElement?.tagName !== "INPUT"
      && document.activeElement?.tagName !== "TEXTAREA") refreshInspector();
}

const socket = new ViewportSocket({
  frame: async (meta, blob) => {
    if (meta.ram) { ram.accept(meta, blob); return; }
    if (meta.requestId !== latest) return;
    try {
      const bitmap = await createImageBitmap(blob);
      if (meta.requestId === latest && meta.revision === project.revision) draw(bitmap, meta);
      bitmap.close();
    } catch (error) { status(error.message, true); }
  },
  reload: ({ revision }) => {
    if (project && revision !== project.revision) void load("已同步外部修改");
  },
  done: message => void ram.done(message),
  status: (message, id) => {
    if (id === ram.session?.id) { ram.stop(); $("play").textContent = "▶"; }
    status(message, true);
  },
});

function seek(seconds, settled = true) {
  if (!project) return;
  setTime(seconds);
  clearTimeout(settle);
  clearTimeout(seekTimer);
  const send = () => {
    lastSeek = performance.now();
    latest = socket.send({ cmd: "seek", t: time, scale: .5, revision: project.revision });
  };
  if (settled) settle = setTimeout(() => renderFull(), 150);
  else if (performance.now() - lastSeek >= 37) send();
  else seekTimer = setTimeout(send, 37 - (performance.now() - lastSeek));
}

function renderFull() {
  latest = socket.send({ cmd: "seek", t: time, scale: 1, revision: project.revision });
}

function patchTransform(id, changes) {
  const index = selectedIndex(id);
  return transformPatch(main().layers[index], index, time, project.spec.meta.fps, changes);
}

const gizmo = new Gizmo($("gizmo"), {
  select: id => select(id, false, true),
  transform: id => transformAt(selectedLayer(id), time),
  preview: (id, change) => {
    if (ram.session) stop();
    if (performance.now() - lastPreview < 100) return;
    lastPreview = performance.now();
    clearTimeout(previewTimer);
    previewTimer = setTimeout(() => {
      if (gizmo.drag) latest = socket.send({ cmd: "preview_patch", t: time, scale: .5, revision: project.revision,
        operations: patchTransform(id, change) });
    }, 20);
  },
  commit: (id, changes) => { clearTimeout(previewTimer); void commit(patchTransform(id, changes)); },
  edit: id => inlineEdit(id),
});

const timeline = new Timeline($("timeline"), {
  select, seek: (t, settled) => { if (ram.session) stop(); seek(t, settled); },
  commit: operations => void commit(operations),
});
const ram = new RAMPlayer((bitmap, metadata) => draw(bitmap, metadata, true), note => {
  $("ram-status").textContent = note;
}, t => {
  $("play").textContent = "▶";
  $("gizmo").style.visibility = "";
  seek(t);
});

function stop() {
  ram.stop();
  $("play").textContent = "▶";
  $("gizmo").style.visibility = "";
  seek(time);
}

function select(id, keepTimeline = false, keepGizmo = false) {
  if (!project || id === selected) return;
  selected = id;
  canvas.dataset.selected = selected || "";
  if (!keepTimeline) timeline.update(project.spec, selected);
  else $("timeline").querySelectorAll("[data-layer]").forEach(el => el.classList.toggle("selected", el.dataset.layer === selected));
  if (!keepGizmo) gizmo.update(probe, selected, main().width, main().height);
  else {
    gizmo.selection = selected;
    $("gizmo").querySelectorAll("polygon").forEach(el => el.classList.toggle("selected", el.dataset.layer === selected));
  }
  refreshInspector();
}

function refreshInspector() {
  inspector(inspectorDom, selectedLayer(), selectedIndex(), time, project.spec.meta.duration, project.fontWarnings, {
    field: (field, value) => void fieldPatch(selected, field, value),
    transform: changed => void commit(patchTransform(selected, changed)),
  });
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
    if (event.key === "Escape" || (event.key === "Enter" && event.ctrlKey)) {
      event.preventDefault(); close(event.key !== "Escape");
    }
  });
  editing = textarea;
  stage.append(textarea);
  textarea.focus();
  textarea.select();
}

function hydrate(data, message) {
  project = data;
  ready = true;
  if (selected && !selectedLayer()) selected = null;
  $("project-name").textContent = project.spec.meta.title || "MotionForge";
  $("duration").textContent = `/ ${timecode(project.spec.meta.duration)}`;
  $("frame-rate").textContent = `${project.spec.meta.fps} fps`;
  $("undo").disabled = !data.canUndo;
  $("redo").disabled = !data.canRedo;
  const dimensions = project.spec.meta.renderCanvas;
  $("resolution").options[0].textContent = `${dimensions.width} × ${dimensions.height}`;
  $("resolution").selectedIndex = 0;
  timeline.update(project.spec, selected);
  fitStage();
  refreshInspector();
  status(data.externalError ?? message, !!data.externalError);
  setTime(time);
  renderFull();
}

async function load(message = "已保存") {
  if (ram.session) stop();
  try { hydrate(await api("project"), message); }
  catch (error) { status(error.message, true); }
}

function commit(operation, path = "spec/patch") {
  chain = chain.then(async () => {
    status("正在保存…");
    try {
      const body = { revision: project.revision };
      if (operation) body.operations = operation;
      hydrate(await api(path, body), "已保存");
    } catch (error) {
      await load();
      status(error.message, true);
    }
  });
  return chain;
}

$("play").addEventListener("click", () => {
  if (!ready) return;
  if (ram.session) { stop(); return; }
  clearTimeout(settle);
  clearTimeout(seekTimer);
  $("play").textContent = "❚❚";
  $("gizmo").style.visibility = "hidden";
  const last = project.spec.meta.duration - 1 / project.spec.meta.fps;
  ram.begin(command => socket.send({ ...command, revision: project.revision }), project, time >= last ? 0 : time);
});
$("undo").addEventListener("click", () => void commit(null, "undo"));
$("redo").addEventListener("click", () => void commit(null, "redo"));
$("resolution").addEventListener("change", event => {
  if (!project || event.target.value === "native") return;
  const base = project.spec.meta.designCanvas, short = Number(event.target.value);
  const factor = short / Math.min(base.width, base.height);
  const even = n => Math.max(2, Math.round(n * factor / 2) * 2);
  void commit([{ op: "replace", path: "/meta/renderCanvas", value: { width: even(base.width), height: even(base.height) } }]);
});
$("export").addEventListener("click", async () => {
  if (!project) return;
  const button = $("export"), target = $("export-status");
  button.disabled = true;
  target.hidden = false;
  target.dataset.error = false;
  target.textContent = "正在提交导出…";
  try {
    const { jobId } = await api("export", { format: $("format").value, revision: project.revision });
    const poll = async () => {
      try {
        const info = await api(`export/${jobId}`);
        if (info.status === "done" || info.status === "failed") {
          button.disabled = false;
          target.dataset.error = info.status === "failed";
          target.textContent = info.error || (info.status === "done" ? "质检通过 · " : "质检发现差异 · ")
            + (info.render?.aep || info.render?.output || "查看导出报告");
          return;
        }
        const progress = document.createElement("progress");
        progress.max = 1; progress.value = info.progress;
        const labels = { queued: "排队", rendering: "正在渲染", verifying: "正在质检", building: "正在构建 AE", comparing: "正在对帧" };
        target.replaceChildren(document.createTextNode(labels[info.phase || info.status] || info.status), progress);
        exportTimer = setTimeout(poll, 400);
      } catch (error) { target.textContent = error.message; target.dataset.error = true; button.disabled = false; }
    };
    clearTimeout(exportTimer);
    void poll();
  } catch (error) { target.textContent = error.message; target.dataset.error = true; button.disabled = false; }
});

window.addEventListener("keydown", event => {
  if (!project || /^(INPUT|TEXTAREA|SELECT|BUTTON)$/.test(event.target.tagName)) return;
  if (event.code === "Space") { event.preventDefault(); $("play").click(); }
  else if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "z") {
    event.preventDefault(); $(event.shiftKey ? "redo" : "undo").click();
  } else if (event.code === "ArrowLeft" || event.code === "ArrowRight") {
    event.preventDefault(); seek(time + (event.code === "ArrowRight" ? 1 : -1) / project.spec.meta.fps);
  }
});

new ResizeObserver(fitStage).observe(stage.parentElement);
void load();
