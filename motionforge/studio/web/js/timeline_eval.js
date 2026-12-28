import { CUT_EPSILON } from "./media-time.js";
export const IDENTITY = [1, 0, 0, 1, 0, 0];

const CSS_EASING = {
  ease: [0.25, 0.1, 0.25, 1],
  "ease-in": [0.42, 0, 1, 1],
  "ease-out": [0, 0, 0.58, 1],
  "ease-in-out": [0.42, 0, 0.58, 1],
};

const easeCache = new Map();

function cubicCoordinate(u, p1, p2) {
  return u * (3 * (1 - u) ** 2 * p1 + u * (3 * (1 - u) * p2 + u));
}

function cubicBezier(x, x1, y1, x2, y2) {
  if (x1 === y1 && x2 === y2) return x;
  let low = 0;
  let high = 1;
  for (let i = 0; i < 24; i++) {
    const mid = (low + high) * 0.5;
    if (cubicCoordinate(mid, x1, x2) < x) low = mid;
    else high = mid;
  }
  return cubicCoordinate((low + high) * 0.5, y1, y2);
}

export function easeParts(name) {
  if (!name) return ["linear", []];
  let cached = easeCache.get(name);
  if (cached) return cached;
  if (name in CSS_EASING) {
    cached = ["cubic", CSS_EASING[name]];
  } else {
    const open = name.indexOf("(");
    if (open >= 0 && name.endsWith(")")) {
      const kind = name.slice(0, open);
      const inner = name.slice(open + 1, -1).trim();
      const params = inner ? inner.split(",").map(Number) : [];
      cached = [kind, params];
    } else {
      cached = [name, []];
    }
  }
  if (easeCache.size > 256) easeCache.clear();
  easeCache.set(name, cached);
  return cached;
}

export function easeValue(name, x) {
  if (x <= 0 || x >= 1) return Math.min(1, Math.max(0, x));
  const [kind, params] = easeParts(name);
  if (kind === "hold") return 0;
  if (kind === "cubic") return cubicBezier(x, params[0], params[1], params[2], params[3]);
  if (kind === "elastic") {
    const amplitude = Math.max(1, params[0] ?? 1);
    const period = params[1] ?? 0.3;
    const phase = (period / (2 * Math.PI)) * Math.asin(1 / amplitude);
    return amplitude * 2 ** (-10 * x) * Math.sin(((x - phase) * 2 * Math.PI) / period) + 1;
  }
  if (kind === "bounce") {
    const a = 7.5625;
    const b = 2.75;
    for (const [upper, shift, offset] of [[1, 0, 0], [2, 1.5, 0.75], [2.5, 2.25, 0.9375], [b, 2.625, 0.984375]]) {
      if (x < upper / b) return a * (x - shift / b) ** 2 + offset;
    }
  }
  if (kind === "loop") return (x * (params.length ? params[0] : 1)) % 1;
  return x;
}

export function valueAt(value, t, fallback = 0) {
  if (value === undefined || value === null) return fallback;
  if (typeof value !== "object" || Array.isArray(value) || !Array.isArray(value.k)) return value;
  const keys = value.k;
  if (keys.length === 0) return fallback;
  const first = keys[0];
  const last = keys[keys.length - 1];
  if (t > last.t && value.loop && first.t < last.t) {
    const period = last.t - first.t;
    const cycles = (t - first.t) / period;
    const fraction = cycles % 1;
    t = value.loop === "pingpong" && Math.floor(cycles) % 2
      ? last.t - period * fraction
      : first.t + period * fraction;
  }
  if (t <= first.t) return first.v;
  if (t >= last.t) return last.v;
  let lo = 0;
  let hi = keys.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (keys[mid].t <= t) lo = mid + 1;
    else hi = mid;
  }
  const a = keys[lo - 1];
  const b = keys[lo];
  const x = easeValue(a.ease || "linear", (t - a.t) / (b.t - a.t));
  if (Array.isArray(a.v)) {
    const out = new Array(a.v.length);
    for (let i = 0; i < a.v.length; i++) out[i] = a.v[i] + (b.v[i] - a.v[i]) * x;
    return out;
  }
  return a.v + (b.v - a.v) * x;
}

export function multiply(left, right) {
  const [a, b, c, d, e, f] = left;
  const [g, h, i, j, k, m] = right;
  return [
    a * g + c * h,
    b * g + d * h,
    a * i + c * j,
    b * i + d * j,
    a * k + c * m + e,
    b * k + d * m + f,
  ];
}

export function applyPoint(matrix, x, y) {
  const [a, b, c, d, e, f] = matrix;
  return [a * x + c * y + e, b * x + d * y + f];
}

