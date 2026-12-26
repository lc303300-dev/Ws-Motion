import { api } from "./ws.js?v=8";
import { confirmDelete } from "./confirm.js";

const $ = id => document.getElementById(id);
let project, exportTimer;
const exportFormat = $("format"), exportOptions = $("export-options");
const exportButton = $("export"), exportStatus = $("export-status"), exportMessage = $("export-message");
const exportEta = $("export-eta"), exportProgress = $("export-progress");
const cancelExport = $("cancel-export");
const outputName = $("output-name"), directory = $("output-directory"), picker = $("pick-folder");
const packBundleButton = $("pack-bundle"), bundleDialog = $("bundle-dialog");
const bundleForm = $("bundle-form"), bundleFormat = $("bundle-format"), bundleMode = $("bundle-mode"), bundleOk = $("bundle-ok");
const bundleSelect = $("bundle-select"), bundleTrigger = $("bundle-format-trigger");
const bundleValue = $("bundle-format-value"), bundleMenu = $("bundle-format-menu");

const BUNDLE_ICONS = {
  bundle: '<svg class="app-icon" viewBox="0 0 24 24" aria-hidden="true"><rect x="1" y="1" width="22" height="22" rx="5" fill="#132c33" stroke="#58d5c9" stroke-width="1.5"/><path d="M5.5 16.5V7.5l3.2 4.3 3.2-4.3v9m3.6 0V7.5h3.5m-3.5 4.2h2.9" fill="none" stroke="#58d5c9" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  aep: '<svg class="app-icon" viewBox="0 0 24 24" aria-hidden="true"><rect x="1" y="1" width="22" height="22" rx="5" fill="#00005B" stroke="#9999FF" stroke-width="1.5"/><text x="12" y="16" text-anchor="middle" fill="#9999FF" font-family="system-ui,Segoe UI,sans-serif" font-size="11.5" font-weight="700">Ae</text></svg>',
  jianying: '<svg class="app-icon" viewBox="0 0 24 24" aria-hidden="true"><rect x="1" y="1" width="22" height="22" rx="5" fill="#18181b" stroke="#52525b" stroke-width="1.5"/><path d="M5.5 7.5 13 12l-7.5 4.5M18.5 7.5 11 12l7.5 4.5" fill="none" stroke="#f4f4f5" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  premiere: '<svg class="app-icon" viewBox="0 0 24 24" aria-hidden="true"><rect x="1" y="1" width="22" height="22" rx="5" fill="#00005B" stroke="#EA77FF" stroke-width="1.5"/><text x="12" y="16" text-anchor="middle" fill="#EA77FF" font-family="system-ui,Segoe UI,sans-serif" font-size="11.5" font-weight="700">Pr</text></svg>',
};

const selectedBundleFormat = () => bundleFormat.value === "bundle" ? bundleMode.value : bundleFormat.value;

function setBundleMenuOpen(open) {
  bundleMenu.hidden = !open;
  bundleTrigger.setAttribute("aria-expanded", String(open));
}

function renderBundleSelect() {
  const selected = bundleFormat.selectedOptions[0] || bundleFormat.options[0];
  if (selected) {
    bundleValue.innerHTML = (BUNDLE_ICONS[selected.value] || "") + "<span></span>";
    bundleValue.querySelector("span").textContent = selected.textContent;
  }
  const items = Array.from(bundleFormat.options).map(opt => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "bundle-option";
    btn.setAttribute("role", "option");
    btn.setAttribute("aria-selected", String(opt.value === bundleFormat.value));
    btn.disabled = opt.disabled;
    btn.innerHTML = (BUNDLE_ICONS[opt.value] || "") + "<span></span>";
    btn.querySelector("span").textContent = opt.textContent;
    btn.addEventListener("click", () => {
      if (opt.disabled) return;
      bundleFormat.value = opt.value;
      setBundleMenuOpen(false);
      loadBundleOptions();
      rememberBundle();
      bundleTrigger.focus();
    });
    return btn;
  });
  bundleMenu.replaceChildren(...items);
}
function setDirectory(path) {
  directory.textContent = directory.title = path;
  $("reset-folder").hidden = path === project.outputDirectory;
}
$("reset-folder").onclick = () => setDirectory(project.outputDirectory);
picker.onclick = directory.onclick = async () => {
  if (!project) return;
  picker.disabled = directory.disabled = true;
  try {
    const result = await api("exports/pick-folder", {});
    if (result.directory) setDirectory(result.directory);
    status("");
  } catch (e) { status(e.message, true); }
  finally { picker.disabled = directory.disabled = false; }
};
let activeExportJobId, cancelRequest;
let displayedExportPath;
const exportPreference = "motionforge.exportOptions";
let exportPreferences = {};
let legacyExportAvailable = true;
try { exportPreferences = JSON.parse(localStorage.getItem(exportPreference)) || {}; } catch {}

