import {action as styleAction} from "./actions.js";
import {dreaminaDialog} from "./settings-dreamina.js";
const $ = (id) => document.getElementById(id);
const categories = { text: "文本", video: "视频", image: "图片", audio: "音频" };
const modelCategoryOrder = ["video", "image", "audio", "text", "other"];
const modelCategoryLabels = { video: "视频", image: "图片", audio: "音频", text: "文本", other: "其他" };
const controls = $("settings-controls");
const editor = $("provider-dialog");
const modelsDialog = $("models-dialog");
const removal = $("remove-dialog");
const checkboxes = [...$("provider-form").querySelectorAll('[name="categories"]')];
const results = new Map();
let state = { pool: [] };
let current = null;
let removeId = null;
let editorModels = new Set();
let modelsProvider = null;
let fetchedModels = [];
let fetchedCounts = {};
let selectedModels = new Set();
let activeModelTab = "all";

async function request(data) {
  const options = data ? {
    method: "POST",
    headers: { "Content-Type": "application/json", ...(data.action.startsWith("dreamina_")
      ? {"X-Studio-Action": "dreamina-account"} : {}) },
    body: JSON.stringify(data),
  } : {};
  const response = await fetch("/api/settings", options);
  const payload = await response.json().catch(() => null);
  if (!response.ok || !payload) {
    throw new Error(typeof payload?.detail === "string" ? payload.detail : "无法读取 AI 服务，请重试。");
  }
  return payload;
}

function status(message, error = false) {
  $("settings-status").textContent = message;
  $("settings-status").dataset.error = String(error);
}

function button(label, handler) {
  const item = document.createElement("button");
  item.textContent = label;
  item.type = "button";
  item.addEventListener("click", handler);
  return styleAction(item,label);
}

const openAccounts = dreaminaDialog(request, button, (updated, message) => {
  state = updated;
  results.delete("dreamina-cli");
  render();
  status(message);
});

const cliCatalogs = new Map();
function cliPicker(row) {
  const name = row.localApp;
  const url = "/api/settings/cli/" + name + "/models";
  const select = document.createElement("select");
  select.className = "cli-model";
  select.setAttribute("aria-label", row.name + " 模型");
  const automatic = name === "codex" ? "自动" : "由 Agent 指定";
  select.add(new Option(row.model || automatic, row.model));
  select.disabled = true;
  if (!row.enabled) return select;
  select.title = "正在读取模型…";
  if (!cliCatalogs.has(name)) {
    cliCatalogs.set(name, fetch(url, {cache:"no-store"}).then(async response => {
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail);
      return data;
    }));
  }
  const pending = cliCatalogs.get(name);
  pending.then(data => {
    if (pending !== cliCatalogs.get(name)) return;
    row.model = data.model;
    select.replaceChildren(new Option(automatic, ""));
    for (const [id, label] of Object.entries(data.options)) select.add(new Option(label, id));
    if (row.model && !Object.hasOwn(data.options, row.model)) {
      select.add(new Option(row.model + "（不可用）", row.model));
    }
    select.value = row.model;
    select.disabled = false;
    select.title = "选择后自动保存，下一次调用生效";
  }).catch(error => {
    if (pending !== cliCatalogs.get(name)) return;
    cliCatalogs.delete(name);
    select.title = error.message;
    select.options[0].text = row.model || "模型读取失败，请刷新";
    if (row.model) {
      select.add(new Option(automatic, ""));
      select.disabled = false;
    }
  });
  select.addEventListener("change", () => withControls("正在保存模型…", async () => {
    const response = await fetch(url, {
      method:"PUT", headers:{"Content-Type":"application/json", "X-Studio-Action":"select-" + name},
      body:JSON.stringify({model:select.value}),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail);
    row.model = data.model;
    if (row.model) cliCatalogs.set(name, Promise.resolve(data));
    else cliCatalogs.delete(name);
    results.delete(row.id);
    return row.name + " 模型已保存。";
  }));
  return select;
}