export function layerMatrix(layer, t, override = null) {
  const transform = layer.transform || {};
  const x = override?.x !== undefined ? override.x : valueAt(transform.x, t, 0);
  const y = override?.y !== undefined ? override.y : valueAt(transform.y, t, 0);
  const [ax, ay] = override?.anchor ?? valueAt(transform.anchor, t, [0, 0]);
  const scale = override?.scale !== undefined ? override.scale : valueAt(transform.scale, t, [100, 100]);
  const sx = scale[0] / 100;
  const sy = scale[1] / 100;
  const rotation = override?.rotation !== undefined ? override.rotation : valueAt(transform.rotation, t, 0);
  const skewDeg = override?.skew !== undefined ? override.skew : valueAt(transform.skew, t, 0);
  const theta = (rotation * Math.PI) / 180;
  const skew = Math.tan((skewDeg * Math.PI) / 180);
  const co = Math.cos(theta);
  const si = Math.sin(theta);
  const linear = [co * sx, si * sx, (co * skew - si) * sy, (si * skew + co) * sy, x, y];
  return multiply(multiply(linear, [1, 0, 0, 1, -ax, -ay]), layer.baseMatrix || IDENTITY);
}

// Only GPUPlayer's immutable project snapshots opt in. Interactive callers
// can still evaluate a mutable composition without holding a stale index.
export function compileComp(comp) {
  const layers = comp.layers || [];
  const index = new Map(layers.map(layer => [layer.id, layer]));
  const plain = { index, at: () => layers };
  if (layers.length <= 16) return plain;
  const events = new Map();
  function edge(t, index) {
    if (!events.has(t)) events.set(t, []);
    events.get(t).push(index);
  }
  layers.forEach((layer, i) => {
    const a = layer.in ?? 0, b = layer.out ?? comp.duration;
    if (layer.enabled === false || a >= b) return;
    edge(a, i);
    edge(b, ~i);
  });
  const cuts = [...events.keys()].sort((a, b) => a - b);
  const windows = [], active = new Set();
  let budget = Math.max(1024, layers.length * 8);
  for (const t of cuts) {
    for (const i of events.get(t)) {
      if (i < 0) active.delete(~i);
      else active.add(i);
    }
    // Dense staggered overlays should never expand into a quadratic cache.
    budget -= active.size;
    if (budget < 0) return plain;
    windows.push([...active].sort((a, b) => a - b).map(i => layers[i]));
  }
  return { index, at(t) {
    let lo = 0, hi = cuts.length;
    while (lo < hi) {
      const mid = (lo + hi) >>> 1;
      if (cuts[mid] <= t + CUT_EPSILON) lo = mid + 1;
      else hi = mid;
    }
    return windows[lo - 1] || [];
  }};
}

export function evaluateComp(comp, t, overrides = null, compiled = null) {
  const layers = compiled ? compiled.at(t) : comp.layers || [];
  const index = compiled?.index ?? new Map(layers.map(layer => [layer.id, layer]));
  const matrices = new Map();

  const frameMatrix = layer => {
    let cached = matrices.get(layer.id);
    if (!cached) {
      const override = overrides ? (overrides instanceof Map ? overrides.get(layer.id) : overrides[layer.id]) : null;
      const local = layerMatrix(layer, t, override);
      const parent = layer.parent != null ? frameMatrix(index.get(layer.parent))[0] : IDENTITY;
      cached = [multiply(parent, local), parent, override];
      matrices.set(layer.id, cached);
    }
    return cached;
  };

  const result = [];
  for (const layer of layers) {
    const start = layer.in ?? 0;
    const out = layer.out ?? comp.duration;
    if (layer.enabled !== false && start <= t + CUT_EPSILON && t + CUT_EPSILON < out) {
      const [matrix, parentMatrix, override] = frameMatrix(layer);
      const transform = layer.transform || {};
      const opacityRaw = override?.opacity !== undefined ? override.opacity : valueAt(transform.opacity, t, 100);
      const opacity = Math.min(1, Math.max(0, opacityRaw / 100));
      const x = override?.x !== undefined ? override.x : valueAt(transform.x, t, 0);
      const y = override?.y !== undefined ? override.y : valueAt(transform.y, t, 0);
      result.push({
        layer,
        matrix,
        opacity,
        anchor: applyPoint(parentMatrix, x, y),
        parentMatrix,
      });
    }
  }
  return result;
}

export function computeHitBox(state, bounds, composition) {
  const [l, t, r, b] = bounds;
  const layer = state.layer;
  return {
    id: layer.id,
    composition,
    name: layer.name || layer.id,
    type: layer.type,
    vertices: [
      applyPoint(state.matrix, l, t),
      applyPoint(state.matrix, r, t),
      applyPoint(state.matrix, r, b),
      applyPoint(state.matrix, l, b),
    ],
    anchor: state.anchor,
    parentMatrix: state.parentMatrix,
    text: layer.text ?? null,
  };
}
