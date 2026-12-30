import { api } from "./ws.js";
import { confirmDelete } from "./confirm.js";
import { previewMovie } from "./export-preview.js";
import { bindMovieRange } from "./export-range.js";
import { bindMovieLayers } from "./export-layers.js";

const $ = id => document.getElementById(id);
let project, exportTimer;
const exportFormat = $("format"), exportOptions = $("export-options");
const exportButton = $("export"), exportStatus = $("export-status"), exportMessage = $("export-message");
const exportEta = $("export-eta"), exportProgress = $("export-progress");
const cancelExport = $("cancel-export");
const outputName = $("output-name"), directory = $("output-directory"), picker = $("pick-folder");
const packBundleButton = $("pack-bundle"), aeButton = $("export-aep"), bundleDialog = $("bundle-dialog");
const bundleForm = $("bundle-form"), bundleFormat = $("bundle-format"), bundleMode = $("bundle-mode"), bundleOk = $("bundle-ok");
const bundleSelect = $("bundle-select"), bundleTrigger = $("bundle-format-trigger");
const bundleValue = $("bundle-format-value"), bundleMenu = $("bundle-format-menu");
const originalsOnly = $("originals-only"), nativeBlock = $("native-block");
const jianyingMedia = $("jianying-media");
function showJianyingDetail() {
  const include = jianyingMedia.value === "include";
  if (!include && !project.lightJianying) {
    $("jianying-detail").textContent = "当前 Studio 服务不支持不含原片的剪映工程包，请更新服务后再试。";
    bundleOk.textContent = "不含原片打包";
    bundleOk.disabled = true;
    return;
  }
  bundleOk.disabled = !nativeBlock.hidden && !originalsOnly.checked;
  $("jianying-detail").textContent = "仅打包当前 MotionForge 版本，外部草稿的手调不含在内。" +
    (include ? "包含完整原片，可能带入剪点外的画面和原声。" :
      "跳过原始视频文件，接收方需要相同原片。音频、图文、字幕、LUT 及复杂效果转成的素材仍会随包交付。");
  bundleOk.textContent = include ? "含原片打包" : "不含原片打包";
}
jianyingMedia.onchange = showJianyingDetail;
originalsOnly.onchange = () => {
  if (bundleFormat.value === "jianying") showJianyingDetail();
  else bundleOk.disabled = !nativeBlock.hidden && !originalsOnly.checked;
};

const BUNDLE_ICONS = {
  bundle: '<svg class="app-icon" viewBox="0 0 24 24" aria-hidden="true"><rect x="1" y="1" width="22" height="22" rx="5" fill="#132c33" stroke="#58d5c9" stroke-width="1.5"/><path d="M5.5 16.5V7.5l3.2 4.3 3.2-4.3v9m3.6 0V7.5h3.5m-3.5 4.2h2.9" fill="none" stroke="#58d5c9" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  aep: '<svg class="app-icon" viewBox="0 0 24 24" aria-hidden="true"><rect x="1" y="1" width="22" height="22" rx="5" fill="#00005B" stroke="#9999FF" stroke-width="1.5"/><text x="12" y="16" text-anchor="middle" fill="#9999FF" font-family="system-ui,Segoe UI,sans-serif" font-size="11.5" font-weight="700">Ae</text></svg>',
  jianying: '<svg class="app-icon" viewBox="0 0 24 24" aria-hidden="true"><rect x="1" y="1" width="22" height="22" rx="5" fill="#18181b" stroke="#52525b" stroke-width="1.5"/><path d="M5.5 7.5 13 12l-7.5 4.5M18.5 7.5 11 12l7.5 4.5" fill="none" stroke="#f4f4f5" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  premiere: '<svg class="app-icon" viewBox="0 0 24 24" aria-hidden="true"><rect x="1" y="1" width="22" height="22" rx="5" fill="#00005B" stroke="#EA77FF" stroke-width="1.5"/><text x="12" y="16" text-anchor="middle" fill="#EA77FF" font-family="system-ui,Segoe UI,sans-serif" font-size="11.5" font-weight="700">Pr</text></svg>',
};

