import { computeHitBox, easeValue, evaluateComp, valueAt } from "./timeline_eval.js?v=2";
import { projectId } from "./ws.js";
import { colorSource, cardColor } from "./cut-color.js?v=2";
import { solidCards } from "./solid-cards.js";
import { fetchAudioBytes } from "./ram_player.js?v=6";

const DEFAULT_QUALITIES = {
  eighth: { scale: 0.125, maxEdge: 240 },
  quarter: { scale: 0.25, maxEdge: 480 },
  half: { scale: 0.5, maxEdge: 960 },
  sharp: { scale: 1.0, maxEdge: 1440 },
};

const MAX_VIDEO_ELEMENTS = 24;
const MAX_SPRITE_CACHE = 400;
const MAX_PLATE_CACHE = 12;
const MAX_IMAGE_EDGE = 2048;
const MAX_FRAME_HOLD_MS = 250;
const VIDEO_DRIFT_SECONDS = 0.14;

const canvasBlends = new Set(["normal", "multiply", "screen", "overlay", "darken", "lighten",
  "color-dodge", "color-burn", "hard-light", "soft-light", "difference", "exclusion", "hue",
  "saturation", "color", "luminosity"]);

// Convert matching absolute polygons and colors to numeric tracks once. Reuse
// valueAt for easing, hold frames, looping and local time in nested comps.
const numericTracks = new WeakMap();
function polygonTrack(path) {
  if (numericTracks.has(path)) return numericTracks.get(path);
  let count;
  const k = [];
  for (const key of path.k) {
    const tokens = key.v.trim().split(/[\s,]+/);
    if (tokens.at(-1) !== "Z" || tokens.length < 10 || tokens.length % 3 !== 1) return null;
    const v = [];
    for (let i = 0; i < tokens.length - 1; i += 3) {
      if (tokens[i] !== (i ? "L" : "M")) return null;
      const x = Number(tokens[i + 1]), y = Number(tokens[i + 2]);
      if (!Number.isFinite(x) || !Number.isFinite(y)) return null;
      v.push(x, y);
    }
    count ??= v.length;
    if (count !== v.length) return null;
    k.push({...key, v});
  }
  const track = {...path, k};
  numericTracks.set(path, track);
  return track;
}

function fillAt(fill, t) {
  if (!fill?.k) return hexWithOpacity(fill);
  if (!numericTracks.has(fill)) {
    const k = fill.k.map(key => ({...key, v: (key.v.slice(1) + "ff").slice(0, 8)
      .match(/../g).map(channel => parseInt(channel, 16))}));
    numericTracks.set(fill, {...fill, k});
  }
  const [r,g,b,a] = valueAt(numericTracks.get(fill), t).map(v => Math.min(255, Math.max(0, Math.round(v))));
  return "rgba(" + [r,g,b,a / 255].join(",") + ")";
}

function liveOverlay(layer) {
  return (layer.type === "solid" || layer.type === "image") && layer.effects?.length &&
    layer.effects.every(e => ["ramp", "tint"].includes(e.type) &&
      Object.entries(e).every(([key, v]) => key === "opacity" || !v?.k));
}

export function precisionReason(spec) {
  for (const comp of Object.values(spec.compositions)) {
    for (const layer of comp.layers) {
      if (layer.enabled === false) continue;
      if (!canvasBlends.has(layer.blend ?? "normal")) return "特殊混合模式";
      if (layer.masks?.some(m => m.path?.k && !polygonTrack(m.path))) return "复杂遮罩动画";
      if (liveOverlay(layer) && !layer.shimmer && !layer.trim && !layer.textAnimator) continue;
      if (layer.effects?.length && (["solid", "precomp", "video"].includes(layer.type)
          || layer.trim || layer.textAnimator || layer.shimmer)) return "图层效果";
      if (layer.effects?.some(e => Object.values(e).some(v => Array.isArray(v?.k)))) return "动态效果";
    }
  }
  return "";
}

export function sourceTime(layer, t, duration, fps) {
  const rate = layer.playbackRate ?? 1;
  const end = Math.max(0, duration - 1 / fps);
  const start = layer.mediaStart || (rate < 0 ? end : 0);
  const seconds = layer.timeRemap ? valueAt(layer.timeRemap, t) : start + (t - (layer.in ?? 0) + (layer.reverseTrim ?? 0)) * rate;
  if (duration && layer.loop) return seconds - Math.floor(seconds / duration) * duration;
  if (duration && (layer.type === "video" || layer.timeRemap || layer.mediaStart || rate !== 1))
    return Math.max(0, Math.min(seconds, end));
  return Math.max(0, seconds);
}

function hexWithOpacity(hex, opacity = 1) {
  const clean = (hex || "#FFFFFF").replace("#", "");
  const r = parseInt(clean.slice(0, 2), 16) || 0;
  const g = parseInt(clean.slice(2, 4), 16) || 0;
  const b = parseInt(clean.slice(4, 6), 16) || 0;
  const a = clean.length >= 8 ? (parseInt(clean.slice(6, 8), 16) / 255) : 1;
  return `rgba(${r}, ${g}, ${b}, ${Math.min(1, Math.max(0, a * opacity))})`;
}

function sourcePositions(layer) {
  if (layer.positionedText && !layer.preferFullFont) {
    const original = layer.positionedText.map(row => row.text).join("\n");
    if (layer.text === original) return layer.positionedText;
  }
  return null;
}

function drawMedia(ctx, source, iw, ih, width, height, fit) {
  if (!iw || !ih) return;
  // Keep framing in source coordinates, but sample the actual downscaled bitmap.
  const raster = source instanceof ImageBitmap || source instanceof HTMLCanvasElement;
  const rx = raster ? source.width / iw : 1;
  const ry = raster ? source.height / ih : 1;
  if (width === iw && height === ih && fit === "native" && rx === 1 && ry === 1) {
    ctx.drawImage(source, 0, 0);
    return;
  }
  let sx = 0, sy = 0, sw = iw, sh = ih;
  let dx = 0, dy = 0, dw = width, dh = height;
  if (fit === "cover") {
    const scale = Math.max(width / iw, height / ih);
    sw = width / scale;
    sh = height / scale;
    sx = (iw - sw) / 2;
    sy = (ih - sh) / 2;
  } else if (fit === "contain") {
    const scale = Math.min(width / iw, height / ih);
    dw = iw * scale;
    dh = ih * scale;
    dx = (width - dw) / 2;
    dy = (height - dh) / 2;
  }
  ctx.drawImage(source, sx*rx, sy*ry, sw*rx, sh*ry, dx, dy, dw, dh);
}

function buildCssFilter(effects) {
  if (!effects?.length) return "none";
  const parts = [];
  for (const e of effects) {
    const radius = e.radius ?? e.blur ?? 0;
    const sigma = radius / 2;
    if (e.type === "blur" && sigma > 0) {
      parts.push(`blur(${sigma}px)`);
    } else if ((e.type === "drop_shadow" || e.type === "shadow" || e.type === "glow") && e.opacity > 0) {
      const rad = ((e.angle ?? 135) * Math.PI) / 180;
      const dist = e.type === "glow" ? 0 : (e.distance ?? 0);
      parts.push(`drop-shadow(${Math.cos(rad) * dist}px ${Math.sin(rad) * dist}px ${sigma}px ${hexWithOpacity(e.color, e.opacity)})`);
    } else if (e.type === "hue_saturation") {
      if (e.hue) parts.push(`hue-rotate(${e.hue}deg)`);
      if (e.saturation !== undefined && e.saturation !== 0) parts.push(`saturate(${Math.max(0, 1 + e.saturation)})`);
    }
  }
  return parts.length ? parts.join(" ") : "none";
}

