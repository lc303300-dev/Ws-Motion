import { CUT_EPSILON, frameCount } from "./media-time.js";
import { refreshStrip, releaseStrip, stripArt } from "./strip.js";
import { cutting, cutRows } from "./cut.js";
import { pictureSpans, spanIndex } from "./timeline-spans.js";

const $ = id => document.getElementById(id);
const typeLabels = { video: "视频", image: "图片", text: "文字", shape: "形状", precomp: "合成", solid: "色块", null: "控制" };
const propertyNames = { x: "位置 X", y: "位置 Y", scale: "缩放", opacity: "不透明度", rotation: "旋转",
  anchor: "锚点", fontSize: "字号", timeRemap: "时间重映射", radius: "半径", skew: "倾斜" };

function div(name, text) {
  const element = document.createElement("div");
  element.className = name;
  if (text !== undefined) element.textContent = text;
  return element;
}

function curves(object, path = "", tracks = []) {
  if (!object || typeof object !== "object") return tracks;
  if (Array.isArray(object.k)) tracks.push([path, object.k]);
  else for (const [key, value] of Object.entries(object)) {
    if (key !== "positionedText") curves(value, `${path}/${key}`, tracks);
  }
  return tracks;
}

function addHandles(clip) {
  clip.title = "拖动片段移动，拖动两端裁剪";
  for (const edge of ["in", "out"]) {
    const handle = div("clip-handle");
    handle.dataset.edge = edge;
    handle.title = edge === "in" ? "裁剪片段开头" : "裁剪片段结尾";
    clip.append(handle);
  }
}

export class Timeline {
  constructor(node, callbacks) {
    this.node = node;
    this.callbacks = callbacks;
    this.playhead = div("playhead");
    this.playhead.style.left = "0px";
    this.playhead.style.willChange = "transform";
    this._playheadX = 0;
    this._metrics = null;
    this._currentShot = null;
    this._resizeObserver = new ResizeObserver(() => {
      if (!this.ruler) return;
      this._measure(true);
      this.setTime(this.time);
      this._queueStripRefresh();
    });
    this._resizeObserver.observe(node);
    this.cache = div("ram-cache");
    this.neuralCache = div("neural-cache");
    this.cache.setAttribute("aria-hidden", "true");
    this.drag = null;
    this.duration = 1;
    this.time = 0;
    this.zoom = 1;
    this.cut = true;
    this.audioOnly = false;
    this.query = "";
    this.openGroups = new Set();
    this.keyRows = new Set();
    this.groupFor = new Map();
    for (const id of ["view-cut", "view-audio", "view-layers"]) $(id).onclick = () => this.view(id);
    $("layer-search").oninput = event => {
      this.query = event.target.value.trim().toLowerCase();
      this.node.scrollTop = 0;
      this.render();
    };
    $("zoom-in").onclick = () => this.setZoom(this.zoom * 2);
    $("zoom-out").onclick = () => this.setZoom(this.zoom / 2);
    $("zoom-fit").onclick = () => this.setZoom(1);
    if(cutting) {
      const range=$("zoom-range");
      range.before($("zoom-out"));
      range.after($("zoom-in"),$("zoom-fit"));
      range.oninput=()=>this.setZoom(2**Number(range.value));
      range.ondblclick=()=>this.setZoom(1);
    }
    const zoomArea=cutting?node.closest(".sequence"):node;
    zoomArea.addEventListener("wheel", event => {
      if (!event.ctrlKey) return;
      event.preventDefault();
      if(!event.deltaY||!this.project||this.drag)return;
      const onTrack=node.contains(event.target)&&!event.target.closest(".timeline-label");
      const delta=event.deltaY*(event.deltaMode===1?32:event.deltaMode===2?100:1);
      const factor=cutting ? 2**Math.max(-1,Math.min(1,-delta/300)) : (event.deltaY>0 ? .5 : 2);
      this.setZoom(this.zoom*factor,onTrack?event.clientX:undefined);
    }, { passive: false });
    node.addEventListener("click", event => {
      const el = event.target.closest("button");
      if (!el) return;
      const { group, keys, shot } = el.dataset;
      if (cutting || shot !== undefined) {
        if ((shot !== undefined || el.classList.contains("cut-block")) && (event.pointerType || event.detail)) {
          this.callbacks.seek(this.at(event), true);
        } else if (el.dataset.seek !== undefined) {
          // Keyboard activation has no position on the ruler.
          this.callbacks.seek(Number(el.dataset.seek), true);
        }
        // Navigate the picture without dropping the audio clip being adjusted.
        if (cutting || this.audioOnly) return;
        const layer = this.project.compositions.main.layers[Number(shot)];
        this.callbacks.select(layer.id, true);
        this.node.scrollTop = 0;
        this.render();
        return;
      }
      const set = keys !== undefined ? this.keyRows : this.openGroups;
      const id = keys ?? group;
      if (set.has(id)) set.delete(id);
      else set.add(id);
      this.render();
    });
    node.addEventListener("pointerdown", event => this.down(event));
    node.addEventListener("pointermove", event => this.move(event));
    node.addEventListener("pointerup", event => this.up(event));
    node.addEventListener("pointercancel", () => {
      const seeking=this.drag?.kind==="seek";
      this.drag = null; this.render();
      if(seeking)this.callbacks.seek(this.time,true);
    });
    node.addEventListener("scroll", () => {
      this._measure();
      if (this._metrics) this.playhead.hidden = this._metrics.width * this.time / this.duration < node.scrollLeft;
    }, { passive: true });
  }

