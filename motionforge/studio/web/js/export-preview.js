// The history player uses the delivered file, including its original audio.
// Only browsers without a compatible decoder need individual PNG frames.
import { api, projectId } from "./ws.js";

const dialog = document.getElementById("movie-preview");
const video = dialog.querySelector("video"), still = dialog.querySelector("img");
const slider = dialog.querySelector("input"), status = dialog.querySelector("p");
const prev = dialog.querySelector("#movie-prev"), next = dialog.querySelector("#movie-next");
const position = dialog.querySelector("#movie-position");
const facts = dialog.querySelector(".video-facts");
dialog.querySelector("#movie-close").onclick = () => dialog.close();

export async function previewMovie(item, selection, addSeekCopy) {
  if (dialog.open) return;
  const query = new URLSearchParams({relPath: item.relPath, fileVersion: item.fileVersion});
  if (projectId !== null) query.set("project", projectId);
  const url = "/api/exports/media?" + query;
  const controller = new AbortController();
  const {signal} = controller;
  let fps, count, index = 0, frameMode = false, busy = false, pending = null, objectURL;
  function tell(text = "") {
    status.hidden = !text;
    status.textContent = text;
  }
  function update(target) {
    index = Math.min(Math.max(target, 0), count - 1);
    slider.value = index;
    position.textContent = (frameMode ? "逐帧 · " : "") + (index + 1) + " / " + count + " 帧";
    prev.disabled = index === 0;
    next.disabled = index === count - 1;
  }
  async function draw() {
    // Coalesce rapid slider input. At most one decoder and one outstanding
    // target per dialog, and no intermediate frame is allowed to flash.
    if (busy) return;
    busy = true;
    try {
      while (pending !== null && !signal.aborted) {
        const target = pending;
        pending = null;
        const response = await fetch(url + "&frame=" + target, {signal});
        if (!response.ok) throw Error("导出视频不可用，请刷新列表核对。");
        const blob = await response.blob();
        if (signal.aborted || pending !== null) continue;
        if (objectURL) URL.revokeObjectURL(objectURL);
        still.src = objectURL = URL.createObjectURL(blob);
        await still.decode();
        if (signal.aborted || pending !== null) continue;
        still.hidden = false;
        tell();
      }
    } catch (error) {
      if (!signal.aborted) tell(error.message);
    } finally {
      busy = false;
    }
  }
  function seek(target) {
    if (!count || !fps) return;
    video.pause();
    update(target);
    if (frameMode) {
      pending = index;
      draw();
    } else {
      video.currentTime = index ? (index + .25) / fps : 0;
    }
  }
  function release() {
    video.pause();
    video.removeAttribute("src");
    video.load();
    video.hidden = true;
  }
  function frames() {
    if (frameMode) return;
    frameMode = true;
    release();
    if (!count || !fps) return tell("此视频无法在浏览器内解码，请使用系统播放器。");
    slider.max = count - 1;
    slider.hidden = false;
    seek(index);
  }
  function sync() {
    if (frameMode || !fps || !count) return;
    update(Math.floor(video.currentTime * fps + 1e-5));
  }

  dialog.querySelector("#movie-name").textContent = item.name;
  position.textContent = "";
  facts.hidden = true;
  facts.replaceChildren();
  slider.hidden = still.hidden = video.hidden = true;
  prev.disabled = next.disabled = true;
  tell("正在读取成片…");
  dialog.addEventListener("close", () => {
    controller.abort();
    release();
    facts.replaceChildren();
    still.removeAttribute("src");
    if (objectURL) URL.revokeObjectURL(objectURL);
  }, {once: true});
  dialog.showModal();
  try {
    const quality = item.quality;
    const needIndex = !quality || (item.format === "mp4" && (!quality.fastStart || quality.maxKeyframeGapSeconds > .51));
    const info = needIndex ? await api("exports/inspect", selection) : quality;
    if (signal.aborted) return;
    if (info.seekCopy && !item.external) {
      facts.textContent = info.seekCopy === "index" ? "视频索引位于片尾。"
        : "关键帧最长间隔 " + (+info.maxKeyframeGapSeconds.toFixed(3)) + " 秒，拖动可能较慢。";
      addSeekCopy(item, facts, info.seekCopy);
      facts.hidden = false;
    }
    if (info.silentCopy && !item.external) {
      addSeekCopy(item, facts, "mute");
      facts.hidden = false;
    }
    fps = info.seekCopy === "align" ? 24 : info.fps;
    count = info.frames;
    prev.addEventListener("click", () => seek(index - 1), {signal});
    next.addEventListener("click", () => seek(index + 1), {signal});
    slider.addEventListener("input", () => seek(slider.valueAsNumber), {signal});
    dialog.addEventListener("keydown", event => {
      if (event.altKey || event.ctrlKey || event.metaKey || !count) return;
      if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
      event.preventDefault();
      seek(event.key === "Home" ? 0 : event.key === "End" ? count - 1 :
        index + (event.key === "ArrowRight" ? 1 : -1));
    }, {signal, capture: true});
    if (item.format === "mov") return frames();
    video.addEventListener("error", frames, {signal});
    video.addEventListener("loadeddata", () => {
      if (frameMode) return;
      if (!count && fps && Number.isFinite(video.duration)) count = Math.round(video.duration * fps);
      sync();
      tell();
    }, {signal});
    for (const event of ["timeupdate", "seeked", "pause"]) video.addEventListener(event, sync, {signal});
    video.hidden = false;
    video.src = url;
  } catch (error) {
    if (!signal.aborted) tell(error.message);
  }
}
