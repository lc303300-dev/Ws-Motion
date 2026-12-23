// The server assigns a fresh identity on each connection. No page state is persisted.
export function connectAgent(read, execute) {
  let socket, identity, previous, seq = 0, last = 0, suspended = false;
  const seen = new Set();
  function report(ack) {
    if (!identity || socket?.readyState !== WebSocket.OPEN) return;
    const snapshot = read();
    if (!snapshot || snapshot.projectId !== identity.projectId) return socket.close();
    const {projectId, ...data} = snapshot;
    const serialized = JSON.stringify(data);
    if (ack || previous !== serialized) ++seq;
    else if (Date.now() - last < 1500) return;
    previous = serialized;
    last = Date.now();
    socket.send(JSON.stringify({state:{...data, seq}, ...ack}));
  }
  function tick() {
    if (suspended) return;
    if (socket) return report();
    const snapshot = read();
    if (!snapshot) return;
    const url = new URL("/ws/agent", location.href);
    url.protocol = location.protocol === "https:" ? "wss:" : "ws:";
    url.searchParams.set("project", snapshot.projectId);
    const ws = socket = new WebSocket(url);
    ws.onclose = () => {
      identity = previous = null;
      seen.clear();
      setTimeout(() => { socket = null; }, 1200);
    };
    ws.onmessage = async event => {
      const cmd = JSON.parse(event.data);
      if (!identity) {
        identity = cmd;
        report();
        return;
      }
      const ack = {commandId:cmd.commandId, ok:false};
      try {
        const now = read();
        const {projectId, ...data} = now;
        // Playback advances between reports. Pause still requires the latest
        // published sequence and unchanged document, selection and controls.
        if (cmd.op === "pause" && data.playing) data.frame = JSON.parse(previous).frame;
        if (cmd.sessionId !== identity.sessionId || cmd.projectId !== projectId ||
            cmd.seq !== seq || Date.now() >= cmd.expiresAt || seen.has(cmd.commandId) ||
            previous !== JSON.stringify(data)) throw Error("stale or duplicate command");
        if (now.busy) throw Error("page busy");
        seen.add(cmd.commandId);
        if (seen.size > 512) seen.delete(seen.values().next().value);
        await execute(cmd);
        ack.ok = true;
      } catch (error) { ack.reason = error.message; }
      if (socket === ws) report(ack);
    };
  }
  addEventListener("pagehide", () => { suspended = true; socket?.close(); });
  addEventListener("pageshow", () => { suspended = false; });
  setInterval(tick, 200);
}