function buildProviderRow(row) {
  const entry = document.createElement("article");
  entry.className = "provider-row";
  const info = document.createElement("div");
  const titleLine = document.createElement("div");
  titleLine.className = "provider-title-line";
  const name = document.createElement("strong");
  name.textContent = row.name;
  titleLine.append(name);
  if (row.group !== "cli") {
    const count = row.models?.length ?? 0;
    const badge = document.createElement("span");
    badge.className = "model-badge";
    badge.dataset.active = String(count > 0);
    badge.textContent = count > 0 ? `已选 ${count} 个模型` : "未限定模型";
    titleLine.append(badge);
  }
  const meta = document.createElement("span");
  meta.className = "minor";
  const kind = row.kind === "atlas" ? "Atlas Cloud" : "自定义 HTTPS";
  const source = row.localApp ? (row.kind === "codex" ? "ChatGPT" : "Gemini")
    : row.managed ? (row.installed ? "本机自动检测" : "未检测到 CLI") : kind;
  const key = row.hasStoredKey ? "Key 已保存" : row.hasKey ? "使用环境变量中的 Key" : "未填写 Key";
  meta.textContent = [source, row.categories.map((category) => categories[category]).join("、"),
    row.managed ? "" : key].filter(Boolean).join(" · ");
  info.append(titleLine, meta);
  const actions = document.createElement("div");
  actions.className = "settings-actions";
  const probe = button("测试连接", () => row.localApp ? checkLocalProvider(row) : test(row));
  if (row.localApp) {
    entry.id = row.localApp;
    actions.append(cliPicker(row));
    probe.disabled = !row.enabled;
  }
  if (row.kind === "dreamina") {
    const account = document.createElement("span");
    const browser = row.browser === "chrome" ? "Google Chrome" : "系统默认浏览器";
    account.textContent = row.account ? `Agent 账号 · ${row.account} · ${browser}`
      : row.enabled ? "尚未指定账号，Agent 暂不可用" : "开启后可指定 Agent 账号";
    info.append(account);
    const manage = button(row.account ? "切换账号" : "指定账号", () => openAccounts(row));
    manage.disabled = !row.installed || !row.enabled;
    actions.append(manage);
    probe.disabled = !row.enabled || !row.available;
  }
  actions.append(probe);
  if (!row.managed) {
    actions.append(button("编辑", () => openEditor(row)), button("删除", () => confirmRemoval(row)));
  }
  const toggle = button("", () => row.localApp ? checkLocalProvider(row, row.enabled ? "disable" : "enable") : withControls("正在保存开关…", async () => {
    state = await request({action: "toggle", id: row.id, enabled: !row.enabled});
    results.delete(row.id);
    return row.name + (row.enabled ? " 已关闭。" : " 已开启。");
  }));
  toggle.className = "app-switch";
  toggle.setAttribute("role", "switch");
  toggle.setAttribute("aria-label", "允许 Agent 调用 " + row.name);
  toggle.setAttribute("aria-checked", String(row.enabled));
  toggle.disabled = !row.localApp && !(row.installed ?? row.available) && !row.enabled;
  entry.append(info, actions, toggle);
  if (results.has(row.id)) {
    const result = results.get(row.id);
    const report = document.createElement("p");
    report.className = "provider-result";
    report.dataset.ok = String(result.ok);
    report.dataset.error = String(!result.ok);
    report.textContent = result.message;
    entry.append(report);
  }
  return entry;
}

function render() {
  const list = $("pool-list");
  list.replaceChildren();
  if (!state.pool.length) {
    const empty = document.createElement("p");
    empty.className = "minor";
    empty.textContent = "AI 服务为空。点击「添加 API」填写第一个配置。";
    list.append(empty);
    return;
  }
  const groups = [
    { key: "api", title: "API", rows: state.pool.filter((row) => row.group !== "cli") },
    { key: "cli", title: "CLI", rows: state.pool.filter((row) => row.group === "cli") },
  ];
  for (const group of groups) {
    if (!group.rows.length) continue;
    const section = document.createElement("section");
    section.className = "pool-group";
    const header = document.createElement("div");
    header.className = "pool-group-header";
    const heading = document.createElement("h3");
    heading.textContent = group.title;
    if (group.key === "cli") heading.id = "cli-heading";
    const badge = document.createElement("span");
    badge.className = "pool-group-count";
    badge.textContent = String(group.rows.length);
    header.append(heading, badge);
    section.append(header, ...group.rows.map(buildProviderRow));
    list.append(section);
  }
}