function status(text, error = false) {
  $("notice").textContent = text;
  $("notice").dataset.error = String(error);
}
function setSubmitDisabled(disabled) {
  exportButton.disabled = disabled;
  packBundleButton.disabled = disabled;
}
function savedExportOptions(format) {
  if (["jianying","premiere","bundle_full","bundle_light"].includes(format)) return { resolution: "native" };
  const resSelect = format === "aep" ? $("aep-resolution") : $("resolution");
  const fpsSelect = format === "aep" ? $("aep-fps") : $("export-fps");
  const saved = exportPreferences[format] || {};
  const resolution = Array.from(resSelect.options).some(option => option.value === saved.resolution)
    ? saved.resolution : "native";
  const options = { resolution };
  if (Number.isFinite(saved.fps) && Array.from(fpsSelect.options).some(o => o.value === String(saved.fps))) {
    options.fps = saved.fps;
  }
  if (format === "mp4") {
    // Map older numeric preferences to the closest of the three presets.
    const rate = Number.isFinite(saved.bitrateMbps) ? saved.bitrateMbps : 25;
    options.bitrateMbps = Array.from($("export-bitrate").options, o => Number(o.value))
      .reduce((best, value) => Math.abs(value - rate) < Math.abs(best - rate) ? value : best, 25);
  }
  if (format === "aep") options.engine = legacyExportAvailable && saved.engine === "legacy" ? "legacy" : "direct";
  return options;
}

function loadExportOptions() {
  if (!["mp4", "mov"].includes(exportFormat.value)) exportFormat.value = "mp4";
  const format = exportFormat.value;
  const options = savedExportOptions(format);
  const bitrate = $("export-bitrate");
  $("export-options-title").textContent = `${format.toUpperCase()} 导出设置`;
  exportButton.textContent = "开始导出";
  $("neural-options").hidden = false;
  for (const field of exportOptions.querySelectorAll("[data-export-for]")) field.hidden = field.dataset.exportFor !== format;
  $("resolution").value = options.resolution;
  $("export-fps").value = options.fps ?? "native";
  bitrate.value = options.bitrateMbps ?? 25;
  bitrate.disabled = format !== "mp4";
}

function loadBundleOptions() {
  if (!bundleFormat.selectedOptions[0] || bundleFormat.selectedOptions[0].disabled) bundleFormat.value = "bundle";
  if (!["bundle_full", "bundle_light"].includes(bundleMode.value)) bundleMode.value = "bundle_full";
  const group = bundleFormat.value;
  const format = selectedBundleFormat();
  const labels = {
    bundle_full: "打包全量工程",
    bundle_light: "打包轻量工程",
    aep: "导出 AEP",
    jianying: "打包剪映工程",
    premiere: "导出 Pr XML",
  };
  bundleOk.textContent = labels[format] || "开始打包";
  for (const field of bundleForm.querySelectorAll("[data-bundle-for]")) field.hidden = field.dataset.bundleFor !== group;
  for (const note of bundleForm.querySelectorAll("[data-bundle-mode]")) note.hidden = group !== "bundle" || note.dataset.bundleMode !== bundleMode.value;
  const engine = $("export-engine");
  engine.options[1].disabled = !legacyExportAvailable;
  if (group === "aep") {
    const options = savedExportOptions("aep");
    $("aep-resolution").value = options.resolution;
    $("aep-fps").value = options.fps ?? "native";
    engine.value = options.engine ?? "direct";
  }
  renderBundleSelect();
}

function rememberBundle() {
  const group = bundleFormat.value;
  exportPreferences.bundleFormat = group;
  exportPreferences.bundleMode = bundleMode.value;
  if (group === "aep") {
    const options = { resolution: $("aep-resolution").value, engine: $("export-engine").value };
    if ($("aep-fps").value !== "native") options.fps = Number($("aep-fps").value);
    exportPreferences.aep = options;
  }
  try { localStorage.setItem(exportPreference, JSON.stringify(exportPreferences)); } catch {}
}

