import { videoSeekTime } from "./media-time.js";
import { sourceTime, videoSourceTime } from "./gpu_player.js";

// Small display-only derivatives. Limit decoding to two visible assets at a
// time, never retain full-sized bitmaps or decoded AudioBuffers.
const cache = new Map(), recipes = new WeakMap(), current = new WeakMap(), jobs = new Map();
let running = 0;
const observer = new IntersectionObserver(entries => {
  for (const { target, isIntersecting } of entries) {
    if (isIntersecting && target.isConnected) {
      observer.unobserve(target);
      const recipe = recipes.get(target);
      if (!recipe) continue;
      const next = recipe(target);
      const prev = current.get(target);
      if (prev && prev.key === next.key && prev.width === next.width) continue;
      current.set(target, next);
      jobs.set(target, next);
    }
  }
  pump();
});

// Re-evaluate thumbnail density only once zooming settles. Keep the images
// already on screen until replacements for the new size have decoded.
export function refreshStrip(root) {
  for (const node of root.querySelectorAll(".strip-art")) {
    if (recipes.has(node)) observer.observe(node);
  }
}

export function releaseStrip(root) {
  for (const node of root.querySelectorAll(".strip-art")) {
    observer.unobserve(node);
    recipes.delete(node);
    current.delete(node);
    jobs.delete(node);
  }
}

function pump() {
  while (running < 2 && jobs.size) {
    const [node, job] = jobs.entries().next().value;
    jobs.delete(node);
    if (!node.isConnected) continue;
    if (!cache.has(job.key)) {
      running++;
      const load = job.load().catch(() => {
        if (cache.get(job.key) === load) cache.delete(job.key);
        return null;
      }).finally(() => { running--; pump(); });
      cache.set(job.key, load);
      if (cache.size > 128) cache.delete(cache.keys().next().value);
    }
    cache.get(job.key).then(data => {
      if (current.get(node) !== job) return;
      if (data && node.isConnected) job.draw(node, data);
      else current.delete(node);
    });
  }
}

async function thumbnails(asset, entry, times) {
  const video = asset.type === "video";
  if (video && asset.duration && asset.url.startsWith("/media/") && /[?&]v=/.test(asset.url)) {
    const url = new URL(asset.url.replace("/media/", "/api/timeline-strip/"), location.href);
    const points = times.map(t => sourceTime(entry, t, asset.duration, asset.fps || 30).toFixed(12));
    url.searchParams.set("times", points.join(","));
    const abort = new AbortController();
    const timeout = setTimeout(() => abort.abort(), 5000);
    try {
      const response = await fetch(url, { priority: "low", signal: abort.signal });
      if (response.status === 409) return null;
      if (response.ok) {
        const { frames } = await response.json();
        if (frames?.length === times.length) return frames;
      }
    } catch { /* The browser can still decode media if the thumbnail service is unavailable. */ }
    finally { clearTimeout(timeout); }
  }
  const media = document.createElement(video ? "video" : "img");
  let timer;
  const waitFor = (event, start) => new Promise((resolve, reject) => {
    timer = setTimeout(reject, 5000);
    media.onerror = reject;
    media[event] = resolve;
    start();
  }).finally(() => { clearTimeout(timer); media[event] = null; });
  try {
    media.muted = true;
    await waitFor(video ? "onloadeddata" : "onload", () => { media.src = asset.proxyUrl || asset.url; });
    const canvas = document.createElement("canvas");
    const w = media.videoWidth || media.naturalWidth, h = media.videoHeight || media.naturalHeight;
    canvas.height = 76;
    canvas.width = Math.min(160, Math.max(1, Math.round(76 * w / h)));
    const frames = [];
    for (const time of times) {
      if (video) {
        const point = videoSourceTime(entry, time, asset, asset.duration || media.duration);
        if (Math.abs(media.currentTime - point) > .001) {
          await waitFor("onseeked", () => { media.currentTime = videoSeekTime(point, asset.fps || 30); });
        }
      }
      canvas.getContext("2d").drawImage(media, 0, 0, canvas.width, 76);
      frames.push(canvas.toDataURL("image/webp", .79));
    }
    return frames;
  } finally {
    clearTimeout(timer);
    if (video) { media.removeAttribute("src"); media.load(); }
  }
}

async function waveform(asset) {
  const abort = new AbortController();
  const timeout = setTimeout(() => abort.abort(), 15000);
  try {
    // Project media has a bounded streaming peak extractor shared by all
    // versions. Avoid pulling a whole WAV file across the UI for each strip.
    if (asset.url.startsWith("/media/")) {
      const peaks = await fetch(asset.url.replace("/media/", "/api/waveform/"), {signal: abort.signal});
      if (peaks.ok) return await peaks.json();
    }
    const response = await fetch(asset.url, { signal: abort.signal });
    if (!response.ok) return null;
    if (Number(response.headers.get("content-length")) > 32 * 1024 * 1024) {
      abort.abort();
      return null;
    }
    const audio = await new OfflineAudioContext(1, 1, 12000).decodeAudioData(await response.arrayBuffer());
    const peaks = new Float32Array(Math.min(8192, audio.length));
    for (let c = 0; c < audio.numberOfChannels; c++) {
      const samples = audio.getChannelData(c);
      for (let j = 0; j < samples.length; j++) {
        const i = Math.floor(j * peaks.length / samples.length);
        peaks[i] = Math.max(peaks[i], Math.abs(samples[j]));
      }
    }
    return { peaks, duration: audio.duration };
  } finally { clearTimeout(timeout); }
}

export function stripArt(host, asset, entry, duration, timelineStart = 0) {
  if (!asset?.url) return;
  const sound = asset.type === "audio", start = entry.mediaStart ?? 0;
  const node = document.createElement(sound ? "canvas" : "span");
  node.className = "strip-art";
  node.setAttribute("aria-hidden", "true");
  host.append(node);
  recipes.set(node, el => {
    if (!sound) {
      const aspect = asset.width && asset.height ? asset.width / asset.height : 1;
      const count = asset.type === "video" ? Math.min(12, Math.max(1,
        Math.round(el.clientWidth / Math.max(22, el.clientHeight * aspect)))) : 1;
      const times = Array.from({ length: count }, (_, i) => timelineStart + (i + .5) * duration / count);
      return {
        key: JSON.stringify([asset.url, asset.src, asset.duration, asset.fps, entry.in, start, entry.playbackRate, entry.reverseTrim,
          entry.loop, entry.timeRemap, times]),
        load: () => thumbnails(asset, entry, times),
        draw(target, frames) {
          const images = document.createDocumentFragment();
          for (const src of frames) {
            const img = new Image();
            img.alt = "";
            img.src = src;
            images.append(img);
          }
          target.replaceChildren(images);
        },
      };
    }
    const width = Math.min(4096, Math.max(160, el.clientWidth * 2));
    return {
      width,
      key: JSON.stringify([asset.url, asset.src]),
      load: () => waveform(asset),
      draw(el, data) {
        const { peaks } = data;
        el.width = width;
        el.height = 40;
        const ctx = el.getContext("2d");
        ctx.fillStyle = "#62c3b0";
        const at = x => (start + x / width * duration) * peaks.length / data.duration;
        for (let x = 0; x < width; x++) {
          let level = 0;
          for (let i = Math.floor(at(x)); i < Math.min(peaks.length, at(x + 1)); i++) level = Math.max(level, peaks[i]);
          const h = Math.max(1, Math.min(20, 20 * Math.sqrt(level)));
          ctx.fillRect(x, 20 - h, 1, 2 * h);
        }
      },
    };
  });
  observer.observe(node);
}
