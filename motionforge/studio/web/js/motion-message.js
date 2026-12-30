import { composeSize } from "./compose-size.js";
import { showConnection } from "./conversation.js";

export function motionComposer(api, context, selection) {
  const form = document.getElementById("motion-message");
  const field = document.getElementById("motion-text");
  const send = document.getElementById("motion-send");
  const copy = document.getElementById("agent-context");
  const status = document.getElementById("motion-receipt");
  let key, destination = "", busy = false, composing = false, timer, generation = 0;
  let pending, poll, cutContext, requestReceipts, draftTarget;
  let lastStatus = "";

  const resize = composeSize(field);

  function notifyReview(project) {
    try { localStorage.setItem("motion.history." + project, String(Date.now())); } catch {}
  }

  function storageKey(project = key, target = destination) { return "motion.receipt." + project + "." + target; }
  function storeReceipt(id, receipt) {
    try {
      if (receipt) sessionStorage.setItem(id, JSON.stringify(receipt));
      else sessionStorage.removeItem(id);
    } catch { /* The current tab can poll without storage. */ }
  }
  function rememberDraft() {
    if (!key) return;
    if (!field.value.trim()) draftTarget = undefined;
    else draftTarget ??= destination;
    try {
      const id = "motion.draft." + key;
      const recipient = "motion.draftTarget." + key;
      if (field.value) sessionStorage.setItem(id, field.value);
      else sessionStorage.removeItem(id);
      if (draftTarget != null) sessionStorage.setItem(recipient, draftTarget);
      else sessionStorage.removeItem(recipient);
    } catch { /* The open editor still owns this draft. */ }
  }
  function switched() {
    return destination && field.value.trim() && draftTarget != null && draftTarget !== destination;
  }
  function watch(receipt) {
    clearTimeout(poll);
    pending = receipt;
    storeReceipt(storageKey(), receipt);
    update();
    if (!receipt) return;
    const { token, start } = receipt;
    const check = async () => {
      if (pending !== receipt) return;
      let state, received = false, unavailable = false, deliveryUncertain = false;
      try {
        ({state, received, deliveryUncertain} = await api("motion/receipt/" + token, undefined, key));
      } catch (error) { unavailable = error.status === 404; }
      if (pending !== receipt) return;
      const elapsed = Date.now() - start;
      if (receipt.draft) {
        if (state === "queued" || state === "received") {
          if (field.value === receipt.draft) {
            field.value = "";
            rememberDraft();
          }
          delete receipt.draft;
          storeReceipt(storageKey(), receipt);
          notifyReview(key);
          update();
        } else if (state !== "failed" || deliveryUncertain) {
          if (elapsed < (unavailable ? 5000 : 30000)) {
            poll = setTimeout(check, 1000);
            return;
          }
          if (!receipt.uncertain) {
            receipt.uncertain = true;
            storeReceipt(storageKey(), receipt);
            update();
          }
          tell("尚未确认送达，已保留草稿。重发前请核对接收对话。", true, 0);
          if (elapsed < 900000) poll = setTimeout(check, 5000);
          return;
        }
      }
      if (state === "received" || state === "failed" || unavailable || elapsed >= 900000) {
        watch(null);
        notifyReview(key);
        lastStatus = state === "received" ? "已回复 ✓" : state === "failed" ? "发送失败，请查看审阅页。" : "请查看审阅记录";
        tell(lastStatus, state !== "received", 0);
        return;
      }
      const message = received ? "Agent 已读，等待回复…" : receipt.notice ||
        (elapsed > 45000 ? "已入队，等待接收。可检查 Agent 连接。" : "已入队，等待 Agent 接收…");
      if (message !== lastStatus) tell(lastStatus = message, false, 0);
      poll = setTimeout(check, elapsed < 15000 ? 1000 : 5000);
    };
    lastStatus = receipt.draft ? "正在核对发送回执…" : receipt.notice || "已入队，等待 Agent 接收…";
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
    send.disabled = !key || busy || composing || !field.value.trim() ||
      Boolean(pending?.draft && !pending.uncertain && field.value === pending.draft);
    send.title = switched() ? "先核对接收对话，保留输入内容" : destination ? "发送给 Agent · Enter" : "先连接 Agent，保留输入内容";
    send.setAttribute("aria-label", switched() ? "核对接收对话" : destination ? "发送给 Agent" : "连接 Agent");
    copy.disabled = !key || busy;
  }
  async function connect(project, force = false, confirmed) {
    if (!force && key === project) return;
    const serial = ++generation;
    clearTimeout(poll);
    pending = null;
    lastStatus = "";
    if (key !== project) {
      rememberDraft();
      field.value = "";
      draftTarget = undefined;
      try {
        if (project) field.value = sessionStorage.getItem("motion.draft." + project) || "";
        if (field.value) draftTarget = sessionStorage.getItem("motion.draftTarget." + project);
      } catch {}
    }
    key = project;
    destination = "";
    field.disabled = !key;
    tell();
    update();
    if (!key) return;
    try {
      const result = await api("motion/message", undefined, project);
      if (project !== key || serial !== generation) return;
      destination = result.destination;
      cutContext = result.cutContext;
      requestReceipts = result.requestReceipts;
      // A selection in this tab confirms the new recipient. A passive
      // refresh or another tab changing a shared binding never does.
      if (field.value.trim() && (confirmed === destination || draftTarget == null)) {
        draftTarget = destination;
        rememberDraft();
      }
      if (!destination) tell("点「连接 Agent」选择对话", false, 0);
      else if (switched()) tell("对话已变化，请先核对草稿的接收人。", true, 0);
      else if (!busy && !pending) {
        try {
          const saved = JSON.parse(sessionStorage.getItem(storageKey()));
          if (/^[a-f0-9]{32}$/.test(saved?.token) && (saved.draft || Date.now() - saved.start < 900000)) watch(saved);
        } catch { /* No usable saved receipt. */ }
      }
    } catch {
      if (serial !== generation) return;
      if (project === key) tell("连接失败，可重连或复制消息。", true);
    }
    showConnection(destination, key);
    update();
  }
  field.onfocus = () => { if (!destination && !busy) void connect(key, true); };
  field.oninput = () => { rememberDraft(); update(); };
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
    if (!text || send.disabled || busy) return;
    if (!destination || switched()) return document.querySelector("[data-agent-connect]").click();
    if (pending?.draft?.trim() === text &&
        !window.confirm("上次发送可能已入队。已核对接收对话并确认需要重发吗？")) return;
    const body = { text, destination, ...selection() };
    // A running Studio may still be serving the old API until its next restart.
    if (body.cut && !cutContext) {
      const {source, selected} = body.cut;
      body.text += "\n\n【剪辑】" + [source, selected.length && "选中片段 " + selected.join("、")].filter(Boolean).join(" · ");
      if (body.text.length > 4000) return tell("消息和选段合计超过 4000 字，请精简后再发。", true);
      delete body.cut;
    }
    watch(null);
    const storage = storageKey(), originalDraft = field.value;
    let submitted;
    if (requestReceipts && crypto.randomUUID) {
      body.requestId = crypto.randomUUID().replaceAll("-", "");
      submitted = { token: body.requestId, start: Date.now(), draft: originalDraft };
      storeReceipt(storage, submitted);
    }
    lastStatus = "";
    busy = true;
    update();
    tell("正在投递…", false, 0);
    try {
      const result = await api("motion/message", body, project);
      if (!result.queued) throw Error("未收到入队回执，请核对对话。");
      const receipt = result.receipt && { token: result.receipt, start: Date.now(), notice: result.notice };
      storeReceipt(storage, receipt);
      notifyReview(project);
      if (storage !== storageKey()) {
        try {
          const id = "motion.draft." + project;
          const target = "motion.draftTarget." + project;
          if (sessionStorage.getItem(id) === originalDraft && sessionStorage.getItem(target) === body.destination) {
            sessionStorage.removeItem(id);
            sessionStorage.removeItem(target);
          }
        } catch {}
        return;
      }
      if (field.value === originalDraft) { field.value = ""; rememberDraft(); }
      if (receipt) watch(receipt);
      else tell("已入队，暂无回执");
    } catch (error) {
      if (submitted && (!error.status || [500,502,504].includes(error.status))) {
        if (storage === storageKey()) watch(submitted);
        return;
      }
      storeReceipt(storage, null);
      if (storage !== storageKey()) return;
      notifyReview(project);
      if (error.status === 409) await connect(project, true);
      tell(error.message || "发送失败，已保留消息。", true);
    } finally {
      busy = false;
      update();
    }
  };
  return { connect, get destination() { return destination; } };
}