  view(id) {
    this.cut = id === "view-cut";
    this.audioOnly = id === "view-audio";
    if ((this.audioOnly && this.selection) || (!this.audioOnly && this.audioSelection != null)) {
      this.callbacks.select(null, true);
    }
    const hint = this.audioOnly ? "查找音轨或分组" : "查找元素或分组";
    $("layer-search").placeholder = hint;
    $("layer-search").setAttribute("aria-label", hint);
    for (const button of document.querySelectorAll(".timeline-tabs button")) {
      button.setAttribute("aria-pressed", String(button.id === id));
    }
    this.query = $("layer-search").value = "";
    this.node.scrollTop = 0;
    this.render();
  }

  update(project, selection, audioSelection = null, assets = {}) {
    if (this.project !== project) this.drag = null;
    this._fixedRow = null;
    this.project = project;
    this.assets = assets;
    this.selection = selection;
    this.audioSelection = audioSelection;
    this.duration = project.meta.duration;
    this.boundaries = [...new Set(project.compositions.main.layers.flatMap(l => [l.in ?? 0, l.out ?? this.duration]))].sort((a,b) => a-b);
    if (audioSelection != null && !this.audioOnly) return this.view("view-audio");
    if (selection && this.audioOnly) return this.view("view-cut");
    this.render();
  }

  midpoint(layer) {
    return ((layer.in ?? 0) + (layer.out ?? this.duration)) / 2;
  }

  setZoom(zoom, cursor) {
    if (!this.project || !this.ruler || !Number.isFinite(zoom)) return;
    const old = this.ruler.getBoundingClientRect();
    if (!old.width) return;
    const focus = cursor === undefined ? this.time / this.duration : Math.max(0, (cursor - old.left) / old.width);
    const offset = cursor === undefined ? old.width / this.zoom / 2 : cursor - old.left - this.node.scrollLeft;
    this.zoom = Math.min(64, Math.max(1, zoom));
    // Clip and marker positions are percentages. Keep their DOM, selection,
    // pointer capture, and decoded art while the ruler changes scale.
    this._scale();
    this._measure(true);
    this.node.scrollLeft = this._metrics.width * focus - offset;
    this._metrics.scrollLeft = this.node.scrollLeft;
    this.setTime(this.time);
    this._queueStripRefresh();
  }

  _queueStripRefresh() {
    clearTimeout(this._stripTimer);
    this._stripTimer = setTimeout(() => refreshStrip(this.node), 120);
  }

