import { CUT_EPSILON, frameCount } from "./media-time.js";
import { liveFeed } from "./cut-live.js";
import { playbackSurface } from "./cut-playback.js";

// Motion only auditions the project's effects. No timeline or export mutations.
export function motionNeural(toggle, bar) {
  const label = toggle.parentElement, still = document.getElementById("fx-frame");
  const cache = new Map(), cached = index => cache.get(index);
  const surface = playbackSurface(document.getElementById("fx-live"), cached);
  const live = liveFeed(cached, remember, paint);
  const exact = liveFeed(cached, remember, paint, true);
  let project, quality, timer, index, running, paused = true;
  let effects = [], shots = [];

  function paint() {
    const total = project.spec.meta.duration * project.spec.meta.fps;
    const frames = [...cache.keys()].sort((a,b) => a-b), spans = [];
    for (let i=0; i<frames.length;) {
      const first = frames[i++];
      while (i<frames.length && frames[i] === frames[i-1]+1) i++;
      const span = document.createElement("span");
      span.style.left = first/total*100+"%";
      span.style.width = (frames[i-1]+1-first)/total*100+"%";
      spans.push(span);
    }
    bar.replaceChildren(...spans);
    bar.dataset.frames = frames.length;
    bar.hidden = !toggle.checked;
  }

  function state(value) {
    label.dataset.state = value;
    label.title = toggle.disabled ? "项目中没有已启用的 AI 增强效果" :
      value === "error" ? "增强预览不可用，正在显示主画面" :
      value === "loading" ? "正在缓存 AI 增强画面" : "仅切换预览，紫色表示已缓存的增强帧";
  }

  function show(url) {
    still.src = url;
    still.dataset.frame = index;
    still.hidden = false;
    state("ready");
  }

  function remember(frame, url) {
    cache.set(frame, {index:frame, url});
    if (cache.size > 300) {
      const first = cache.keys().next().value;
      URL.revokeObjectURL(cached(first).url);
      cache.delete(first);
    }
    if (!paused && !running && frame === index) show(url);
  }

  function hide() {
    paused = true;
    clearTimeout(timer);
    live.stop();
    exact.stop();
    surface.clear();
    still.hidden = true;
    still.removeAttribute("src");
    bar.hidden = !toggle.checked;
    state("");
  }

  function update(p, t, size, playing, scrubbing) {
    if (project !== p || quality !== size) {
      hide();
      for (const entry of cache.values()) URL.revokeObjectURL(entry.url);
      cache.clear();
      surface.prime(0);
      project = p;
      quality = size;
      effects = (p.spec.adjustments || []).filter(f => f.kind === "neural" && f.enabled !== false && f.amount !== 0);
      const layers = p.spec.compositions.main.layers;
      const videoLane = layers.some(l => ["video","precomp"].includes(l.type)) ||
        Object.values(p.spec.assets || {}).some(a => a.sourceKey);
      shots = layers.filter(l => l.type === (videoLane ? "video" : "image") && l.enabled !== false);
      toggle.disabled = !effects.length || !shots.length;
      if (toggle.disabled) toggle.checked = false;
      paint();
      state("");
    }
    if (!toggle.checked || scrubbing) return hide();
    const {fps,duration} = p.spec.meta;
    const frame = Math.round(t*fps), pos = frame/fps;
    const fx = effects.find(f => pos + CUT_EPSILON >= f.start && pos + CUT_EPSILON < f.end);
    const shot = shots.find(l => pos + CUT_EPSILON >= (l.in ?? 0) && pos + CUT_EPSILON < (l.out ?? duration));
    if (!fx || !shot) return hide();
    if (!paused && frame === index && playing === running) return;
    if (!playing || !running || Math.abs(frame-index)>2) hide();
    paused = false;
    index = frame;
    running = playing;
    const fast = fx.settings?.passes === 1 && !shot.finishMix;
    if (playing) {
      if (fast) void live.fill(p,frame,size,true);
      const end = frameCount(Math.min(fx.end,shot.out ?? duration), fps);
      state(surface.draw(frame,shot.id,end,fps) ? "ready" : fast ? "loading" : "");
      return;
    }
    if (cached(frame)) show(cached(frame).url);
    else state("loading");
    timer = setTimeout(() => {
      const single = () => {
        if (!cached(frame)) void exact.fill(p,frame,size,false,() => state("error"));
      };
      if (fast) void live.fill(p,frame,size,false,single);
      else single();
    }, 160);
  }
  addEventListener("pagehide",hide);
  return {update,hide};
}
