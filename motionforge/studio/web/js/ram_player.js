const CHUNK_FRAMES = 16;
const MAX_CONCURRENT_REQUESTS = 2;
const MAX_BUFFER_FRAMES = 128;
const MAX_BUFFER_BYTES = 128 * 1024 ** 2;
const MAX_BLOB_CACHE_BYTES = 96 * 1024 ** 2;
const sharedAudioBytes = new Map();

export function fetchAudioBytes(url) {
  let pending = sharedAudioBytes.get(url);
  if (!pending) {
    pending = fetch(url).then(response => {
      if (!response.ok) throw new Error("无法读取音轨");
      return response.arrayBuffer();
    });
    sharedAudioBytes.set(url, pending);
    pending.catch(() => sharedAudioBytes.delete(url));
  }
  return pending;
}

export class RAMPlayer {
  constructor(paint, status, end) {
    this.paint = paint;
    this.status = status;
    this.end = end;
    this.audioCache = new Map();
    this.blobCache = new Map();
    this.blobBytes = 0;
    this.session = null;
    this.sources = [];
  }

  _cacheBlob(revision, quality, index, meta, blob) {
    if (revision == null || !quality || !Number.isInteger(index)) return;
    const key = `${revision}:${quality}:${index}`;
    const prev = this.blobCache.get(key);
    if (prev) {
      this.blobBytes -= prev.size;
      this.blobCache.delete(key);
    }
    this.blobCache.set(key, { blob, meta, size: blob.size });
    this.blobBytes += blob.size;
    while (this.blobBytes > MAX_BLOB_CACHE_BYTES && this.blobCache.size > 0) {
      const [oldestKey, oldest] = this.blobCache.entries().next().value;
      this.blobCache.delete(oldestKey);
      this.blobBytes -= oldest.size;
    }
  }

  begin(send, project, position, quality) {
    this.stop();
    const fps = project.spec.meta.fps, duration = project.spec.meta.duration;
    const end = Math.ceil(duration * fps - 1e-9);
    const start = Math.min(end - 1, Math.max(0, Math.round(position * fps)));
    const limits = project.previewQualities?.[quality];
    let frameBudget = MAX_BUFFER_FRAMES;
    if (limits) {
      const { width, height } = project.spec.meta.renderCanvas;
      const scale = Math.min(limits.scale, limits.maxEdge / Math.max(width, height));
      const bytes = 4 * Math.max(1, Math.round(width * scale)) * Math.max(1, Math.round(height * scale));
      frameBudget = Math.min(frameBudget, Math.floor(MAX_BUFFER_BYTES / bytes));
    }
    const capacity = Math.min(frameBudget, Math.max(CHUNK_FRAMES, Math.ceil(fps * 2.5)));
    const preroll = Math.min(Math.ceil(fps * .5), Math.ceil(capacity / 2));
    const chunkFrames = quality === "sharp" ? 8 : Math.min(32, Math.max(16, Math.round(fps / 2)));
    const session = { send, fps, duration, end, capacity, preroll, chunkFrames, quality,
      revision: project.revision, position: start, available: start, requested: start,
      bitmaps: new Map(), requests: new Map(), clockStart: null, audio: null };
    this.session = session;
    this.status("正在缓冲预览…");
    this.pump(session);
    this.prepareAudio(project).then(audio => {
      if (this.session !== session) return;
      session.audio = audio;
      this.playWhenReady(session);
    });
  }

  prefetchAudio(project) {
    const tracks = project?.spec?.audio?.tracks?.filter(track => track.enabled !== false) ?? [];
    for (const track of tracks) {
      const url = project.assets[track.assetId]?.url;
      if (url && !this.audioCache.has(url)) void fetchAudioBytes(url).catch(() => {});
    }
  }

  async prepareAudio(project) {
    if (!project.spec.audio?.tracks?.some(track => track.enabled !== false)) return [];
    try {
      const context = this.context ??= new AudioContext();
      await context.resume();
      return await this.audio(project);
    } catch { return []; }
  }

  async audio(project) {
    const tracks = project.spec.audio?.tracks?.filter(track => track.enabled !== false) ?? [];
    return (await Promise.all(tracks.map(async track => {
      const url = project.assets[track.assetId]?.url;
      if (!url) return null;
      if (!this.audioCache.has(url)) {
        const loading = fetchAudioBytes(url).then(data => this.context.decodeAudioData(data.slice(0)));
        this.audioCache.set(url, loading);
        loading.catch(() => this.audioCache.delete(url));
      }
      try { return [track, await this.audioCache.get(url)]; }
      catch { return null; }
    }))).filter(Boolean);
  }

  _advance(session) {
    while (session.available < session.end && session.bitmaps.has(session.available)) {
      session.available++;
    }
    this.playWhenReady(session);
    this.pump(session);
  }

