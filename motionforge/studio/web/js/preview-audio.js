// One Web Audio clock and one decode per source or PCM window for both preview engines.
// Keep only the imminent cues on the playback critical path.
const LOOKAHEAD = 6;
const PREROLL = .6;
const MAX_LOADS = 4;
let context;

async function resumeContext(){
  if (!context || context.state === "closed") context = new AudioContext();
  if (context.state === "running") return true;
  // A page loaded by a remote play command can lack a user activation.
  // Chromium can leave resume() pending until the next human gesture.
  let timer;
  try {
    return await Promise.race([
      context.resume().then(() => context.state === "running"),
      new Promise(done => { timer = setTimeout(() => done(false), 450); }),
    ]);
  } finally { clearTimeout(timer); }
}

class AudioCache {
  constructor(limit) {
    this.limit = limit;
    this.bytes = 0;
    this.items = new Map();
  }

  get(key) {
    const item = this.items.get(key);
    if (!item) return null;
    this.items.delete(key);
    this.items.set(key, item);
    return item.data;
  }

  set(key, data, size) {
    this.delete(key);
    if (size > this.limit) return;
    this.items.set(key, {data, size});
    this.bytes += size;
    while (this.bytes > this.limit) this.delete(this.items.keys().next().value);
  }

  delete(key) {
    this.bytes -= this.items.get(key)?.size || 0;
    this.items.delete(key);
  }
}

const raw = new AudioCache(32 * 1024 ** 2);
const decoded = new AudioCache(128 * 1024 ** 2);
const fetching = new Map(), decoding = new Map(), waiting = [];
let active = 0;

async function limited(job) {
  if (active >= MAX_LOADS) await new Promise(resolve => waiting.push(resolve));
  else active++;
  try { return await job(); }
  finally {
    if (waiting.length) waiting.shift()();
    else active--;
  }
}

function bytes(url) {
  const cached = raw.get(url) || fetching.get(url);
  if (cached) return cached;
  const pending = limited(async () => {
    const response = await fetch(url);
    if (!response.ok) throw new Error("无法读取音轨");
    const data = await response.arrayBuffer();
    raw.set(url, data, data.byteLength);
    return data;
  }).finally(() => fetching.delete(url));
  fetching.set(url, pending);
  return pending;
}

async function bufferFor(url) {
  const cached = decoded.get(url) || decoding.get(url);
  if (cached) return cached;
  const pending = (async () => {
    const data = await bytes(url);
    // decodeAudioData takes ownership. No copy is needed after a cache handoff.
    raw.delete(url);
    const buffer = await limited(() => context.decodeAudioData(data));
    decoded.set(url, buffer, buffer.length * buffer.numberOfChannels * 4);
    return buffer;
  })().finally(() => decoding.delete(url));
  decoding.set(url, pending);
  return pending;
}

function cues(project, from, to) {
  const rows = [];
  for (const track of project.spec.audio?.tracks ?? []) {
    const start = track.start ?? 0, end = Math.min(to, start + track.dur);
    if (track.enabled === false || end <= from || start >= to) continue;
    const {url, audioWindow: pcm} = project.assets[track.assetId] || {};
    if (!url) continue;
    if (track.syncLayerId || track.bandDuck) {
      // Fetch only imminent timeline windows. The server applies the source
      // time map, fades and gain, so the client must not apply them twice.
      const query = new URL(url, location.href).searchParams;
      query.set("fingerprint", project.fingerprint);
      for (let block = Math.floor(Math.max(0, from-start)/8); start+block*8 < end; block++) {
        query.set("block", block);
        const at = start+block*8, base = block ? -.02 : 0;
        rows.push({track:{start, dur:track.dur}, at, end:Math.min(end, at+8), base:block*8+base,
                   url:"/api/synced-audio/"+encodeURIComponent(track.id)+"?"+query});
      }
      continue;
    }
    if (!pcm || !url.startsWith("/media/")) {
      rows.push({track, url, at:start, end, base:0});
      continue;
    }
    const origin = start - (track.mediaStart ?? 0);
    const limit = Math.min(end, origin + pcm.duration);
    const first = Math.max(0, Math.floor((Math.max(from,start) - origin) / pcm.seconds));
    for (let block = first; origin + block * pcm.seconds < limit; block++) {
      const time = block * pcm.seconds;
      const at = Math.max(start, origin + time);
      const until = Math.min(limit, origin + (block + 1) * pcm.seconds);
      if (until > Math.max(from, at)) {
        rows.push({track, url:url.replace("/media/", "/api/audio-window/") + "&block=" + block,
                   at, end:until, base:Math.max(0, time - pcm.guard)});
      }
    }
  }
  return rows.sort((a,b) => a.at - b.at);
}

export function prefetchAudio(project, from) {
  const to = Math.min(project.spec.meta.duration, from + LOOKAHEAD);
  const urls = new Set(cues(project, from, to).map(cue => cue.url));
  for (const url of [...urls].slice(0, MAX_LOADS)) {
    if (!decoded.get(url) && !decoding.has(url)) void Promise.resolve(bytes(url)).catch(() => {});
  }
}