const neuralLayers = () => (project.spec.adjustments || []).filter(f => f.kind === "neural" && (f.amount ?? 1) > 0);
const neural = $("export-neural");
function neuralHint() {
  const layers = neuralLayers();
  neural.disabled = !layers.length;
  if (neural.disabled) {
    $("neural-hint").textContent = project.spec.adjustments?.some(f => f.kind === "neural")
      ? "项目中的 DLSS 混合为 0%，请在剪辑区调整" : "当前项目未添加 DLSS";
    return;
  }
  const layer = layers.length === 1 ? layers[0] : null;
  const values = [["强度", layer?.settings?.strength], ["混合", layer?.amount]]
    .filter(([, value]) => Number.isFinite(value))
    .map(([label, value]) => `${label} ${Math.round(value * 100)}%`);
  $("neural-hint").textContent = neural.indeterminate ? "跟随项目中各效果条的开关和参数" :
    neural.checked ? ["沿用项目参数", ...values].join(" · ") : "本次跳过 AI，保留调色和变速";
}
neural.addEventListener("change", neuralHint);

function remember() {
  const format = exportFormat.value;
  const options = { resolution: $("resolution").value };
  if ($("export-fps").value !== "native") options.fps = Number($("export-fps").value);
  if (format === "mp4") options.bitrateMbps = Number($("export-bitrate").value);
  exportPreferences[format] = options;
  try { localStorage.setItem(exportPreference, JSON.stringify(exportPreferences)); } catch {}
}

exportFormat.addEventListener("change", loadExportOptions);
bundleFormat.addEventListener("change", () => { loadBundleOptions(); rememberBundle(); });
bundleMode.addEventListener("change", () => { loadBundleOptions(); rememberBundle(); });
bundleForm.addEventListener("change", event => {
  if (event.target !== bundleFormat && event.target !== bundleMode) rememberBundle();
});
$("export-options-form").addEventListener("change", event => {
  if (event.target !== exportFormat && event.currentTarget.checkValidity()) remember();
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
    badge.textContent = item.format === "jianying" ? "剪映"
      : item.format === "bundle_full" ? "全量包"
      : item.format === "bundle_light" ? "轻量包"
      : item.format.toUpperCase();
    const name = document.createElement("span");
    name.className = "export-name";
    name.textContent = item.engine === "legacy" ? `${item.name}（AE 写入）` : item.name;
    name.title = item.path;
    const details = document.createElement("small");
    const date = new Date(item.mtime * 1000).toLocaleString("zh-CN", { hour12: false });
    details.textContent = date + "　·　" + (item.size / 1048576).toFixed(1) + " MB";
    const caption = document.createElement("div");
    caption.className = "export-caption";
    caption.append(name, details);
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
    actions.append(openFile, openFolder);
    if (!item.external) actions.append(remove);
    row.append(badge, caption, actions);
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
  setSubmitDisabled(!terminal);
  if (terminal) {
    activeExportJobId = undefined;
    displayedExportPath = info.render?.aep || info.render?.output;
    if (info.status === "cancelled") {
      showExportStatus("导出已取消");
      return false;
    }
    const baked = info.render?.bakedLayers?.length;
    const result = info.verification?.kind === "bundle" ? `工程包已校验 · ${info.render.specs?.length || 1} 版本 · `
      : info.verification?.kind === "draft" ? `剪映包已校验 · ${info.render.shots} 镜 · ` : info.verification?.kind === "xml" ? "Pr XML 结构已校验 · " : info.verification?.kind === "structure"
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
    : info.format === "jianying" && phase === "rendering" && !info.total ? "正在准备镜头…"
    : info.format === "jianying" && phase === "rendering" ? `正在打包原片 · ${percent}%`
    : info.format === "jianying" && phase === "finalizing" ? "正在打包剪映工程…"
    : ["bundle_full","bundle_light"].includes(info.format) && phase === "rendering" && !info.total ? "正在收集工程依赖…"
    : ["bundle_full","bundle_light"].includes(info.format) && phase === "rendering" ? `正在打包工程素材 · ${percent}%`
    : ["bundle_full","bundle_light"].includes(info.format) && phase === "finalizing" ? "正在写入工程清单…"
    : ["bundle_full","bundle_light"].includes(info.format) && phase === "verifying" ? `正在校验工程包 · ${percent}%`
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
      setSubmitDisabled(false);
      showExportStatus("导出任务状态已不可用。", true);
    } else {
      exportEta.hidden = false;
      exportEta.textContent = "正在重新连接";
      exportTimer = setTimeout(() => void followExport(jobId), 1000);
    }
  }
}

