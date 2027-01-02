import { api, projectId } from "./ws.js";
import { confirmDelete } from "./confirm.js";
import { versionTime } from "./version-time.js";
import { editorContext } from "./workspace-back.js";

const $ = id => document.getElementById(id);
const editorURL = id => "/?" + (id === projectId ? editorContext() : new URLSearchParams({project:id}));
let projects = [], active = projectId, tab = "active", requestId = 0;
const tiles = new WeakMap();

function element(tag, text, style) {
  const node = document.createElement(tag);
  if (text) node.textContent = text;
  if (style) node.className = style;
  return node;
}

function remove(item) {
  const taskIds = item.taskIds ?? [item.id];
  const prompt = "将「" + item.title + "」的 " + taskIds.length + " 个任务目录移入回收站？\n" +
    taskIds.map(id => "• tasks/" + id).join("\n") +
    "\n\n保留所有版本、素材和交付文件，可从项目库的回收站恢复。";
  confirmDelete(prompt, async () => {
    const result = await api("projects/trash", { projectId: item.id, taskIds });
    if (item.versions.some(v => v.id === active)) active = result.nextProjectId;
    await load();
  }, load, {title:"移入回收站", label:"移入回收站", busy:"正在移动…", icon:"trash", style:"danger-btn"});
}

function recycled(item) {
  const tile = element("article", "", "project-card recycled");
  const when = new Date(1000 * item.deletedAt).toLocaleString("zh-CN", {hour12:false});
  tile.append(element("strong", item.title), element("span", item.versions+" 个版本 · "+when, "minor"));
  const dirs = item.taskIds.map(id => "tasks/"+id);
  for (const dir of dirs) tile.append(element("span", dir, "minor"));
  if (item.interrupted) tile.append(element("span", "旧版删除中断，文件可能不全。", "warning"));
  if (item.blocked) tile.append(element("span", item.blocked, "warning"));
  const tools = element("div", "", "card-tools");
  const body = {token:item.token, taskIds:item.taskIds};
  const restore = element("button", "恢复", "primary");
  restore.disabled = !!item.blocked;
  restore.onclick = () => confirmDelete(
    "将「" + item.title + "」恢复到原目录？\n" + dirs.join("\n") +
    (item.interrupted ? "\n\n这是旧版中断目录，只能恢复现存文件。" : ""),
    async () => {
      const result = await api("projects/restore", body);
      active ??= result.initial;
      $("search").value = "";
      tab = item.taskIds.every(id=>id.startsWith("_archive/")) ? "archive" : "active";
      await load();
    }, load, {title:"恢复项目", label:"确认恢复", busy:"正在恢复…", icon:"undo", style:"primary"});
  tools.append(restore);
  const purge = element("button", "永久删除", "quiet purge");
  purge.setAttribute("aria-label", "永久删除 " + item.title);
  if (item.interrupted && !item.canPurge) {
    purge.disabled = true;
    tile.append(element("span", "重启 Studio 后可永久删除这条旧版记录。", "warning"));
  }
  purge.onclick = () => confirmDelete(
    "永久删除回收站里的「" + item.title + "」？\n" +
    (item.interrupted ? "旧版删除曾中断，以下目录中的剩余文件将被清除。\n" : "") +
    "所有版本、素材和交付文件都会被删除，无法撤销。\n\n" + dirs.join("\n"),
    async () => { await api("projects/purge", body); await load(); },
    load, {title:"永久删除项目", label:"永久删除", icon:"trash", style:"danger-btn"});
  tools.append(purge);
  tile.append(tools);
  return tile;
}

function showCover(link, preview, id) {
  link.href = editorURL(id);
  if (preview.dataset.version === id) return;
  preview.dataset.version = id;
  const image = element("img");
  image.alt = "";
  image.loading = "lazy";
  image.decoding = "async";
  const fallback = element("span", "暂无预览", "fallback");
  fallback.hidden = true;
  image.onload = () => {
    if (image.parentNode !== preview) return;
    // Preserve the complete portrait instead of cutting off the upper and lower thirds.
    if (image.naturalWidth < image.naturalHeight) {
      preview.classList.add("portrait");
      preview.style.setProperty("--backdrop", 'url("' + image.src + '")');
    }
    image.classList.add("ready");
  };
  image.onerror = () => {
    image.remove();
    fallback.hidden = false;
  };
  preview.classList.remove("portrait");
  preview.style.removeProperty("--backdrop");
  preview.replaceChildren(image, fallback);
  image.src = "/api/projects/cover?" + new URLSearchParams({ project: id });
}

