import { ViewportSocket } from "./ws.js?v=12";

// Use a short-lived viewport so sampling cannot replace a user's pending seek.
export function reviewStrip(host, player) {
  let socket, timer, key, syncTimer, visible = false;
  const observer = new ResizeObserver(() => {
    clearTimeout(timer);
    timer = setTimeout(fill, 160);
  });

  function fill(force = false) {
    const { clientWidth: w, clientHeight: h } = host;
    if (!visible || !w || !h) return;
    const { revision, projectId, fingerprint, spec } = player.project();
    const { renderCanvas, fps } = spec.meta;
    const width = Math.max(24, h * renderCanvas.width / renderCanvas.height);
    const total = player.totalFrames();
    const count = Math.min(total, 64, Math.max(1, Math.round(w / width)));
    const nextKey = JSON.stringify([projectId, revision, fingerprint, total, fps, count]);
    if (!force && key === nextKey) return;
    clearTimeout(syncTimer);
    socket?.close();
    key = nextKey;
    const cells = Array.from({ length: count }, () => {
      const img = new Image();
      img.alt = "";
      return img;
    });
    host.replaceChildren(...cells);
    let i = 0, requestId, retries = 0, failed = false;
    function stale() {
      if (socket !== sampling) return;
      sampling.close();
      socket = null;
      // Keep the key during the grace period so resize cannot retry a stale revision.
      syncTimer = setTimeout(() => {
        key = null;
        if (visible && player.project().projectId === projectId && player.project().revision === revision)
          void player.load("已同步时间轴");
      }, 250);
    }
    function next() {
      if (socket !== sampling) return;
      if (i === count) {
        socket.close();
        socket = null;
        if (failed) key = null;
        return;
      }
      const frame = Math.floor((i + .5) * total / count);
      requestId = sampling.send({ cmd: "seek", revision, t: frame / fps, scale: .5, maxEdge: retries ? 1280 : 640 });
    }
    const sampling = socket = new ViewportSocket({
      project: projectId,
      frame(meta, blob) {
        if (socket !== sampling || meta.requestId !== requestId) return;
        if (meta.revision !== revision) return stale();
        retries = 0;
        const img = cells[i++];
        const url = URL.createObjectURL(blob);
        img.onload = img.onerror = () => URL.revokeObjectURL(url);
        img.src = url;
        next();
      },
      reload: stale,
      status(_, id) {
        if (socket !== sampling || (id != null && id !== requestId)) return;
        if (retries++ >= 1) {
          failed = true;
          retries = 0;
          i++;
        }
        next();
      },
    });
    next();
  }

  return {
    refresh() { fill(true); },
    show(on) {
      visible = on;
      clearTimeout(timer);
      observer.disconnect();
      if (on) {
        observer.observe(host);
        fill();
      } else {
        clearTimeout(syncTimer);
        socket?.close();
        socket = null;
        key = null;
      }
    },
  };
}
