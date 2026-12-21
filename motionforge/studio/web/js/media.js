import { uploadAsset } from "./ws.js?v=8";

const $ = id => document.getElementById(id);
const label = asset => asset.src.split("/").at(-1);
const usesAsset = (layer, id) => layer.assetId === id || layer.sourceInk?.assetId === id;

function referenceNames(spec, id) {
  const names = [];
  for (const [key, comp] of Object.entries(spec.compositions)) {
    for (const layer of comp.layers) {
      if (usesAsset(layer, id)) names.push(`${key === "main" ? "主合成" : key} / ${layer.name || layer.id}`);
    }
  }
  for (const track of spec.audio?.tracks ?? []) {
    if (track.assetId === id) names.push([track.group, track.comment || track.id].filter(Boolean).join(" / "));
  }
  return names;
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
    const names = referenceNames(spec, selected);
    const source = $("media-source");
    source.textContent = `${label(asset)} · ${names.length} 处引用`;
    source.title = [asset.src, ...names].join("\n");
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
}
