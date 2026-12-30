// A binding is local to a project version. Only the server handles Codex IDs.
const buttons = () => document.querySelectorAll("[data-agent-connect]");
const syncKey = "motion.agent.binding";

let lastCheck, openPicker, retryTimer;
const draftChecks = new WeakMap();
const retryDelays = [3000, 8000, 20000];

export const connectionEvents = new EventTarget();

export function connectionHealth(project, destination) {
  if (project && destination && lastCheck?.project === project && lastCheck.destination === destination)
    return lastCheck.health;
}

function display(destination, health) {
  for (const button of buttons()) {
    button.disabled = false;
    button.dataset.bound = String(Boolean(destination));
    button.dataset.health = !destination ? "none" : !health ? "checking" : health.healthy ? "ready" : "offline";
    button.textContent = !destination ? "连接 Agent" : !health ? "Agent 已绑定"
      : health.healthy ? "Agent 已连接" : "Agent 需重连";
    button.setAttribute("aria-label", button.textContent + (health?.title ? " · " + health.title : ""));
    button.title = !destination ? "在本机 Codex 中选择接收对话"
      : health?.problem || [health?.title, "检查连接、切换或断开接收对话"].filter(Boolean).join(" · ");
  }
  for (const button of document.querySelectorAll(".agent-link")) draftChecks.get(button)?.();
  connectionEvents.dispatchEvent(new Event("change"));
}

export function showConnection(destination, project, recheck = false) {
  if (recheck) lastCheck = null;
  if (!destination || !project) {
    clearTimeout(retryTimer);
    lastCheck = null;
    display(destination);
    return;
  }
  if (lastCheck?.destination === destination && lastCheck.project === project &&
      Date.now() - lastCheck.start < (lastCheck.health?.healthy ? 60000 : 10000)) {
    display(destination, lastCheck.health);
    return;
  }
  probe(destination, project, 0);
}

function probe(destination, project, attempt) {
  clearTimeout(retryTimer);
  const previous = connectionHealth(project, destination);
  const check = lastCheck = { destination, project, start: Date.now(), health: previous };
  display(destination, previous);
  function receive(health, retry = true) {
    if (lastCheck !== check) return;
    check.health = health;
    display(destination, health);
    if (retry && !health.healthy && attempt < retryDelays.length) {
      retryTimer = setTimeout(() => {
        if (check === lastCheck && !document.hidden) probe(destination, project, attempt + 1);
      }, retryDelays[attempt]);
    }
  }
  // Only probe the same saved queue. Never replay a possibly delivered message.
  fetch("/api/agent/health?" + new URLSearchParams({project}), {
    method: "POST", signal: AbortSignal.timeout?.(20000)
  })
    .then(async response => {
      if (lastCheck !== check) return;
      if (response.status === 404) {
        receive({healthy:false, problem:"当前 Studio 或工程不支持连接检查。"}, false);
        return;
      }
      const info = await response.json();
      if (info.destination === destination) receive(info);
      else receive({healthy:false, problem:info.detail || "接收对话已变化，请重新核对。"}, !response.ok);
    }).catch(() => {
      receive({healthy:false, problem:"无法连接本机 Studio，请检查服务。"});
    });
}

addEventListener("focus", () => {
  if (lastCheck) showConnection(lastCheck.destination, lastCheck.project);
});

function element(tag, text, className) {
  const el = document.createElement(tag);
  if (text) el.textContent = text;
  if (className) el.className = className;
  return el;
}

// A running editor keeps its draft and never sends on connection. Only a
// choice made here may retarget it. Cross-tab changes still require review.
function connectionButton(read, selected) {
  const button = element("button", "连接 Agent", "agent-link");
  button.type = "button";
  button.title = "核对接收对话，保留当前输入";
  button.onclick = () => {
    const key = read().project;
    openPicker?.((project, target) => {
      const current = read();
      if (button.isConnected && key === project && project === current.project && target === current.destination) {
        selected(target);
      }
    });
  };
  return button;
}

