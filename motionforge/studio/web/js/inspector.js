const defaults = { x: 0, y: 0, rotation: 0, skew: 0, opacity: 100, anchor: [0, 0], scale: [100, 100] };
const blendLabels = {
  normal: "正常", dissolve: "溶解", "dancing-dissolve": "动态抖动溶解",
  darken: "变暗", multiply: "正片叠底", "color-burn": "颜色加深", "classic-color-burn": "经典颜色加深",
  "linear-burn": "线性加深", "darker-color": "深色", add: "相加", lighten: "变亮", screen: "滤色",
  "color-dodge": "颜色减淡", "classic-color-dodge": "经典颜色减淡", "linear-dodge": "线性减淡",
  "lighter-color": "浅色", overlay: "叠加", "soft-light": "柔光", "hard-light": "强光",
  "linear-light": "线性光", "vivid-light": "亮光", "pin-light": "点光", "hard-mix": "实色混合",
  difference: "差值", "classic-difference": "经典差值", exclusion: "排除", subtract: "相减", divide: "相除",
  hue: "色相", saturation: "饱和度", color: "颜色", luminosity: "明度", "stencil-alpha": "模板 Alpha",
  "stencil-luma": "模板亮度", "silhouette-alpha": "轮廓 Alpha", "silhouette-luma": "轮廓亮度",
};
import { valueAt as trackValue } from "./timeline_eval.js?v=2";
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

export function transformPatch(layer, index, t, fps, changed) {
  const transform = { ...layer.transform };
  for (const [property, value] of Object.entries(changed)) {
    const round = x => Math.round(x * 1000) / 1000;
    const v = Array.isArray(value) ? value.map(round) : round(value);
    transform[property] = editedValue(transform[property], t, fps, v);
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
  add("锚点 X", xform.anchor[0], x => callbacks.transform({ anchor: [x, xform.anchor[1]] }));
  add("锚点 Y", xform.anchor[1], y => callbacks.transform({ anchor: [xform.anchor[0], y] }));
  const numeric = (label, path, original, fallback) =>
    add(label, trackValue(original, t, fallback), value => callbacks.numeric(path, original, value));
  if (layer.type === "text" && (!layer.positionedText?.length || layer.preferFullFont)) {
    numeric("字号", "fontSize", layer.fontSize, 48);
    numeric("字距", "letterSpacing", layer.letterSpacing, 0);
    numeric("行高倍数", "lineHeight", layer.lineHeight, 1.2);
  }
  if (layer.type === "shape" && layer.stroke) {
    numeric("描边宽度", "stroke/width", layer.stroke.width, 1);
    numeric("虚线偏移", "stroke/dashOffset", layer.stroke.dashOffset, 0);
  }
  add("旋转 °", xform.rotation, rotation => callbacks.transform({ rotation }));
  add("不透明度 %", xform.opacity, opacity => callbacks.transform({ opacity }));
  add("入点 秒", layer.in ?? 0, value => callbacks.field("in", value), { step: ".01" });
  add("出点 秒", layer.out ?? duration, value => callbacks.field("out", value), { step: ".01" });
  if (layer.type !== "null") {
    const field = document.createElement("label");
    field.className = "field wide";
    const select = document.createElement("select");
    for (const [value, label] of Object.entries(blendLabels)) select.add(new Option(label, value));
    select.value = layer.blend ?? "normal";
    select.addEventListener("change", () => callbacks.field("blend", select.value));
    field.append("混合模式", select);
    grid.append(field);
    const row = document.createElement("label");
    row.className = "alpha-exclude wide";
    const skip = document.createElement("input");
    skip.type = "checkbox";
    skip.checked = !!layer.excludeFromAlpha;
    skip.addEventListener("change", () => callbacks.field("excludeFromAlpha", skip.checked));
    row.append(skip, "透明导出时隐藏此层");
    row.title = "仅影响透明 MOV 和 WebM，预览、MP4 和 AE 保留此层";
    grid.append(row);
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
