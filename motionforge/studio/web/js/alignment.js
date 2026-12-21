// All measurements are in the main composition's design coordinates.
export function edges(box, axis) {
  const points = box.vertices.map(pair => pair[axis]);
  const lo = Math.min(...points), hi = Math.max(...points);
  return [lo, (lo + hi) / 2, hi];
}

export function canvasBox({ width, height }) {
  return { vertices: [[0, 0], [width, height]], name: "画布" };
}

export function alignDelta(box, target, command) {
  const axes = [["left", "centerX", "right"], ["top", "centerY", "bottom"]];
  return axes.map((names, axis) => {
    const i = command === "center" ? 1 : names.indexOf(command);
    return i < 0 ? 0 : edges(target, axis)[i] - edges(box, axis)[i];
  });
}

export function canMove(box) {
  if (!box) return false;
  const [a, b, c, d] = box.parentMatrix;
  return Math.abs(a * d - b * c) > 1e-9;
}

export function snapMove(box, targets, delta, tolerance) {
  const lines = [];
  const offset = delta.map((raw, axis) => {
    let best = Infinity, line;
    const from = edges(box, axis);
    for (const target of targets) {
      const to = edges(target, axis);
      // Match centres to centres, edges to edges. Do not snap to the far
      // side of the canvas when the element is dragged off-screen.
      for (const i of [1, 0, 2]) {
        for (const j of i === 1 || !target.id ? [i] : [i, 2 - i]) {
          const correction = to[j] - from[i] - raw;
          if (Math.abs(correction) <= tolerance && Math.abs(correction) < Math.abs(best)) {
            best = correction;
            line = { axis, at: to[j] };
          }
        }
      }
    }
    if (!line) return raw;
    lines.push(line);
    return raw + best;
  });
  return { offset, lines };
}

// Children move with their parent and cannot serve as fixed references.
export function references(layers, boxes, selected) {
  const byId = new Map(layers.map(layer => [layer.id, layer]));
  return boxes.filter(box => {
    const layer = byId.get(box.id);
    if (!layer || layer.type === "null" || layer.enabled === false) return false;
    for (let item = layer; item; item = byId.get(item.parent)) {
      if (item.id === selected) return false;
    }
    return true;
  });
}
