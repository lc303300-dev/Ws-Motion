import { CUT_EPSILON } from "./media-time.js";
import { solidCards } from "./solid-cards.js";
// A cached composited frame can survive edits to other shots. Share the
// serialized inputs across all frames in the same interval. Nested clocks,
// masks and animated transforms are compared by their entire descriptions.
const plans = new WeakMap();

function compile(project) {
  const spec = project.spec, main = spec.compositions.main;
  const cuts = new Set([0, spec.meta.duration]);
  const byId = new Map();
  for (const layer of main.layers) {
    byId.set(layer.id,layer);
    cuts.add(layer.in ?? 0);
    cuts.add(layer.out ?? spec.meta.duration);
  }
  for (const fx of spec.adjustments ?? []) {
    cuts.add(fx.start);
    cuts.add(fx.end);
  }
  const common = JSON.stringify([project.projectId, project.mediaRevision, spec.meta, spec.fonts,
    main.width, main.height, main.duration, Object.values(spec.assets ?? {}).some(a => a.sourceKey),
    spec.adjustments?.some(f => f.kind === "lut" && f.enabled !== false) ? [...solidCards(spec)] : null,
    main.layers.some(l => l.type === "video" || l.type === "precomp")]);
  const asset = id => id ? [spec.assets?.[id], project.assets?.[id]?.url] : null;
  const sources = layer => [asset(layer.assetId), asset(layer.sourceInk?.assetId)];
  const nested = new Map();
  function dependencies(layers, found) {
    for (const layer of layers) {
      const id = layer.compId;
      if (layer.type !== "precomp" || found.has(id)) continue;
      const comp = spec.compositions[id];
      if (!nested.has(id)) nested.set(id, JSON.stringify([comp, comp.layers.map(sources)]));
      found.set(id, nested.get(id));
      dependencies(comp.layers, found);
    }
  }
  function inputs(time) {
    const layers = main.layers.filter(l => l.enabled !== false && (l.in ?? 0) <= time &&
      time < (l.out ?? spec.meta.duration));
    // Even a disabled control layer can affect an active child.
    const parents = new Map();
    for (const layer of layers) {
      let id = layer.parent;
      while (id && !parents.has(id) && byId.has(id)) {
        const parent = byId.get(id);
        parents.set(id, parent);
        id = parent.parent;
      }
    }
    const effects = spec.adjustments?.filter(x => x.enabled !== false && x.start <= time && time < x.end)
      .map(({start, end, id, ...settings}) => settings);
    const local = JSON.stringify([layers, layers.map(sources), [...parents.values()], effects]);
    const comps = new Map();
    dependencies(layers, comps);
    return [common, local, ...comps.values()];
  }
  return {cuts:[...cuts].sort((a,b) => a-b), cache:new Map(), inputs};
}

export function frameInputs(project, frame) {
  if (!plans.has(project)) plans.set(project, compile(project));
  const {cuts, cache, inputs} = plans.get(project);
  const time = frame / project.spec.meta.fps + CUT_EPSILON;
  let lo = 0, hi = cuts.length;
  while (lo < hi) {
    const mid = (lo + hi) >>> 1;
    if (cuts[mid] <= time) lo = mid + 1;
    else hi = mid;
  }
  if (!cache.has(lo)) cache.set(lo, inputs(time));
  return cache.get(lo);
}

export function sameInputs(a,b) {
  return a === b || (a.length === b.length && a.every((value,i) => value === b[i]));
}
