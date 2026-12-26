export const projectId = new URLSearchParams(location.search).get("project");
const projectQuery = projectId === null ? "" : `?${new URLSearchParams({ project: projectId })}`;

export class ViewportSocket {
  constructor({ frame, reload, done, status, proxyReady, project = projectId }) {
    this.query = project == null ? "" : "?" + new URLSearchParams({ project });
    this.handlers = { frame, reload, done, status, proxyReady };
    this.id = 0;
    this.pending = null;
    this.activeSeek = null;
    this.nextSeek = null;
    this.queue = [];
    this.connect();
  }

  close() {
    this.closed = true;
    this.socket.close();
  }

  connect() {
    if (this.closed) return;
    const protocol = location.protocol === "https:" ? "wss" : "ws";
    this.socket = new WebSocket(`${protocol}://${location.host}/ws/viewport${this.query}`);
    this.socket.binaryType = "arraybuffer";
    this.socket.addEventListener("open", () => {
      for (const payload of this.queue) this.socket.send(payload);
      this.queue = [];
    });
    this.socket.addEventListener("close", () => {
      if (this.closed) return;
      this.pending = null;
      this.activeSeek = null;
      this.nextSeek = null;
      this.handlers.status("预览连接已断开，正在重连");
      setTimeout(() => this.connect(), 450);
    });
    this.socket.addEventListener("message", ({ data }) => {
      if (this.closed) return;
      if (typeof data === "string") {
        const message = JSON.parse(data);
        if (message.type === "frame") this.pending = message;
        else if (message.type === "reload") this.handlers.reload(message);
        else if (message.type === "ram_done") this.handlers.done(message);
        else if (message.type === "proxy_ready") this.handlers.proxyReady?.(message);
        else if (message.type === "error") {
          this.finishSeek(message.requestId);
          this.handlers.status(message.detail, message.requestId);
        }
      } else if (this.pending) {
        const metadata = this.pending;
        this.pending = null;
        if (!metadata.ram) this.finishSeek(metadata.requestId);
        this.handlers.frame(metadata, new Blob([data], { type: metadata.mime }));
      }
    });
  }

  finishSeek(requestId) {
    if (requestId !== this.activeSeek) return;
    const next = this.nextSeek;
    this.activeSeek = null;
    this.nextSeek = null;
    if (next && this.socket.readyState === WebSocket.OPEN) {
      this.activeSeek = next.requestId;
      this.socket.send(next.message);
    }
  }

  send(data) {
    const requestId = ++this.id;
    const message = JSON.stringify({ ...data, requestId });
    if (this.socket.readyState === WebSocket.OPEN) {
      // During a scrub only the latest unsent position can reach the canvas.
      // Never discard playback ranges or queue a chain of obsolete seeks.
      if (data.cmd === "seek" || data.cmd === "preview_patch") {
        if (this.activeSeek !== null) {
          this.nextSeek = { requestId, message };
          return requestId;
        }
        this.activeSeek = requestId;
      }
      this.socket.send(message);
    } else {
      if (data.cmd === "seek") this.queue = [];
      this.queue.push(message);
    }
    return requestId;
  }
}

export async function api(path, data, project = projectId) {
  const query = project === null ? "" : `?${new URLSearchParams({ project })}`;
  const response = await fetch(`/api/${path}${query}`, data === undefined ? { cache: "no-store" } : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data),
  });
  return readResponse(response);
}

export async function uploadAsset(file, revision, start) {
  const query = new URLSearchParams(projectQuery);
  query.set("filename", file.name);
  query.set("revision", revision);
  query.set("start", start);
  return readResponse(await fetch(`/api/assets/import?${query}`, {
    method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: file,
  }));
}

async function readResponse(response) {
  const result = await response.json();
  if (!response.ok) {
    const error = new Error(typeof result.detail === "string" ? result.detail : JSON.stringify(result.detail));
    error.status = response.status;
    throw error;
  }
  return result;
}
