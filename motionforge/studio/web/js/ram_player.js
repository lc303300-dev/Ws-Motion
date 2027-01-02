import { frameCount } from "./media-time.js";
import { PreviewAudio } from "./preview-audio.js";

const CHUNK_FRAMES = 16;
const MAX_CONCURRENT_REQUESTS = 2;
const MAX_BUFFER_FRAMES = 128;
const MAX_BUFFER_BYTES = 128 * 1024 ** 2;
const MAX_BLOB_CACHE_BYTES = 96 * 1024 ** 2;

// In Motion, finish a short composition while idle. Keep the short runway
// for long projects and the cut desk. Never chase evicted frames backwards.
export function warmRange(ranges, from, total, fps, quality, cutting, cursor = from) {
  const short = !cutting && total <= Math.min(600, fps * 20);
  const end = short ? total : Math.min(total, from + Math.min(128, Math.ceil(fps * 4)));
  const chunk = quality === "sharp" ? 8 : Math.min(32, Math.max(16, Math.round(fps / 2)));
  const gap = (start, stop) => {
    for (const [a, b] of ranges) {
      if (b <= start) continue;
      if (a > start) { stop = Math.min(stop, a); break; }
      start = b;
    }
    return start < stop ? [start, Math.min(stop, start + chunk)] : null;
  };
  // The cursor counts past total during the single pass before the playhead.
  const forward = gap(cursor, end);
  return forward || (short && from > 0 ? gap(Math.max(0, cursor - total), from) : null);
}

export class RAMPlayer {
  constructor(paint, status, end) {
    this.paint = paint;
    this.status = status;
    this.end = end;
    this.audio = new PreviewAudio();
    this.blobCache = new Map();
    this.blobBytes = 0;
    this.session = null;
  }

  setProject(project) {
    const key = JSON.stringify([project.projectId, project.revision, project.fingerprint]);
    if (key === this.scope) return false;
    this.scope = key;
    this.blobCache.clear();
    this.blobBytes = 0;
    return true;
  }

  cachedFrame(revision, quality, index) {
    return this.blobCache.get(`${revision}:${quality}:${index}`);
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
    this.setProject(project);
    const fps = project.spec.meta.fps, duration = project.spec.meta.duration;
    const end = frameCount(duration, fps);
    const start = Math.min(end - 1, Math.max(0, Math.round(position * fps)));
    const limits = project.previewQualities?.[quality];
    let frameBudget = MAX_BUFFER_FRAMES;
    if (limits) {
      const { width, height } = project.spec.meta.renderCanvas;
      const scale = Math.min(limits.scale, limits.maxEdge / Math.max(width, height));
      const bytes = 4 * Math.max(1, Math.round(width * scale)) * Math.max(1, Math.round(height * scale));
      frameBudget = Math.min(frameBudget, Math.floor(MAX_BUFFER_BYTES / bytes));
    }
    // One displayed frame and at least one successor, even for large canvases.
    const capacity = Math.max(3, Math.min(frameBudget, Math.max(CHUNK_FRAMES, Math.ceil(fps * 2.5))));
    const preroll = Math.max(2, Math.min(Math.ceil(fps * .5), Math.ceil(capacity / 2)));
    const chunkFrames = quality === "sharp" ? 8 : Math.min(32, Math.max(16, Math.round(fps / 2)));
    const session = { send, fps, duration, end, capacity, preroll, chunkFrames, quality,
      revision: project.revision, position: start, available: start, requested: start,
      bitmaps: new Map(), requests: new Map(), clockStart: null, audio: null };
    this.session = session;
    this.status("正在缓冲预览…");
    this.pump(session);
    this.audio.prepare(project, start / fps).then(audio => {
      if (this.session !== session) return;
      session.audio = audio;
      this.playWhenReady(session);
    });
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
      if (start >= stop) return;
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
    const usingAudio = session.audio;
    session.clock = usingAudio ? () => this.audio.time : () => performance.now() / 1000;
    session.clockStart = session.clock() + (usingAudio ? .04 : 0);
    session.playFrom = session.position;
    if (usingAudio) {
      try { this.audio.play(session.clockStart, session.playFrom / session.fps); }
      catch (error) { this.fail(error.message); return; }
    }
    this.status("RAM 预览播放中" + (this.audio.notice || ""));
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
      if (session.audio) this.audio.advance(index / session.fps);
      this.pump(session);
    }
    if (target >= session.available) {
      this.audio.pause();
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

  fail(message) {
    const { position, fps } = this.session;
    this.stop();
    this.end(position / fps, message);
  }

  stop() {
    cancelAnimationFrame(this.raf);
    this.audio.stop();
    if (this.session) for (const [image] of this.session.bitmaps.values()) image.close();
    this.session = null;
    this.status("");
  }
}
