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
    this.cache = div("ram-cache");
    this.cache.setAttribute("aria-hidden", "true");
    this.drag = null;
    this.duration = 1;
    this.time = 0;
    node.addEventListener("pointerdown", event => this.down(event));
    node.addEventListener("pointermove", event => this.move(event));
    node.addEventListener("pointerup", event => this.up(event));
    node.addEventListener("pointercancel", () => { this.drag = null; this.render(); });
  }

  update(project, selection, audioSelection = null) {
    if (this.project !== project) this.drag = null;
    this.project = project;
    this.selection = selection;
    this.audioSelection = audioSelection;
    this.duration = project.meta.duration;
    this.render();
  }

  setSelection(selection, audioSelection = null) {
    this.selection = selection;
    this.audioSelection = audioSelection;
    this.node.querySelectorAll("[data-layer], [data-audio]").forEach(el => {
      el.classList.toggle("selected", el.dataset.layer === selection || el.dataset.audio === audioSelection);
    });
  }

  percent(t) { return 100 * t / this.duration; }

  render() {
    if (!this.project) return;
    const fragment = document.createDocumentFragment();
    const header = div("timeline-row ruler");
    header.append(div("timeline-label", "图层"));
    this.ruler = div("timeline-track");
    this.ruler.append(this.cache);
    const unit = this.duration > 30 ? Math.ceil(this.duration / 8) : this.duration > 10 ? 2 : this.duration >= 3 ? 1 : .25;
    for (let t = 0; t < this.duration; t += unit) {
      const tick = div("tick number", `${Number(t.toFixed(2))}s`);
      tick.style.left = `${this.percent(t)}%`;
      this.ruler.append(tick);
    }
    header.append(this.ruler);
    fragment.append(header);
    for (const [i, layer] of [...this.project.compositions.main.layers.entries()].reverse()) {
      const row = div("timeline-row");
      row.classList.toggle("clip-disabled", layer.enabled === false);
      const label = div(`timeline-label${layer.id === this.selection ? " selected" : ""}`, layer.name || layer.id);
      label.dataset.layer = layer.id;
      label.title = layer.name || layer.id;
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
      for (const [path, keys] of curves(layer)) for (const [keyIndex, key] of keys.entries()) {
        const mark = div("keyframe");
        mark.style.left = `${this.percent(key.t)}%`;
        mark.title = `${path.split("/").pop()} · ${Number(key.t.toFixed(3))}s`;
        Object.assign(mark.dataset, { path, index: i, layer: layer.id, keyIndex, time: key.t });
        track.append(mark);
      }
      row.append(label, track);
      fragment.append(row);
    }
    for (const [index, track] of (this.project.audio?.tracks ?? []).entries()) {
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
      lane.append(clip);
      row.append(label, lane);
      fragment.append(row);
    }
    fragment.append(this.playhead);
    this.node.replaceChildren(fragment);
    this.setTime(this.time);
  }

  setTime(t) {
    this.time = t;
    if (!this.ruler) return;
    const bounds = this.ruler.getBoundingClientRect();
    const start = bounds.left - this.node.getBoundingClientRect().left + this.node.scrollLeft;
    this.playhead.style.left = `${start + bounds.width * t / this.duration}px`;
    this.playhead.style.height = `${this.node.scrollHeight}px`;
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
    const target = event.target, key = target.closest(".keyframe"), clip = target.closest(".clip");
    const id = key?.dataset.layer ?? clip?.dataset.layer ?? target.dataset.layer;
    const audio = clip?.dataset.audio ?? target.dataset.audio;
    if (id || audio != null) this.node.focus({ preventScroll: true });
    if (audio != null) this.callbacks.selectAudio(audio);
    else if (id) this.callbacks.select(id, true);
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
    else if (target.closest(".ruler .timeline-track")) {
      this.drag = { kind: "seek" };
      this.callbacks.seek(this.at(event), false);
    } else return;
    this.node.setPointerCapture(event.pointerId);
    event.preventDefault();
  }

  move(event) {
    if (!this.drag) return;
    const t = this.at(event), drag = this.drag;
    if (drag.kind === "seek") { this.callbacks.seek(t, false); return; }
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
      for (const mark of drag.target.parentElement.querySelectorAll(".keyframe")) {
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
    else if (state.kind === "key" && state.time !== undefined) {
      const path = `/compositions/main/layers/${state.index}${state.path}/k/${state.keyIndex}/t`;
      this.callbacks.commit([{ op: "add", path, value: state.time }]);
    } else if (state.range) {
      const operations = this.clipOperations(state);
      this.render();
      if (operations.length) this.callbacks.commit(operations);
    }
  }
}
