const defaults = { x: 0, y: 0, rotation: 0, skew: 0, opacity: 100, scale: [100, 100] };
const curveAliases = { ease: [.25, .1, .25, 1], "ease-in": [.42, 0, 1, 1], "ease-out": [0, 0, .58, 1], "ease-in-out": [.42, 0, .58, 1] };

function ease(name, t) {
  if (name === "hold") return 0;
  if (name?.startsWith("elastic")) {
    const values = name === "elastic" ? [1, .3] : name.slice(8, -1).split(",").map(Number);
    const amplitude = Math.max(1, values[0]), period = values[1];
    const phase = period * Math.asin(1 / amplitude) / (2 * Math.PI);
    return amplitude * 2 ** (-10 * t) * Math.sin((t - phase) * 2 * Math.PI / period) + 1;
  }
  if (name?.startsWith("bounce")) {
    for (const [end, shift, offset] of [[1, 0, 0], [2, 1.5, .75], [2.5, 2.25, .9375], [2.75, 2.625, .984375]]) {
      if (t < end / 2.75) return 7.5625 * (t - shift / 2.75) ** 2 + offset;
    }
  }
  if (name?.startsWith("loop(")) return (t * (Number(name.slice(5, -1)) || 1)) % 1;
  const points = curveAliases[name] || (name?.startsWith("cubic(") ? name.slice(6, -1).split(",").map(Number) : null);
  if (!points) return t;
  const coordinate = (u, a, b) => 3 * (1 - u) ** 2 * u * a + 3 * (1 - u) * u * u * b + u ** 3;
  let l = 0, h = 1;
  for (let i = 0; i < 20; ++i) {
    const m = (l + h) / 2;
    if (coordinate(m, points[0], points[2]) < t) l = m;
    else h = m;
  }
  return coordinate((l + h) / 2, points[1], points[3]);
}

export function trackValue(value, t, fallback) {
  if (!value?.k) return value ?? fallback;
  const first = value.k[0], last = value.k.at(-1);
  if (t < first.t) return first.v;
  if (t > last.t && value.loop && last.t > first.t) {
    const span = last.t - first.t, cycle = (t - first.t) / span;
    const part = cycle % 1;
    t = first.t + span * (value.loop === "pingpong" && Math.floor(cycle) % 2 ? 1 - part : part);
  }
  if (t >= last.t) return last.v;
  const j = value.k.findIndex(key => key.t > t);
  const a = value.k[j - 1], b = value.k[j];
  const f = t === a.t ? 0 : ease(a.ease, (t - a.t) / (b.t - a.t));
  return Array.isArray(a.v) ? a.v.map((v, i) => v + f * (b.v[i] - v)) : a.v + f * (b.v - a.v);
}

export function transformAt(layer, t) {
  return Object.fromEntries(Object.entries(defaults).map(([key, value]) => [key, trackValue(layer?.transform?.[key], t, value)]));
}

export function transformPatch(layer, index, t, fps, changed) {
  const transform = { ...layer.transform };
  for (const [property, value] of Object.entries(changed)) {
    const original = transform[property];
    const round = x => Math.round(x * 1000) / 1000;
    const v = Array.isArray(value) ? value.map(round) : round(value);
    if (!original?.k) { transform[property] = v; continue; }
    const keys = original.k.map(key => ({ ...key }));
    const i = keys.findIndex(key => Math.abs(key.t - t) < .5 / fps);
    if (i >= 0) keys[i].v = v;
    else {
      keys.push({ t: Math.round(t * fps) / fps, v });
      keys.sort((a, b) => a.t - b.t);
    }
    transform[property] = { ...original, k: keys };
  }
  return [{ op: "add", path: `/compositions/main/layers/${index}/transform`, value: transform }];
}

export function inspector(dom, layer, index, t, duration, warnings, callbacks, audio) {
  dom.content.replaceChildren();
  dom.type.textContent = audio?.group || layer?.type || "";
  dom.warnings.hidden = true;
  if (audio) {
    const title = document.createElement("h2");
    title.className = "layer-name";
    title.textContent = audio.comment || audio.id;
    dom.content.append(title);
    return;
  }
  if (!layer) {
    const empty = document.createElement("p");
    empty.className = "empty";
    empty.textContent = "选择图层或音轨查看属性。";
    dom.content.append(empty);
    return;
  }
  const title = document.createElement("h2");
  title.className = "layer-name";
  title.textContent = layer.name || layer.id;
  const grid = document.createElement("div");
  grid.className = "properties";
  dom.content.append(title, grid);
  const add = (label, value, change, options = {}) => {
    const field = document.createElement("label");
    field.className = options.wide ? "field wide" : "field";
    field.append(document.createTextNode(label));
    const input = document.createElement(options.text ? "textarea" : "input");
    if (!options.text) { input.type = "number"; input.step = options.step || ".1"; }
    input.value = options.text ? value : Number(value.toFixed(3));
    input.addEventListener("change", () => {
      if (options.text) change(input.value);
      else if (Number.isFinite(input.valueAsNumber)) change(input.valueAsNumber);
    });
    field.append(input);
    grid.append(field);
  };
  if (layer.type === "text") add("文字", layer.text || "", text => callbacks.field("text", text), { text: true, wide: true });
  const xform = transformAt(layer, t);
  add("X", xform.x, x => callbacks.transform({ x }));
  add("Y", xform.y, y => callbacks.transform({ y }));
  add("宽度缩放 %", xform.scale[0], x => callbacks.transform({ scale: [x, xform.scale[1]] }));
  add("高度缩放 %", xform.scale[1], y => callbacks.transform({ scale: [xform.scale[0], y] }));
  add("旋转 °", xform.rotation, rotation => callbacks.transform({ rotation }));
  add("不透明度 %", xform.opacity, opacity => callbacks.transform({ opacity }));
  add("入点 秒", layer.in ?? 0, value => callbacks.field("in", value), { step: ".01" });
  add("出点 秒", layer.out ?? duration, value => callbacks.field("out", value), { step: ".01" });
  const warning = warnings.find(item => item.layerId === layer.id && item.composition === "main");
  if (warning) {
    dom.warnings.replaceChildren(document.createTextNode(warning.missing ? `缺字 ${warning.missing}`
      : warning.switchedToFull ? `子集缺字 ${warning.subsetMissing}，已切换完整字体`
        : `使用回退字体 ${warning.fallback || warning.subsetMissing}`));
    if (warning.hasFullFont && !layer.preferFullFont) {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = "使用完整字体";
      button.addEventListener("click", () => callbacks.field("preferFullFont", true));
      dom.warnings.append(button);
    }
    dom.warnings.hidden = false;
  }
}