function modelsStatus(message, error = false) {
  const box = $("models-status");
  box.textContent = message;
  box.dataset.error = String(error);
  box.hidden = !message;
}

function updateModelsSummary() {
  $("models-summary").textContent = `已选 ${selectedModels.size} / ${fetchedModels.length}`;
}

function renderModelTabs() {
  const tabs = $("models-tabs");
  tabs.replaceChildren();
  const entries = [["all", "全部", fetchedModels.length]];
  for (const cat of modelCategoryOrder) {
    const count = fetchedCounts[cat] || 0;
    if (count > 0) entries.push([cat, modelCategoryLabels[cat], count]);
  }
  for (const [key, label, count] of entries) {
    const tab = button(`${label} (${count})`, () => {
      activeModelTab = key;
      renderModelTabs();
      renderModels();
    });
    tab.className = "models-tab";
    tab.dataset.icon = {all:"grid",video:"film",image:"image",audio:"sound",text:"script",other:"box"}[key];
    tab.setAttribute("role", "tab");
    tab.setAttribute("aria-pressed", String(activeModelTab === key));
    tabs.append(tab);
  }
}

function renderModels() {
  const container = $("models-list");
  container.replaceChildren();
  const query = $("models-search").value.trim().toLowerCase();
  const onlySelected = $("models-selected-only").checked;
  const visible = fetchedModels.filter((model) => {
    if (activeModelTab !== "all" && model.category !== activeModelTab) return false;
    if (onlySelected && !selectedModels.has(model.id)) return false;
    if (!query) return true;
    const haystack = [model.name, model.id, model.owner, ...(model.tags || [])].join(" ").toLowerCase();
    return haystack.includes(query);
  });
  updateModelsSummary();
  if (!visible.length) {
    const empty = document.createElement("p");
    empty.className = "minor";
    empty.textContent = fetchedModels.length ? "没有匹配的模型。" : "未获取到可用模型。";
    container.append(empty);
    return;
  }
  for (const cat of modelCategoryOrder) {
    const items = visible.filter((model) => model.category === cat);
    if (!items.length) continue;
    const group = document.createElement("div");
    group.className = "model-group";
    const header = document.createElement("div");
    header.className = "model-group-header";
    const title = document.createElement("strong");
    title.textContent = `${modelCategoryLabels[cat]} · ${items.length}`;
    const actions = document.createElement("div");
    actions.className = "model-group-actions";
    actions.append(
      button("全选本类", () => {
        for (const item of items) selectedModels.add(item.id);
        renderModels();
      }),
      button("取消本类", () => {
        for (const item of items) selectedModels.delete(item.id);
        renderModels();
      }),
    );
    header.append(title, actions);
    group.append(header);
    for (const model of items) {
      const label = document.createElement("label");
      label.className = "model-item";
      const input = document.createElement("input");
      input.type = "checkbox";
      input.checked = selectedModels.has(model.id);
      input.addEventListener("change", () => {
        if (input.checked) selectedModels.add(model.id);
        else selectedModels.delete(model.id);
        updateModelsSummary();
      });
      const body = document.createElement("div");
      body.className = "model-item-body";
      const titleRow = document.createElement("div");
      titleRow.className = "model-item-title";
      const name = document.createElement("span");
      name.textContent = model.name;
      titleRow.append(name);
      if (model.owner) {
        const owner = document.createElement("span");
        owner.className = "model-tag";
        owner.textContent = model.owner;
        titleRow.append(owner);
      }
      for (const tag of model.tags || []) {
        const chip = document.createElement("span");
        chip.className = "model-tag";
        chip.textContent = tag;
        titleRow.append(chip);
      }
      const idText = document.createElement("span");
      idText.className = "model-id";
      idText.textContent = model.id;
      body.append(titleRow, idText);
      label.append(input, body);
      group.append(label);
    }
    container.append(group);
  }
}

