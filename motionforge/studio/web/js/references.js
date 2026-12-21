const $ = id => document.getElementById(id);
const params = new URLSearchParams(location.search);
const project = params.get("project");
if (project !== null) $("studio-back").href = `/?${new URLSearchParams({ project })}`;

const movie = $("case-movie"), frame = $("case-demo"), seek = $("demo-seek"), play = $("demo-play");
let pending, current, mode, time = 0, playing = false, demoReady = false, animation, readyTimer;

function previewStatus(message = "", error = false) {
  const display = $("preview-status");
  display.textContent = message;
  display.dataset.error = String(error);
  display.hidden = !message;
}

function sendTime() {
  seek.value = String(time);
  $("demo-time").textContent = `${time.toFixed(2)} / ${current.preview.demo.duration.toFixed(2)} 秒`;
  frame.contentWindow?.postMessage({ type: "motion-demo:seek", time }, "*");
}

function pauseDemo() {
  playing = false;
  cancelAnimationFrame(animation);
  play.textContent = "播放";
}

function selectMode(next) {
  mode = next;
  const demo = mode === "demo";
  $("movie-mode").setAttribute("aria-pressed", String(!demo));
  $("demo-mode").setAttribute("aria-pressed", String(demo));
  movie.hidden = demo;
  $("demo-panel").hidden = !demo;
  previewStatus();
  if (demo) {
    movie.pause();
    if (!frame.hasAttribute("src")) {
      frame.src = current.preview.demo.url;
      previewStatus("正在加载动作示意…");
      readyTimer = setTimeout(() => {
        if (mode === "demo" && !demoReady) previewStatus("动作示意未能启动。", true);
      }, 8000);
    } else if (demoReady) previewStatus("动作示意仅供分析构图与节奏。");
  } else {
    pauseDemo();
    if (!movie.hasAttribute("src")) {
      movie.src = current.preview.playback || current.preview.original;
      previewStatus(current.preview.playback ? "正在准备兼容预览…" : "正在加载参考原片…");
    } else if (movie.error) {
      previewStatus("原片暂时无法加载。", true);
    }
  }
}

frame.addEventListener("load", () => frame.contentWindow?.postMessage({ type: "motion-demo:init" }, "*"));
window.addEventListener("message", ({ source, data }) => {
  if (source !== frame.contentWindow || !current?.preview.demo || !frame.hasAttribute("src") ||
      data?.type !== "motion-demo:ready" || demoReady) return;
  clearTimeout(readyTimer);
  demoReady = true;
  play.disabled = seek.disabled = false;
  seek.max = String(current.preview.demo.duration);
  if (mode === "demo") previewStatus("动作示意仅供分析构图与节奏。");
  sendTime();
});

for (const name of ["loadeddata", "playing"]) {
  movie.addEventListener(name, () => { if (mode === "movie") previewStatus(); });
}
movie.addEventListener("waiting", () => { if (mode === "movie") previewStatus("正在缓冲原片…"); });
movie.addEventListener("error", () => {
  if (mode !== "movie" || !movie.hasAttribute("src")) return;
  if (current.preview.playback && movie.getAttribute("src") === current.preview.playback) {
    movie.src = current.preview.original;
    previewStatus("正在尝试直接加载原片…");
  } else previewStatus("原片暂时无法加载。", true);
});
$("movie-mode").addEventListener("click", () => selectMode("movie"));
$("demo-mode").addEventListener("click", () => selectMode("demo"));
seek.addEventListener("input", () => {
  pauseDemo();
  time = Number(seek.value);
  sendTime();
});
play.addEventListener("click", () => {
  if (!demoReady) return;
  if (playing) { pauseDemo(); return; }
  const duration = current.preview.demo.duration;
  if (duration - time <= Number(seek.step)) time = 0;
  playing = true;
  play.textContent = "暂停";
  const started = performance.now() - time * 1000;
  let previous = -Infinity;
  const tick = now => {
    if (!playing) return;
    if (now - previous >= 32) {
      time = Math.min(duration, Math.max(0, (now - started) / 1000));
      sendTime();
      previous = now;
    }
    if (time < duration) animation = requestAnimationFrame(tick);
    else pauseDemo();
  };
  animation = requestAnimationFrame(tick);
});

function releaseCase() {
  mode = null;
  pauseDemo();
  movie.pause();
  movie.removeAttribute("src");
  movie.load();
  frame.removeAttribute("src");
  clearTimeout(readyTimer);
  demoReady = false;
  time = 0;
  play.disabled = seek.disabled = true;
  seek.value = "0";
  $("demo-time").textContent = "";
  previewStatus();
}

function showCase(item, button) {
  releaseCase();
  current = item;
  for (const row of $("case-results").children) row.setAttribute("aria-pressed", String(row === button));
  $("case-title").textContent = item.title_zh;
  $("case-summary").textContent = item.summary || (item.local ? "本项目提供的参考视频" : "");
  const original = $("case-original");
  original.hidden = !item.preview.original;
  if (item.preview.original) original.href = item.preview.original;
  else original.removeAttribute("href");
  $("movie-mode").hidden = !item.preview.original;
  $("movie-mode").textContent = item.local ? "项目原片" : "参考原片";
  $("demo-mode").hidden = !item.preview.demo;
  $("case-view").hidden = false;
  selectMode(item.preview.original ? "movie" : "demo");
  $("case-timing").replaceChildren(...item.timing_table.map(row => {
    const line = document.createElement("li");
    line.textContent = `${row.time} · ${row.beat}`;
    return line;
  }));
}

async function search(query) {
  if (!query && project === null) return;
  pending?.abort();
  const request = new AbortController();
  pending = request;
  if (query) params.set("q", query);
  else params.delete("q");
  history.replaceState(null, "", `?${params}`);
  $("case-status").textContent = "正在搜索…";
  $("case-view").hidden = true;
  releaseCase();
  $("case-results").replaceChildren();
  try {
    const requestParams = new URLSearchParams({ q: query });
    if (project !== null) requestParams.set("project", project);
    const response = await fetch(`/api/references?${requestParams}`, { signal: request.signal });
    const data = await response.json();
    if (request !== pending) return;
    if (!response.ok) throw new Error("无法读取参考，请检查项目或关键词。");
    const items = [...(data.projectReferences || []), ...data.matches];
    for (const item of items) {
      if (typeof item.preview.demo === "string") {
        item.preview.demo = item.duration > 0 ? {
          url: item.preview.demo.replace(/preview\.html$/, "demos/sequence.html"), duration: item.duration,
        } : null;
      }
    }
    $("case-status").textContent = data.matches.length
      ? `${data.matches.length} 个 OpenMotion 案例`
      : (items.length ? items.length + " 个项目参考视频" : "没有找到匹配案例。");
    const buttons = items.map(item => {
      const button = document.createElement("button");
      button.type = "button";
      button.setAttribute("aria-pressed", "false");
      button.textContent = item.title_zh;
      const kind = document.createElement("span");
      kind.className = "case-kind";
      kind.textContent = item.local ? "项目参考原片" : (item.preview.original ? "参考原片" : "动作示意");
      button.append(kind);
      button.addEventListener("click", () => showCase(item, button));
      return button;
    });
    $("case-results").append(...buttons);
    if (buttons.length) showCase(items[0], buttons[0]);
  } catch (error) {
    if (error.name !== "AbortError") $("case-status").textContent = error.message;
  }
}

$("case-search").addEventListener("submit", event => {
  event.preventDefault();
  void search($("case-query").value.trim());
});
$("case-query").value = params.get("q") || "";
void search($("case-query").value.trim());
