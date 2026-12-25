import { api, projectId } from "./ws.js?v=8";
import { confirmDelete } from "./confirm.js";
import { versionTime } from "./version-time.js";

const $ = id => document.getElementById(id);
const editorURL = id => {
  const target = new URLSearchParams({ project: id });
  const current = new URLSearchParams(location.search);
  if (id === projectId) {
    for (const key of ["mode","t","view","zoom"]) {
      if (current.has(key)) target.set(key,current.get(key));
    }
  }
  return "/?" + target;
};
let projects = [], active = projectId, archived = false;

function element(tag, text, style) {
  const node = document.createElement(tag);
  if (text) node.textContent = text;
  if (style) node.className = style;
  return node;
}

function remove(item) {
  const taskIds = item.taskIds ?? [item.id];
  const prompt = "永久删除「" + item.title + "」的全部 " + taskIds.length + " 个任务目录？\n" +
    taskIds.map(id => "• tasks/" + id).join("\n") +
    "\n\n目录内所有版本、素材和交付文件都会被删除，无法撤销。";
  confirmDelete(prompt, async () => {
    const result = await api("projects/delete", { projectId: item.id, taskIds });
    if (item.versions.some(v => v.id === active)) active = result.nextProjectId;
    await load();
  }, load);
}

function showCover(link, preview, id) {
  link.href = editorURL(id);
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
    for (const version of matches) {
      const stamp = versionTime(version);
      select.add(new Option(version.name + (stamp ? " · " + stamp : "") + (version.archived ? "（归档）" : ""), version.id));
    }
    select.value = selected.id;
    select.onchange = () => showCover(link, preview, select.value);
    tools.append(select);
  }
  const button = element("button", "", "quiet delete");
  button.disabled = !item.canDelete;
  button.title = item.canDelete ? "删除项目" :
    !item.taskIds && new Set(item.versions.map(v => v.taskId)).size > 1
      ? "请重启 Studio 以启用整组删除"
      : "项目包含受保护目录，无法删除";
  button.setAttribute("aria-label", button.title + " " + item.title);
  button.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 6h18M9 6V3h6v3M5 6l1 13q0 2 2 2h8q2 0 2-2l1-13M10 10v7m4-7v7"/></svg>';
  if (item.canDelete) button.onclick = () => remove(item);
  tools.append(button);
  tile.append(tools);
  return tile;
}

function render() {
  $("active").setAttribute("aria-pressed", String(!archived));
  $("archive").setAttribute("aria-pressed", String(archived));
  const query = $("search").value.trim().toLowerCase();
  const cards = [];
  for (const item of projects) {
    if (item.archived !== archived) continue;
    const matches = item.versions.filter(version =>
      [item.title, item.folder, version.name, version.taskId].some(s => s.toLowerCase().includes(query)));
    if (matches.length) cards.push(card(item, matches));
  }
  $("count").textContent = cards.length + " 个项目";
  $("library").replaceChildren(...(cards.length ? cards : [element("p", query ? "没有匹配的项目" : "暂无项目", "minor")]));
}

async function load() {
  try {
    const data = await api("projects");
    projects = data.projects;
    active ??= data.initial;
    const current = projects.find(p => p.versions.some(v => v.id === active));
    $("back").hidden = !current;
    if (current) {
      $("back").href = editorURL(active);
      $("back").onclick = event => {
        if (!event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey &&
            active === projectId && document.referrer && new URL(document.referrer).origin === location.origin &&
            new URL(document.referrer).pathname === "/" && history.length > 1) {
          event.preventDefault();
          history.back();
        }
      };
    }
    render();
  } catch (error) {
    $("library").textContent = error.message;
  }
}
$("search").oninput = render;
$("active").onclick = () => { archived = false; render(); };
$("archive").onclick = () => { archived = true; render(); };
window.addEventListener("pageshow", event => { if (event.persisted) void load(); });
void load();