  reveal(id) {
    this.setSelection(id);
    if (!id) return;
    if (this.audioOnly || this.query) this.view(this.cut || this.audioOnly ? "view-cut" : "view-layers");
    if (this.time + CUT_EPSILON < this.windowStart || this.time + CUT_EPSILON >= this.windowEnd) this.render();
    const group = this.groupFor.get(id);
    if (group && !this.openGroups.has(group)) {
      this.openGroups.add(group);
      this.render();
    }
    const label = [...this.node.querySelectorAll(".timeline-label[data-layer]")].find(el => el.dataset.layer === id);
    if (!label) return;
    const top = label.getBoundingClientRect().top - this.node.getBoundingClientRect().top;
    if (top < 27 || top > this.node.clientHeight - 30) this.node.scrollTop += top - this.node.clientHeight / 2;
    if (this.playhead.hidden || this._playheadX > this.node.scrollLeft + this.node.clientWidth) {
      this.node.scrollLeft = this.ruler.getBoundingClientRect().width * this.time / this.duration - this.node.clientWidth / 3;
    }
  }

  // The film strip navigates the existing sources. It never creates a second edit list.
  shots(fragment) {
    const layers = this.project.compositions.main.layers;
    let items = layers.map((layer, i) => ({ layer, i })).filter(({ layer }) => layer.enabled !== false);
    const videos = items.filter(({ layer }) => ["video","precomp"].includes(layer.type));
    items = videos.length ? videos : items.filter(({ layer }) => layer.type === "image");
    if (!items.length) return;
    const row = div("timeline-row strip-row" + (this.audioOnly ? " audio-picture" : "")), track = div("timeline-track");
    row.append(div("timeline-label", "镜头浏览"), track);
    const spans = pictureSpans(items.map(({layer,i}) => ({
      layer, i, start:layer.in ?? 0, end:layer.out ?? this.duration
    })), this.duration);
    for (const { item, start, end } of spans) {
      if (!item || start >= end) continue;
      const { layer, i } = item;
      const shot = document.createElement("button");
      shot.dataset.shot = i;
      shot.dataset.layer = layer.id;
      // Snap forward at sub-frame cuts so the previous shot never flashes.
      const fps = this.project.meta.fps;
      shot.dataset.seek = frameCount(start, fps) / fps;
      if (this.audioOnly) this.audioShots.push({ shot, start, end });
      shot.className = "shot" + (layer.id === this.selection ? " selected" : "");
      shot.title = (layer.name || layer.id) + " · " + start.toFixed(2) + " – " + end.toFixed(2) + " 秒";
      shot.setAttribute("aria-label", shot.title);
      shot.style.left = this.percent(start) + "%";
      shot.style.width = this.percent(end - start) + "%";
      stripArt(shot, this.assets[layer.assetId], layer, end - start, start);
      track.append(shot);
    }
    fragment.append(row);
  }

  setSelection(selection, audioSelection = null) {
    this.selection = selection;
    this.audioSelection = audioSelection;
    for (const el of this.node.querySelectorAll("[data-layer].selected, [data-audio].selected")) el.classList.remove("selected");
    for (const [kind,id] of [["layer",selection],["audio",audioSelection]]) {
      if (id == null) continue;
      for (const el of this.node.querySelectorAll('[data-' + kind + '="' + CSS.escape(id) + '"]')) el.classList.add("selected");
    }
  }

  percent(t) { return 100 * t / this.duration; }

  _scale() {
    const target = this.duration / (this.zoom * Math.max(3, (this.node.clientWidth - 218) / 90));
    $("zoom-fit").textContent = Number(this.zoom.toFixed(2)) + "×";
    if(cutting){
      $("zoom-range").value=Math.log2(this.zoom);
      $("zoom-range").setAttribute("aria-valuetext",$("zoom-fit").textContent);
    }
    $("zoom-out").disabled = this.zoom === 1;
    $("zoom-in").disabled = this.zoom >= 64;
    this.node.style.setProperty("--zoom", this.zoom);
    const unit = [1 / this.project.meta.fps, .05, .1, .2, .5, 1, 2, 5, 10, 15, 30, 60, 120].find(v => v >= target) ?? Math.ceil(target);
    if (this._tickUnit === unit) return;
    this._tickUnit = unit;
    const ticks = document.createDocumentFragment();
    for (let t = 0; t < this.duration; t += unit) {
      const tick = div("tick number", `${Number(t.toFixed(2))}s`);
      tick.style.left = `${this.percent(t)}%`;
      ticks.append(tick);
    }
    this.ticks.replaceChildren(ticks);
  }

