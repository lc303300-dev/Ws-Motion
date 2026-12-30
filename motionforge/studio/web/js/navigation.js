import "./actions.js";
import {editorContext} from "./workspace-back.js";
// The embedded grade panel uses the enclosing workspace's return control.
const header = document.querySelector("body > header");
const params = new URLSearchParams(location.search);
const page = location.pathname;
const context = editorContext(params);
const workspaceName=context.get("panel")==="mcp"||context.get("mode")==="mcp"?"MCP":
  context.get("mode")==="story"?"剧情":context.get("mode")==="cut"?"剪辑":"Motion";
function href(path) {
  return path + (context.size ? "?" + context : "");
}

function buildNavigation() {
  const anchor = header.querySelector("#back, #studio-back");
  const workspace = header.querySelector(".workspace-left");
  const trigger = document.createElement("button");
  trigger.type = "button";
  trigger.id = "studio-menu-button";
  trigger.title = "主菜单";
  trigger.setAttribute("aria-label","MotionForge 主菜单");
  trigger.setAttribute("aria-expanded","false");
  trigger.setAttribute("aria-controls","studio-menu");
  trigger.setAttribute("popovertarget","studio-menu");
  trigger.innerHTML = '<i aria-hidden="true"></i><span>MotionForge</span><svg width="14" height="14" viewBox="0 0 16 16" aria-hidden="true"><path d="m4 6 4 4 4-4" fill="none" stroke="currentColor" stroke-width="1.6"/></svg>';
  const menu = document.createElement("div");
  menu.id = "studio-menu";
  menu.popover = "auto";
  menu.setAttribute("role","navigation");
  menu.setAttribute("aria-label","工作区导航");
  document.body.append(menu);
  (workspace || header).prepend(trigger);
  if (anchor) {
    trigger.before(anchor);
    anchor.className = "studio-return";
    anchor.dataset.icon = "back";
    if(page==="/3d")anchor.href=href("/");
  }

  const icons = {
    home:"M3 10 12 3l9 7v11h-6v-7H9v7H3Z",
    edit:"M4 4h16v16H4z M4 10h16M9 10v10",
    reference:"M3 5h18v14H3z M10 9l5 3-5 3z",
    ai:"M9 3Q9 12 1 12Q9 12 9 21Q9 12 17 12Q9 12 9 3ZM18 2v6m-3-3h6M19 15v6m-3-3h6",
    settings:"M3 7h5m4 0h9M3 17h10m4 0h4M8 5h4v4H8zM13 15h4v4h-4z",
  };
  function row(id, label, icon, path) {
    const item = document.createElement(path ? "a" : "button");
    item.id = id;
    if (path) {
      item.href = href(path);
      if (page === path) item.setAttribute("aria-current","page");
    } else item.type = "button";
    item.textContent = label;
    const line = document.createElement("div");
    line.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="'+icons[icon]+'"/></svg>';
    line.append(item);
    menu.append(line);
    return item;
  }
  if (workspace) row("library-link","项目库","home","/projects");
  else if (page !== "/") row("nav-library","项目库","home","/projects");
  if (page !== "/" && page !== "/projects" && context.has("project")) {
    row("nav-editor",workspaceName,"edit","/");
  }
  if (menu.childElementCount) menu.append(document.createElement("hr"));
  row("reference-link","动态参考","reference","/references");
  row("ai-setup","AI 环境","ai");
  row("settings-link","设置","settings","/settings");
  import("./neural-setup.js");

  function place() {
    const box = trigger.getBoundingClientRect();
    menu.style.left = Math.max(6, Math.min(box.left, innerWidth-224)) + "px";
    menu.style.top = box.bottom + 7 + "px";
  }
  menu.addEventListener("beforetoggle", e => {
    const open = e.newState === "open";
    trigger.setAttribute("aria-expanded", String(open));
    if (open) place();
  });
  addEventListener("resize",place);
  menu.addEventListener("click", e => {
    const item = e.target.closest("button,a");
    if (!item) return;
    if (item.hasAttribute("aria-current")) e.preventDefault();
    menu.hidePopover();
  },true);
  addEventListener("keydown", e => {
    if (!menu.matches(":popover-open") && !(e.target === trigger && e.key === "ArrowDown")) return;
    e.stopImmediatePropagation();
    if (e.key === "Escape") {
      e.preventDefault();
      menu.hidePopover();
      trigger.focus();
    } else if (["ArrowUp","ArrowDown","Home","End"].includes(e.key)) {
      e.preventDefault();
      menu.showPopover();
      const items = [...menu.querySelectorAll("a,button")];
      const i = items.indexOf(document.activeElement);
      const n = e.key === "Home" ? 0 : e.key === "End" ? items.length-1 :
        e.key === "ArrowDown" ? i+1 : i<1 ? items.length-1 : i-1;
      items[n%items.length].focus();
    }
  },true);
  document.addEventListener("focusin", e => {
    if (menu.matches(":popover-open") && !menu.contains(e.target) && !trigger.contains(e.target)) menu.hidePopover();
  });

  if(!anchor)return;
  const labels={"/projects":"项目库","/settings":"设置","/references":"动态参考","/export":"导出","/3d":"三维工作室","/grade":"调色台"};
  let destination=context.has("project")?workspaceName:"工作区";
  if (["/settings","/references","/export"].includes(page)) {
    const previous = document.referrer ? new URL(document.referrer) : null;
    const internal = previous?.origin === location.origin &&
      (previous.pathname==="/" || Object.hasOwn(labels,previous.pathname)) &&
      previous.pathname !== page;
    anchor.href = internal && previous.pathname !== "/" ? previous.href :
      href(context.has("project") || page === "/export" ? "/" : "/projects");
    destination=labels[anchor.pathname]||destination;
    if (internal && history.length > 1) {
      anchor.addEventListener("click", e => {
        if (e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
        e.preventDefault();
        history.back();
      });
    }
  }
  anchor.title="返回"+destination;
  anchor.setAttribute("aria-label",anchor.title);
}
if (parent === window || !params.has("embedded")) buildNavigation();
