import { composeSize } from "./compose-size.js?v=1";

export function motionComposer(api, context, selection) {
  const form = document.getElementById("motion-message");
  const field = document.getElementById("motion-text");
  const send = document.getElementById("motion-send");
  const copy = document.getElementById("agent-context");
  const status = document.getElementById("motion-receipt");
  let key, destination = "", busy = false, composing = false, timer;
  let pending, poll, cutContext;
  let lastStatus = "";

  const resize = composeSize(field);

  function notifyReview(project) {
    try { localStorage.setItem("motion.history." + project, String(Date.now())); } catch {}
  }

  function storageKey() { return "motion.receipt." + key + "." + destination; }
  function watch(receipt) {
    clearTimeout(poll);
    pending = receipt;
    try {
      if (receipt) sessionStorage.setItem(storageKey(), JSON.stringify(receipt));
      else sessionStorage.removeItem(storageKey());
    } catch { /* Session storage is optional. */ }
    if (!receipt) return;
    const { token, start } = receipt;
    const check = async () => {
      if (pending !== receipt) return;
      let state, unavailable = false;
      try {
        state = (await api("motion/receipt/" + token, undefined, key)).state;
      } catch (error) { unavailable = error.status === 404; }
      if (pending !== receipt) return;
      const elapsed = Date.now() - start;
      if (state === "received" || state === "failed" || unavailable || elapsed >= 900000) {
        watch(null);
        notifyReview(key);
        lastStatus = state === "received" ? "已回复 ✓" : state === "failed" ? "发送失败，请查看审阅页。" : "请查看审阅记录";
        tell(lastStatus, state !== "received", 0);
        return;
      }
      poll = setTimeout(check, elapsed < 15000 ? 1000 : 5000);
    };
    lastStatus = "修改中...";
    tell(lastStatus, false, 0);
    poll = setTimeout(check, 800);
  }

  function tell(message = "", error = false, duration = 3000) {
    clearTimeout(timer);
    status.hidden = !message;
    status.textContent = message;
    field.title = message;
    status.classList.toggle("error", error);
    if (message && !error && duration) timer = setTimeout(() => tell(lastStatus, false, 0), duration);
  }
  function update() {
    resize();
    field.readOnly = busy;
    send.disabled = !destination || busy || composing || !field.value.trim();
    copy.disabled = !key || busy;
  }
  async function connect(project, force = false) {
    if (!force && key === project) return;
    clearTimeout(poll);
    pending = null;
    lastStatus = "";
    if (key !== project) field.value = "";
    key = project;
    destination = "";
    field.disabled = !key;
    tell();
    update();
    if (!key) return;
    try {
      const result = await api("motion/message", undefined, project);
      if (project !== key) return;
      destination = result.destination;
      cutContext = result.cutContext;
      if (!destination) tell("此版本尚未绑定对话，可先复制给 Agent。", true);
      else if (!busy && !pending) {
        try {
          const saved = JSON.parse(sessionStorage.getItem(storageKey()));
          if (/^[a-f0-9]{32}$/.test(saved?.token) && Date.now() - saved.start < 900000) watch(saved);
        } catch { /* No usable saved receipt. */ }
      }
    } catch {
      if (project === key) tell("暂时无法连接对话，可先复制给 Agent。", true);
    }
    update();
  }
  field.onfocus = () => { if (!destination && !busy) void connect(key, true); };
  field.oninput = update;
  field.oncompositionstart = () => { composing = true; update(); };
  field.oncompositionend = () => { composing = false; update(); };
  field.onkeydown = event => {
    if (event.key !== "Enter" || event.shiftKey || event.isComposing || composing || event.keyCode === 229) return;
    event.preventDefault();
    if (!event.repeat && !send.disabled) form.requestSubmit();
  };
  copy.onclick = async () => {
    const text = [context(), field.value.trim()].filter(Boolean).join("\n");
    try {
      await navigator.clipboard.writeText(text);
      tell("已复制");
    } catch { window.prompt("复制给 Agent", text); }
  };
  form.onsubmit = async event => {
    event.preventDefault();
    const text = field.value.trim(), project = key;
    if (!text || send.disabled || busy || !destination) return;
    const body = { text, destination, ...selection() };
    // A running Studio may still be serving the old API until its next restart.
    if (body.cut && !cutContext) {
      const {source, selected} = body.cut;
      body.text += "\n\n【剪辑】" + [source, selected.length && "选中片段 " + selected.join("、")].filter(Boolean).join(" · ");
      if (body.text.length > 4000) return tell("消息和选段合计超过 4000 字，请精简后再发。", true);
      delete body.cut;
    }
    watch(null);
    lastStatus = "";
    busy = true;
    update();
    tell("修改中...", false, 0);
    try {
      const result = await api("motion/message", body, project);
      if (key !== project) return;
      if (!result.queued) throw Error("未收到入队回执，请核对对话。");
      field.value = "";
      notifyReview(project);
      if (result.receipt) watch({ token: result.receipt, start: Date.now() });
      else tell("已入队，暂无回执");
    } catch (error) {
      if (key !== project) return;
      notifyReview(project);
      if (error.status === 409) await connect(project, true);
      tell(error.message || "发送失败，已保留消息。", true);
    } finally {
      busy = false;
      update();
    }
  };
  return { connect };
}