function card(item, matches) {
  const saved = tiles.get(item);
  if (saved) {
    const select = saved.querySelector("select");
    if (select) {
      const ids = new Set(matches.map(v=>v.id));
      for (const opt of select.options) opt.disabled = opt.hidden = !ids.has(opt.value);
      if (!ids.has(select.value)) {
        select.value = matches[0].id;
        select.onchange();
      }
    }
    return saved;
  }
  const tile = element("article", "", "project-card");
  const current = item.versions.some(v => v.id === active);
  const link = element("a", "", "project-link");
  link.setAttribute("aria-label", "打开 " + item.title);
  link.title = item.title + " · " + item.folder;
  const preview = element("div", "", "cover");
  link.append(preview, element("strong", item.title));
  tile.append(link);
  if (current) {
    tile.classList.add("editing");
    tile.append(element("span", "当前编辑", "current"));
  }
  let last;
  try { last = localStorage.getItem("motionforge.lastVersion." + item.id); } catch {}
  const selected = matches.find(v => v.id === active) ?? matches.find(v => v.id === last) ?? matches[0];
  showCover(link, preview, selected.id);
  const tools = element("div", "", "card-tools");
  const count = element("span", item.versions.length + " 个版本", "minor");
  count.insertAdjacentHTML("afterbegin", '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3 2 8l10 5 10-5zM2 12l10 5 10-5M2 16l10 5 10-5"/></svg>');
  tools.append(count);
  if (item.versions.length > 1) {
    const select = element("select");
    select.setAttribute("aria-label", item.title + " 的版本");
    const ids = new Set(matches.map(v=>v.id));
    for (const version of item.versions) {
      const stamp = versionTime(version);
      const option = new Option(version.name + (stamp ? " · " + stamp : "") + (version.archived ? "（归档）" : ""), version.id);
      option.disabled = option.hidden = !ids.has(option.value);
      select.add(option);
    }
    select.value = selected.id;
    select.onchange = () => showCover(link, preview, select.value);
    tools.append(select);
  }
  const button = element("button", "", "quiet delete");
  button.disabled = !item.canDelete;
  button.title = item.canDelete ? "移入回收站" :
    !item.taskIds && new Set(item.versions.map(v => v.taskId)).size > 1
      ? "请重启 Studio 以启用整组删除"
      : "项目包含受保护目录，无法删除";
  button.setAttribute("aria-label", button.title + " " + item.title);
  button.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 6h18M9 6V3h6v3M5 6l1 13q0 2 2 2h8q2 0 2-2l1-13M10 10v7m4-7v7"/></svg>';
  if (item.canDelete) button.onclick = () => remove(item);
  tools.append(button);
  tile.append(tools);
  tiles.set(item, tile);
  return tile;
}

function render() {
  for (const name of ["active","archive","trash"]) $(name).setAttribute("aria-pressed", String(tab === name));
  const query = $("search").value.trim().toLowerCase();
  const cards = [];
  for (const item of projects) {
    if (tab === "trash") {
      if ([item.title,...item.taskIds].some(s=>s.toLowerCase().includes(query))) cards.push(recycled(item));
      continue;
    }
    if (item.archived !== (tab === "archive")) continue;
    const matches = item.versions.filter(version =>
      [item.title, item.folder, version.name, version.taskId].some(s => s.toLowerCase().includes(query)));
    if (matches.length) cards.push(card(item, matches));
  }
  $("count").textContent = cards.length + " 个项目";
  const empty = query ? "没有匹配的项目" : tab === "trash" ? "回收站为空" : "暂无项目";
  $("library").replaceChildren(...(cards.length ? cards : [element("p", empty, "minor")]));
}

async function load() {
  const id = ++requestId;
  try {
    const data = await api(tab === "trash" ? "projects/trash" : "projects");
    if (id !== requestId) return;
    projects = data.projects;
    active ??= data.initial;
    render();
  } catch (error) {
    if (id === requestId) $("library").textContent = error.message;
  }
}
$("search").oninput = render;
for (const name of ["active","archive","trash"]) $(name).onclick = () => {
  const reload = (name === "trash") !== (tab === "trash");
  tab = name;
  if (reload) projects = [];
  render();
  if (reload) void load();
};
window.addEventListener("pageshow", event => { if (event.persisted) void load(); });
void load();
