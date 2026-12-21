import { canMove, snapMove } from "./alignment.js";
const SVG = "http://www.w3.org/2000/svg";

function svg(name, attributes = {}) {
  const element = document.createElementNS(SVG, name);
  for (const [key, value] of Object.entries(attributes)) element.setAttribute(key, value);
  return element;
}

export function inverseVector(matrix, x, y) {
  const [a, b, c, d] = matrix;
  const det = a * d - b * c;
  return Math.abs(det) > 1e-9 ? [(d * x - c * y) / det, (a * y - b * x) / det] : [x, y];
}

export class Gizmo {
  constructor(node, callbacks) {
    this.node = node;
    this.callbacks = callbacks;
    this.boxes = [];
    this.selection = null;
    this.drag = null;
    node.addEventListener("pointerdown", event => this.down(event));
    node.addEventListener("pointermove", event => this.move(event));
    node.addEventListener("pointerup", event => this.up(event));
    node.addEventListener("pointercancel", () => this.cancel());
    window.addEventListener("blur", () => this.cancel());
    window.addEventListener("pointerup", () => { if (this.drag) this.cancel(); });
    node.addEventListener("dblclick", event => {
      const id = event.target.dataset?.layer;
      if (id) this.callbacks.edit(id);
    });
  }

  update(boxes, selection, width, height) {
    this.boxes = boxes;
    this.selection = selection;
    this.node.setAttribute("viewBox", `0 0 ${width} ${height}`);
    if (!this.drag) this.draw();
  }

  point(event) {
    const inverse = this.node.getScreenCTM()?.inverse();
    const vector = new DOMPoint(event.clientX, event.clientY);
    return inverse ? vector.matrixTransform(inverse) : vector;
  }

  cancel() {
    if (!this.drag) return;
    this.drag = null;
    this.draw();
    this.callbacks.cancel();
  }

  draw(override, guides = [], keepTargets = false) {
    const fragment = document.createDocumentFragment();
    const scale = this.node.getScreenCTM()?.a || .5;
    const dot = Math.max(3, 4 / Math.abs(scale));
    const controls = document.createDocumentFragment();
    const targets = keepTargets && this.node.querySelectorAll("polygon");
    let index = 0;
    for (const source of this.boxes) {
      const box = override?.id === source.id ? override : source;
      const points = box.vertices;
      const poly = targets ? targets[index++] : svg("polygon", { points: points.map(pair => pair.join(",")).join(" ") });
      poly.dataset.layer = box.id;
      poly.classList.toggle("selected", box.id === this.selection);
      poly.classList.toggle("reference", box.id === this.reference);
      if (!targets) fragment.append(poly);
      if (box.id !== this.selection) continue;
      const top = [(points[0][0] + points[1][0]) / 2, (points[0][1] + points[1][1]) / 2];
      const rot = [top[0], top[1] - dot * 5];
      controls.append(svg("line", { x1: top[0], y1: top[1], x2: rot[0], y2: rot[1] }));
      controls.append(svg("circle", { cx: rot[0], cy: rot[1], r: dot, "data-action": "rotate", "data-layer": box.id }));
      for (const [i, corner] of points.entries()) {
        if (Math.hypot(corner[0] - box.anchor[0], corner[1] - box.anchor[1]) < dot) continue;
        controls.append(svg("rect", { x: corner[0] - dot, y: corner[1] - dot, width: 2 * dot, height: 2 * dot,
          "data-action": "scale", "data-layer": box.id, class: i % 2 ? "diagonal" : "" }));
      }
      controls.append(svg("circle", { cx: box.anchor[0], cy: box.anchor[1], r: dot * .7, class: "anchor" }));
    }
    fragment.append(controls);
    const { width, height } = this.node.viewBox.baseVal;
    for (const { axis, at } of guides) {
      fragment.append(svg("line", { class: "snap-guide", x1: axis ? 0 : at, y1: axis ? at : 0,
        x2: axis ? width : at, y2: axis ? at : height }));
    }
    if (targets) {
      this.node.querySelectorAll("line, rect, circle").forEach(el => el.remove());
      this.node.append(fragment);
    } else this.node.replaceChildren(fragment);
  }

