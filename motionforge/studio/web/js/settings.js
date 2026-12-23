const $ = (id) => document.getElementById(id);
const categories = { video: "视频", image: "图片", audio: "音频" };
const controls = $("settings-controls");
const editor = $("provider-dialog");
const removal = $("remove-dialog");
const checkboxes = [...$("provider-form").querySelectorAll('[name="categories"]')];
const results = new Map();
let state = { pool: [], selected: {} };
let current = null;
let removeId = null;

async function request(data) {
  const options = data ? {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  } : {};
  const response = await fetch("/api/settings", options);
  const payload = await response.json().catch(() => null);
  if (!response.ok || !payload) {
    throw new Error(typeof payload?.detail === "string" ? payload.detail : "无法读取 API 设置，请重试。");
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
  return item;
}

function render() {
  for (const category of Object.keys(categories)) {
    const select = $(category);
    const chosen = state.selected[category];
    select.replaceChildren(new Option("未指定", ""));
    for (const row of state.pool) {
      if (!row.categories.includes(category)) continue;
      const option = new Option(row.available ? row.name : `${row.name}（未检测到）`, row.id);
      option.disabled = !row.available;
      select.add(option);
    }
    select.value = chosen ?? "";
  }
  const list = $("pool-list");
  list.replaceChildren();
  if (!state.pool.length) {
    const empty = document.createElement("p");
    empty.className = "minor";
    empty.textContent = "API 池为空。点击「添加 API」填写第一个配置。";
    list.append(empty);
  }
  for (const row of state.pool) {
    const entry = document.createElement("article");
    entry.className = "provider-row";
    const info = document.createElement("div");
    const name = document.createElement("strong");
    name.textContent = row.name;
    const meta = document.createElement("span");
    meta.className = "minor";
    const kind = row.kind === "atlas" ? "Atlas Cloud" : "自定义 HTTPS";
    const source = row.managed ? (row.available ? "本机自动检测" : "未检测到 CLI") : kind;
    const key = row.hasStoredKey ? "Key 已保存" : row.hasKey ? "使用环境变量中的 Key" : "未填写 Key";
    meta.textContent = [source, row.categories.map((category) => categories[category]).join("、"),
      row.managed ? "" : key].filter(Boolean).join(" · ");
    info.append(name, meta);
    const actions = document.createElement("div");
    actions.className = "settings-actions";
    actions.append(button("测试连接", () => test(row)));
    if (!row.managed) {
      actions.append(button("编辑", () => openEditor(row)), button("删除", () => confirmRemoval(row)));
    }
    entry.append(info, actions);
    if (results.has(row.id)) {
      const result = results.get(row.id);
      const report = document.createElement("p");
      report.className = "provider-result";
      report.dataset.ok = String(result.ok);
      report.dataset.error = String(!result.ok);
      report.textContent = result.message;
      entry.append(report);
    }
    list.append(entry);
  }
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
  return withControls("正在读取 API 设置…", async () => {
    state = await request();
    results.clear();
    return "";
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
  $("remove-description").textContent = `确定删除「${row.name}」？使用此配置的分类会恢复为未指定。`;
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
  const data = { action: "save", name: $("name").value, kind: $("kind").value, categories: selected };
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

for (const category of Object.keys(categories)) {
  $(category).addEventListener("change", (event) => {
    const id = event.target.value || null;
    withControls("正在保存分类选择…", async () => {
      state = await request({ action: "select", category, id });
      return `${categories[category]}分类已保存。`;
    });
  });
}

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
    label.dataset.ok = String(["可调用", "已连接", "已就绪"].includes(result.status));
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
  label.dataset.error = String(label.dataset.ok !== "true" && label.textContent !== "未启用");
  if (download) download.hidden = label.dataset.ok === "true";
  row.ariaBusy = "false";
}

const appPanel = $("apps-heading").closest("section");
const appRows = [...appPanel.querySelectorAll(".provider-row")];
async function checkApps() {
  $("check-apps").disabled = true;
  try {
    await Promise.all(appRows.map(row => checkApp(row.id)));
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
checkApps();
load();