aeButton.insertAdjacentHTML("afterbegin", BUNDLE_ICONS.aep);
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
let legacyExportAvailable = false;
try {
  const saved = JSON.parse(localStorage.getItem(exportPreference));
  if (saved && typeof saved === "object" && !Array.isArray(saved)) exportPreferences = saved;
} catch {}

function status(text, error = false) {
  $("notice").textContent = text;
  $("notice").dataset.error = String(error);
}
function setSubmitDisabled(disabled) {
  exportButton.disabled = disabled;
  aeButton.disabled = disabled;
  packBundleButton.disabled = disabled;
  document.querySelectorAll(".video-copy").forEach(button => { button.disabled = disabled; });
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
  return options;
}

const movieLayers = bindMovieLayers(updateEstimate);

function loadExportOptions() {
  if (!["mp4", "mov", "webm"].includes(exportFormat.value)) exportFormat.value = "mp4";
  const format = exportFormat.value;
  const options = savedExportOptions(format);
  const bitrate = $("export-bitrate");
  movieLayers.prepare(project.spec, format, project.movieOptions);
  $("export-options-title").textContent = `${format.toUpperCase()} 导出设置`;
  exportButton.textContent = "开始导出";
  $("neural-options").hidden = !project.spec.adjustments?.some(f => f.kind === "neural");
  for (const field of exportOptions.querySelectorAll("[data-export-for]")) field.hidden = field.dataset.exportFor !== format;
  $("resolution").value = options.resolution;
  $("export-fps").value = options.fps ?? "native";
  bitrate.value = options.bitrateMbps ?? 25;
  bitrate.disabled = format !== "mp4";
  updateEstimate();
}

function fileSize(bytes) {
  if (bytes < 1000) return bytes + " B";
  if (bytes < 1e6) return Math.round(bytes / 1000) + " KB";
  if (bytes < 1e9) return (bytes / 1e6).toFixed(1) + " MB";
  return (bytes / 1e9).toFixed(2) + " GB";
}

const range = bindMovieRange(updateEstimate);
function updateEstimate() {
  const seconds = range.refresh(movieLayers.suffix());
  if (exportFormat.value !== "mp4" || !project) return;
  const bytes = Math.round(seconds * Number($("export-bitrate").value) * 1e6 / 8);
  $("movie-estimate").textContent = seconds ? "H.264 · 视频约 " + fileSize(bytes) + "，不含音频" : "";
}
$("export-bitrate").addEventListener("change", updateEstimate);

function showAeDetail() {
  const select = $("export-engine");
  const { compositions, aeSidecar: sidecar } = project.spec;
  const layers = Object.values(compositions).flatMap(c => c.layers);
  select.options[1].disabled = sidecar || !legacyExportAvailable;
  select.options[2].disabled = sidecar;
  if (select.selectedOptions[0]?.disabled) select.value = "direct";
  const engine = select.value;
  const count = type => layers.filter(l => l.type === type && !l.bake).length;
  const baked = layers.filter(l => l.bake).length;
  const summary = [
    [count("video"), "视频层"], [count("image"), "图片层"], [count("text"), "文字层"],
    [count("shape"), "形状层"], [count("solid"), "纯色层"], [count("precomp"), "预合成"],
    [project.spec.audioTracks, "音轨"],
  ].filter(([n]) => n).map(([n, title]) => title + " " + n).join(" · ");
  const prefix = engine === "direct"
    ? (summary ? summary + "。" : "") + "主合成在 01_Master，子合成可双击展开。" +
      (baked ? `工程中指定了 ${baked} 个单层转素材。` : "原片独立保留。")
    : engine === "compat" ? "文字、形状和带效果的图层可能转成图片或视频。"
    : "启动本机 AE 构建工程并对帧。部分复杂图层会转为素材。";
  $("ae-detail").textContent = prefix + (sidecar ? engine === "direct"
    ? "可还原的调色写成曲线或通道混合器，其他调色和 AI 设置随包交接。" : "当前效果需选择可编辑分层。" : "");
}
$("export-engine").addEventListener("change", showAeDetail);