export function draftRecipient(read, update, target = read().destination) {
  let active = true;
  const button = connectionButton(read, next => {
    target = next;
    check();
    update();
  });
  function check() {
    const current = read();
    const changed = target !== current.destination;
    const offline = target && lastCheck?.project === current.project && lastCheck.destination === target
      && lastCheck.health?.healthy === false;
    button.hidden = !active || (Boolean(target) && !changed && !offline);
    button.textContent = changed ? "核对对话" : offline ? "重连 Agent" : "连接 Agent";
    button.title = offline ? lastCheck.health.problem || "接收对话已断开" : "核对接收对话，保留当前输入";
    return !changed;
  }
  draftChecks.set(button, check);
  check();
  return {button, check, setActive(value) { active = value; check(); }, get target() { return target; }};
}

export function noteDraft(read, storage, key, note, update) {
  // A saved note belongs to the conversation it was written for. Restore the
  // text even on a failed request, but never adopt a new recipient silently.
  note.value = (storage(key) || "").slice(0, note.maxLength);
  const previous = note.value ? storage(key + ".recipient") : undefined;
  const recipient = draftRecipient(read, () => { save(); update(); }, previous ?? read().destination);
  function save() {
    storage(key, note.value || null);
    storage(key + ".recipient", note.value ? recipient.target || "" : null);
  }
  note.addEventListener("input", save);
  return {recipient, save, clear() {
    if (storage(key) !== note.value || storage(key + ".recipient") !== recipient.target) return;
    storage(key, null);
    storage(key + ".recipient", null);
  }};
}