  render() {
    if (!this.project) return;
    clearTimeout(this.refreshTimer);
    this.refreshTimer = null;
    this.windowEnd = this.boundaries.find(t => t > this.time + CUT_EPSILON) ?? Infinity;
    this.windowStart = this.boundaries.findLast(t => t <= this.time + CUT_EPSILON) ?? 0;
    const fragment = document.createDocumentFragment();
    const shotView = !cutting && this.cut && !this.audioOnly && !this.query;
    const keepStrip = shotView && this._fixedRow?.parentNode === this.node;
    if (!keepStrip) {
      clearTimeout(this._stripTimer);
      releaseStrip(this.node);
      const header = div("timeline-row ruler");
      header.append(div("timeline-label", cutting ? "时间线" : this.audioOnly ? "声音" : this.query ? "全片搜索" : this.cut ? "当前画面" : "全部图层"));
      this.ruler = div("timeline-track");
      this.ticks = div("timeline-ticks");
      this.ruler.append(this.cache, this.neuralCache, this.ticks);
      this._tickUnit = null;
      this._scale();
      header.append(this.ruler);
      fragment.append(header);
      this.audioShots = [];
      if (cutting) {
        cutRows(this, fragment);
        return this._mountRows(fragment);
      }
      if (this.audioOnly || shotView) this.shots(fragment);
      this._fixedRow = shotView ? fragment.lastChild : null;
    }
    const matches = (...values) => values.join(" ").toLowerCase().includes(this.query);
    const layers = this.audioOnly ? [] : [...this.project.compositions.main.layers.entries()].reverse().filter(([,l]) =>
      this.query ? matches(l.name, l.id, l.text, l.group, typeLabels[l.type]) :
        !this.cut || (l.in ?? 0) <= this.time + CUT_EPSILON && this.time + CUT_EPSILON < (l.out ?? this.duration));
    const rows = [];
    this.groupFor.clear();
    for (const entry of layers) {
      const path = entry[1].group || "";
      if (!this.cut || this.query || !path || rows.at(-1)?.path !== path) rows.push({ path, items: [] });
      rows.at(-1).items.push(entry);
    }
    let count = 0;
    for (const {path, items} of rows) {
      if (items.length >= 4) {
        const group = path;
        for (const [,l] of items) this.groupFor.set(l.id, group);
        const row = div("timeline-row group-row"), toggle = document.createElement("button");
        toggle.dataset.group = group;
        const open = this.openGroups.has(group);
        toggle.className = "timeline-label";
        toggle.title = path;
        toggle.setAttribute("aria-expanded", String(open));
        toggle.textContent = (open ? "▾ " : "▸ ") + path.split("/").at(-1) + " · " + items.length;
        const lane = div("timeline-track"), bar = div("group-bar");
        const a = Math.min(...items.map(([,l]) => l.in ?? 0));
        const b = Math.max(...items.map(([,l]) => l.out ?? this.duration));
        bar.style.left = this.percent(a) + "%";
        bar.style.width = this.percent(b-a) + "%";
        lane.append(bar);
        row.append(toggle, lane);
        fragment.append(row);
        if (!open) continue;
      }
      for (const [i, layer] of items) this.layerRow(fragment, i, layer);
    }
    const tracks = this.audioOnly ? this.project.audio?.tracks ?? [] : [];
    for (const [index, track] of tracks.entries()) {
      if (!matches(track.id, track.group, track.comment, "音轨")) continue;
      this.audioRow(fragment, index, track);
      count++;
    }
    $("row-count").textContent = this.audioOnly ? count + " 音轨" : layers.length + " 层";
    if (!layers.length && !count) fragment.append(div("empty", this.query ? "没有匹配项" : this.audioOnly ? "尚无音轨" : "此处没有图层"));
    this._mountRows(fragment, keepStrip);
  }

  _mountRows(fragment, keepStrip = false) {
    fragment.append(this.playhead);
    if (keepStrip) {
      while (this._fixedRow.nextSibling) this._fixedRow.nextSibling.remove();
      this.node.append(fragment);
    } else this.node.replaceChildren(fragment);
    if (cutting) this.node.dispatchEvent(new Event("cut-render"));
    this._currentShot = null;
    this._measure(true);
    this.setTime(this.time);
  }