function loadBundleOptions() {
  if (!bundleFormat.selectedOptions[0] || bundleFormat.selectedOptions[0].disabled) bundleFormat.value = "bundle";
  if (!["bundle_full", "bundle_light"].includes(bundleMode.value)) bundleMode.value = "bundle_full";
  const group = bundleFormat.value;
  $("bundle-scope").textContent = project.projectId.includes("/versions/") ? "当前版本" : "全部在用版本";
  const format = selectedBundleFormat();
  nativeBlock.hidden = !["jianying", "premiere"].includes(group) ||
      !project.spec.adjustments?.some(f => f.kind === "neural" && f.enabled !== false);
  originalsOnly.checked = false;
  bundleOk.disabled = !nativeBlock.hidden;
  const labels = {
    bundle_full: "打包全量工程",
    bundle_light: "打包轻量工程",
    aep: "导出 AEP",
    jianying: "打包剪映工程",
    premiere: "导出 Pr XML",
  };
  bundleOk.textContent = labels[format] || "开始打包";
  if (group === "jianying") showJianyingDetail();
  for (const field of bundleForm.querySelectorAll("[data-bundle-for]")) field.hidden = field.dataset.bundleFor !== group;
  for (const note of bundleForm.querySelectorAll("[data-bundle-mode]")) note.hidden = group !== "bundle" || note.dataset.bundleMode !== bundleMode.value;
  const engine = $("export-engine");
  engine.options[1].disabled = !legacyExportAvailable;
  if (group === "aep") {
    const options = savedExportOptions("aep");
    $("aep-resolution").value = options.resolution;
    $("aep-fps").value = options.fps ?? "native";
    // Compatibility modes can rasterize layers. Require an explicit choice
    // for this export even on profiles that saved the old engine default.
    engine.value = "direct";
    showAeDetail();
  }
  renderBundleSelect();
}

