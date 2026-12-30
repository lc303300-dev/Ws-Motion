// Keep the actual editor, its selection and unsaved drafts alive under MCP.
// Register ahead of the cut tools so keyboard commands never edit a hidden track.
const $ = id => document.getElementById(id);
const visible = () => document.body.matches(".finishing:not(.reviewing)");
const wantsMcp = () => {
  const p = new URLSearchParams(location.search);
  return p.get("panel") === "mcp" || p.get("mode") === "mcp";
};
addEventListener("keydown", event => {
  if (!visible() || document.querySelector("dialog:modal,:popover-open")) return;
  if (event.key === "Escape" && !event.isComposing && !event.target.matches("select")) {
    const panel = $("mcp-workspace");
    const cancel = panel.querySelector(panel.ariaBusy === "true" ? "[data-mcp-stop]" : "[data-mcp-cancel]");
    if (cancel) { event.preventDefault(); cancel.click(); }
  }
  // Keep default keyboard behavior for links, text editing and native form controls.
  event.stopImmediatePropagation();
}, true);

export function finishingMode(source, read, pause) {
  const trigger = $("mcp-mode"), panel = $("mcp-workspace");
  const toolbar = trigger.closest(".toolbar"), group = trigger.closest(".workspace-switch");
  let desk, active = false, generation = 0;
  const measure = () => {
    if (visible()) panel.style.top = toolbar.getBoundingClientRect().height + "px";
  };
  new ResizeObserver(measure).observe(toolbar);
  function selectTab() {
    for (const tab of group.querySelectorAll("button")) {
      tab.setAttribute("aria-pressed", String(tab.id === (active ? "mcp" : source) + "-mode"));
    }
    for (const id of ["library-link", "reference-link", "settings-link"]) {
      const link = $(id);
      if (!link) continue;
      const target = new URL(link.href);
      if (target.searchParams.get("mode") === "mcp") target.searchParams.delete("mode");
      if (active) target.searchParams.set("panel","mcp");
      else target.searchParams.delete("panel");
      link.href = target;
    }
  }
  async function switchTo(on, push = true) {
    if (trigger.disabled || active === on) return;
    const ticket = ++generation;
    if (on) {
      await pause();
      if (ticket !== generation || !read()) return;
    }
    active = on;
    if (push) {
      const url = new URL(location.href);
      if (url.searchParams.get("mode") === "mcp") url.searchParams.delete("mode");
      if (on) url.searchParams.set("panel", "mcp");
      else url.searchParams.delete("panel");
      url.searchParams.set("project", read().project);
      history.pushState(history.state, "", url);
    }
    document.body.classList.toggle("finishing", on);
    panel.hidden = !on;
    if (source === "story") $("export-link").hidden = !on;
    selectTab();
    const tab = on ? trigger : $(source + "-mode");
    tab.focus({preventScroll:true});
    if (!on) return;
    measure();
    if (!desk) {
      panel.textContent = "正在读取关联工程…";
      try {
        const {finishingDesk} = await import("./finishing.js");
        if (ticket !== generation) return;
        desk = finishingDesk(panel, read);
      } catch {
        panel.textContent = "无法载入 MCP 工作区，请切回原工作区后重试。";
        return;
      }
    }
    desk.open();
  }
  trigger.onclick = () => switchTo(true);
  group.addEventListener("click", event => {
    const tab = event.target.closest("button");
    if (!tab || tab === trigger) return;
    if (!active) { ++generation; return; }
    if (tab.id === source + "-mode") event.stopImmediatePropagation();
    // Other workspace buttons retain their native navigation and save behavior.
    void switchTo(false, tab.id === source + "-mode");
  }, true);
  addEventListener("popstate", () => switchTo(wantsMcp(), false));
  addEventListener("pageshow", event => {
    if (!event.persisted) return;
    if (active !== wantsMcp()) void switchTo(wantsMcp(), false);
    else if (active) desk?.open();
  });
  return {
    get active() { return active; },
    ready() {
      const first = trigger.disabled;
      trigger.disabled = false;
      if (active) selectTab();
      if (first && wantsMcp()) void switchTo(true, false);
    },
  };
}