async function fetchModels(row) {
  $("models-refresh").disabled = $("models-save").disabled = true;
  modelsStatus("正在拉取模型列表…");
  $("models-list").replaceChildren();
  $("models-tabs").replaceChildren();
  try {
    const payload = await request({ action: "models", id: row.id });
    if (modelsProvider?.id !== row.id) return;
    fetchedModels = payload.models || [];
    fetchedCounts = payload.counts || {};
    if (activeModelTab !== "all" && !(fetchedCounts[activeModelTab] > 0)) activeModelTab = "all";
    renderModelTabs();
    renderModels();
    modelsStatus(`已拉取 ${fetchedModels.length} 个模型。`);
  } catch (error) {
    if (modelsProvider?.id !== row.id) return;
    fetchedModels = [];
    fetchedCounts = {};
    renderModelTabs();
    renderModels();
    modelsStatus(error.message, true);
  } finally {
    $("models-refresh").disabled = $("models-save").disabled = false;
  }
}

function updateEditorModelsSummary() {
  $("editor-models-summary").textContent = editorModels.size > 0
    ? `已选 ${editorModels.size} 个模型`
    : "未限定模型";
}

function openModels(row) {
  modelsProvider = row;
  fetchedModels = [];
  fetchedCounts = {};
  selectedModels = new Set(editorModels);
  activeModelTab = "all";
  $("models-subtitle").textContent = row.name;
  $("models-search").value = "";
  $("models-selected-only").checked = false;
  updateModelsSummary();
  modelsDialog.showModal();
  void fetchModels(row);
}

async function withControls(message, operation) {
  controls.disabled = true;
  status(message);
  try {
    status(await operation());
  } catch (error) {
    status(error.message, true);
  } finally {
    render();
    controls.disabled = false;
  }
}

function load() {
  cliCatalogs.clear();
  return withControls("正在读取 AI 服务…", async () => {
    state = await request();
    results.clear();
    return "";
  });
}

let loginWatch = 0;
async function watchLogin(id, ticket) {
  for (let attempt = 0; attempt < 60; attempt++) {
    await new Promise(resolve => setTimeout(resolve, 5000));
    if (ticket !== loginWatch) return;
    if (document.hidden) continue;
    const row = state.pool.find(item => item.id === id);
    if (!row?.enabled) return;
    try {
      const response = await fetch("/api/settings/apps/antigravity", {method: "POST"});
      if (!response.ok) continue;
      const result = await response.json();
      if (ticket !== loginWatch || !state.pool.includes(row) || !row.enabled) return;
      if (result.status === "未登录") continue;
      row.enabled = result.enabled ?? row.enabled;
      cliCatalogs.delete("antigravity");
      results.set(id, {ok: result.status === "已就绪", message: result.status + " · " + result.detail});
      render();
      status(row.name + " · " + result.status);
      return;
    } catch { /* Retry transient failures without opening another terminal. */ }
  }
  if (ticket === loginWatch && state.pool.some(row => row.id === id && row.enabled)) {
    results.set(id, {ok: false, message: "自动检测已结束，登录后请点击「测试连接」。"});
    render();
  }
}

function checkLocalProvider(row, action = "") {
  return withControls(action ? "正在保存开关…" : "正在测试连接…", async () => {
    const name = row.localApp;
    if (name === "antigravity") loginWatch++;
    const response = await fetch(`/api/settings/apps/${name}${action ? "/" + action : ""}`, {
      method: "POST", headers: action ? {"X-Studio-Action": action + "-" + name} : {},
    });
    if (!response.ok) throw new Error("无法读取 CLI 状态，请刷新重试。");
    const result = await response.json();
    if (typeof result.enabled === "boolean") row.enabled = result.enabled;
    cliCatalogs.delete(name);
    if (action) {
      try {
        localStorage.setItem("motion.app-switch", String(Date.now()));
        if (name === "codex") localStorage.setItem("motion.codex.images", String(Date.now()));
      } catch {}
    }
    if (result.status === "等待登录") void watchLogin(row.id, loginWatch);
    if (row.enabled) results.set(row.id, {
      ok: result.status === "已就绪", message: result.status + " · " + result.detail,
    });
    else results.delete(row.id);
    return row.name + " · " + result.status;
  });
}

