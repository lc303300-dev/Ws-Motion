export class RAMPlayer {
  constructor(paint, status, end) {
    this.paint = paint;
    this.status = status;
    this.end = end;
    this.audioCache = new Map();
    this.session = null;
    this.sources = [];
  }

  begin(send, project, position) {
    this.stop();
    const context = this.context ??= new AudioContext();
    const resumed = context.resume();
    const fps = project.spec.meta.fps, duration = project.spec.meta.duration;
    const start = Math.floor(position * fps) / fps;
    const stop = Math.min(duration, start + 6);
    const id = send({ cmd: "ram_preview", tStart: start, tEnd: stop, scale: .5 });
    this.session = { id, start, stop, fps, bitmaps: new Map(), pending: [], project, stopRequested: false };
    this.session.audio = resumed.then(() => this.audio(project)).catch(() => []);
    this.status("正在缓冲…");
  }

  async audio(project) {
    const tracks = project.spec.audio?.tracks?.filter(track => track.enabled !== false) ?? [];
    return (await Promise.all(tracks.map(async track => {
      const url = project.assets[track.assetId]?.url;
      if (!url) return null;
      if (!this.audioCache.has(url)) {
        const loading = fetch(url).then(response => {
          if (!response.ok) throw new Error("无法读取音轨");
          return response.arrayBuffer();
        }).then(data => this.context.decodeAudioData(data));
        this.audioCache.set(url, loading);
        loading.catch(() => this.audioCache.delete(url));
      }
      try { return [track, await this.audioCache.get(url)]; }
      catch { return null; }
    }))).filter(Boolean);
  }

  accept(meta, blob) {
    const session = this.session;
    if (!session || session.id !== meta.requestId) return;
    const index = Math.round((meta.t - session.start) * session.fps);
    session.pending.push(createImageBitmap(blob).then(image => {
      if (this.session !== session) image.close();
      else session.bitmaps.set(index, [image, meta]);
    }));
    if (index % 12 === 0) this.status(`正在缓冲 ${index + 1} 帧`);
  }

  async done(message) {
    const session = this.session;
    if (session?.id !== message.requestId) return;
    try {
      const [, audio] = await Promise.all([Promise.all(session.pending), session.audio]);
      if (session !== this.session) return;
      this.status(`${session.bitmaps.size} 帧 · RAM 预览`);
      const start = this.context.currentTime + .06;
      session.audioStart = start;
      this.schedule(audio, start, session.start, session.stop);
      const tick = () => {
        if (session !== this.session) return;
        const elapsed = this.context.currentTime - start;
        if (elapsed >= session.stop - session.start) {
          const final = session.stop >= session.project.spec.meta.duration ? session.start : session.stop;
          this.stop();
          this.end(final);
          return;
        }
        const index = Math.max(0, Math.floor(elapsed * session.fps));
        const frame = session.bitmaps.get(index);
        if (frame && index !== session.lastIndex) {
          session.lastIndex = index;
          this.paint(...frame);
        }
        this.raf = requestAnimationFrame(tick);
      };
      this.raf = requestAnimationFrame(tick);
    } catch (error) {
      if (session !== this.session) return;
      this.stop();
      this.status(error.message);
    }
  }

  schedule(tracks, start, from, to) {
    const context = this.context;
    for (const [track, buffer] of tracks) {
      const at = Math.max(from, track.start), end = Math.min(to, track.start + track.dur);
      const offset = (track.mediaStart || 0) + at - track.start;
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
      schedule(fadeIn.gain, track.start, track.start + (track.fadeIn || 0), true);
      schedule(fadeOut.gain, track.start + track.dur - (track.fadeOut || 0), track.start + track.dur, false);
      audio.connect(gain).connect(fadeIn).connect(fadeOut).connect(context.destination);
      audio.start(when, offset, length);
      this.sources.push(audio);
    }
  }

  stop() {
    cancelAnimationFrame(this.raf);
    for (const source of this.sources) source.stop();
    this.sources = [];
    if (this.session) for (const [image] of this.session.bitmaps.values()) image.close();
    this.session = null;
    this.status("");
  }
}
