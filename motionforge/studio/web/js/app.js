import { ViewportSocket, api, projectId } from "./ws.js";
import { Gizmo } from "./gizmo.js";
import { Timeline } from "./timeline.js?v=2";
import { inspector, transformAt, transformPatch } from "./inspector.js";
import { RAMPlayer } from "./ram_player.js?v=2";

const $ = id => document.getElementById(id);
const stage = $("stage"), canvas = $("preview"), ctx = canvas.getContext("2d");
const previewQuality = $("preview-quality");
const qualityPreference = "motionforge.previewQuality";
const savedQuality = localStorage.getItem(qualityPreference);
if (Array.from(previewQuality.options).some(option => option.value === savedQuality)) previewQuality.value = savedQuality;
const inspectorDom = { content: $("inspector-content"), type: $("layer-type"), warnings: $("font-notice") };
let project, selected = null, time = 0, probe = [], latest = 0, ready = false;
let settle, previewTimer, seekTimer, lastPreview = 0, exportTimer, editing, lastSeek = 0, socket;
let chain = Promise.resolve();
let cachedRanges = [];
const precache = { timer: null, requestId: null, startFrame: 0 };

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
  if (!ready || !project || !socket || !project.previewQualities) return;
  if (ram.session || gizmo.drag || timeline.drag || precache.requestId !== null) return;
  clearTimeout(precache.timer);
  precache.timer = setTimeout(stepPrecache, delay);
}

function stepPrecache() {
  precache.timer = null;
  if (!ready || !project || !socket || !project.previewQualities) return;
  if (ram.session || gizmo.drag || timeline.drag || precache.requestId !== null) return;
  const end = totalFrames();
  const startFrame = frameAt(time);
  if (end <= 0 || startFrame >= end) return;
  const quality = previewQuality.disabled ? "quarter" : previewQuality.value;
  const chunkSize = quality === "sharp" ? 4 : 8;
  const next = nextUncachedRange(cachedRanges, startFrame, end, chunkSize);
  if (!next) return;
  precache.startFrame = startFrame;
  precache.requestId = socket.send({
    cmd: "ram_preview", frameStart: next[0], frameEnd: next[1], quality, revision: project.revision,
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
  const info = `${metadata.width} × ${metadata.height}  ·  ${playing ? "播放预览" : metadata.scale === 1 ? "全分辨率" : "半分辨率"}`;
  if ($("preview-info").textContent !== info) $("preview-info").textContent = info;
  if (playing) { setTime(metadata.t); return; }
  probe = metadata.hitBoxes;
  gizmo.update(probe, selected, main().width, main().height);
  if (metadata.scale === 1 && !gizmo.drag && document.activeElement?.tagName !== "INPUT"
      && document.activeElement?.tagName !== "TEXTAREA") refreshInspector();
}

const connectViewport = () => new ViewportSocket({
  frame: async (meta, blob) => {
    if (meta.ram) { if (meta.revision === project.revision) ram.accept(meta, blob); return; }
    if (meta.requestId !== latest) return;
    try {
      const bitmap = await createImageBitmap(blob);
      if (meta.requestId === latest && meta.revision === project.revision) {
        draw(bitmap, meta);
        if (meta.scale === 1 && !ram.session) schedulePrecache(120);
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
    stopPrecache();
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
}, (t, error) => {
  $("play").textContent = "▶";
  $("gizmo").style.visibility = "";
  seek(t);
  if (error) status(error, true);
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
  if (data.revision !== project?.revision) {
    stopPrecache();
    if (ram.session) stop();
    cachedRanges = [];
    timeline.setCachedFrames([]);
  }
  project = data;
  previewQuality.disabled = !data.previewQualities;
  socket ??= connectViewport();
  $("reference-link").href = `/references?${new URLSearchParams({ project: data.projectId ?? projectId ?? "." })}`;
  ready = true;
  if (selected && !selectedLayer()) selected = null;
  $("project-name").textContent = project.spec.meta.title || "MotionForge";
  $("duration").textContent = `/ ${timecode(project.spec.meta.duration)}`;
  $("frame-rate").textContent = `${project.spec.meta.fps} fps`;
  $("undo").disabled = !data.canUndo;
  $("redo").disabled = !data.canRedo;
  const aeOption = $("format").querySelector('option[value="ae"]');
  if (aeOption) {
    const supported = data.aeExportSupported !== false;
    aeOption.hidden = !supported;
    aeOption.disabled = !supported;
    if (!supported && $("format").value === "ae") $("format").value = "";
  }
  const dimensions = project.spec.meta.renderCanvas;
  $("resolution").options[0].textContent = `${dimensions.width} × ${dimensions.height}`;
  $("resolution").selectedIndex = 0;
  timeline.update(project.spec, selected);
  fitStage();
  refreshInspector();
  status(data.externalError ?? message, !!data.externalError);
  renderExportList(data.exports ?? []);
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

function startPlayback(position) {
  stopPrecache();
  clearTimeout(settle);
  clearTimeout(seekTimer);
  latest = 0;
  $("play").textContent = "❚❚";
  $("gizmo").style.visibility = "hidden";
  ram.begin(command => socket.send({ ...command, revision: project.revision }), project, position,
    previewQuality.disabled ? "quarter" : previewQuality.value);
}

$("play").addEventListener("click", () => {
  if (!ready) return;
  if (ram.session) { stop(); return; }
  const last = frameTime(project.spec.meta.duration);
  startPlayback(time >= last ? 0 : time);
});
previewQuality.addEventListener("change", () => {
  localStorage.setItem(qualityPreference, previewQuality.value);
  stopPrecache();
  cachedRanges = [];
  timeline.setCachedFrames([]);
  if (ram.session) startPlayback(time);
  else schedulePrecache(120);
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
    badge.textContent = item.format;
    const name = document.createElement("span");
    name.className = "export-name";
    name.textContent = item.name;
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
    actions.append(openFile, openFolder);
    row.append(badge, name, actions);
    return row;
  });
  list.replaceChildren(...nodes);
}

$("export").addEventListener("click", async () => {
  if (!project || !$("format").reportValidity()) return;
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
          try {
            const { exports } = await api("exports");
            renderExportList(exports);
          } catch {}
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

function confirmDeleteProject(item, active) {
  const dialog = $("confirm-dialog");
  const message = $("confirm-message");
  const errorBox = $("confirm-error");
  const cancel = $("confirm-cancel");
  const confirm = $("confirm-ok");
  message.textContent = `确定要删除项目「${item.title}」（${item.folder}）吗？此操作将永久移除该任务目录及其工程与素材文件，无法恢复。`;
  errorBox.hidden = true;
  errorBox.textContent = "";
  confirm.disabled = false;
  confirm.textContent = "确认删除";
  const close = () => { if (dialog.open) dialog.close(); };
  cancel.onclick = close;
  dialog.onclick = event => { if (event.target === dialog) close(); };
  confirm.onclick = async () => {
    confirm.disabled = true;
    confirm.textContent = "正在删除…";
    errorBox.hidden = true;
    try {
      const result = await api("projects/delete", { projectId: item.id });
      close();
      if (item.id === active) {
        location.assign(result.nextProjectId ? `/?${new URLSearchParams({ project: result.nextProjectId })}` : "/");
        return;
      }
      status("已删除项目");
      await loadProjects();
    } catch (error) {
      errorBox.textContent = error.message;
      errorBox.hidden = false;
      status(error.message, true);
      confirm.disabled = false;
      confirm.textContent = "确认删除";
    }
  };
  dialog.showModal();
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