function test(row) {
  return withControls(`正在测试 ${row.name}…`, async () => {
    const result = await request({ action: "test", id: row.id });
    results.set(row.id, result);
    return `${row.name}连接测试已完成。`;
  });
}

function confirmRemoval(row) {
  removeId = row.id;
  $("remove-description").textContent = `确定删除「${row.name}」？`;
  removal.returnValue = "";
  removal.showModal();
}

removal.addEventListener("close", () => {
  if (removal.returnValue !== "delete") return;
  withControls("正在删除配置…", async () => {
    state = await request({ action: "delete", id: removeId });
    results.delete(removeId);
    return "已删除配置。";
  });
});

function updateEditor() {
  const custom = $("kind").value === "http";
  $("http-fields").hidden = !custom;
  $("base-url").required = custom;
  $("test-path").required = custom;
  $("atlas-help").hidden = custom;
  $("api-key").disabled = $("clear-key").checked;
  $("api-key").placeholder = current?.hasStoredKey ? "留空保留已保存的 Key"
    : custom ? "服务无需认证时可留空" : "粘贴 Atlas Cloud 模型 API Key";
}

function openEditor(row = null) {
  current = row;
  $("provider-title").textContent = row ? "编辑 API" : "添加 API";
  $("kind").value = row?.kind ?? "atlas";
  $("kind").disabled = Boolean(row);
  $("name").value = row?.name ?? "Atlas Cloud";
  $("base-url").value = row?.baseUrl ?? "";
  $("base-url").readOnly = Boolean(row);
  $("test-path").value = row?.testPath ?? "";
  $("api-key").value = "";
  $("clear-key").checked = false;
  $("clear-key-label").hidden = !row?.hasStoredKey;
  $("form-error").hidden = true;
  editorModels = new Set(row?.models || []);
  updateEditorModelsSummary();
  $("open-models").disabled = !row;
  $("editor-models-hint").hidden = Boolean(row);
  for (const checkbox of checkboxes) checkbox.checked = row ? row.categories.includes(checkbox.value) : true;
  updateEditor();
  editor.showModal();
}

$("kind").addEventListener("change", () => {
  const name = $("name");
  if (name.value === "" || name.value === "Atlas Cloud") name.value = $("kind").value === "atlas" ? "Atlas Cloud" : "";
  updateEditor();
});
$("clear-key").addEventListener("change", updateEditor);
$("add").addEventListener("click", () => openEditor());
$("refresh").addEventListener("click", load);
$("cancel").addEventListener("click", () => editor.close());
$("open-models").addEventListener("click", () => {
  if (current) openModels(current);
});
$("models-search").addEventListener("input", renderModels);
$("models-selected-only").addEventListener("change", renderModels);
$("models-refresh").addEventListener("click", () => {
  if (modelsProvider) void fetchModels(modelsProvider);
});
$("models-clear").addEventListener("click", () => {
  selectedModels.clear();
  renderModels();
});
$("models-cancel").addEventListener("click", () => modelsDialog.close());
$("models-save").addEventListener("click", () => {
  editorModels = new Set(selectedModels);
  updateEditorModelsSummary();
  modelsDialog.close();
});
editor.addEventListener("cancel", (event) => {
  if ($("save").disabled) event.preventDefault();
});
editor.addEventListener("close", () => { $("api-key").value = ""; });

$("provider-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const errorBox = $("form-error");
  const selected = checkboxes.filter((checkbox) => checkbox.checked).map((checkbox) => checkbox.value);
  errorBox.hidden = true;
  if (!selected.length) {
    errorBox.textContent = "请至少选择一个支持的分类。";
    errorBox.dataset.error = "true";
    errorBox.hidden = false;
    checkboxes[0].focus();
    return;
  }
  const data = {
    action: "save",
    name: $("name").value,
    kind: $("kind").value,
    categories: selected,
    models: [...editorModels],
  };
  if (current) data.id = current.id;
  if (data.kind === "http") {
    data.baseUrl = $("base-url").value;
    data.testPath = $("test-path").value;
  }
  if ($("clear-key").checked) data.apiKey = "";
  else if ($("api-key").value) data.apiKey = $("api-key").value;
  $("save").disabled = $("cancel").disabled = true;
  try {
    state = await request(data);
    results.delete(state.changedId);
    render();
    editor.close();
    status("API 配置已保存，可以测试连接。");
  } catch (error) {
    errorBox.textContent = error.message;
    errorBox.dataset.error = "true";
    errorBox.hidden = false;
  } finally {
    $("save").disabled = $("cancel").disabled = false;
  }
});

