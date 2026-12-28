// Visibility is local to the export form. Only transparent formats inherit
// excludeFromAlpha, and only editable text can be hidden automatically.
export function bindMovieLayers(changed) {
  const byId = id => document.getElementById(id);
  const details = byId("alpha-options"), list = byId("alpha-layers");
  const reset = byId("alpha-reset"), text = byId("hide-text");
  let rows = [], captions = [], alpha = false;

  function prepare(spec, format, capabilities) {
    rows = [];
    alpha = format !== "mp4";
    const comps = new Set(alpha || capabilities?.includes("hiddenLayers") ? ["main"] : []);
    for (const cid of comps) {
      for (const layer of spec.compositions[cid]?.layers || []) {
        if (layer.enabled === false || layer.type === "null") continue;
        if (layer.type === "precomp") comps.add(layer.compId);
        const initial = alpha && !!layer.excludeFromAlpha;
        rows.push({cid, layer, initial, hidden: initial});
      }
    }
    captions = rows.filter(row => row.layer.type === "text");
    details.hidden = !rows.length;
    text.hidden = !captions.length;
    byId("visibility-hint").textContent = (alpha ? "透明导出沿用工程的隐藏设置。" : "") +
      "勾选要隐藏的图层，不改时间线。" + (captions.length ? "画面中已有的字不会被抹去。" : "");
    list.replaceChildren();
    update();
    fill();
  }

  function update() {
    const count = rows.filter(row => row.hidden).length;
    const allText = captions.length && captions.every(row => row.hidden);
    const onlyText = allText && count === captions.length;
    byId("alpha-summary").textContent = count
      ? (alpha ? "透明导出" : "本次导出") + " · 隐藏 " + count + " 层" + (onlyText ? "文字" : "")
      : (captions.length ? "隐藏文字或指定图层" : "选择要隐藏的底图或图层");
    reset.disabled = rows.every(row => row.hidden === row.initial);
    text.textContent = allText ? "显示全部文字层" : "隐藏全部文字层";
    for (const row of rows) if (row.input) row.input.checked = row.hidden;
  }

  function fill() {
    if (!details.open || list.childElementCount) return;
    const fragment = document.createDocumentFragment();
    for (const row of rows) {
      const {cid, layer} = row;
      const label = document.createElement("label");
      const input = row.input = document.createElement("input"), name = document.createElement("span");
      input.type = "checkbox";
      input.checked = row.hidden;
      input.onchange = () => { row.hidden = input.checked; update(); changed(); };
      name.textContent = (cid === "main" ? "" : cid + " / ") + (layer.name || layer.text || layer.id);
      label.title = name.textContent + " · " + layer.id;
      label.append(input, name);
      fragment.append(label);
    }
    list.append(fragment);
  }

  function restore() {
    for (const row of rows) row.hidden = row.initial;
    update();
    changed();
  }

  function options() {
    if (reset.disabled) return {};
    const overrides = Object.create(null);
    for (const {cid, layer, hidden, initial} of rows) {
      if (hidden === initial) continue;
      if (alpha) (overrides[cid] ??= Object.create(null))[layer.id] = hidden;
      else (overrides[cid] ??= []).push(layer.id);
    }
    return alpha ? {alphaOverrides: overrides} : {hiddenLayers: overrides};
  }

  function suffix() {
    if (reset.disabled) return "";
    if (captions.length && rows.every(r => r.hidden === (r.layer.type === "text"))) return "-无文字层";
    return "-选层";
  }

  details.ontoggle = fill;
  reset.onclick = restore;
  text.onclick = () => {
    const hide = !captions.every(row => row.hidden);
    for (const row of captions) row.hidden = hide;
    update();
    changed();
  };
  return { prepare, restore, options, suffix };
}