function rememberBundle() {
  const group = bundleFormat.value;
  exportPreferences.bundleFormat = group;
  exportPreferences.bundleMode = bundleMode.value;
  if (group === "aep") {
    const options = { resolution: $("aep-resolution").value };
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

const undoDelete = $("undo-delete");
function showUndo(item) {
  undoDelete.hidden = !item;
  undoDelete.title = item?.name ? "还原 " + item.name : "";
  undoDelete.textContent = item ? "撤销删除 · " + item.name : "撤销删除";
  undoDelete.onclick = item && (async () => {
    undoDelete.disabled = true;
    try {
      const result = await api("exports/restore", { token:item.token });
      showUndo(result.undoDelete);
      renderExportList(result.exports);
      status("已还原 " + item.name);
    } catch (error) { status(error.message, true); }
    finally { undoDelete.disabled = false; }
  });
}

function selection({relPath, mtime, fileVersion}) {
  return {relPath, mtime, fileVersion};
}

function videoFacts(video) {
  const facts = [video.codec?.toUpperCase(), `${video.width}×${video.height}`];
  if (video.bt709) facts.push("BT.709");
  if (video.fps) facts.push(`${+video.fps.toFixed(3)} fps`);
  if (video.frames) facts.push(`${video.frames} 帧`);
  if (video.keyframes) {
    facts.push(`${video.keyframes} 个关键帧`);
    facts.push(`最长间隔 ${+video.maxKeyframeGapSeconds.toFixed(3)} 秒`);
  }
  if (typeof video.fastStart === "boolean") facts.push(video.fastStart ? "索引已前置" : "索引未前置");
  if (video.maxKeyframeGapSeconds > 1.1) facts.push("关键帧较稀，拖动可能较慢");
  return facts.join(" · ");
}

function addSeekCopy(item, facts, mode) {
  const mute = mode === "mute";
  const align = mode === "align";
  const encode = mode === "encode" || align;
  const note = document.createElement("span");
  note.textContent = mute ? "沿用这份成片的全部画面，只去掉音轨，原片保留。" : encode
    ? "另存到原目录，保留原片。视频将高质量重编码，画质可能略有变化，音频原样复制。"
    : "只把索引移到文件开头，音视频原样复制，原片保留。";
  if (align) note.textContent = "逐帧确认是 24 帧节奏。副本将校正显示时间戳，保留所有帧，尾帧时长可能略变。" + note.textContent;
  const button = document.createElement("button");
  button.type = "button";
  button.className = mute ? "video-copy silent-copy" : "video-copy seek-copy";
  button.textContent = mute ? "另存无声版" : align ? "另存 24 帧易拖动版" : encode ? "另存易拖动版" : "另存索引前置版";
  button.disabled = exportButton.disabled;
  button.onclick = async () => {
    if (exportButton.disabled || !button.isConnected) return;
    button.closest("dialog")?.close();
    setSubmitDisabled(true);
    displayedExportPath = undefined;
    showExportStatus("正在另存 " + item.name);
    try {
      const {jobId} = await api("exports/seek-copy", {...selection(item), mode});
      activeExportJobId = jobId;
      clearTimeout(exportTimer);
      void followExport(jobId);
    } catch (error) {
      showExportStatus(error.message, true);
      setSubmitDisabled(false);
      if (!error.status) void resumeExport();
    }
  };
  facts.append(note, button);
}

function videoDetails(item, caption) {
  const toggle = document.createElement("button");
  toggle.type = "button";
  toggle.className = "export-inspect";
  toggle.setAttribute("aria-expanded", "false");
  toggle.setAttribute("aria-label", "查看编码与关键帧信息 " + item.name);
  const label = item.quality?.technicalCopy ? "副本校验通过"
    : item.quality ? (item.quality.pass ? "质检通过" : "待复核") : "视频信息";
  toggle.textContent = label;
  if (item.quality?.pass === false) toggle.dataset.warning = "true";
  const facts = document.createElement("small");
  facts.className = "video-facts";
  facts.hidden = true;
  facts.setAttribute("role", "status");
  toggle.addEventListener("click", async () => {
    facts.hidden = !facts.hidden;
    toggle.setAttribute("aria-expanded", String(!facts.hidden));
    if (facts.hidden) return;
    facts.textContent = "正在读取视频索引…";
    try {
      const video = await api("exports/inspect", selection(item));
      facts.textContent = videoFacts(video);
      if (!item.external && video.seekCopy) addSeekCopy(item, facts, video.seekCopy);
      if (!item.external && video.silentCopy) addSeekCopy(item, facts, "mute");
    } catch (error) {
      facts.textContent = error.message;
    }
  });
  caption.append(toggle, facts);
}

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
    const movie = ["mp4", "mov", "webm"].includes(item.format);
    const name = document.createElement(movie ? "button" : "span");
    name.className = "export-name";
    name.textContent = item.engine === "legacy" ? `${item.name}（AE 写入）` : item.name;
    name.title = item.path;
    const details = document.createElement("small");
    const date = new Date(item.mtime * 1000).toLocaleString("zh-CN", { hour12: false });
    details.textContent = date + "　·　" + fileSize(item.size);
    const caption = document.createElement("div");
    caption.className = "export-caption";
    caption.append(name, details);
    if (movie) {
      name.type = "button";
      name.title = "预览成片 · " + item.path;
      name.setAttribute("aria-label", "预览 " + item.name);
      name.setAttribute("aria-haspopup", "dialog");
      name.addEventListener("click", () => previewMovie(item, selection(item), addSeekCopy));
      videoDetails(item, caption);
    }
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
        const res = await api("exports/open", { ...selection(item), action: "file" });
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
        const res = await api("exports/open", { ...selection(item), action: "folder" });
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
        const result = await api("exports/delete", selection(item));
        showUndo(result.undoDelete);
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
  queued: "排队中", rendering: "正在渲染", remixing: "正在复用画面并处理音轨", finalizing: "正在写入视频",
  patching: "正在渲染改动片段", assembling: "正在合并画面并处理音轨",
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
    const layers = info.render?.layers || {};
    const retained = Object.values(layers).reduce((a, b) => a + b, 0) - (baked || 0);
    const curves = info.render?.nativeCurves?.length;
    const mixers = info.render?.nativeMixers?.length;
    const aeResult = `AEP 结构已校验 · ${retained} 个原生图层` +
      (info.render?.audioTracks ? ` · ${info.render.audioTracks} 条独立音轨` : "") +
      (info.render?.editable ? " · 主合成在 01_Master" : "") +
      (baked ? ` · ${baked} 层转素材（${info.render.bakedLayers.slice(0, 3).join("、")}）` : "") +
      (curves ? ` · ${curves} 层已写入可编辑调色曲线` : "") +
      (mixers ? ` · ${mixers} 层已写入通道混合器` : "") +
      (curves || mixers ? " · 其他调色和 AI 参数见随附说明"
        : info.render?.colorSidecar ? " · 附调色与 AI 参数，画面未套用" : "") + " · ";
    const draftResult = info.verification?.kind === "draft" ?
      "剪映包结构已校验 · " + info.render.shots + " 镜 · " +
      (info.render.includeMedia === false ? "不含原片，需重连 " + info.render.requiresRelink + " 份 · " :
        info.render.includeMedia ? "含原片 · " : "") +
      (info.render.hostVerified ? "" : "接收端待重开验证 · ") : "";
    const result = info.copyMode ? "副本已校验，原片保留 · "
      : info.verification?.kind === "bundle" ? `工程包已校验 · ${info.render.specs?.length || 1} 版本 · `
      : draftResult ? draftResult : info.verification?.kind === "xml" ? "Pr XML 结构已校验 · 序列导入待核对 · " : info.verification?.kind === "structure"
      ? aeResult
      : info.status === "done" ? "质检通过 · " : "质检发现差异 · ";
    const isolated = info.render?.isolatedLayers || [];
    const note = isolated.length ? `${isolated.length} 层生成独立透明素材（${isolated.slice(0,3).join("、")}） · ` : "";
    const notice = info.warning && info.render?.aep ? `AE 工程已导出 · 对帧未通过 · ${info.warning} · `
      : info.warning ? `${info.warning} · ` : result + note;
    const sourceNote = info.render?.neuralSettings ? "原片交接 · 已附 DLSS 参数 · " : "";
    const aligned = info.render?.alignedSources?.length;
    const clockNote = aligned ? `${aligned} 份素材无重编码对齐 24 fps · ` : "";
    const codecNote = info.render?.reused ? "" : info.render?.videoReused ? "已复用画面，无需重新编码 · "
      : info.render?.redrawn ? `重绘第 ${info.render.redrawn.firstFrame}–${info.render.redrawn.lastFrame} 帧 · `
      : info.render?.encoderFallback ? "硬件编码不可用，已使用软件编码 · " : "";
    const video = info.verification?.video;
    const seekNote = video?.shortGop && info.format === "mp4"
      ? `关键帧最长间隔 ${+video.maxKeyframeGapSeconds.toFixed(3)} 秒 · ` : "";
    const mixes = info.render?.variants;
    if (mixes?.length) {
      showExportStatus(info.error || notice + mixes.length + " 版配乐 · " + mixes.map(m => m.output.split(/[\\/]/).pop()).join("、"), info.status === "failed");
      return false;
    }
    showExportStatus(info.error || sourceNote + codecNote + notice + clockNote + seekNote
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
    : info.copyMode && phase === "rendering" ? (info.copyMode === "mute" ? "正在另存无声版" :
        info.copyMode === "index" ? "正在前置索引" : "正在生成易拖动副本") + " · " + percent + "%"
    : info.format === "jianying" && phase === "rendering" && !info.total ? "正在准备镜头…"
    : info.format === "jianying" && phase === "rendering" ? `正在准备工程素材 · ${percent}%`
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
  const name = (["mp4", "mov", "webm"].includes(format) ? outputName.value : range.titleForPackage()).trim();
  if (!name) {
    showExportStatus("请填写标题后再导出。", true);
    outputName.focus();
    return;
  }
  setSubmitDisabled(true);
  showExportStatus("正在提交导出…");
  try {
    const { jobId } = await api("export", { format, revision: project.revision, fingerprint: project.fingerprint, ...options,
      outputName: name, outputDirectory: directory.title });
    if (options.alphaOverrides || options.hiddenLayers) movieLayers.restore();
    activeExportJobId = jobId;
    clearTimeout(exportTimer);
    void followExport(jobId);
  } catch (error) {
    let message = error.message;
    if (error.status === 409) {
      try {
        const latest = await api("exports/options");
        if (latest.externalError) message = latest.externalError;
        else if (latest.revision !== project.revision || latest.fingerprint !== project.fingerprint) {
          displayProject(latest, true);
          message = "工程已变更，已载入最新内容。本次未导出，请核对范围和设置后重新提交。";
        }
      } catch { message += " 暂时无法刷新工程。"; }
    }
    showExportStatus(message, true);
    setSubmitDisabled(false);
  }
}

function openPackage(format) {
  if (!project || packBundleButton.disabled || picker.disabled || bundleDialog.open) return;
  if (format) bundleFormat.value = format;
  loadBundleOptions();
  setBundleMenuOpen(false);
  bundleDialog.showModal();
}
packBundleButton.addEventListener("click", () => openPackage());
aeButton.addEventListener("click", () => openPackage("aep"));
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
  if (!project || packBundleButton.disabled || picker.disabled || bundleOk.disabled) return;
  if (selectedBundleFormat() === "jianying" && jianyingMedia.value === "relink" && !project.lightJianying) {
    return showJianyingDetail();
  }
  rememberBundle();
  bundleDialog.close();
  const format = selectedBundleFormat();
  const options = savedExportOptions(format);
  if (format === "aep") options.engine = $("export-engine").value;
  if (format === "jianying" && project.lightJianying) options.includeMedia = jianyingMedia.value === "include";
  if (!nativeBlock.hidden && originalsOnly.checked) options.originalsOnly = true;
  await submitExport(format, options);
});