async function checkApp(name, action = "") {
  const row = $(name);
  if (row.ariaBusy === "true") return;
  row.ariaBusy = "true";
  const label = row.querySelector("b");
  const detail = row.querySelector("span");
  label.textContent = ({start: "启动中…", enable: name === "wsmj" ? "安装中…" : "开启中…", disable: "停用中…"})[action] || "检测中…";
  const toggle = row.querySelector(".app-switch");
  toggle.disabled = true;
  const button = row.querySelector('[id^="start-"]');
  const download = row.querySelector(".app-download");
  if (download) download.hidden = true;
  for (const control of row.querySelectorAll("button[id]")) control.hidden = true;
  label.dataset.ok = label.dataset.error = "false";
  detail.textContent = name === "wsmj" && action === "enable" ? "正在准备独立组件并验证 MCP，首次下载可能需要几分钟。" : "";
  try {
    const response = await fetch(`/api/settings/apps/${name}${action ? "/" + action : ""}`, {
      method: "POST", headers: action ? { "X-Studio-Action": action + "-" + (name === "ableton" ? "live" : name) } : {},
    });
    if (!response.ok) throw new Error();
    const result = await response.json();
    label.textContent = result.status;
    detail.textContent = `${result.detail} · ${new Date().toLocaleTimeString()}`;
    label.dataset.ok = String(row.hasAttribute("data-finishing") ? result.enabled === true :
      ["可调用", "已连接", "已就绪"].includes(result.status));
    if (button) button.hidden = !["已就绪", "启动失败", "连接超时", "端口占用"].includes(result.status);
    if (typeof result.enabled === "boolean") {
      toggle.setAttribute("aria-checked", String(result.enabled));
      toggle.disabled = false;
    }
    if (name === "wsmj" && typeof result.enabled === "boolean") {
      $("enable-wsmj").hidden = !result.enabled || !result.update;
    }
  } catch {
    label.textContent = "检测失败";
    detail.textContent = "请确认 Studio 服务已启动并重试。";
  }
  label.dataset.error = String(label.dataset.ok !== "true" && label.textContent !== "未启用" &&
    !(row.hasAttribute("data-finishing") && !toggle.disabled));
  if (download) download.hidden = label.dataset.ok === "true" || toggle.ariaChecked !== "true";
  row.ariaBusy = "false";
  if (action || toggle.disabled) void refreshSwitches();
  if (action) {
    try { localStorage.setItem("motion.app-switch", String(Date.now())); } catch {}
  }
}

const appPanel = $("apps-heading").closest("section");
const appRows = [...appPanel.querySelectorAll(".provider-row")];
async function checkApps() {
  $("check-apps").disabled = true;
  try {
    await Promise.all(appRows.map(row => checkApp(row.id)));
    await refreshSwitches();
  } finally {
    $("check-apps").disabled = false;
  }
}

