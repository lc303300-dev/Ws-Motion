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
    if (key !== "positionedText" && key !== "effects") curves(value, `${path}/${key}`, tracks);
  }
  return tracks;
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

  update(project, selection) {
    this.project = project;
    this.selection = selection;
    this.duration = project.meta.duration;
    this.render();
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
      const label = div(`timeline-label${layer.id === this.selection ? " selected" : ""}`, layer.name || layer.id);
      label.dataset.layer = layer.id;
      const track = div("timeline-track");
      const clip = div(`clip${layer.id === this.selection ? " selected" : ""}`);
      clip.dataset.layer = layer.id;
      clip.dataset.index = i;
      clip.dataset.type = layer.type;
      const start = layer.in ?? 0, end = layer.out ?? this.duration;
      clip.style.left = `${this.percent(start)}%`;
      clip.style.width = `${this.percent(end - start)}%`;
      for (const edge of ["in", "out"]) {
        const handle = div("clip-handle");
        handle.dataset.edge = edge;
        handle.title = edge === "in" ? "拖动入点" : "拖动出点";
        clip.append(handle);
      }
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
    for (const track of this.project.audio?.tracks ?? []) {
      const row = div("timeline-row");
      const label = div("timeline-label", `${track.group} · ${track.comment || track.id}`);
      const lane = div("timeline-track");
      const clip = div("clip");
      clip.dataset.type = "audio";
      clip.style.left = `${this.percent(track.start)}%`;
      clip.style.width = `${this.percent(Math.min(track.dur, this.duration - track.start))}%`;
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

  at(event) {
    const bounds = this.ruler.getBoundingClientRect();
    const fps = this.project.meta.fps;
    return Math.max(0, Math.min(this.duration, Math.round((event.clientX - bounds.left) / bounds.width * this.duration * fps) / fps));
  }

  down(event) {
    if (event.button !== 0) return;
    const target = event.target, key = target.closest(".keyframe"), clip = target.closest(".clip");
    const id = key?.dataset.layer ?? clip?.dataset.layer ?? target.dataset.layer;
    if (id) this.callbacks.select(id, true);
    if (key) this.drag = { kind: "key", target: key, pointerTime: this.at(event), ...key.dataset };
    else if (target.dataset.edge && clip) this.drag = { kind: "trim", target: clip, edge: target.dataset.edge, ...clip.dataset };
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
    const layer = this.project.compositions.main.layers[Number(drag.index)];
    const quantum = 1 / this.project.meta.fps;
    if (drag.kind === "trim") {
      const start = layer.in ?? 0, end = layer.out ?? this.duration;
      drag.time = drag.edge === "in" ? Math.min(t, end - quantum) : Math.max(t, start + quantum);
      const a = drag.edge === "in" ? drag.time : start, b = drag.edge === "out" ? drag.time : end;
      drag.target.style.left = `${this.percent(a)}%`;
      drag.target.style.width = `${this.percent(b - a)}%`;
    } else {
      const keys = drag.path.split("/").filter(Boolean).reduce((data, key) => data[key], layer).k;
      const i = Number(drag.keyIndex);
      const target = Number(drag.time) + t - drag.pointerTime;
      drag.time = Math.min(keys[i + 1] ? keys[i + 1].t - quantum / 4 : this.duration,
        Math.max(keys[i - 1] ? keys[i - 1].t + quantum / 4 : 0, target));
      drag.pointerTime = t;
      drag.target.style.left = `${this.percent(drag.time)}%`;
    }
  }

  up(event) {
    if (!this.drag) return;
    const state = this.drag;
    this.drag = null;
    if (this.node.hasPointerCapture(event.pointerId)) this.node.releasePointerCapture(event.pointerId);
    if (state.kind === "seek") this.callbacks.seek(this.at(event), true);
    else if (state.time !== undefined) {
      const path = `/compositions/main/layers/${state.index}` + (state.kind === "trim"
        ? `/${state.edge}` : `${state.path}/k/${state.keyIndex}/t`);
      this.callbacks.commit([{ op: "add", path, value: state.time }]);
    } else this.render();
  }
}