$("export-options-form").addEventListener("submit", async event => {
  event.preventDefault();
  if (!project || exportButton.disabled || picker.disabled) return;
  remember();
  const format = exportFormat.value;
  const options = {...savedExportOptions(format), ...range.options()};
  Object.assign(options, movieLayers.options());
  if (!$("neural-options").hidden && !neural.disabled && !neural.indeterminate &&
      neuralLayers().some(layer => (layer.enabled !== false) !== neural.checked)) {
    options.neural = neural.checked;
  }
  await submitExport(format, options);
});

function displayProject(latest, preserve = false) {
  if (preserve) range.resetTitle();
  if (!preserve || outputName.value === project.outputName) outputName.value = latest.outputName;
  project = latest;
  $("older-service").hidden = !!project.movieOptions;
  range.prepare(project, preserve);
  setDirectory(preserve && directory.title ? directory.title : project.outputDirectory);
  const meta = project.spec.meta, { width, height } = meta.renderCanvas;
  legacyExportAvailable = project.aeExportSupported !== false && project.aeLegacyAllowed === true;
  $("export-engine").options[1].textContent = !project.aeLegacyAllowed ?
    "After Effects 写入并对帧 · 未授权" : "After Effects 写入并对帧";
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
  showUndo(project.undoDelete);
  status(project.externalError || "", !!project.externalError);
}

async function init() {
  setSubmitDisabled(true);
  try {
    const latest = await api("exports/options");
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
    displayProject(latest);
    if (project.externalError) return;
    await resumeExport();
    // A hand-off link only opens the options. Export still requires form submission.
    const link = new URL(location.href);
    const target = link.searchParams.get("package");
    if (["aep","jianying","premiere"].includes(target)) {
      if (target === "jianying") {
        jianyingMedia.value = link.searchParams.get("includeMedia") === "false" ? "relink" : "include";
      }
      link.searchParams.delete("package");
      link.searchParams.delete("includeMedia");
      history.replaceState(history.state, "", link);
      openPackage(target);
    }
  } catch (error) { status(error.message, true); }
}
window.addEventListener("pageshow", event => {
  if (event.persisted) { clearTimeout(exportTimer); void init(); }
});
void init();
