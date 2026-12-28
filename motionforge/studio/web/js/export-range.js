import { frameCount } from "./media-time.js";

// The form always uses zero-based, inclusive project frames. Changing the
// delivery frame rate only changes the output samples, never these edit points.
export function bindMovieRange(updateEstimate) {
  const byId = id => document.getElementById(id);
  const select = byId("movie-range"), mute = byId("movie-mute");
  const first = byId("movie-first"), last = byId("movie-last");
  const fps = byId("export-fps"), info = byId("range-info");
  const title = byId("output-name");
  let project, total, automatic;
  const number = n => Number(n.toFixed(4));

  function prepare(data, preserve = false) {
    const capable = data.movieOptions?.includes("firstFrame") && data.movieOptions.includes("lastFrame");
    const previous = preserve && capable ? select.value : "full";
    select.disabled = !capable;
    select.closest(".movie-scope").hidden = !capable;
    const sameRate = project?.spec.meta.fps === data.spec.meta.fps;
    project = data;
    automatic = project.outputName;
    const { meta, compositions } = project.spec;
    total = frameCount(meta.duration, meta.fps);
    first.max = last.max = total - 1;
    const audio = capable && project.spec.audioTracks && data.movieOptions.includes("mute");
    mute.checked = !!(preserve && audio && mute.checked);
    byId("mute-label").hidden = !audio;
    select.replaceChildren(new Option("全片", "full"), new Option("按帧指定", "custom"));
    const query = new URLSearchParams(location.search);
    const cursor = Math.floor((Number(query.get("t")) + 1e-9) * meta.fps);
    const choices = [];
    for (const layer of compositions.main.layers) {
      if (layer.enabled === false) continue;
      const a = frameCount(layer.start || 0, meta.fps);
      const b = frameCount(layer.end ?? meta.duration, meta.fps) - 1;
      if (b < a || (a === 0 && b === total - 1)) continue;
      const selected = query.get("rangeLayer") === layer.id;
      if (!selected && !["video", "image", "precomp"].includes(layer.type)) continue;
      const here = query.has("t") && a <= cursor && cursor <= b;
      const label = (selected ? "已选 · " : here ? "当前 · " : "") + (layer.name || layer.id);
      const option = new Option(label + "　" + a + "–" + b, "layer:" + layer.id);
      Object.assign(option.dataset, {first:a, last:b});
      choices.push({option, priority:selected ? 0 : here ? 1 : 2, start:a});
    }
    if (choices.length) {
      const group = document.createElement("optgroup");
      group.label = "按图层取时段 · 保留同段全部画面";
      group.append(...choices.sort((a,b)=>a.priority-b.priority || a.start-b.start).map(c=>c.option));
      select.append(group);
    }
    select.value = previous;
    if (!select.value || (previous === "custom" && !sameRate)) {
      // Removed shots and changed source clocks require a fresh selection.
      // Never promote a short delivery to an entire movie on a stale tab.
      select.value = "custom";
      first.value = last.value = "";
    } else if (previous === "full") {
      first.value = 0;
      last.value = total - 1;
    }
    showFields();
  }

  function showFields() {
    const full = select.value === "full";
    byId("range-frames").hidden = first.disabled = last.disabled = full;
    const row = select.selectedOptions[0]?.dataset;
    if (row?.first != null) {
      first.value = row.first;
      last.value = row.last;
    }
    select.title = full ? "导出完整时间线" :
      select.selectedOptions[0].text + " · 保留此时段内的全部可见图层";
  }

  function refresh(layerSuffix = "") {
    if (!project) return 0;
    const meta = project.spec.meta;
    const full = select.value === "full";
    const a = full ? 0 : first.valueAsNumber, b = full ? total - 1 : last.valueAsNumber;
    const rate = ({23.976:24000/1001, 29.97:30000/1001, 59.94:60000/1001})[fps.value] || Number(fps.value) || meta.fps;
    const count = frameCount(Math.min(meta.duration, (b+1)/meta.fps), rate) - frameCount(a/meta.fps, rate);
    const issue = !Number.isInteger(a) || !Number.isInteger(b) || a<0 || b<a || b>=total
      ? "请填写 0–"+(total-1)+" 的整数帧，末帧不能早于首帧。"
      : count<1 ? "这个区间在所选帧率下没有画面。" : "";
    last.setCustomValidity(issue);
    info.dataset.error = String(!!issue);
    info.textContent = issue || "从 0 起算，含首末帧 · 输出 "+count+" 帧 · "+number(count/rate)+" 秒";
    if (!issue && title.value === automatic) {
      const suffix = (full ? "" : "-F"+a+"-"+b) + layerSuffix + (mute.checked ? "-无声" : "");
      automatic = project.outputName.slice(0, 160 - suffix.length) + suffix;
      title.value = automatic;
    }
    return issue ? 0 : count/rate;
  }

  select.addEventListener("change", () => {showFields();updateEstimate();});
  for (const input of [first,last]) input.addEventListener("input", () => {
    select.value = "custom";
    updateEstimate();
  });
  mute.addEventListener("change", updateEstimate);
  fps.addEventListener("change", updateEstimate);
  return {
    prepare, refresh,
    titleForPackage:()=>title.value === automatic ? project.outputName : title.value,
    resetTitle:()=>{if (title.value === automatic) title.value = project.outputName;},
    options:()=>({
      ...(select.value === "full" ? {} : {firstFrame:first.valueAsNumber, lastFrame:last.valueAsNumber}),
      ...(mute.checked ? {mute:true} : {})
    })
  };
}