async function resumeExport() {
  setSubmitDisabled(true);
  displayedExportPath = undefined;
  try {
    const { job } = await api("export/latest");
    if (job && showExportJob(job)) {
      void followExport(job.jobId);
      return;
    }
  } catch {}
  setSubmitDisabled(false);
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

async function submitExport(format, options) {
  if (!project || exportButton.disabled || picker.disabled) return;
  const name = outputName.value.trim();
  if (!name) {
    showExportStatus("请填写标题后再导出。", true);
    outputName.focus();
    return;
  }
  setSubmitDisabled(true);
  showExportStatus("正在提交导出…");
  try {
    const { jobId } = await api("export", { format, revision: project.revision, ...options,
      outputName: name, outputDirectory: directory.title });
    activeExportJobId = jobId;
    clearTimeout(exportTimer);
    void followExport(jobId);
  } catch (error) {
    showExportStatus(error.status === 409 ? "工程或导出状态已改变，请刷新页面后重新确认。" : error.message, true);
    setSubmitDisabled(false);
  }
}

packBundleButton.addEventListener("click", () => {
  if (!project || packBundleButton.disabled || picker.disabled) return;
  loadBundleOptions();
  setBundleMenuOpen(false);
  bundleDialog.showModal();
});
bundleTrigger.addEventListener("click", () => setBundleMenuOpen(bundleMenu.hidden));
bundleDialog.addEventListener("click", event => {
  if (!bundleSelect.contains(event.target)) setBundleMenuOpen(false);
});
bundleDialog.addEventListener("cancel", event => {
  if (!bundleMenu.hidden) {
    event.preventDefault();
    setBundleMenuOpen(false);
    bundleTrigger.focus();
  }
});
bundleDialog.addEventListener("close", () => setBundleMenuOpen(false));
$("bundle-cancel").addEventListener("click", () => bundleDialog.close());
bundleForm.addEventListener("submit", async event => {
  event.preventDefault();
  if (!project || packBundleButton.disabled || picker.disabled) return;
  rememberBundle();
  bundleDialog.close();
  const format = selectedBundleFormat();
  await submitExport(format, savedExportOptions(format));
});

$("export-options-form").addEventListener("submit", async event => {
  event.preventDefault();
  if (!project || exportButton.disabled || picker.disabled) return;
  remember();
  const format = exportFormat.value;
  const options = savedExportOptions(format);
  if (!$("neural-options").hidden && !neural.disabled && !neural.indeterminate &&
      neuralLayers().some(layer => (layer.enabled !== false) !== neural.checked)) {
    options.neural = neural.checked;
  }
  await submitExport(format, options);
});

async function init() {
  try {
    project = await api("project");
    const blocked=project.spec.adjustments?.some(f=>f.kind==="neural" && f.enabled!==false)??false;
    $("native-block").hidden=!blocked;
    for(const opt of bundleFormat.options){
      if(["jianying","premiere"].includes(opt.value))opt.disabled=blocked;
    }
    const savedBundle = exportPreferences.bundleFormat;
    if (savedBundle === "bundle_full" || savedBundle === "bundle_light") {
      bundleFormat.value = "bundle";
      bundleMode.value = savedBundle;
    } else if (savedBundle && Array.from(bundleFormat.options).some(o => o.value === savedBundle && !o.disabled)) {
      bundleFormat.value = savedBundle;
    } else if (bundleFormat.selectedOptions[0]?.disabled) {
      bundleFormat.value = "bundle";
    }
    if (savedBundle !== "bundle_full" && savedBundle !== "bundle_light" &&
        ["bundle_full", "bundle_light"].includes(exportPreferences.bundleMode)) {
      bundleMode.value = exportPreferences.bundleMode;
    }
    outputName.value = project.outputName;
    setDirectory(project.outputDirectory);
    const meta = project.spec.meta, { width, height } = meta.renderCanvas;
    legacyExportAvailable = project.aeExportSupported !== false;
    $("project-name").textContent = (project.projectTitle || meta.title || "未命名工程") + " · " + project.versionName;
    $("project-info").textContent = [width + " × " + height, meta.fps + " fps", meta.duration + " 秒"].join("　·　");
    $("resolution").options[0].textContent = $("aep-resolution").options[0].textContent = "项目分辨率 · " + width + " × " + height;
    $("export-fps").options[0].textContent = $("aep-fps").options[0].textContent = "跟随项目 · " + Number(meta.fps.toFixed(3)) + " fps";
    const layers = neuralLayers();
    neural.checked = layers.some(f => f.enabled !== false);
    neural.indeterminate = neural.checked && layers.some(f => f.enabled === false);
    neuralHint();
    loadExportOptions();
    loadBundleOptions();
    renderExportList(project.exports);
    if (project.externalError) { status(project.externalError, true); return; }
    await resumeExport();
  } catch (error) { status(error.message, true); }
}
window.addEventListener("pageshow", event => {
  if (event.persisted) { clearTimeout(exportTimer); void init(); }
});
void init();