function makeQuery(extra) {
  const params = new URLSearchParams();
  if (projectId !== null) params.set("project", projectId);
  for (const [k, v] of Object.entries(extra)) {
    if (v !== undefined && v !== null) params.set(k, String(v));
  }
  return params.toString();
}

export class GPUPlayer {
  constructor(canvas, { onFrame, onStatus, onEnd, onReady }) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d", { alpha: true });
    this.onFrame = onFrame;
    this.onStatus = onStatus;
    this.onEnd = onEnd;
    this.onReady = onReady;

    this.project = null;
    this.quality = "half";
    this.time = 0;
    this.overrides = new Map();

    this.images = new Map();
    this.videos = new Map();
    this.sprites = new Map();
    this.blockAtlases = new Map();
    this.paths = new Map();
    this.pathMetrics = new Map();
    this.plates = new Map();
    this.scratchStack = [];
    this.compositeStack = [];

    this.svgHelper = null;
    this.redrawHandle = null;
    this.session = null;
    this.audioContext = null;
    this.audioCache = new Map();
    this.audioSources = [];
  }

  _ensureSvg() {
    if (this.svgHelper) return this.svgHelper;
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("aria-hidden", "true");
    Object.assign(svg.style, {
      position: "fixed", left: "-99999px", top: "-99999px",
      width: "1px", height: "1px", opacity: "0", pointerEvents: "none",
    });
    const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
    svg.appendChild(path);
    document.body.appendChild(svg);
    this.svgHelper = path;
    return path;
  }

  _path2d(d) {
    let path = this.paths.get(d);
    if (!path) {
      path = new Path2D(d);
      if (this.paths.size > 1000) this.paths.clear();
      this.paths.set(d, path);
    }
    return path;
  }

  _pathMetric(d) {
    let metric = this.pathMetrics.get(d);
    if (!metric) {
      const el = this._ensureSvg();
      el.setAttribute("d", d);
      const box = el.getBBox();
      let length = 0;
      try { length = el.getTotalLength(); } catch { length = 0; }
      metric = { bounds: [box.x, box.y, box.x + box.width, box.y + box.height], length, samples: null, step: 2 };
      if (this.pathMetrics.size > 1000) this.pathMetrics.clear();
      this.pathMetrics.set(d, metric);
    }
    return metric;
  }

  _ensurePathSamples(d, metric) {
    if (metric.samples || metric.length <= 0) return metric.samples;
    const el = this._ensureSvg();
    el.setAttribute("d", d);
    const step = 2;
    const count = Math.max(2, Math.ceil(metric.length / step));
    const actualStep = metric.length / count;
    const samples = new Float32Array((count + 1) * 2);
    for (let i = 0; i <= count; i++) {
      const pt = el.getPointAtLength(Math.min(metric.length, i * actualStep));
      samples[i * 2] = pt.x;
      samples[i * 2 + 1] = pt.y;
    }
    metric.step = actualStep;
    metric.samples = samples;
    return samples;
  }

  _trimmedPath2d(d, lo, hi, offset) {
    const metric = this._pathMetric(d);
    const total = metric.length;
    const span = hi - lo;
    if (total <= 0 || span <= 1e-6) return new Path2D();
    if (span >= 0.9999) return this._path2d(d);
    const samples = this._ensurePathSamples(d, metric);
    const step = metric.step;
    const maxIdx = samples.length / 2 - 1;
    const off = ((lo + offset) % 1 + 1) % 1;
    const intervals = off + span <= 1
      ? [[off, off + span]]
      : [[0, off + span - 1], [off, 1]];

    const sampleAt = dist => {
      const f = Math.min(maxIdx, Math.max(0, dist / step));
      const i = Math.min(maxIdx - 1, Math.floor(f));
      const frac = f - i;
      const x = samples[i * 2] + (samples[(i + 1) * 2] - samples[i * 2]) * frac;
      const y = samples[i * 2 + 1] + (samples[(i + 1) * 2 + 1] - samples[i * 2 + 1]) * frac;
      return [x, y, i];
    };

    const out = new Path2D();
    for (const [u0, u1] of intervals) {
      const d0 = u0 * total;
      const d1 = u1 * total;
      if (d1 - d0 <= 1e-4) continue;
      const [sx, sy, i0] = sampleAt(d0);
      out.moveTo(sx, sy);
      let prevX = sx, prevY = sy;
      const i1 = Math.floor(d1 / step);
      for (let i = i0 + 1; i <= Math.min(maxIdx, i1); i++) {
        const px = samples[i * 2], py = samples[i * 2 + 1];
        if (Math.hypot(px - prevX, py - prevY) > step * 3) out.moveTo(px, py);
        else out.lineTo(px, py);
        prevX = px;
        prevY = py;
      }
      const [ex, ey] = sampleAt(d1);
      if (Math.hypot(ex - prevX, ey - prevY) > step * 3) out.moveTo(ex, ey);
      else out.lineTo(ex, ey);
    }
    return out;
  }

  _scratch(depth, width, height, stack = this.scratchStack) {
    while (stack.length <= depth) {
      const c = document.createElement("canvas");
      stack.push({ canvas: c, ctx: c.getContext("2d") });
    }
    const entry = stack[depth];
    if (entry.canvas.width !== width || entry.canvas.height !== height) {
      entry.canvas.width = width;
      entry.canvas.height = height;
    } else {
      entry.ctx.setTransform(1, 0, 0, 1, 0, 0);
      entry.ctx.clearRect(0, 0, width, height);
    }
    return entry;
  }

  _scheduleRedraw() {
    if (this.session || this.redrawHandle !== null) return;
    this.redrawHandle = requestAnimationFrame(() => {
      this.redrawHandle = null;
      if (!this.project || this.session) return;
      this.renderFrame(this.time);
    });
  }

  setProject(project, time = this.time) {
    const prevAssets = this.project?.assets;
    this.time = time;
    this.project = project;
    this.lutCards = project?.spec.adjustments?.some(a=>a.kind==="lut") ? solidCards(project.spec) : new Set();
    this.stillLane = !!project && !project.spec.compositions.main.layers.some(l=>["video","precomp"].includes(l.type))
      && !Object.values(project.spec.assets||{}).some(a=>a.sourceKey);
    this.hasFrame = false;
    this.holdSince = null;
    this.overrides.clear();
    this.plates.clear();
    if (prevAssets && project?.assets) {
      for (const [id, entry] of this.videos) {
        const asset = project.assets[entry.assetId];
        const nextUrl = asset?.proxyUrl || asset?.url;
        if (!asset || nextUrl !== entry.url) {
          entry.el.pause();
          entry.el.removeAttribute("src");
          entry.el.load();
          entry.posterBitmap?.close?.();
          this.videos.delete(id);
        }
      }
    }
    if (this.sprites.size > MAX_SPRITE_CACHE) {
      const drop = this.sprites.size - MAX_SPRITE_CACHE;
      let n = 0;
      for (const key of this.sprites.keys()) {
        const val = this.sprites.get(key);
        val.bitmap?.close?.();
        this.sprites.delete(key);
        if (++n >= drop) break;
      }
    }
    if (project) this._warmupWindow(this.time, 2.5);
  }

  setQuality(quality) {
    if (this.quality === quality) return;
    this.quality = quality;
    this.plates.clear();
    if (!this.session && this.project) this.renderFrame(this.time);
  }

  setOverride(layerId, changes) {
    if (!changes) this.overrides.delete(layerId);
    else this.overrides.set(layerId, changes);
    this.plates.clear();
  }

  clearOverrides() {
    this.overrides.clear();
    this.plates.clear();
  }

  _canvasSize(quality) {
    const { width: rw, height: rh } = this.project.spec.meta.renderCanvas;
    const limits = this.project.previewQualities?.[quality] || DEFAULT_QUALITIES[quality] || DEFAULT_QUALITIES.half;
    const scale = Math.min(limits.scale, limits.maxEdge / Math.max(rw, rh));
    return {
      width: Math.max(1, Math.round(rw * scale)),
      height: Math.max(1, Math.round(rh * scale)),
      scale,
    };
  }

  _loadImage(url) {
    let entry = this.images.get(url);
    if (entry) return entry;
    entry = { bitmap: null, width: 0, height: 0, failed: false, promise: null };
    entry.promise = fetch(url)
      .then(res => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return res.blob();
      })
      .then(blob => createImageBitmap(blob))
      .then(async bitmap => {
        entry.width = bitmap.width;
        entry.height = bitmap.height;
        const maxSide = Math.max(bitmap.width, bitmap.height);
        if (maxSide > MAX_IMAGE_EDGE && typeof createImageBitmap === "function") {
          const ratio = MAX_IMAGE_EDGE / maxSide;
          const rw = Math.max(1, Math.round(bitmap.width * ratio));
          const rh = Math.max(1, Math.round(bitmap.height * ratio));
          try {
            const resized = await createImageBitmap(bitmap, {
              resizeWidth: rw,
              resizeHeight: rh,
              resizeQuality: "medium",
            });
            bitmap.close();
            entry.bitmap = resized;
          } catch {
            entry.bitmap = bitmap;
          }
        } else {
          entry.bitmap = bitmap;
        }
        this._scheduleRedraw();
        return entry;
      })
      .catch(() => {
        entry.failed = true;
      });
    this.images.set(url, entry);
    return entry;
  }

  _bakeScale() {
    const { scale } = this._canvasSize(this.quality);
    return Math.min(1.5, Math.max(0.5, Number((scale * 1.25).toFixed(2))));
  }

  _spriteSignature(compId, layer, scale) {
    if (layer.type === "text") {
      return JSON.stringify([
        "sprite", compId, layer.id, scale, layer.text, layer.fontId, layer.fontSize, layer.fontWeight,
        layer.letterSpacing, layer.lineHeight, layer.align, layer.maxWidth, layer.glyphScale, layer.fill,
        layer.positionedText, layer.sourceInk, layer.preferFullFont, layer.effects, layer.collapse,
        this.project.spec.fonts?.[layer.fontId] ?? null,
      ]);
    }
    if (layer.type === "image") {
      const url = this.project.assets[layer.assetId]?.url || "";
      return JSON.stringify([
        "sprite", compId, layer.id, scale, layer.assetId, url, layer.width, layer.height, layer.fit,
        layer.effects, layer.collapse,
      ]);
    }
    return JSON.stringify([
      "sprite", compId, layer.id, scale, layer.path, layer.fillRule, layer.fill, layer.stroke,
      layer.trim, layer.effects, layer.collapse,
    ]);
  }

  _getSprite(compId, layer) {
    const scale = this._bakeScale();
    const sig = this._spriteSignature(compId, layer, scale);
    let entry = this.sprites.get(sig);
    if (entry) return entry;
    entry = { bitmap: null, bounds: null, failed: false };
    this.sprites.set(sig, entry);
    const qs = makeQuery({ comp: compId, layer: layer.id, scale, revision: this.project.revision });
    fetch(`/api/preview/bake?${qs}`)
      .then(async res => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const bounds = [
          parseFloat(res.headers.get("X-Bake-Left") || "0"),
          parseFloat(res.headers.get("X-Bake-Top") || "0"),
          parseFloat(res.headers.get("X-Bake-Right") || "1"),
          parseFloat(res.headers.get("X-Bake-Bottom") || "1"),
        ];
        const bitmap = await createImageBitmap(await res.blob());
        entry.bounds = bounds;
        entry.bitmap = bitmap;
        this._scheduleRedraw();
      })
      .catch(() => {
        entry.failed = true;
      });
    return entry;
  }

  _blocksSignature(compId, layer, scale) {
    return JSON.stringify([
      "blocks", compId, layer.id, scale, layer.text, layer.fontId, layer.fontSize, layer.fontWeight,
      layer.letterSpacing, layer.lineHeight, layer.align, layer.maxWidth, layer.glyphScale, layer.fill,
      layer.positionedText, layer.preferFullFont, layer.textAnimator?.by, layer.effects, layer.collapse,
      this.project.spec.fonts?.[layer.fontId] ?? null,
    ]);
  }

  _getBlockAtlas(compId, layer) {
    const scale = this._bakeScale();
    const sig = this._blocksSignature(compId, layer, scale);
    let entry = this.blockAtlases.get(sig);
    if (entry) return entry;
    entry = { bitmap: null, meta: null, failed: false };
    this.blockAtlases.set(sig, entry);
    const qs = makeQuery({ comp: compId, layer: layer.id, scale, revision: this.project.revision });
    fetch(`/api/preview/bake-blocks?${qs}`)
      .then(async res => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data = await res.json();
        const blob = await fetch(data.atlasDataUrl).then(r => r.blob());
        const bitmap = await createImageBitmap(blob);
        entry.meta = data;
        entry.bitmap = bitmap;
        this._scheduleRedraw();
      })
      .catch(() => {
        entry.failed = true;
      });
    return entry;
  }

  _releaseVideo(entry) {
    entry.el.pause();
    entry.el.removeAttribute("src");
    entry.el.load();
    entry.posterBitmap?.close?.();
    entry.posterBitmap = null;
  }

  _capturePoster(entry) {
    if (entry.posterBitmap || entry.seeking || entry.el.readyState < 2) return;
    if (entry.el.videoWidth <= 0 || entry.el.videoHeight <= 0) return;
    const time = entry.el.currentTime;
    createImageBitmap(entry.el).then(bmp => {
      if (this.videos.get(entry.layerPath) === entry) {
        entry.posterBitmap?.close?.();
        entry.posterTime = time;
        entry.posterBitmap = bmp;
      } else bmp.close();
    }).catch(() => {});
  }

  _videoEntry(layerPath, layer, asset) {
    const url = asset.proxyUrl || asset.url;
    const preseekTarget = this._videoLocalTime(layer, asset, null, layer.in ?? 0);
    let entry = this.videos.get(layerPath);
    if (entry && entry.url === url) {
      entry.lastUsed = performance.now();
      entry.preseekTarget = preseekTarget;
      return entry;
    }
    if (entry) this._releaseVideo(entry);
    if (this.videos.size >= MAX_VIDEO_ELEMENTS) {
      const now = performance.now();
      let oldestKey = null;
      let oldestTime = Infinity;
      for (const [k, v] of this.videos) {
        if (now - v.lastUsed < 1000) continue;
        if (v.lastUsed < oldestTime) {
          oldestTime = v.lastUsed;
          oldestKey = k;
        }
      }
      if (!oldestKey) {
        for (const [k, v] of this.videos) {
          if (v.lastUsed < oldestTime) {
            oldestTime = v.lastUsed;
            oldestKey = k;
          }
        }
      }
      if (oldestKey) {
        this._releaseVideo(this.videos.get(oldestKey));
        this.videos.delete(oldestKey);
      }
    }
    const el = document.createElement("video");
    el.muted = true;
    el.playsInline = true;
    el.preload = "auto";
    el.crossOrigin = "anonymous";
    el.src = url;
    entry = {
      el,
      url,
      layerPath,
      assetId: layer.assetId,
      duration: asset.duration || 0,
      preseekTarget,
      posterBitmap: null,
      seeking: false,
      lastRequestedTime: -1,
      pendingTime: null,
      lastUsed: performance.now(),
    };
    el.addEventListener("loadedmetadata", () => {
      if (Number.isFinite(el.duration) && el.duration > 0) entry.duration = el.duration;
      if (entry.lastRequestedTime < 0 && !entry.seeking) {
        const target = entry.duration > 0 ? Math.min(entry.preseekTarget, Math.max(0, entry.duration - 0.001)) : entry.preseekTarget;
        entry.lastRequestedTime = target;
        // Seeking to zero again can delay loadeddata and the first-frame poster.
        if (Math.abs(el.currentTime - target) > 0.005) {
          entry.seeking = true;
          el.currentTime = target;
        }
      }
    });
    el.addEventListener("loadeddata", () => {
      if (!entry.seeking) {
        if (entry.replacePosterOnLoad) {
          entry.replacePosterOnLoad = false;
          entry.posterBitmap?.close?.();
          entry.posterBitmap = null;
        }
        this._capturePoster(entry);
      }
      this._scheduleRedraw();
    });
    el.addEventListener("seeked", () => {
      entry.seeking = false;
      if (entry.replacePosterOnLoad) {
        entry.replacePosterOnLoad = false;
        entry.posterBitmap?.close?.();
        entry.posterBitmap = null;
      }
      this._capturePoster(entry);
      if (entry.pendingTime !== null && Math.abs(entry.pendingTime - entry.lastRequestedTime) > 0.005) {
        const next = entry.pendingTime;
        entry.pendingTime = null;
        entry.seeking = true;
        entry.lastRequestedTime = next;
        el.currentTime = next;
      } else {
        entry.pendingTime = null;
        this._scheduleRedraw();
      }
    });
    this.videos.set(layerPath, entry);
    return entry;
  }

  _videoLocalTime(layer, asset, entry, t) {
    const dur = entry?.duration || asset?.duration || 0;
    return sourceTime(layer, t, dur, asset?.fps || 30);
  }

  _syncVideo(layerPath, layer, asset, t, playing) {
    const entry = this._videoEntry(layerPath, layer, asset);
    const el = entry.el;
    if (entry.upgradePending && !playing && !entry.seeking) {
      this._applyProxyUpgrade(entry);
    }
    const localTime = this._videoLocalTime(layer, asset, entry, t);
    const clamped = entry.duration > 0 ? Math.min(localTime, Math.max(0, entry.duration - 0.001)) : localTime;
    if (playing && !layer.timeRemap && (layer.playbackRate ?? 1) > 0) {
      const rate = Math.max(0.0625, Math.min(16, Math.abs(layer.playbackRate ?? 1)));
      if (el.playbackRate !== rate) el.playbackRate = rate;
      el.loop = !!layer.loop;
      if (el.paused) {
        const drift = Math.abs(el.currentTime - clamped);
        // play() rewinds an ended element. Keep its final frame when the
        // native clock finishes slightly ahead of the composition clock.
        if (el.ended && !el.loop && drift <= VIDEO_DRIFT_SECONDS) return entry;
        if (el.readyState >= 1 && drift > 0.12 && !entry.seeking) {
          entry.seeking = true;
          entry.lastRequestedTime = clamped;
          el.currentTime = clamped;
        }
        el.play().catch(() => {});
      } else if (!entry.seeking && Math.abs(el.currentTime - clamped) > VIDEO_DRIFT_SECONDS) {
        entry.seeking = true;
        entry.lastRequestedTime = clamped;
        el.currentTime = clamped;
      }
    } else {
      if (!el.paused) el.pause();
      if (Math.abs(entry.lastRequestedTime - clamped) > 0.005) {
        if (entry.seeking) {
          entry.pendingTime = clamped;
        } else {
          entry.seeking = true;
          entry.lastRequestedTime = clamped;
          el.currentTime = clamped;
        }
      }
    }
    return entry;
  }

  _warmupWindow(t, lookahead, compId = "main") {
    const comp = this.project?.spec?.compositions?.[compId];
    if (!comp) return;
    const endT = t + lookahead;
    for (const layer of comp.layers) {
      if (layer.enabled === false) continue;
      const start = layer.in ?? 0;
      const out = layer.out ?? comp.duration;
      if (out <= t || start > endT) continue;
      if (layer.type === "image") {
        const url = this.project.assets[layer.assetId]?.url;
        if (url) this._loadImage(url);
        if (layer.effects?.length && !liveOverlay(layer)) this._getSprite(compId, layer);
      } else if (layer.type === "video") {
        const asset = this.project.assets[layer.assetId];
        if (asset) {
          const entry = this._videoEntry(`${compId}/${layer.id}`, layer, asset);
          if (start > t && entry.el.paused && entry.el.readyState >= 1 && !entry.seeking) {
            const preT = entry.duration > 0
              ? Math.min(entry.preseekTarget, Math.max(0, entry.duration - 0.001))
              : entry.preseekTarget;
            if (entry.lastRequestedTime < 0 || Math.abs(entry.el.currentTime - preT) > 0.05) {
              entry.seeking = true;
              entry.lastRequestedTime = preT;
              entry.el.currentTime = preT;
            }
          }
        }
      } else if (layer.type === "text") {
        if (layer.sourceInk && sourcePositions(layer) && !layer.textAnimator && !layer.shimmer && !layer.effects?.length) {
          const inkUrl = this.project.assets[layer.sourceInk.assetId]?.url;
          if (inkUrl) this._loadImage(inkUrl);
        } else if (layer.textAnimator) {
          this._getBlockAtlas(compId, layer);
        } else {
          this._getSprite(compId, layer);
        }
      } else if (layer.type === "shape" && layer.effects?.length && !layer.trim) {
        this._getSprite(compId, layer);
      } else if (layer.type === "precomp") {
        const sub = this.project.spec.compositions[layer.compId];
        if (sub) {
          const overlapStart = Math.max(t, start);
          const overlapEnd = Math.min(endT, out);
          const rate = layer.playbackRate ?? 1;
          const localStart = sourceTime(layer, overlapStart, sub.duration, this.project.spec.meta.fps);
          const localSpan = Math.max(0.1, (overlapEnd - overlapStart) * Math.abs(rate));
          this._warmupWindow(localStart, localSpan, layer.compId);
        }
      }
    }
  }

  _applyProxyUpgrade(entry) {
    entry.upgradePending = false;
    const sep = entry.baseUrl.includes("?") ? "&" : "?";
    const nextUrl = `${entry.baseUrl}${sep}_p=1`;
    if (entry.url === nextUrl) return;
    const target = entry.lastRequestedTime >= 0 ? entry.lastRequestedTime : (entry.el.currentTime || 0);
    entry.url = nextUrl;
    entry.replacePosterOnLoad = true;
    entry.seeking = false;
    entry.lastRequestedTime = -1;
    entry.preseekTarget = target;
    entry.el.pause();
    entry.el.src = nextUrl;
    entry.el.load();
  }

  upgradeProxy(assetId) {
    let changed = false;
    for (const entry of this.videos.values()) {
      if (entry.assetId !== assetId) continue;
      entry.baseUrl ??= entry.url.replace(/[?&]_p=1$/, "");
      if (entry.url.includes("_p=1")) continue;
      if (!this.session && !entry.seeking && entry.el.paused) {
        this._applyProxyUpgrade(entry);
        changed = true;
      } else {
        entry.upgradePending = true;
      }
    }
    if (changed) this._scheduleRedraw();
  }

  _pauseInactiveVideos(activePaths) {
    for (const [path, entry] of this.videos) {
      if (!activePaths.has(path) && !entry.el.paused) entry.el.pause();
    }
  }

  pauseAllVideos() {
    for (const entry of this.videos.values()) {
      if (!entry.el.paused) entry.el.pause();
    }
  }

  _applyMasks(ctx, masks, t) {
    if (!masks?.length) return;
    for (const mask of masks) {
      let p;
      if (mask.path.k) {
        const points = valueAt(polygonTrack(mask.path), t);
        p = new Path2D();
        p.moveTo(points[0], points[1]);
        for (let i = 2; i < points.length; i += 2) p.lineTo(points[i], points[i + 1]);
        p.closePath();
      } else p = this._path2d(mask.path);
      if (mask.inverted) {
        const inv = new Path2D("M -100000 -100000 H 100000 V 100000 H -100000 Z");
        inv.addPath(p);
        ctx.clip(inv, "evenodd");
      } else {
        ctx.clip(p, "nonzero");
      }
    }
  }

  _drawShimmer(ctx, layer, bounds, t, width, height, depth, drawBase) {
    const effect = layer.shimmer;
    if (!effect || effect.enabled === false || effect.opacity <= 0) {
      drawBase(ctx);
      return;
    }
    const progress = valueAt(effect.progress, t, 0);
    if (progress <= 0 || progress >= 1) {
      drawBase(ctx);
      return;
    }
    const [gx, gy] = layer.glyphScale || [1, 1];
    const [bl, bt, br, bb] = [bounds[0] / gx, bounds[1] / gy, bounds[2] / gx, bounds[3] / gy];
    const angle = ((effect.angle ?? 25) * Math.PI) / 180;
    const dx = Math.cos(angle), dy = Math.sin(angle);
    const projs = [bl * dx + bt * dy, br * dx + bt * dy, bl * dx + bb * dy, br * dx + bb * dy];
    const minP = Math.min(...projs), maxP = Math.max(...projs);
    const sw = effect.width ?? 180;
    const middle = minP - sw / 2 + (maxP - minP + sw) * progress;
    const e0 = middle - sw / 2, e1 = middle + sw / 2;

    const scratch = this._scratch(depth, width, height);
    const sctx = scratch.ctx;
    sctx.setTransform(ctx.getTransform());
    drawBase(sctx);
    sctx.save();
    sctx.scale(gx, gy);
    sctx.globalCompositeOperation = "source-atop";
    const grad = sctx.createLinearGradient(e0 * dx, e0 * dy, e1 * dx, e1 * dy);
    grad.addColorStop(0, hexWithOpacity(effect.color, 0));
    grad.addColorStop(0.5, hexWithOpacity(effect.color, effect.opacity));
    grad.addColorStop(1, hexWithOpacity(effect.color, 0));
    sctx.fillStyle = grad;
    sctx.fillRect(bl - 4, bt - 4, br - bl + 8, bb - bt + 8);
    sctx.restore();

    ctx.save();
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.drawImage(scratch.canvas, 0, 0);
    ctx.restore();
  }

  _drawShapeDirect(ctx, layer, t) {
    const path = this._path2d(layer.path);
    const rule = layer.fillRule === "evenodd" ? "evenodd" : "nonzero";
    if (layer.fill) {
      ctx.fillStyle = fillAt(layer.fill, t);
      ctx.fill(path, rule);
    }
    const stroke = layer.stroke;
    if (stroke) {
      ctx.strokeStyle = hexWithOpacity(stroke.color, 1);
      ctx.lineWidth = stroke.width ?? 1;
      ctx.lineCap = stroke.cap ?? "butt";
      ctx.lineJoin = stroke.join ?? "miter";
      let drawPath = path;
      if (layer.trim) {
        const start = Math.min(1, Math.max(0, valueAt(layer.trim.start, t, 0) / 100));
        const end = Math.min(1, Math.max(0, valueAt(layer.trim.end, t, 100) / 100));
        const offset = valueAt(layer.trim.offset, t, 0) / 360;
        const lo = Math.min(start, end), hi = Math.max(start, end);
        const span = hi - lo;
        const total = this._pathMetric(layer.path).length;
        if (span <= 1e-6 || total <= 0) return;
        if (stroke.dash?.length) {
          drawPath = this._trimmedPath2d(layer.path, lo, hi, offset);
          ctx.setLineDash(stroke.dash.length % 2 === 0 ? stroke.dash : [...stroke.dash, ...stroke.dash]);
          ctx.lineDashOffset = stroke.dashOffset ?? 0;
        } else if (span < 0.9999) {
          const off = ((lo + offset) % 1 + 1) % 1;
          if (off + span <= 1) {
            ctx.setLineDash([span * total, total * 2]);
            ctx.lineDashOffset = -off * total;
          } else {
            ctx.setLineDash([(off + span - 1) * total, (1 - span) * total, (1 - off) * total, total * 2]);
            ctx.lineDashOffset = 0;
          }
        } else {
          ctx.setLineDash([]);
        }
      } else if (stroke.dash?.length) {
        ctx.setLineDash(stroke.dash.length % 2 === 0 ? stroke.dash : [...stroke.dash, ...stroke.dash]);
        ctx.lineDashOffset = stroke.dashOffset ?? 0;
      } else {
        ctx.setLineDash([]);
      }
      ctx.stroke(drawPath);
      ctx.setLineDash([]);
    }
  }

  _drawOverlayEffects(ctx, effects, width, height, t) {
    if (!effects?.length) return;
    for (const e of effects) {
      const opacity = valueAt(e.opacity, t, 1);
      if (e.type === "tint") {
        ctx.fillStyle = hexWithOpacity(e.color, opacity);
        ctx.fillRect(0, 0, width, height);
      } else if (e.type === "ramp") {
        const [x0, y0] = e.start || [0, 0];
        const [x1, y1] = e.end || [0, 100];
        const grad = ctx.createLinearGradient(x0, y0, x1, y1);
        grad.addColorStop(0, hexWithOpacity(e.color, opacity));
        grad.addColorStop(1, hexWithOpacity(e.color2, opacity));
        ctx.fillStyle = grad;
        ctx.fillRect(0, 0, width, height);
      }
    }
  }

  _boundsAndDrawer(compId, comp, state, t, playing, depth, width, height, frame) {
    const layer = state.layer;
    const kind = layer.type;

    if (kind === "solid") {
      const w = layer.width || comp.width;
      const h = layer.height || comp.height;
      return {
        bounds: [0, 0, w, h],
        draw: ctx => {
          const fill=fillAt(layer.fill || "#FFFFFF", t);
          ctx.fillStyle = compId==="main" && this.lutCards.has(layer.id) ? cardColor(this,layer,t,fill) : fill;
          ctx.fillRect(0, 0, w, h);
        },
      };
    }

    if (kind === "image") {
      const asset = this.project.assets[layer.assetId];
      const imgEntry = asset ? this._loadImage(asset.url) : null;
      const fit = layer.fit || "native";
      const iw = imgEntry?.width || comp.width;
      const ih = imgEntry?.height || comp.height;
      const w = layer.width || (fit === "native" ? iw : comp.width);
      const h = layer.height || (fit === "native" ? ih : comp.height);
      const bounds = [0, 0, w, h];
      const pending = imgEntry && !imgEntry.bitmap && !imgEntry.failed;
      const drawStill = ctx => {
        const bitmap = imgEntry?.bitmap;
        if (!bitmap) return;
        const source = compId === "main" && (this.stillLane || layer.grade)
          ? colorSource(this, layer, t, bitmap, bitmap.width, bitmap.height) : bitmap;
        drawMedia(ctx, source, imgEntry.width, imgEntry.height, w, h, fit);
      };
      if (layer.effects?.length && !liveOverlay(layer)) {
        const sprite = this._getSprite(compId, layer);
        return {
          bounds,
          pending: pending && !sprite.bitmap,
          draw: ctx => {
            if (sprite.bitmap && sprite.bounds) {
              const [bl, bt, br, bb] = sprite.bounds;
              ctx.drawImage(sprite.bitmap, bl, bt, br - bl, bb - bt);
            } else if (imgEntry?.bitmap) {
              drawStill(ctx);
            }
          },
        };
      }
      return {
        bounds,
        pending,
        draw: drawStill,
      };
    }

    if (kind === "video") {
      const asset = this.project.assets[layer.assetId];
      const fit = layer.fit || "cover";
      const pathKey = `${compId}/${layer.id}`;
      frame.activeVideos.add(pathKey);
      const entry = asset ? this._syncVideo(pathKey, layer, asset, t, playing) : null;
      const ow = asset?.width || entry?.el.videoWidth || this.project.spec.meta.designCanvas.width;
      const oh = asset?.height || entry?.el.videoHeight || this.project.spec.meta.designCanvas.height;
      const w = layer.width || (fit === "native" ? ow : comp.width);
      const h = layer.height || (fit === "native" ? oh : comp.height);
      const hasTintOrRamp = layer.effects?.some(e => e.type === "tint" || e.type === "ramp");
      const filterStr = buildCssFilter(layer.effects);
      const el = entry?.el;
      const ready = el && el.readyState >= 2 && el.videoWidth && el.videoHeight;
      let source = ready ? el : entry?.posterBitmap;
      if (!ready && source && playing) {
        const target = this._videoLocalTime(layer, asset, entry, t);
        if (Math.abs(entry.posterTime - target) > VIDEO_DRIFT_SECONDS) source = null;
      }
      return {
        bounds: [0, 0, w, h],
        pending: el && !source && !el.error,
        videoPending: !!(el && !source && !el.error),
        draw: ctx => {
          if (!source) return;
          const sw = source === entry?.el ? source.videoWidth : source.width;
          const sh = source === entry?.el ? source.videoHeight : source.height;
          if (!sw || !sh) return;
          if (compId === "main") source = colorSource(this, layer, t, source, sw, sh);
          if (hasTintOrRamp) {
            const scratch = this._scratch(depth, width, height);
            const sctx = scratch.ctx;
            sctx.setTransform(ctx.getTransform());
            if (filterStr !== "none") sctx.filter = filterStr;
            drawMedia(sctx, source, sw, sh, w, h, fit);
            sctx.filter = "none";
            sctx.globalCompositeOperation = "source-atop";
            this._drawOverlayEffects(sctx, layer.effects, w, h, t);
            ctx.save();
            ctx.setTransform(1, 0, 0, 1, 0, 0);
            ctx.drawImage(scratch.canvas, 0, 0);
            ctx.restore();
            return;
          }
          if (filterStr !== "none") {
            ctx.save();
            ctx.filter = filterStr;
            drawMedia(ctx, source, sw, sh, w, h, fit);
            ctx.restore();
          } else {
            drawMedia(ctx, source, sw, sh, w, h, fit);
          }
        },
      };
    }

    if (kind === "shape") {
      const metric = this._pathMetric(layer.path);
      const spread = layer.stroke ? (layer.stroke.width ?? 1) / 2 : 0;
      const [l, top, r, b] = metric.bounds;
      const bounds = [l - spread, top - spread, r + spread, b + spread];
      if (layer.effects?.length && !layer.trim) {
        const sprite = this._getSprite(compId, layer);
        return {
          bounds,
          pending: !sprite.bitmap && !sprite.failed,
          draw: ctx => {
            if (sprite.bitmap && sprite.bounds) {
              const [bl, bt, br, bb] = sprite.bounds;
              ctx.drawImage(sprite.bitmap, bl, bt, br - bl, bb - bt);
            } else {
              this._drawShapeDirect(ctx, layer, t);
            }
          },
        };
      }
      return {
        bounds,
        draw: ctx => this._drawShapeDirect(ctx, layer, t),
      };
    }

    if (kind === "text") {
      const pos = sourcePositions(layer);
      if (layer.sourceInk && pos && !layer.textAnimator && !layer.shimmer && !layer.effects?.length) {
        const ink = layer.sourceInk;
        const asset = this.project.assets[ink.assetId];
        const imgEntry = asset ? this._loadImage(asset.url) : null;
        return {
          bounds: [ink.x, ink.y, ink.x + ink.width, ink.y + ink.height],
          pending: !!(imgEntry && !imgEntry.bitmap && !imgEntry.failed),
          draw: ctx => {
            if (!imgEntry?.bitmap) return;
            ctx.save();
            ctx.translate(ink.x, ink.y);
            drawMedia(ctx, imgEntry.bitmap, imgEntry.width, imgEntry.height, ink.width, ink.height, "native");
            ctx.restore();
          },
        };
      }
      if (layer.textAnimator) {
        const atlas = this._getBlockAtlas(compId, layer);
        const bounds = atlas.meta?.bounds || [0, -layer.fontSize, layer.fontSize * 4, layer.fontSize * 0.3];
        return {
          bounds,
          draw: ctx => {
            if (!atlas.bitmap || !atlas.meta?.blocks?.length) return;
            const anim = layer.textAnimator;
            const [gx, gy] = layer.glyphScale || [1, 1];
            const finished = t >= (layer.in ?? 0) + (anim.start ?? 0) + (anim.duration ?? 0.3)
              + (anim.stagger ?? 0) * atlas.meta.maxBlock;
            const drawBlocks = targetCtx => {
              for (const b of atlas.meta.blocks) {
                if (finished) {
                  targetCtx.drawImage(atlas.bitmap, b.sx, b.sy, b.sw, b.sh, b.x, b.y, b.w, b.h);
                  continue;
                }
                const since = t - (layer.in ?? 0) - (anim.start ?? 0) - b.block * (anim.stagger ?? 0);
                const rem = 1 - easeValue(anim.ease || "linear", since / (anim.duration ?? 0.3));
                const from = anim.from || {};
                const op = Math.min(1, Math.max(0, 1 - (1 - (from.opacity ?? 100) / 100) * rem));
                if (op <= 0) continue;
                const ox = (from.x ?? 0) * rem * gx;
                const oy = (from.y ?? 0) * rem * gy;
                targetCtx.save();
                targetCtx.globalAlpha *= op;
                if (from.scale || from.rotation) {
                  const [px, py] = b.pivot;
                  targetCtx.translate(px + ox, py + oy);
                  targetCtx.rotate((from.rotation ?? 0) * rem * Math.PI / 180);
                  targetCtx.scale(...(from.scale ?? [100, 100]).map(v => 1 + (v / 100 - 1) * rem));
                  targetCtx.translate(-px - ox, -py - oy);
                }
                targetCtx.drawImage(atlas.bitmap, b.sx, b.sy, b.sw, b.sh, b.x + ox, b.y + oy, b.w, b.h);
                targetCtx.restore();
              }
            };
            this._drawShimmer(ctx, layer, bounds, t, width, height, depth, drawBlocks);
          },
        };
      }
      const sprite = this._getSprite(compId, layer);
      const bounds = sprite.bounds || [0, -layer.fontSize, layer.fontSize * 4, layer.fontSize * 0.3];
      return {
        bounds,
        pending: !sprite.bitmap && !sprite.failed,
        draw: ctx => {
          if (!sprite.bitmap || !sprite.bounds) return;
          const [bl, bt, br, bb] = sprite.bounds;
          this._drawShimmer(ctx, layer, bounds, t, width, height, depth, targetCtx => {
            targetCtx.drawImage(sprite.bitmap, bl, bt, br - bl, bb - bt);
          });
        },
      };
    }

    const sub = this.project.spec.compositions[layer.compId];
    const localTime = sourceTime(layer, t, sub.duration, this.project.spec.meta.fps);
    const children = state.opacity > 0 && localTime < sub.duration
      ? this._prepareComp(layer.compId, sub, localTime, null, playing, depth + 1, width, height, frame)
      : [];
    return {
      bounds: [0, 0, sub.width, sub.height],
      draw: ctx => {
        if (!layer.collapse) {
          ctx.beginPath();
          ctx.rect(0, 0, sub.width, sub.height);
          ctx.clip();
        }
        this._drawComp(ctx, children, depth + 1, width, height, layer.compId);
      },
    };
  }

  // Sync media before clearing the visible canvas, including inside precomps.
  _prepareComp(compId, comp, t, boxes, playing, depth, width, height, frame) {
    const states = evaluateComp(comp, t, compId === "main" ? this.overrides : null);
    const draws = [];
    for (const state of states) {
      const layer = state.layer;
      if (layer.type === "null") continue;
      if (playing && state.opacity <= 0) continue;

      const { bounds, draw, pending, videoPending } = this._boundsAndDrawer(compId, comp, state, t, playing, depth, width, height, frame);
      if (boxes && bounds) boxes.push(computeHitBox(state, bounds, compId));
      if (state.opacity <= 0) continue;
      if (pending) frame.pending = true;
      if (videoPending) frame.videoPending = true;
      draws.push({ state, draw, t, bounds, pending: !!pending });
    }
    return draws;
  }

  _isTrackStaticAt(prop, t) {
    const keys = prop?.k;
    if (!Array.isArray(keys) || keys.length <= 1 || t <= keys[0].t) return true;
    if (!prop.loop && t >= keys.at(-1).t) return true;
    if (prop.loop) return false;
    for (let i = 0; i < keys.length - 1; i++) {
      const a = keys[i], b = keys[i + 1];
      if (a.t <= t && t <= b.t) {
        return JSON.stringify(a.v) === JSON.stringify(b.v) && a.ease !== "elastic" && a.ease !== "bounce";
      }
    }
    return true;
  }

  _isSettledEntry(entry, t) {
    const { state, pending } = entry;
    const layer = state.layer;
    if (layer.type === "solid" && this.lutCards.has(layer.id)) return false;
    if (layer.type === "image" && (this.stillLane || layer.grade)) return false;
    if (pending || (layer.blend ?? "normal") !== "normal" || layer.masks?.length) return false;
    if (layer.type === "video" || layer.type === "precomp" || layer.type === "null") return false;
    if (layer.type === "shape" && layer.trim) return false;
    if (layer.type === "text" && (layer.shimmer?.enabled || layer.textAnimator)) return false;
    if (layer.effects?.some(e => Object.values(e).some(v => Array.isArray(v?.k)))) return false;
    if (layer.fill?.k && !this._isTrackStaticAt(layer.fill, t)) return false;
    if (layer.transform) {
      for (const prop of Object.values(layer.transform)) {
        if (prop?.k && !this._isTrackStaticAt(prop, t)) return false;
      }
    }
    return true;
  }

  _drawSingleEntry(ctx, entry, depth, width, height) {
    const { state, draw, t, bounds } = entry;
    const layer = state.layer;
    const blend = layer.blend ?? "normal";
    const overlay = liveOverlay(layer);
    const directBlend = blend !== "normal" && !overlay && !layer.shimmer
      && (layer.type === "image" || layer.type === "video" || layer.type === "solid");
    const needsScratch = overlay || (blend !== "normal" && !directBlend) || (state.opacity < 0.999999 && (
      layer.type === "precomp" || (layer.type === "shape" && layer.fill && layer.stroke)
    ));

    ctx.save();
    ctx.transform(...state.matrix);
    this._applyMasks(ctx, layer.masks, t);
    // Match Skia's mipmapped minification for stills and glyphs. The default
    // bilinear sampler can skip thin strokes at reduced preview resolutions.
    const filterStill = layer.type === "image" || layer.type === "text";

    if (needsScratch) {
      const scratch = this._scratch(depth, width, height, this.compositeStack);
      scratch.ctx.setTransform(ctx.getTransform());
      scratch.ctx.save();
      if (filterStill) scratch.ctx.imageSmoothingQuality = "medium";
      draw(scratch.ctx);
      if (overlay) {
        scratch.ctx.globalCompositeOperation = "source-atop";
        this._drawOverlayEffects(scratch.ctx, layer.effects, bounds[2], bounds[3], t);
      }
      scratch.ctx.restore();
      ctx.setTransform(1, 0, 0, 1, 0, 0);
      if (blend !== "normal") ctx.globalCompositeOperation = blend;
      ctx.globalAlpha *= state.opacity;
      ctx.drawImage(scratch.canvas, 0, 0);
    } else {
      if (filterStill) ctx.imageSmoothingQuality = "medium";
      if (directBlend) ctx.globalCompositeOperation = blend;
      ctx.globalAlpha *= state.opacity;
      draw(ctx);
    }
    ctx.restore();
  }

  _drawComp(ctx, draws, depth, width, height, compId = "main") {
    let i = 0;
    while (i < draws.length) {
      if (!this._isSettledEntry(draws[i], draws[i].t)) {
        this._drawSingleEntry(ctx, draws[i], depth, width, height);
        i++;
        continue;
      }
      let j = i + 1;
      while (j < draws.length && this._isSettledEntry(draws[j], draws[j].t)) j++;
      if (j - i < 2) {
        this._drawSingleEntry(ctx, draws[i], depth, width, height);
        i = j;
        continue;
      }
      const run = draws.slice(i, j);
      const m = ctx.getTransform();
      const key = JSON.stringify([
        compId, width, height, this.project?.revision, this.quality,
        m.a, m.b, m.c, m.d, m.e, m.f,
        run.map(e => [e.state.layer.id, e.state.matrix, e.state.opacity]),
      ]);
      let plate = this.plates.get(key);
      if (!plate) {
        const canvas = document.createElement("canvas");
        canvas.width = width;
        canvas.height = height;
        const pctx = canvas.getContext("2d", { alpha: true });
        pctx.setTransform(ctx.getTransform());
        for (const entry of run) this._drawSingleEntry(pctx, entry, depth, width, height);
        plate = canvas;
        this.plates.set(key, plate);
        if (this.plates.size > MAX_PLATE_CACHE) {
          this.plates.delete(this.plates.keys().next().value);
        }
      } else {
        this.plates.delete(key);
        this.plates.set(key, plate);
      }
      ctx.save();
      ctx.setTransform(1, 0, 0, 1, 0, 0);
      ctx.drawImage(plate, 0, 0);
      ctx.restore();
      i = j;
    }
  }

  renderFrame(t, { playing = false } = {}) {
    if (!this.project) return null;
    this.time = t;
    const t0 = performance.now();
    const { width, height, scale } = this._canvasSize(this.quality);
    const meta = this.project.spec.meta;
    const comp = this.project.spec.compositions.main;
    const boxes = playing ? null : [];
    const frame = { activeVideos: new Set(), pending: false, videoPending: false };
    const draws = this._prepareComp("main", comp, t, boxes, playing, 0, width, height, frame);
    this._pauseInactiveVideos(frame.activeVideos);
    // Keep the last complete frame through a short decode delay. Hold longer
    // for video cuts than for late overlay PNGs so overlays never stall motion.
    if (playing && frame.pending && this.hasFrame) {
      this.holdSince ??= t0;
      const holdBudget = frame.videoPending ? MAX_FRAME_HOLD_MS : 60;
      if (t0 - this.holdSince < holdBudget) return null;
    } else {
      this.holdSince = null;
    }
    if (this.canvas.width !== width || this.canvas.height !== height) {
      this.canvas.width = width;
      this.canvas.height = height;
    }

    const ctx = this.ctx;
    const factor = Math.min(width / comp.width, height / comp.height);
    const offsetX = (width - comp.width * factor) / 2;
    const offsetY = (height - comp.height * factor) / 2;

    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.globalAlpha = 1;
    if (meta.transparent) {
      ctx.clearRect(0, 0, width, height);
    } else {
      ctx.fillStyle = (meta.backgroundColor || "#000000").slice(0, 7);
      ctx.fillRect(0, 0, width, height);
    }

    ctx.save();
    ctx.translate(offsetX, offsetY);
    ctx.scale(factor, factor);
    this._drawComp(ctx, draws, 0, width, height);
    ctx.restore();
    this.hasFrame = true;

    const renderMs = Number((performance.now() - t0).toFixed(2));
    const metadata = {
      type: "frame",
      revision: this.project.revision,
      t,
      scale,
      width,
      height,
      mime: "canvas/gpu",
      hitBoxes: boxes || [],
      designBox: [offsetX, offsetY, factor],
      renderMs,
    };
    this.onFrame?.(metadata, playing);
    return metadata;
  }

  seek(t, settled = true) {
    this.stop({ keepFrame: true });
    if (settled) this._warmupWindow(t, 2.0);
    return this.renderFrame(t, { playing: false });
  }

  async _prepareAudio(project) {
    const tracks = project.spec.audio?.tracks?.filter(track => track.enabled !== false) ?? [];
    if (!tracks.length) return [];
    try {
      const context = this.audioContext ??= new AudioContext();
      await context.resume();
      return (await Promise.all(tracks.map(async track => {
        const url = project.assets[track.assetId]?.url;
        if (!url) return null;
        if (!this.audioCache.has(url)) {
          const loading = fetchAudioBytes(url)
            .then(data => context.decodeAudioData(data.slice(0)));
          this.audioCache.set(url, loading);
          loading.catch(() => this.audioCache.delete(url));
        }
        try { return [track, await this.audioCache.get(url)]; }
        catch { return null; }
      }))).filter(Boolean);
    } catch {
      return [];
    }
  }

  _scheduleAudio(tracks, start, from, to) {
    const context = this.audioContext;
    for (const [track, buffer] of tracks) {
      const trackStart = track.start ?? 0;
      const trackEnd = trackStart + track.dur;
      const at = Math.max(from, trackStart), end = Math.min(to, trackEnd);
      const offset = (track.mediaStart ?? 0) + at - trackStart;
      const length = Math.min(end - at, buffer.duration - offset);
      if (length <= 0) continue;
      const when = start + at - from;
      const audio = context.createBufferSource();
      audio.buffer = buffer;
      const gain = context.createGain(), fadeIn = context.createGain(), fadeOut = context.createGain();
      gain.gain.value = 10 ** ((track.gainDb || 0) / 20);
      const schedule = (param, fadeStart, fadeEnd, up) => {
        const curve = time => Math.min(1, Math.max(0, (time - fadeStart) / (fadeEnd - fadeStart)));
        if (fadeEnd === fadeStart) return;
        const first = curve(at);
        param.setValueAtTime(up ? first : 1 - first, when);
        for (const time of [fadeStart, fadeEnd, at + length]) {
          if (time > at && time <= at + length) {
            const value = curve(time);
            param.linearRampToValueAtTime(up ? value : 1 - value, when + time - at);
          }
        }
      };
      schedule(fadeIn.gain, trackStart, trackStart + (track.fadeIn ?? 0), true);
      schedule(fadeOut.gain, trackEnd - (track.fadeOut ?? 0), trackEnd, false);
      audio.connect(gain).connect(fadeIn).connect(fadeOut).connect(context.destination);
      audio.start(when, offset, length);
      this.audioSources.push(audio);
    }
  }

  _stopAudio() {
    for (const source of this.audioSources) {
      try { source.stop(); } catch {}
    }
    this.audioSources = [];
  }

  play(fromTime, audioProject=this.project) {
    if (!this.project) return;
    this.stop({ keepFrame: true });
    const fps = this.project.spec.meta.fps;
    const duration = this.project.spec.meta.duration;
    const lastFrame = Math.max(0, Math.ceil(duration * fps - 1e-9) - 1);
    const lastTime = lastFrame / fps;
    const startPos = Math.min(lastTime, Math.max(0, fromTime));
    const session = {
      startPos, duration, fps, lastFrame,
      clockStart: null, clock: null, raf: null,
      lastWarmupAt: -Infinity, lastFrameIndex: -1,
    };
    this.session = session;
    this._warmupWindow(startPos, 4.0);

    const startLoop = audioTracks => {
      if (this.session !== session) return;
      const usingAudio = audioTracks.length > 0 && this.audioContext?.state === "running";
      session.clock = usingAudio ? () => this.audioContext.currentTime : () => performance.now() / 1000;
      session.clockStart = session.clock() + (usingAudio ? 0.03 : 0);
      if (usingAudio) {
        try { this._scheduleAudio(audioTracks, session.clockStart, startPos, duration); }
        catch {}
      }
      this.onStatus?.("GPU 实时播放中");
      const tick = () => {
        if (this.session !== session) return;
        const elapsed = Math.max(0, session.clock() - session.clockStart);
        const nowTime = startPos + elapsed;
        if (nowTime >= duration) {
          this.stop({ keepFrame: true });
          this.renderFrame(lastTime, { playing: false });
          this.onEnd?.(lastTime);
          return;
        }
        if (nowTime - session.lastWarmupAt >= 0.25) {
          session.lastWarmupAt = nowTime;
          this._warmupWindow(nowTime, 4.0);
        }
        const frameIndex = Math.min(session.lastFrame, Math.floor(nowTime * fps));
        if (frameIndex !== session.lastFrameIndex) {
          if (this.renderFrame(frameIndex / fps, { playing: true })) session.lastFrameIndex = frameIndex;
        }
        session.raf = requestAnimationFrame(tick);
      };
      session.raf = requestAnimationFrame(tick);
    };

    const hasAudio = audioProject.spec.audio?.tracks?.some(track => track.enabled !== false);
    if (!hasAudio) {
      startLoop([]);
    } else {
      this.onStatus?.("准备音轨…");
      void this._prepareAudio(audioProject).then(startLoop);
    }
  }

  stop({ keepFrame = false } = {}) {
    if (this.redrawHandle !== null) {
      cancelAnimationFrame(this.redrawHandle);
      this.redrawHandle = null;
    }
    if (this.session) {
      cancelAnimationFrame(this.session.raf);
      this.session = null;
    }
    this._stopAudio();
    this.pauseAllVideos();
    this.onStatus?.("");
    if (!keepFrame && this.project) {
      this.renderFrame(this.time, { playing: false });
    }
  }
}