  _measure(resizing = false) {
    if (!this.ruler) { this._metrics = null; return; }
    // A horizontal scrollbar reduces clientHeight. An old full-height
    // playhead would then force an extra vertical scrollbar and shift cuts.
    if (resizing) this.playhead.style.height = "0px";
    const bounds = this.ruler.getBoundingClientRect();
    const nodeBounds = this.node.getBoundingClientRect();
    const scrollLeft = this.node.scrollLeft;
    this._metrics = {
      start: bounds.left - nodeBounds.left + scrollLeft,
      width: bounds.width,
      scrollLeft,
      scrollHeight: this.node.scrollHeight,
    };
    this.playhead.style.height = `${this._metrics.scrollHeight}px`;
  }

  layerRow(fragment, i, layer) {
    const row = div("timeline-row");
    row.classList.toggle("clip-disabled", layer.enabled === false);
    const label = div(`timeline-label${layer.id === this.selection ? " selected" : ""}`, layer.name || layer.id);
    label.dataset.layer = layer.id;
    label.title = [layer.group, layer.name || layer.id, "点击定位"].filter(Boolean).join(" · ");
    const tracks = curves(layer);
    const expanded = this.keyRows.has(layer.id);
    if (tracks.length) {
      const button = document.createElement("button");
      button.className = "show-keys";
      button.dataset.keys = layer.id;
      button.title = expanded ? "收起关键帧" : "展开各属性关键帧";
      button.setAttribute("aria-expanded", String(expanded));
      button.textContent = expanded ? "▾" : "▸";
      label.prepend(button);
    }
    label.append(div("layer-kind", typeLabels[layer.type] || layer.type));
    const track = div("timeline-track");
    const clip = div(`clip${layer.id === this.selection ? " selected" : ""}`);
    clip.dataset.layer = layer.id;
    clip.dataset.index = i;
    clip.dataset.type = layer.type;
    const start = layer.in ?? 0, end = layer.out ?? this.duration;
    clip.style.left = `${this.percent(start)}%`;
    clip.style.width = `${this.percent(end - start)}%`;
    addHandles(clip);
    track.append(clip);
    row.append(label, track);
    fragment.append(row);
    if (!expanded) return;
    for (const [path, keys] of tracks) {
      const prop = path.split("/").pop(), lane = div("timeline-track"), keyRow = div("timeline-row key-row");
      const name = div("timeline-label", propertyNames[prop] || prop);
      name.title = path;
      keyRow.dataset.owner = layer.id;
      keyRow.append(name, lane);
      fragment.append(keyRow);
      for (const [keyIndex, key] of keys.entries()) {
        const mark = div("keyframe");
        mark.style.left = `${this.percent(key.t)}%`;
        mark.title = `${path.split("/").pop()} · ${Number(key.t.toFixed(3))}s`;
        Object.assign(mark.dataset, { path, index: i, layer: layer.id, keyIndex, time: key.t });
        lane.append(mark);
      }
    }
  }

  audioRow(fragment, index, track) {
    const row = div("timeline-row");
    row.classList.toggle("clip-disabled", track.enabled === false);
    const label = div("timeline-label", `${track.group} · ${track.comment || track.id}`);
    const lane = div("timeline-track");
    const clip = div("clip");
    clip.dataset.type = "audio";
    clip.dataset.index = index;
    for (const element of [label, clip]) {
      element.dataset.audio = track.id;
      element.classList.toggle("selected", track.id === this.audioSelection);
    }
    const start = track.start ?? 0;
    clip.style.left = `${this.percent(start)}%`;
    clip.style.width = `${this.percent(Math.max(0, Math.min(track.dur, this.duration - start)))}%`;
    addHandles(clip);
    stripArt(clip, this.assets[track.assetId], track, Math.min(track.dur, this.duration - start));
    lane.append(clip);
    row.append(label, lane);
    fragment.append(row);
  }