export function conversationPicker(project, reload) {
  const dialog = element("dialog", "", "agent-picker");
  dialog.setAttribute("aria-label", "连接 Agent");
  const head = element("header");
  const close = element("button", "关闭", "quiet");
  const heading = element("strong", "连接 Agent");
  head.append(heading, close);
  const hint = element("p", "仅显示当前账号在此工作区的 Codex 对话。连接不会发送消息。");
  const search = element("input");
  search.type = "search";
  search.maxLength = 96;
  search.placeholder = "搜索对话标题";
  search.setAttribute("aria-label", search.placeholder);
  const reloadButton = element("button", "刷新");
  const bar = element("div", "", "agent-search");
  bar.append(search, reloadButton);
  const status = element("p", "", "agent-feedback");
  status.setAttribute("role", "status");
  const list = element("div", "", "agent-choices");
  const pages = element("div", "", "agent-pages");
  const newer = element("button", "较新对话", "quiet");
  const older = element("button", "更早对话", "quiet");
  const pageLabel = element("span");
  pages.append(newer, pageLabel, older);
  pages.hidden = true;
  const shared = element("input");
  shared.type = "checkbox";
  const scope = element("label", "", "agent-share");
  scope.append(shared, "本项目其他未单独绑定的版本也使用所选对话");
  const disconnect = element("button", "断开此版本", "quiet");
  const clear = element("button", "停用项目默认", "quiet");
  const save = element("button", "连接所选对话", "primary");
  const footer = element("footer");
  footer.append(disconnect, clear, save);
  dialog.append(head, hint, bar, status, list, pages, scope, footer);
  document.body.append(dialog);
  let key = "", serial = 0, timer, selected, options, saving = false, onSelected;
  let history = [null];

  function tell(message, failed = false) {
    status.textContent = message;
    status.classList.toggle("error", failed);
  }
  function controls() {
    search.disabled = reloadButton.disabled = close.disabled = saving;
    save.disabled = !selected || saving;
    shared.disabled = !selected || saving;
    disconnect.hidden = !options?.connected;
    clear.hidden = !options?.inherited;
    disconnect.disabled = clear.disabled = saving;
    pages.hidden = !options || (!options.nextPage && history.length === 1);
    newer.disabled = saving || history.length < 2;
    older.disabled = saving || !options?.nextPage;
    pageLabel.textContent = "第 " + history.length + " 页";
    list.inert = saving;
  }
  async function post(path, body) {
    const query = new URLSearchParams({project:key});
    const response = await fetch("/api/agent/" + path + "?" + query, {
      method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(body),
      signal:AbortSignal.timeout?.(30000),
    });
    if (response.status === 404) throw Error("当前 Studio 服务还未加载对话选择器。");
    const result = await response.json();
    if (!response.ok) throw Error(typeof result.detail === "string" ? result.detail : "连接失败，请刷新后重试。");
    return result;
  }
  async function load(path = [null]) {
    const request = ++serial;
    clearTimeout(timer);
    selected = options = null;
    list.replaceChildren();
    controls();
    tell("正在读取本机对话…");
    try {
      const result = await post("conversations", {search:search.value.trim(), page:path.at(-1)});
      if (request !== serial || !dialog.open || key !== project()) return;
      history = path;
      options = result;
      for (const row of result.choices) {
        const label = element("label");
        const radio = element("input");
        radio.type = "radio";
        radio.name = "recipient";
        radio.checked = row.selected;
        if (row.selected) selected = row.token;
        radio.onchange = () => { selected = row.token; controls(); };
        const detail = element("span");
        const date = row.updated ? new Date(row.updated * 1000).toLocaleString("zh-CN", {hour12:false}) : "";
        const meta = [row.selected && "当前接收", row.shared && "项目默认",
          row.launcher && "启动 Studio 的对话", date].filter(Boolean).join(" · ");
        detail.append(element("strong", row.title), element("small", meta));
        label.append(radio, detail);
        list.append(label);
      }
      list.scrollTop = 0;
      tell(result.problem || (!result.choices.length
        ? result.nextPage || history.length > 1 ? "此页没有可用对话，可继续翻页或搜索。"
        : search.value ? "找不到匹配的对话。" : "此工作区暂无可选对话。打开 Codex 工作区后可刷新。"
        : result.healthy ? "本机 Codex 和接收队列已连通。" : "请选择接收消息的对话。"), Boolean(result.problem));
    } catch (error) {
      if (request === serial) tell(error.name === "TimeoutError"
        ? "读取本机对话超时，请刷新列表。" : error.message, true);
    } finally {
      if (request === serial) controls();
    }
  }
  async function commit(token, all) {
    if (saving || !token || key !== project()) return;
    const original = key;
    saving = true;
    controls();
    tell("正在核对接收对话…");
    try {
      const result = await post("connection", {token, shared:all});
      if (original !== project()) return;
      const notify = onSelected;
      dialog.close();
      lastCheck = null;
      showConnection(result.destination, original);
      try { localStorage.setItem(syncKey, JSON.stringify([original.split("/versions/")[0], Date.now()])); } catch {}
      await reload(result.destination);
      notify?.(original, result.destination);
    } catch (error) {
      selected = null;
      options = null;
      list.replaceChildren();
      tell(error.name === "TimeoutError" ? "连接结果尚未确认，请刷新核对当前接收对话。"
        : error.message + " 请刷新列表。", true);
    } finally {
      saving = false;
      controls();
    }
  }
  function open(callback) {
    if (!project() || dialog.open || saving) return;
    onSelected = callback;
    key = project();
    search.value = "";
    shared.checked = false;
    dialog.showModal();
    search.focus();
    void load();
  }
  save.onclick = () => void commit(selected, shared.checked);
  disconnect.onclick = () => void commit(options.disconnect, false);
  clear.onclick = () => void commit(options.disconnect, true);
  close.onclick = () => dialog.close();
  reloadButton.onclick = () => void load();
  older.onclick = () => { if (options?.nextPage) void load([...history, options.nextPage]); };
  newer.onclick = () => { if (history.length > 1) void load(history.slice(0, -1)); };
  search.oninput = () => {
    ++serial;
    clearTimeout(timer);
    selected = options = null;
    list.replaceChildren();
    controls();
    timer = setTimeout(load, 260);
  };
  dialog.addEventListener("keydown", event => {
    event.stopPropagation();
    if (event.target === search && event.key === "Enter" && !event.isComposing) void load();
  });
  dialog.oncancel = event => { if (saving) event.preventDefault(); };
  dialog.onclose = () => {
    // close is queued. A subsequent open may already be reading a new list.
    if (dialog.open) return;
    ++serial;
    clearTimeout(timer);
    list.replaceChildren();
    onSelected = null;
  };
  openPicker = open;
  for (const button of buttons()) button.onclick = () => open();
  addEventListener("storage", event => {
    if (event.key !== syncKey || !project()) return;
    try {
      if (JSON.parse(event.newValue)?.[0] === project().split("/versions/")[0]) void reload();
    } catch {}
  });
  return open;
}
