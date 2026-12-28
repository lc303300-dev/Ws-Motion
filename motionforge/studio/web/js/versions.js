import { confirmDelete } from "./confirm.js";
import { versionTime } from "./version-time.js";

const $ = id => document.getElementById(id);

export function bindVersions({getProject, pause, settle, prepareNavigation, navigate, seek, api, status}) {
  const versionsDialog = $("versions-dialog"), versionForm = $("version-form");
  function versionError(message) {
    $("version-error").textContent = message;
    $("version-error").hidden = !message;
  }
  const manager = $("versions");
  const filter = $("version-filter"), order = $("version-sort"), tools = $("version-tools");
  let versionRequest = 0, catalog = null;
  $("versions-link").onclick = () => {
    if (!getProject() || manager.open) return;
    pause();
    catalog = null;
    filter.value = "";
    tools.hidden = true;
    $("version-count").textContent = "";
    $("version-list").textContent = "正在读取版本…";
    manager.showModal();
    void loadVersions();
  };
  $("manager-close").onclick = () => manager.close();
  manager.onclick = event => {
    if (event.target !== manager) return;
    const box = manager.getBoundingClientRect();
    if (event.clientX < box.left || event.clientX > box.right ||
        event.clientY < box.top || event.clientY > box.bottom) manager.close();
  };
  function revealVersion() {
    const list = $("version-list"), current = list.querySelector("[aria-current]");
    if (!current || !list.clientHeight) return;
    const offset = current.getBoundingClientRect().top - list.getBoundingClientRect().top;
    if (offset < 0 || offset + current.offsetHeight > list.clientHeight) list.scrollTop += offset - 6;
  }
  async function openVersion(id, replace = false) {
    if (id === getProject().projectId) { manager.close(); return; }
    await prepareNavigation();
    versionsDialog.close();
    manager.close();
    navigate(id, replace);
  }
  async function removeVersion(item) {
    await prepareNavigation();
    const current = item.id === getProject().projectId;
    const prompt = "删除版本「" + item.name + "」？" + (current ? "删除后将切回主版本。" : "") +
      "可以从版本列表底部的「已删除」恢复。素材、导出文件和其他版本都会保留。";
    confirmDelete(prompt, async () => {
      const result = await api("versions/delete", { versionId: item.id });
      if (current) await openVersion(result.nextProjectId, true);
      else await loadVersions();
    }, loadVersions);
  }

  function versionLabel(item) {
    const label = document.createElement("span");
    label.className = "version-label";
    label.append(item.name);
    const stamp = versionTime(item);
    if (stamp) {
      const time = document.createElement("time");
      time.dateTime = new Date(item.mtime * 1000).toISOString();
      time.title = "最后更新 · 本地时间";
      time.textContent = stamp;
      label.append(time);
    }
    return label;
  }

  function versionRow(item) {
    const row = document.createElement("div");
    row.className = "version-row";
    const open = document.createElement("button");
    open.className = "version-open";
    open.type = "button";
    open.title = item.name + " · " + item.taskId;
    const tags = [];
    if (item.id === getProject().projectId) {
      row.setAttribute("aria-current", "true");
      tags.push("当前版本");
    }
    if (item.archived) tags.push("已归档");
    open.append(versionLabel(item));
    if (tags.length) {
      const note = document.createElement("small");
      note.textContent = tags.join(" · ");
      open.append(note);
    }
    open.onclick = () => openVersion(item.id);
    row.append(open);
    if (item.id !== getProject().projectId) {
      const compare = document.createElement("button");
      compare.className = "quiet version-compare";
      compare.type = "button";
      compare.setAttribute("aria-haspopup", "dialog");
      compare.title = "比较「" + item.name + "」与当前版本";
      compare.setAttribute("aria-label", compare.title);
      compare.textContent = "对比";
      compare.onclick = async () => {
        compare.disabled = true;
        try {
          const { showChanges } = await import("./version-changes.js");
          await settle();
          if (manager.open && compare.isConnected && getProject()) {
            showChanges(item, {manager, api, getProject, prepareNavigation, navigate, seek});
          }
        } catch (error) { status(error.message, true); }
        finally { compare.disabled = false; }
      };
      row.append(compare);
    }
    if (item.canDelete) {
      const remove = document.createElement("button");
      remove.className = "quiet version-delete";
      remove.type = "button";
      remove.title = "删除版本";
      remove.setAttribute("aria-label", "删除版本 " + item.name);
      remove.innerHTML = '<svg viewBox="0 0 20 20" width="15" height="15" aria-hidden="true"><path d="M3 5h14M8 5V3h4v2m-7 0 1 12h8l1-12M8 8l.4 6m3.6-6-.4 6" stroke="currentColor" stroke-width="1.5" fill="none" stroke-linecap="round" stroke-linejoin="round"/></svg>';
      remove.onclick = () => removeVersion(item);
      row.append(remove);
    }
    return row;
  }
  function deletedVersions(items, expanded) {
    const details = document.createElement("details");
    details.open = expanded;
    const summary = document.createElement("summary");
    summary.textContent = "已删除（" + items.length + "）";
    details.append(summary);
    for (const item of items) {
      const row = document.createElement("div"), label = document.createElement("span");
      row.className = "version-row";
      label.className = "version-removed";
      label.append(versionLabel(item));
      const restore = document.createElement("button");
      restore.type = "button";
      restore.className = "quiet version-restore";
      restore.textContent = "恢复";
      restore.dataset.icon = "reset";
      restore.setAttribute("aria-label", "恢复版本 " + item.name);
      restore.onclick = async () => {
        restore.disabled = true;
        try {
          await api("versions/restore", { versionId: item.id });
          await loadVersions();
          status("已恢复版本「" + item.name + "」");
        } catch (error) {
          restore.disabled = false;
          status(error.message, true);
        }
      };
      row.append(label, restore);
      details.append(row);
    }
    return details;
  }
  function showMatches() {
    if (!catalog) return;
    const list = $("version-list"), terms = filter.value.toLowerCase().trim().split(/\s+/);
    const matches = items => {
      const rows = items.filter(item => [item.name, item.taskId, versionTime(item)]
        .some(field => field && terms.every(term => field.toLowerCase().includes(term))));
      if (order.value === "recent") rows.sort((a,b) => (b.mtime ?? 0) - (a.mtime ?? 0));
      return rows;
    };
    const versions = matches(catalog.versions), removed = matches(catalog.deleted ?? []);
    const searching = !!filter.value.trim();
    const expanded = searching || !!list.querySelector("details[open]");
    $("version-count").textContent = (searching ? versions.length + " / " : "") + catalog.versions.length;
    list.replaceChildren(...versions.map(versionRow));
    if (removed.length) list.append(deletedVersions(removed, expanded));
    if (!list.childElementCount) {
      const empty = document.createElement("div");
      empty.id = "version-empty";
      empty.textContent = "没有匹配的版本";
      list.append(empty);
    }
    if (searching) list.scrollTop = 0;
    else revealVersion();
  }
  filter.oninput = order.onchange = showMatches;
  filter.onkeydown = event => {
    if (event.isComposing) return;
    if (event.key === "Escape" && filter.value) {
      event.preventDefault();
      filter.value = "";
      showMatches();
    }
    const rows = $("version-list").querySelectorAll(".version-open");
    if (event.key === "Enter" && rows.length === 1) rows[0].click();
    if (event.key === "ArrowDown" && rows.length) {
      event.preventDefault();
      rows[0].focus();
    }
  };
  async function loadVersions() {
    if (!manager.open) return;
    const request = ++versionRequest;
    const list = $("version-list");
    try {
      await settle();
      if (!manager.open || request !== versionRequest) return;
      const data = await api("versions");
      if (!manager.open || request !== versionRequest) return;
      const focusSearch = !catalog && document.activeElement === $("manager-close");
      catalog = data;
      tools.hidden = !filter.value && data.versions.length + (data.deleted?.length || 0) < 5;
      showMatches();
      if (focusSearch && !tools.hidden && matchMedia("(pointer: fine)").matches) filter.focus();
    } catch (error) {
      if (manager.open && request === versionRequest) list.textContent = error.message;
    }
  }
  $("versions-close").onclick = () => versionsDialog.close();
  $("version-create").onclick = async () => {
    await prepareNavigation();
    if (!manager.open || versionsDialog.open || getProject().externalError) return;
    versionError("");
    versionForm.reset();
    versionsDialog.showModal();
    $("version-name").focus();
  };
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && manager.open) void loadVersions();
  });
  versionForm.onsubmit = async event => {
    event.preventDefault();
    const button = versionForm.querySelector("button");
    if (button.disabled) return;
    button.disabled = $("versions-close").disabled = true;
    versionsDialog.oncancel = event => event.preventDefault();
    versionError("");
    try {
      const name = $("version-name").value.trim();
      const result = await api("versions", { revision: getProject().revision, fingerprint: getProject().fingerprint, name });
      await openVersion(result.id);
    } catch (error) {
      versionError(error.message);
    } finally {
      button.disabled = $("versions-close").disabled = false;
      versionsDialog.oncancel = null;
    }
  };
}