$("check-apps").addEventListener("click", () => checkApps());
for (const row of appRows) {
  const toggle = row.querySelector(".app-switch");
  toggle.addEventListener("click", () => checkApp(row.id, toggle.getAttribute("aria-checked") === "true" ? "disable" : "enable"));
  for (const button of row.querySelectorAll("button[id]")) {
    button.addEventListener("click", () => checkApp(row.id, button.id.split("-")[0]));
  }
}
let switchRead = 0;
const speedGroup = $("wsmj-fast");
const speedError = $("wsmj").querySelector('[role="alert"]');
const speedButtons = speedGroup.querySelectorAll("button");
function showSpeed(fast) {
  if (speedGroup.ariaBusy === "true") return;
  for (const button of speedButtons) {
    button.disabled = typeof fast !== "boolean";
    if (button.disabled) button.removeAttribute("aria-pressed");
    else button.setAttribute("aria-pressed", String((button.dataset.mode === "fast") === fast));
  }
}
for (const button of speedButtons) {
  button.addEventListener("click", async () => {
    if (speedGroup.ariaBusy === "true" || button.getAttribute("aria-pressed") === "true") return;
    const fast = button.dataset.mode === "fast";
    const action = fast ? "enable" : "disable";
    speedGroup.ariaBusy = "true";
    speedError.hidden = true;
    for (const option of speedButtons) option.disabled = true;
    try {
      const response = await fetch(`/api/settings/apps/wsmj-fast/${action}`, {
        method: "POST", headers: { "X-Studio-Action": action + "-wsmj-fast" },
      });
      if (!response.ok || (await response.json()).enabled !== fast) throw Error();
      try { localStorage.setItem("motion.app-switch", String(Date.now())); } catch {}
    } catch {
      speedError.textContent = "无法确认速度设置，请重新检测。";
      speedError.hidden = false;
    } finally {
      speedGroup.ariaBusy = "false";
      await refreshSwitches();
    }
  });
}
async function refreshSwitches() {
  const ticket = ++switchRead;
  try {
    const response = await fetch("/api/settings/apps", {cache:"no-store"});
    if (response.status === 404 && appRows.some(row => !row.querySelector(".app-switch").disabled)) return;
    if (!response.ok) throw Error();
    const flags = await response.json();
    if (ticket !== switchRead) return;
    showSpeed(flags["wsmj-fast"]);
    let changed = false;
    for (const row of state.pool) {
      if (!row.localApp || typeof flags[row.localApp] !== "boolean" || row.enabled === flags[row.localApp]) continue;
      row.enabled = flags[row.localApp];
      cliCatalogs.delete(row.localApp);
      if (row.localApp === "antigravity") loginWatch++;
      results.delete(row.id);
      changed = true;
    }
    if (changed) render();
    for (const row of appRows) {
      if (row.ariaBusy === "true" || typeof flags[row.id] !== "boolean") continue;
      const toggle = row.querySelector(".app-switch");
      const enabled = flags[row.id];
      if (!toggle.disabled && toggle.ariaChecked === String(enabled)) continue;
      toggle.ariaChecked = String(enabled);
      toggle.disabled = false;
      const status = row.querySelector("b");
      status.textContent = enabled ? "已开启" : "未启用";
      status.dataset.ok = String(enabled);
      status.dataset.error = "false";
      row.querySelector("span").textContent = !enabled ? "已禁止新调用。" : row.hasAttribute("data-finishing")
        ? "可由 Agent 核对，Studio 未直连。" : "按需调用，点「重新检测」检查连接。";
      for (const control of row.querySelectorAll("button[id], .app-download")) {
        control.hidden = !enabled || !control.id.startsWith("start-");
      }
    }
  } catch {
    if (ticket !== switchRead) return;
    showSpeed(undefined);
    for (const row of appRows) {
      if (row.ariaBusy === "true") continue;
      row.querySelector("b").textContent = "授权状态未知";
      row.querySelector("span").textContent = "请重新检测，旧版服务需更新。";
      row.querySelector(".app-switch").disabled = true;
      for (const control of row.querySelectorAll("button[id]")) control.hidden = true;
    }
  }
}
addEventListener("focus", refreshSwitches);
addEventListener("storage", event => { if (event.key === "motion.app-switch") void refreshSwitches(); });
document.addEventListener("visibilitychange", () => { if (!document.hidden) void refreshSwitches(); });
void refreshSwitches();
load().then(() => {
  const row = state.pool.find(item => item.kind === "dreamina");
  if (["#codex", "#antigravity", "#cli-heading"].includes(location.hash)) {
    $(location.hash.slice(1))?.scrollIntoView({block: "center"});
  }
  if (location.hash === "#dreamina" && row?.installed && row.enabled) openAccounts(row);
});