  setTime(t) {
    this.time = t;
    if (!this.ruler) return;
    const entry = this.audioShots[spanIndex(this.audioShots, t)];
    const activeShot = entry && t + CUT_EPSILON < entry.end ? entry.shot : null;
    if (activeShot !== this._currentShot) {
      this._currentShot?.classList.remove("current-shot");
      activeShot?.classList.add("current-shot");
      this._currentShot = activeShot;
    }
    if (!cutting && this.cut && !this.query && !this.drag && !this.refreshTimer && (t + CUT_EPSILON < this.windowStart || t + CUT_EPSILON >= this.windowEnd)) {
      this.refreshTimer = setTimeout(() => {
        this.refreshTimer = null;
        if (!this.drag) this.render();
      }, 80);
    }
    if (!this._metrics) this._measure();
    const m = this._metrics;
    if (!m) return;
    const pos = m.width * t / this.duration;
    this._playheadX = m.start + pos;
    this.playhead.hidden = pos < m.scrollLeft;
    this.playhead.style.transform = `translate3d(${this._playheadX}px, 0, 0)`;
  }

  setCachedFrames(ranges) {
    const fps = this.project?.meta.fps;
    const spans = ranges.map(([start, stop]) => {
      const span = div("ram-cache-range");
      const left = this.percent(start / fps);
      span.style.left = `${left}%`;
      span.style.width = `${Math.min(100, this.percent(stop / fps)) - left}%`;
      return span;
    });
    this.cache.replaceChildren(...spans);
  }

  pointerTime(event) {
    const bounds = this.ruler.getBoundingClientRect();
    const fps = this.project.meta.fps;
    return Math.round((event.clientX - bounds.left) / bounds.width * this.duration * fps) / fps;
  }

  at(event) { return Math.max(0, Math.min(this.duration, this.pointerTime(event))); }

  down(event) {
    if (event.button !== 0) return;
    if (event.target.closest("button")) return;
    const target = event.target, key = target.closest(".keyframe"), clip = target.closest(".clip");
    const id = key?.dataset.layer ?? clip?.dataset.layer ?? target.dataset.layer;
    const audio = clip?.dataset.audio ?? target.dataset.audio;
    if (id || audio != null) this.node.focus({ preventScroll: true });
    if (audio != null) this.callbacks.selectAudio(audio);
    else if (id) {
      if (!key && !clip) {
        const layer = this.project.compositions.main.layers.find(item => item.id === id);
        if (layer && (this.time < (layer.in ?? 0) || this.time >= (layer.out ?? this.duration))) {
          this.callbacks.seek(this.midpoint(layer), true);
        }
      }
      this.callbacks.select(id, true);
    } else if (target === this.node || target.matches(".empty, .timeline-track") && target !== this.ruler) {
      this.callbacks.select(null, true);
    }
    if (key) this.drag = { kind: "key", target: key, pointerTime: this.at(event), ...key.dataset };
    else if (clip) {
      const index = Number(clip.dataset.index), isAudio = audio != null;
      const entry = isAudio ? this.project.audio.tracks[index] : this.project.compositions.main.layers[index];
      const start = (isAudio ? entry.start : entry.in) ?? 0;
      const end = isAudio ? start + entry.dur : entry.out ?? this.duration;
      const edge = target.dataset.edge;
      const isTimedMedia = isAudio || entry.type === "video" || entry.type === "precomp";
      const keyTracks = edge || isAudio ? [] : curves(entry);
      this.drag = { kind: edge ? "trim" : "move", target: clip, edge, index, isAudio, isTimedMedia,
        entry, start, end, keyTracks, pointerTime: this.pointerTime(event), initialX: event.clientX };
    }
    else if (target.closest(".timeline-track")) {
      this.drag = { kind: "seek" };
      this.callbacks.seek(this.at(event), false);
    } else return;
    this.node.setPointerCapture(event.pointerId);
    event.preventDefault();
  }

