import { uploadAsset } from "./ws.js?v=7";

const $ = id => document.getElementById(id);
const escape = value => value.replaceAll("~", "~0").replaceAll("/", "~1");
const label = asset => asset.src.split("/").at(-1);
const usesAsset = (layer, id) => layer.assetId === id || layer.sourceInk?.assetId === id;

function references(spec, id) {
  const compositions = Object.entries(spec.compositions).flatMap(([key, comp]) => {
    const used = comp.layers.filter(layer => usesAsset(layer, id));
    return used.length ? [{ key, comp, used }] : [];
  });
  const tracks = (spec.audio?.tracks ?? []).filter(track => track.assetId === id);
  const count = tracks.length + compositions.reduce((sum, { used }) => sum + used.length, 0);
  return { compositions, tracks, count };
}

function changeReferences(spec, id, refs, replacement) {
  const operations = [];
  for (const { key, comp, used } of refs.compositions) {
    const clipIds = new Set(used.map(layer => layer.id));
    if (!replacement) {
      const child = comp.layers.find(layer => clipIds.has(layer.parent) && !clipIds.has(layer.id));
      if (child) throw new Error(`图层「${child.name || child.id}」依赖即将移除的父图层，请先替换素材或处理父子关系。`);
    }
    const layers = replacement ? comp.layers.map(layer => ({
      ...layer,
      ...(layer.assetId === id ? { assetId: replacement } : {}),
      ...(layer.sourceInk?.assetId === id ? { sourceInk: { ...layer.sourceInk, assetId: replacement } } : {}),
    })) : comp.layers.filter(layer => !clipIds.has(layer.id));
    operations.push({ op: "replace", path: `/compositions/${escape(key)}/layers`, value: layers });
  }
  if (refs.tracks.length) {
    const tracks = spec.audio.tracks;
    const value = replacement ? tracks.map(track => track.assetId === id ? { ...track, assetId: replacement } : track)
      : tracks.filter(track => track.assetId !== id);
    operations.push({ op: "replace", path: "/audio/tracks", value });
  }
  return operations;
}

export class SourceInspector {
  constructor(callbacks) {
    this.callbacks = callbacks;
    this.selected = null;
    this.busy = false;
    const panel = $("stage").parentElement, files = $("media-files");
    $("media-import").onclick = () => files.click();
    files.onchange = () => {
      const batch = Array.from(files.files);
      files.value = "";
      void this.import(batch);
    };
    panel.ondragover = event => {
      if (!event.dataTransfer.types.includes("Files")) return;
      event.preventDefault();
      event.dataTransfer.dropEffect = this.project && !this.busy ? "copy" : "none";
      panel.classList.toggle("drop-target", event.dataTransfer.dropEffect === "copy");
    };
    panel.ondragleave = event => {
      if (!panel.contains(event.relatedTarget)) panel.classList.remove("drop-target");
    };
    panel.ondrop = event => {
      if (!event.dataTransfer.types.includes("Files")) return;
      event.preventDefault();
      panel.classList.remove("drop-target");
      void this.import(Array.from(event.dataTransfer.files));
    };
    $("media-remove").onclick = () => this.remove();
    $("media-replace").onclick = () => this.replace();
    $("media-replacement").onchange = event => { $("media-replace").disabled = !event.target.value; };
    $("media-preview").onclick = () => this.preview();
    $("media-viewer").onclose = () => $("media-viewer-content").replaceChildren();
  }

  update(project, selected) {
    if (this.project === project && this.selected === selected) return;
    this.project = project;
    this.selected = selected;
    const { assets, spec } = project;
    const asset = selected == null ? null : assets[selected];
    $("media-import").disabled = this.busy;
    $("source-properties").hidden = !asset;
    if (!asset) return;
    const refs = references(spec, selected);
    const source = $("media-source");
    const names = refs.compositions.flatMap(({ key, used }) => used.map(layer => `${key === "main" ? "主合成" : key} / ${layer.name || layer.id}`))
      .concat(refs.tracks.map(track => `${track.group} / ${track.comment || track.id}`));
    source.textContent = `${label(asset)} · ${refs.count} 处引用`;
    source.title = [asset.src, ...names].join("\n");
    const replacement = $("media-replacement");
    replacement.replaceChildren(new Option("选择替换素材", ""), ...Object.entries(assets)
      .filter(([id, candidate]) => id !== selected && candidate.type === asset.type)
      .map(([id, candidate]) => new Option(label(candidate), id)));
    replacement.parentElement.hidden = !refs.count || replacement.options.length < 2;
    $("media-replace").disabled = true;
  }

  async import(files) {
    if (!this.project || this.busy || !files.length) return;
    const start = this.callbacks.time();
    this.busy = true;
    $("media-import").disabled = true;
    const failures = [];
    try {
      for (const file of files) {
        try { await this.callbacks.import(revision => uploadAsset(file, revision, start)); }
        catch (error) { failures.push(`${file.name}（${error.message}）`); }
      }
    } finally {
      this.busy = false;
      $("media-import").disabled = false;
      if (failures.length) this.callbacks.status(`导入失败：${failures.join("、")}`, true);
    }
  }

  preview() {
    const asset = this.project.assets[this.selected];
    const media = document.createElement(asset.type === "image" ? "img" : asset.type);
    media.src = asset.url;
    if (asset.type === "image") media.alt = label(asset);
    else { media.controls = true; media.preload = "metadata"; }
    media.onerror = () => {
      const message = document.createElement("p");
      message.textContent = "浏览器无法直接预览此格式，可查看合成预览。";
      media.replaceWith(message);
    };
    $("media-viewer-title").textContent = label(asset);
    $("media-viewer-content").replaceChildren(media);
    $("media-viewer").showModal();
  }

  remove() {
    const id = this.selected, { spec, assets, revision } = this.project;
    const refs = references(spec, id);
    const detail = refs.count ? `将同时删除 ${refs.count} 个引用此素材的图层或音轨。` : "";
    this.callbacks.confirm(`从项目移除「${label(assets[id])}」？${detail}源文件保留，可撤销。`, async () => {
      const operations = changeReferences(spec, id, refs);
      operations.push({ op: "remove", path: `/assets/${escape(id)}` });
      await this.callbacks.commit(operations, revision, null, true);
    });
  }

  replace() {
    const id = this.selected, replacement = $("media-replacement").value;
    const { spec, revision } = this.project;
    const refs = references(spec, id);
    const operations = changeReferences(spec, id, refs, replacement);
    void this.callbacks.commit(operations, revision);
  }
}