  pump(session) {
    while (session.requests.size < MAX_CONCURRENT_REQUESTS) {
      const start = session.requested;
      const stop = Math.min(session.end, start + session.chunkFrames, session.position + session.capacity);
      if (start === stop) return;
      if (stop - start < session.chunkFrames && stop < session.end && start - session.position > session.preroll) return;

      const cached = [];
      for (let idx = start; idx < stop; idx++) {
        const key = `${session.revision}:${session.quality}:${idx}`;
        const hit = this.blobCache.get(key);
        if (!hit) break;
        this.blobCache.delete(key);
        this.blobCache.set(key, hit);
        cached.push([idx, hit]);
      }
      if (cached.length > 0) {
        const hitStop = start + cached.length;
        const localId = `local:${start}`;
        session.requested = hitStop;
        const batch = { id: localId, start, stop: hitStop, pending: new Map() };
        session.requests.set(localId, batch);
        Promise.all(cached.map(([idx, hit]) =>
          createImageBitmap(hit.blob).then(image => {
            if (this.session !== session) image.close();
            else session.bitmaps.set(idx, [image, hit.meta]);
          })
        )).then(() => {
          if (this.session !== session || session.requests.get(localId) !== batch) return;
          session.requests.delete(localId);
          this._advance(session);
        }).catch(error => {
          if (this.session === session) this.fail(error.message);
        });
        continue;
      }

      session.requested = stop;
      const id = session.send({ cmd: "ram_preview", frameStart: start, frameEnd: stop, quality: session.quality });
      session.requests.set(id, { id, start, stop, pending: new Map() });
    }
  }

  accept(meta, blob, quality) {
    this._cacheBlob(meta.revision, quality || this.session?.quality, meta.frameIndex, meta, blob);
    const session = this.session, batch = session?.requests.get(meta.requestId);
    if (!batch) return;
    const index = meta.frameIndex;
    if (!Number.isInteger(index) || index < batch.start || index >= batch.stop || batch.pending.has(index)) {
      this.fail("预览返回了无效帧");
      return;
    }
    batch.pending.set(index, createImageBitmap(blob).then(image => {
      if (this.session !== session) image.close();
      else session.bitmaps.set(index, [image, meta]);
    }).catch(error => {
      if (this.session === session) this.fail(error.message);
    }));
  }

  async done(message) {
    const session = this.session, batch = session?.requests.get(message.requestId);
    if (!batch) return;
    if (batch.pending.size !== batch.stop - batch.start) {
      this.fail("预览缓冲缺少帧");
      return;
    }
    await Promise.all(batch.pending.values());
    if (this.session !== session || session.requests.get(message.requestId) !== batch) return;
    session.requests.delete(message.requestId);
    this._advance(session);
  }

  playWhenReady(session) {
    const queued = session.available - session.position;
    if (session.clockStart !== null || session.audio === null
        || queued < Math.min(session.preroll, session.end - session.position)) return;
    const usingAudio = session.audio.length > 0 && this.context?.state === "running";
    session.clock = usingAudio ? () => this.context.currentTime : () => performance.now() / 1000;
    session.clockStart = session.clock() + (usingAudio ? .04 : 0);
    session.playFrom = session.position;
    if (usingAudio) {
      try { this.schedule(session.audio, session.clockStart, session.playFrom / session.fps, session.duration); }
      catch (error) { this.fail(error.message); return; }
    }
    this.status("RAM 预览播放中");
    this.raf = requestAnimationFrame(() => this.tick(session));
  }

  tick(session) {
    if (this.session !== session) return;
    const elapsed = Math.max(0, session.clock() - session.clockStart);
    const target = Math.min(session.end - 1, session.playFrom + Math.floor(elapsed * session.fps));
    const index = Math.min(target, session.available - 1);
    if (session.lastPainted !== index) {
      this.paint(...session.bitmaps.get(index));
      session.lastPainted = index;
      for (let past = session.position; past < index; past++) {
        session.bitmaps.get(past)[0].close();
        session.bitmaps.delete(past);
      }
      session.position = index;
      this.pump(session);
    }
    if (target >= session.available) {
      this.stopAudio();
      session.clockStart = null;
      this.status("正在补充预览缓冲…");
      return;
    }
    if (elapsed >= session.duration - session.playFrom / session.fps) {
      this.stop();
      this.end(index / session.fps);
      return;
    }
    this.raf = requestAnimationFrame(() => this.tick(session));
  }

  schedule(tracks, start, from, to) {
    const context = this.context;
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
        const first = curve(at), last = curve(at + length);
        param.setValueAtTime(up ? first : 1 - first, when);
        for (const time of [fadeStart, fadeEnd, at + length]) if (time > at && time <= at + length) {
          const value = curve(time);
          param.linearRampToValueAtTime(up ? value : 1 - value, when + time - at);
        }
      };
      schedule(fadeIn.gain, trackStart, trackStart + (track.fadeIn ?? 0), true);
      schedule(fadeOut.gain, trackEnd - (track.fadeOut ?? 0), trackEnd, false);
      audio.connect(gain).connect(fadeIn).connect(fadeOut).connect(context.destination);
      audio.start(when, offset, length);
      this.sources.push(audio);
    }
  }

  stopAudio() {
    for (const source of this.sources) source.stop();
    this.sources = [];
  }

  fail(message) {
    const { position, fps } = this.session;
    this.stop();
    this.end(position / fps, message);
  }

  stop() {
    cancelAnimationFrame(this.raf);
    this.stopAudio();
    if (this.session) for (const [image] of this.session.bitmaps.values()) image.close();
    this.session = null;
    this.status("");
  }
}