  move(event) {
    if (!this.drag) return;
    const drag = this.drag;
    if (drag.kind === "seek") {
      // Keep only the newest position. Pointer-up always seeks the exact release frame.
      drag.clientX = event.clientX;
      if (drag.pending == null) drag.pending = requestAnimationFrame(() => {
        drag.pending = null;
        if (this.drag !== drag) return;
        const t = this.at(drag);
        if (t !== this.time) this.callbacks.seek(t, false);
      });
      return;
    }
    const t = this.at(event);
    const quantum = 1 / this.project.meta.fps;
    if (drag.kind === "key") {
      const layer = this.project.compositions.main.layers[Number(drag.index)];
      const keys = drag.path.split("/").filter(Boolean).reduce((data, key) => data[key], layer).k;
      const i = Number(drag.keyIndex);
      const target = Number(drag.time) + t - drag.pointerTime;
      drag.time = Math.min(keys[i + 1] ? keys[i + 1].t - quantum / 4 : this.duration,
        Math.max(keys[i - 1] ? keys[i - 1].t + quantum / 4 : 0, target));
      drag.pointerTime = t;
      drag.target.style.left = `${this.percent(drag.time)}%`;
      return;
    }
    if (!drag.range && Math.abs(event.clientX - drag.initialX) < 3) return;
    const delta = this.pointerTime(event) - drag.pointerTime;
    const { start, end, edge, isTimedMedia, entry } = drag;
    const rate = entry.playbackRate ?? 1;
    let a = start, b = end;
    if (drag.kind === "move") {
      const earliest = Math.min(start, ...drag.keyTracks.map(([, keys]) => keys[0].t));
      const shift = Math.max(-earliest, Math.min(delta, Math.max(0, this.duration - end)));
      a += shift;
      b += shift;
    } else if (edge === "in") {
      const minimum = Math.min(quantum, end - start);
      const earliest = isTimedMedia && !entry.timeRemap && rate > 0 ? Math.max(0, start - (entry.mediaStart ?? 0) / rate) : 0;
      a = Math.max(earliest, Math.min(start + delta, end - minimum));
    } else {
      const minimum = Math.min(quantum, end - start);
      b = Math.min(this.duration, Math.max(end + delta, start + minimum));
    }
    drag.range = [a, b];
    this.positionClip(drag.target, a, b);
    if (drag.kind === "move") {
      for (const mark of this.node.querySelectorAll(".keyframe")) {
        if (mark.dataset.layer !== entry.id) continue;
        mark.style.left = `${this.percent(Number(mark.dataset.time) + a - start)}%`;
      }
    }
  }

  positionClip(clip, start, end) {
    clip.style.left = `${this.percent(start)}%`;
    clip.style.width = `${this.percent(Math.max(0, Math.min(end, this.duration) - start))}%`;
  }

  clipOperations(state) {
    const [start, end] = state.range;
    const { isAudio, isTimedMedia, entry, keyTracks, index } = state;
    const address = isAudio ? `/audio/tracks/${index}` : `/compositions/main/layers/${index}`;
    const add = (field, value) => ({ op: "add", path: `${address}${field}`, value: Number(value.toFixed(9)) });
    const delta = start - state.start;
    const operations = [];
    if (delta) operations.push(add(isAudio ? "/start" : "/in", start));
    if (isAudio) {
      if (state.kind === "trim" && (delta || end !== state.end)) operations.push(add("/dur", end - start));
    } else if (end !== state.end) operations.push(add("/out", end));
    if (!delta) return operations;
    if (state.kind === "trim" && isTimedMedia && !entry.timeRemap) {
      const rate = entry.playbackRate ?? 1;
      // With implicit reverse start the last source frame depends on decoder fps.
      if (rate < 0) operations.push(add("/reverseTrim", (entry.reverseTrim ?? 0) + delta));
      else if (rate > 0) operations.push(add("/mediaStart", Math.max(0, (entry.mediaStart ?? 0) + delta * rate)));
    }
    if (state.kind === "move") {
      for (const [path, keys] of keyTracks) keys.forEach((key, i) => {
        operations.push(add(`${path}/k/${i}/t`, Math.max(0, key.t + delta)));
      });
    }
    return operations;
  }

  up(event) {
    if (!this.drag) return;
    const state = this.drag;
    this.drag = null;
    if (this.node.hasPointerCapture(event.pointerId)) this.node.releasePointerCapture(event.pointerId);
    if (state.kind === "seek") this.callbacks.seek(this.at(event), true);
    else if (state.kind === "key" && typeof state.time === "number") {
      const path = `/compositions/main/layers/${state.index}${state.path}/k/${state.keyIndex}/t`;
      this.callbacks.commit([{ op: "add", path, value: state.time }]);
    } else if (state.range) {
      const operations = this.clipOperations(state);
      this.render();
      if (operations.length) this.callbacks.commit(operations);
    } else if (state.kind === "move" || state.kind === "trim") {
      // Only a click ends without a drag range, including on narrow clip handles.
      this.callbacks.seek(this.at(event), true);
    }
  }
}