function fade(param, start, end, up, at, length, when) {
  if (end <= start) return;
  const value = t => {
    const fraction = Math.min(1, Math.max(0, (t - start) / (end - start)));
    return up ? fraction : 1 - fraction;
  };
  param.setValueAtTime(value(at), when);
  for (const t of [start, end, at + length]) {
    if (t > at && t <= at + length) param.linearRampToValueAtTime(value(t), when + (t - at));
  }
}

// Linear decibels map to exponential amplitude. Handle late starts and seeks
// inside a ramp, not just playback from the first frame.
function gainCurve(param, track, from, duration, when) {
  const curves = [track.gainEnvelope, track.duckEnvelope].filter(points => points?.length);
  const dbAt = (points, time) => {
    let lo = 0, hi = points.length;
    while (lo < hi) {
      const i = (lo + hi) >>> 1;
      if (points[i].t <= time) lo = i + 1; else hi = i;
    }
    if (!lo || lo === points.length) return points[Math.max(0, lo-1)].db;
    const a = points[lo-1], b = points[lo];
    return a.db + (b.db-a.db) * (time-a.t) / (b.t-a.t);
  };
  const value = t => 10 ** (curves.reduce((db,c) => db + dbAt(c,t), track.gainDb || 0) / 20);
  param.setValueAtTime(value(from), when);
  const times = new Set([from+duration]);
  for (const points of curves) for (const p of points) {
    if (p.t > from && p.t < from+duration) times.add(p.t);
  }
  for (const t of [...times].sort((a,b) => a-b))
    param.exponentialRampToValueAtTime(value(t), when+(t-from));
}

export class PreviewAudio {
  constructor() {
    this.sources = new Set();
  }

  get time() { return context.currentTime; }

  async prepare(project, from) {
    this.stop();
    const to = project.spec.meta.duration;
    const tracks = cues(project, from, to);
    if (!tracks.length) return false;
    this.tracks = tracks;
    try {
      const ready = await resumeContext();
      if (this.tracks !== tracks) return false;
      if (!ready) {
        this.notice = " · 当前静音，点击暂停再播放可启用声音";
        return false;
      }
      await Promise.all(tracks.filter(cue => cue.at < from + PREROLL).map(async cue => {
        try { cue.buffer = await bufferFor(cue.url); }
        catch { cue.failed = true; }
      }));
      if (this.tracks !== tracks) return false;
      if (tracks.some(cue => cue.failed)) this.notice = " · 有音轨无法解码";
      return true;
    } catch {
      if (this.tracks === tracks) this.notice = " · 音频暂不可用";
      return false;
    }
  }

  play(clockStart, from) {
    this.pause();
    this.origin = clockStart - from;
    this.index = 0;
    this.advance(from);
  }

  advance(position) {
    if (this.origin == null) return;
    const generation = this.generation;
    while (this.index < this.tracks.length) {
      const cue = this.tracks[this.index];
      if (cue.at > position + LOOKAHEAD) break;
      this.index++;
      if (cue.failed || cue.end <= position) continue;
      const schedule = buffer => {
        if (generation === this.generation) this.schedule(cue, buffer, position);
      };
      if (cue.buffer) {
        schedule(cue.buffer);
        cue.buffer = null;
      } else {
        void bufferFor(cue.url).then(schedule).catch(() => {
          if (generation === this.generation) this.notice = " · 有音轨无法解码";
        });
      }
    }
  }

  schedule({track, at: cueStart, end: cueEnd, base}, buffer, position) {
    const start = track.start ?? 0, end = start + track.dur;
    // If a file decodes late, skip elapsed samples to stay on the picture.
    const at = Math.max(cueStart, position, context.currentTime - this.origin);
    const offset = Math.max(0, (track.mediaStart ?? 0) + at - start - base);
    const length = Math.min(cueEnd - at, buffer.duration - offset);
    if (length <= 0) return;
    const when = this.origin + at;
    const audio = context.createBufferSource();
    audio.buffer = buffer;
    const gain = context.createGain(), fadeIn = context.createGain(), fadeOut = context.createGain();
    if (track.gainEnvelope?.length || track.duckEnvelope?.length)
      gainCurve(gain.gain, track, at-start, length, when);
    else gain.gain.value = 10 ** ((track.gainDb || 0) / 20);
    fade(fadeIn.gain, start, start + (track.fadeIn ?? 0), true, at, length, when);
    fade(fadeOut.gain, end - (track.fadeOut ?? 0), end, false, at, length, when);
    audio.connect(gain).connect(fadeIn).connect(fadeOut).connect(context.destination);
    audio.onended = () => { audio.disconnect(); this.sources.delete(audio); };
    audio.start(when, offset, length);
    this.sources.add(audio);
  }

  pause() {
    this.origin = null;
    this.generation = {};
    for (const source of this.sources) {
      try { source.stop(); } catch {}
      source.disconnect();
    }
    this.sources.clear();
  }

  stop() {
    this.pause();
    this.tracks = null;
    this.notice = "";
  }
}
