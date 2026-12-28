const defaults = { x: 0, y: 0, rotation: 0, skew: 0, opacity: 100, anchor: [0, 0], scale: [100, 100] };
import { valueAt as trackValue } from "./timeline_eval.js";
export { trackValue };

export function transformAt(layer, t) {
  return Object.fromEntries(Object.entries(defaults).map(([key, value]) => [key, trackValue(layer?.transform?.[key], t, value)]));
}

export function editedValue(original, t, fps, value) {
  if (!original?.k) return value;
  const keys = original.k.map(key => ({ ...key }));
  const frameTime = Math.round(t * fps) / fps;
  const i = keys.findIndex(key => Math.abs(key.t - frameTime) < .5 / fps);
  if (i >= 0) keys[i].v = value;
  else {
    keys.push({ t: frameTime, v: value });
    keys.sort((a, b) => a.t - b.t);
  }
  return { ...original, k: keys };
}

export function transformPatch(layer, index, t, fps, changed, whole = false) {
  const transform = { ...layer.transform };
  const current = transformAt(layer, t);
  for (const [property, value] of Object.entries(changed)) {
    if (value === current[property]) continue;
    const round = x => Math.round(x * 1000) / 1000;
    const v = Array.isArray(value) ? value.map(round) : round(value);
    const track = transform[property];
    if (whole && track?.k && ["x", "y", "rotation", "scale"].includes(property)) {
      const before = current[property];
      const adjust = original => property !== "scale" ? original + (value - before)
        : original.map((n, i) => value[i] === before[i] ? n :
          Math.abs(before[i]) > 1e-7 ? n * (value[i] / before[i]) : n + value[i] - before[i]);
      transform[property] = { ...track, k: track.k.map(key => ({ ...key, v: adjust(key.v) })) };
    } else transform[property] = editedValue(track, t, fps, v);
  }
  return [{ op: "add", path: `/compositions/main/layers/${index}/transform`, value: transform }];
}

export function inspector(dom, layer, t, warnings, callbacks, audio) {
  dom.content.replaceChildren();
  dom.type.textContent = audio?.group || ({ text: "文字", image: "图片", video: "视频", precomp: "合成",
    null: "控制层", solid: "纯色", shape: "形状" })[layer?.type] || "";
  dom.warnings.hidden = true;
  if (audio) {
    const title = document.createElement("h2");
    title.className = "layer-name";
    title.textContent = audio.comment || audio.id;
    dom.content.append(title);
    const controls = document.createElement("div");
    controls.className = "properties";
    for (const [key, name] of [["gainDb","音量 dB"],["start","开始 秒"],["fadeIn","淡入 秒"],["fadeOut","淡出 秒"]]) {
      const field = document.createElement("label"), input = document.createElement("input");
      field.className = "field";
      input.type = "number";
      input.step = key === "gainDb" ? "1" : "0.1";
      if (key !== "gainDb") input.min = "0";
      if (key.startsWith("fade")) input.max = String(audio.dur);
      input.value = audio[key] ?? 0;
      input.onchange = () => {
        if (Number.isFinite(input.valueAsNumber) && !input.validity.rangeUnderflow && !input.validity.rangeOverflow) callbacks.audio(key, input.valueAsNumber);
        else input.value = audio[key] ?? 0;
      };
      field.append(name, input);
      controls.append(field);
    }
    dom.content.append(controls);
    return;
  }
  if (!layer) {
    const empty = document.createElement("p");
    empty.className = "studio-tips";
    empty.textContent = "点选画面中的元素，或从时间轴选择。";
    for (const line of ["双击文字可直接改字", "方向键微调位置，Shift 加速", "拖动时按 Alt 暂停吸附", "选中后按 Shift 点击参考元素"]) {
      const tip = document.createElement("span");
      tip.textContent = line;
      empty.append(tip);
    }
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
  add("位置 X", xform.x, x => callbacks.transform({ x }));
  add("位置 Y", xform.y, y => callbacks.transform({ y }));
  add("等比缩放 %", xform.scale[0], x => callbacks.transform({ scale: [x,
    xform.scale[0] ? x * xform.scale[1] / xform.scale[0] : x] }));
  add("旋转 °", xform.rotation, rotation => callbacks.transform({ rotation }));
  add(layer.transform?.opacity?.k ? "不透明度 % · 当前帧" : "不透明度 %",
    xform.opacity, opacity => callbacks.transform({ opacity: Math.max(0, Math.min(100, opacity)) }));
  if (layer.type === "text" && (!layer.positionedText?.length || layer.preferFullFont)) {
    add("字号", trackValue(layer.fontSize, t, 48), value => callbacks.numeric("fontSize", layer.fontSize, value));
  }
  if (!layer.fill?.k && ((layer.type === "text" && !layer.sourceInk && !layer.positionedText?.length) ||
      (["shape","solid"].includes(layer.type) && layer.fill))) {
    const fill = layer.fill || "#ffffff";
    const field = document.createElement("label"), input = document.createElement("input");
    field.className = "field";
    input.type = "color";
    input.value = fill.slice(0, 7);
    input.onchange = () => callbacks.numeric("fill", layer.fill, input.value + fill.slice(7));
    field.append("颜色", input);
    grid.append(field);
  }
  if (layer.type !== "null") {
    const field = document.createElement("label"), input = document.createElement("input");
    field.className = "alpha-layer wide";
    input.type = "checkbox";
    input.checked = !!layer.excludeFromAlpha;
    input.onchange = () => callbacks.field("excludeFromAlpha", input.checked);
    field.title = "只影响透明 MOV 和 WebM，普通预览和 MP4 保留此层";
    field.append(input, "透明导出时隐藏此层");
    grid.append(field);
  }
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