  down(event) {
    if (event.button !== 0) return;
    const id = event.target.dataset?.layer;
    if (this.callbacks.pick(id, event)) return;
    if (!id) { this.callbacks.select(null); return; }
    const box = this.boxes.find(item => item.id === id);
    if (!box) return;
    this.callbacks.select(id);
    if (!canMove(box)) return;
    const p = this.point(event);
    this.drag = { id, box, p, action: event.target.dataset?.action || "move", initial: this.callbacks.transform(id),
      targets: this.callbacks.targets(id) };
    // Capture only after an actual move so a double-click keeps its target.
  }

  move(event) {
    const drag = this.drag;
    if (!drag || !(event.buttons & 1)) return;
    const p = this.point(event);
    let dx = p.x - drag.p.x, dy = p.y - drag.p.y, guides = [];
    const scale = Math.abs(this.node.getScreenCTM()?.a || 1);
    if (!drag.change && Math.hypot(dx, dy) * scale < 2) return;
    if (!this.node.hasPointerCapture(event.pointerId)) this.node.setPointerCapture(event.pointerId);
    const { box, initial } = drag;
    const [ax, ay] = box.anchor;
    let vertices, anchor = box.anchor;
    let change;
    if (drag.action === "move") {
      if (!event.altKey && drag.targets.length) {
        const snapped = snapMove(box, drag.targets, [dx, dy], 5 / scale);
        [dx, dy] = snapped.offset;
        guides = snapped.lines;
      }
      const [x, y] = inverseVector(box.parentMatrix, dx, dy);
      change = { x: initial.x + x, y: initial.y + y };
      vertices = box.vertices.map(([x0, y0]) => [x0 + dx, y0 + dy]);
      anchor = [ax + dx, ay + dy];
    } else if (drag.action === "rotate") {
      const local = inverseVector(box.parentMatrix, p.x - ax, p.y - ay);
      const initialLocal = inverseVector(box.parentMatrix, drag.p.x - ax, drag.p.y - ay);
      const angle = Math.atan2(local[1], local[0]) - Math.atan2(initialLocal[1], initialLocal[0]);
      change = { rotation: initial.rotation + angle * 180 / Math.PI };
      const a = Math.atan2(p.y - ay, p.x - ax) - Math.atan2(drag.p.y - ay, drag.p.x - ax);
      vertices = box.vertices.map(([x, y]) => [ax + (x - ax) * Math.cos(a) - (y - ay) * Math.sin(a),
        ay + (x - ax) * Math.sin(a) + (y - ay) * Math.cos(a)]);
    } else {
      const [v0, v1, , v3] = box.vertices;
      const axes = [v1[0] - v0[0], v1[1] - v0[1], v3[0] - v0[0], v3[1] - v0[1]];
      const base = inverseVector(axes, drag.p.x - ax, drag.p.y - ay);
      const next = inverseVector(axes, p.x - ax, p.y - ay);
      let sx = Math.max(.02, Math.abs(base[0]) > 1e-4 ? next[0] / base[0] : 1);
      let sy = Math.max(.02, Math.abs(base[1]) > 1e-4 ? next[1] / base[1] : 1);
      if (event.shiftKey) sx = sy = (sx + sy) / 2;
      change = { scale: [initial.scale[0] * sx, initial.scale[1] * sy] };
      vertices = box.vertices.map(([x, y]) => {
        const [u, v] = inverseVector(axes, x - ax, y - ay);
        return [ax + axes[0] * u * sx + axes[2] * v * sy, ay + axes[1] * u * sx + axes[3] * v * sy];
      });
    }
    drag.change = change;
    this.draw({ ...box, vertices, anchor }, guides);
    this.callbacks.preview(drag.id, change);
  }

  up(event) {
    if (!this.drag) return;
    const { id, change } = this.drag;
    this.drag = null;
    if (this.node.hasPointerCapture(event.pointerId)) this.node.releasePointerCapture(event.pointerId);
    if (change) {
      this.node.querySelectorAll(".snap-guide").forEach(line => line.remove());
      this.callbacks.commit(id, change);
    }
  }
}
