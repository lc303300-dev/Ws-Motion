// Only the local record is read on entry. An explicit request to the bound Agent
// goes through the version's existing queue and receipt API, never a second host.
import {icon} from "./actions.js";
import {editorContext} from "./workspace-back.js";

const names = {ae:"AE", pr:"PR", jianying:"剪映"};
const formats = {ae:"aep", pr:"premiere", jianying:"jianying"};
const objects = {ae:"合成或图层", pr:"序列或片段", jianying:"草稿或片段"};
const creation = {
  ae:"导出分层 AEP 后，在 After Effects 中打开文件并核对合成和字体。",
  pr:"导出 XML 后，在 Premiere Pro 中导入新序列。请核对序列身份、字幕与调色。",
  jianying:"导出草稿 ZIP 后，按包内说明在接收端打开新草稿。请核对素材与剪点。"
};
const fields = {
  text:"文字", scale:"缩放", position:"位置", opacity:"不透明度", rotation:"旋转",
  markers:"标记", cut:"切点", cutFrame:"切点（帧）", duration:"时长", color:"颜色", grade:"调色",
  startFrame:"起始帧", durationFrames:"总帧数", fps:"帧率", dropFrame:"丢帧时间码", rollSafe:"已核对切点",
  leftId:"左片段", rightId:"右片段", leftFrames:"左片段帧数", rightFrames:"右片段帧数",
  tailFrames:"片尾余量（帧）", headFrames:"片头余量（帧）", lastKeyFrame:"末关键帧",
  previousKeyFrame:"上一关键帧", parentId:"父级", interpolation:"插值", otherKeys:"其他关键帧",
  timing:"时间位置", audio:"声音", otherLayers:"其他图层", adjustments:"调整条", appearance:"画面属性",
};
const fieldName = key => Object.hasOwn(fields,key) ? fields[key] : key;
const outcomes = {pending:"待核对", alreadySatisfied:"已满足目标", matched:"读数与目标一致", notAccepted:"确认未受理"};
const operations = {title:"修改文字", roll:"移动切点", marker:"添加标记", lastKey:"移动末关键帧", restore:"恢复属性"};
const uses = {candidate:"尚未入轨", inUse:"已在原位置使用", useChanged:"已引用，使用区间有变化",
  targetMissing:"原片段未找到", targetChanged:"原片段有变化", assetChanged:"素材登记已变化",
  mediaChanged:"候选文件已变化", mediaUnavailable:"无法读取候选文件"};
const interval = ([start,stop]) => "[" + start + ", " + stop + ")";
const rate = ([n,d]) => (d === 1 ? n : n + "/" + d) + " fps";
function node(tag, text, className) {
  const el = document.createElement(tag);
  if (text != null) el.textContent = text;
  if (className) el.className = className;
  return el;
}
function row(...items) {
  const box = node("div", null, "mf-row");
  box.append(...items.filter(Boolean));
  return box;
}
function button(label, action, glyph, style) {
  const item = node("button", label, style);
  item.type = "button";
  item.onclick = action;
  return icon(item, glyph);
}
function hint(text) { return node("p", text, "mf-note"); }
function warning(text) { return node("p", text, "mf-warning"); }
function label(title, control) {
  const wrap = node("label");
  wrap.append(node("span", title), control);
  return wrap;
}
function value(item) {
  if (item == null) return "未读到";
  if (typeof item === "boolean") return item ? "是" : "否";
  if (item === "") return "空";
  if (Array.isArray(item)) return item.map(value).join("、");
  if (typeof item === "object") return Object.entries(item).map(([k,v]) => k + " " + value(v)).join(" · ");
  return String(item);
}
function facts(entries) {
  const list = node("dl");
  for (const [key, text] of entries) list.append(node("dt", key), node("dd", text));
  return list;
}
function timestamp(iso) {
  const date = new Date(iso);
  return Number.isFinite(date.getTime()) ? date.toLocaleString("zh-CN", {hour12:false}) : "时间待核对";
}
async function request(project, path, body, signal) {
  const response = await fetch("/api/" + path + "?" + new URLSearchParams({project}), {
    method:body ? "POST" : "GET", cache:"no-store",
    headers:{"Content-Type":"application/json", "X-Studio-Action":"finishing"},
    body:body && JSON.stringify(body), signal:signal || AbortSignal.timeout?.(30000)
  });
  const result = await response.json();
  if (!response.ok || result.ok === false) {
    throw Error(typeof result.detail === "string" ? result.detail :
      result.message || "操作未确认，请刷新记录后核对。");
  }
  return result;
}

export function finishingDesk(root, read) {
  const side = node("aside"), main = node("article"), status = node("div", "", "mf-status");
  const content = node("div"), context = node("div", "", "mf-context");
  const stopRead = button("取消读取", () => pendingRead?.abort(), "close");
  stopRead.dataset.mcpStop = "";
  stopRead.hidden = true;
  const refresh = button("刷新记录", () => open(true), "sync");
  refresh.title = "只读取本版本保存的记录，不会连接外部软件或发送消息";
  side.setAttribute("aria-label", "关联工程");
  status.setAttribute("role","status");
  main.append(row(context, stopRead, refresh), status, content);
  root.replaceChildren(side, main);

  let model, current, host, busy = false, draft, receipt, loading, scope, pendingRead;
  const getHost = id => model.apps.find(v => v.app === id);
  const selected = () => model.links.find(v => v.id === current);
  const query = body => request(scope.project, "finishing", body, pendingRead?.signal);
  const message = (text = "", danger = false) => {
    status.textContent = text;
    status.classList.toggle("mf-warning", danger);
  };
  const noteKey = () => "motion.mcp.receipt." + scope.project;
  function rememberLink() {
    try {
      const key = "motion.mcp.link." + scope.project;
      if (current) sessionStorage.setItem(key, current);
      else sessionStorage.removeItem(key);
    } catch {}
  }
  async function run(task, text = "正在读取记录…", cancellable = false) {
    if (busy) return;
    const focused = document.activeElement;
    busy = true;
    refresh.disabled = true;
    side.inert = content.inert = true;
    let timer;
    if (cancellable) {
      pendingRead = new AbortController();
      stopRead.hidden = true;
      timer = setTimeout(() => { stopRead.hidden = false; }, 650);
    }
    root.setAttribute("aria-busy", "true");
    message(text);
    try {
      message(await task() || "");
    } catch (error) {
      message(error.name === "AbortError" ? "已取消读取。" : error.name === "TypeError" || error.name === "TimeoutError"
        ? "暂时无法确认结果，请检查 Studio 连接并刷新记录。"
        : error.message, true);
    } finally {
      clearTimeout(timer);
      stopRead.hidden = true;
      pendingRead = null;
      side.inert = content.inert = false;
      root.removeAttribute("aria-busy");
      busy = refresh.disabled = false;
      if (!root.hidden && document.activeElement === document.body && focused && root.contains(focused)) {
        focused.focus({preventScroll:true});
      }
      if (loading && !root.hidden) open();
    }
  }
  function choose(id, app) {
    current = id;
    rememberLink();
    host = app;
    message();
    render();
    const title = content.querySelector("h1");
    title.tabIndex = -1;
    title.focus({preventScroll:true});
    if (matchMedia("(max-width:680px)").matches) main.scrollIntoView({block:"start"});
  }
  function open(keepScope = false) {
    if (busy) { loading = true; return; }
    loading = false;
    const editor = read();
    if (!editor) return;
    const initial = editor.project !== scope?.project;
    if (initial) {
      model = draft = current = host = receipt = undefined;
      side.replaceChildren();
      content.replaceChildren();
    }
    const changed = editor.useId !== scope?.useId || JSON.stringify(editor.uses) !== JSON.stringify(scope?.uses);
    scope = editor;
    context.textContent = [scope.source, scope.name, scope.time, scope.version].filter(Boolean).join("  /  ");
    void run(async () => {
      const result = await query({action:"list"});
      if (read()?.project !== scope.project) return;
      model = result;
      const matching = scope.useId ? model.links.filter(v => v.useId === scope.useId) : [];
      if (!keepScope && (changed || !host)) {
        // Do not silently pick the first of several links to one use.
        current = matching.length === 1 ? matching[0].id : undefined;
        host = undefined;
      }
      if (initial && (!scope.uses?.length || scope.useId)) {
        try {
          const stored = sessionStorage.getItem("motion.mcp.link." + scope.project);
          if (model.links.some(v => v.id === stored && (!scope.useId || v.useId === scope.useId))) current = stored;
        } catch {}
      }
      if (!selected()) {
        current = undefined;
        if (!scope.useId && !scope.uses?.length && !host && model.links.length === 1) current = model.links[0].id;
      }
      host = selected()?.app || (getHost(host) ? host : model.apps[0]?.app);
      try {
        const saved = JSON.parse(sessionStorage.getItem(noteKey()));
        if (/^[a-f0-9]{32}$/.test(saved?.token)) receipt = saved;
      } catch {}
      const notice = receipt && await checkReceipt();
      render();
      return notice;
    }, "正在读取本地记录…", true);
  }
  function render() {
    const link = selected(), app = getHost(host);
    const add = button("关联已有工程", () => bind(), "link");
    side.replaceChildren(node("h2", "关联工程"));
    if (!model.links.length) side.append(hint("本版本还没有关联。"));
    for (const item of model.links) {
      const pick = button("", () => choose(item.id, item.app), null, "mf-pick");
      pick.setAttribute("aria-pressed", String(item === link));
      pick.append(node("b", names[item.app]), node("strong", item.label),
        node("small", item.pending.length ? "结果待核对" : item.nativeState));
      pick.title = item.projectId + " / " + item.targetId;
      side.append(pick);
    }
    side.append(node("h2", "本机应用"));
    for (const item of model.apps) {
      const pick = button("", () => choose(null, item.app), null, "mf-app");
      pick.setAttribute("aria-pressed", String(!link && item === app));
      pick.append(node("span",item.name), node("small",item.status));
      side.append(pick);
    }
    const settings = node("a","管理应用权限");
    settings.href = "/settings?" + editorContext() + "#mcp-apps";
    settings.target = "_blank";
    settings.rel = "noopener";
    side.append(settings);
    side.append(button("关联历史", () => historyView(), "clock", "mf-quiet"));
    content.replaceChildren();
    if (!app) {
      content.append(node("h1", "本版本暂不可用"));
      return;
    }
    const pack = button("打包工程", () => packageView(app), "archive");
    if (!link) {
      const exact = scope.useId && model.links.filter(v => v.useId === scope.useId);
      const note = scope.uses?.length > 1 ? "已选择多处使用。关联工程时可指定其中一处或整片。" :
        exact?.length > 1 ? "当前选区有多个关联，请选择要核对的目标。" :
        scope.useId ? "当前选区未选定外部目标。" : "可从已有工程继续，或将当前版本交给专业软件。";
      content.append(node("h1",app.name), hint(note), row(add,
        button("新建工程", () => packageView(app, true), "plus"), pack),
        facts([["连接", app.status], ["可交付", app.format]]), hint(app.detail));
      if (app.enabled) agentAction(app);
    } else {
      content.append(node("h1", link.label), hint(app.name + " · " + app.status),
        facts([["工程",link.projectId], [objects[link.app],link.targetId],
          ["原生位置", (link.useId || "整片") + " · " + link.nativeState],
          ...(link.keep.length ? [["保留",link.keep.join("、")]] : [])]));
      if (link.useId && !link.nativeMatches) content.append(warning("请核对原生位置，关联后工程可能有变化。"));
      const count = link.returns?.length || 0;
      if (count) content.append(hint("已登记 " + count + " 份回传候选，实际使用情况需另行核对。"));
      if (link.canCheckShot || count) content.append(row(
        link.canCheckShot && button("预检单镜依赖", () => shotView(link), "layers"),
        count && button("核对候选入轨", () => returnsView({id:link.id}), "see")));
      if (link.pending.length) {
        content.append(warning("外部操作结果待核对，请先查原请求。"));
        for (const id of link.pending) content.append(button("查看目标与回执", () => resultView(id), "compare"));
      }
      if (link.observedAt) {
        content.append(node("h2", (link.source === "agent" ? "上次由 Agent 核对" : "上次记录") +
          " · " + timestamp(link.observedAt)));
        const changes = new Map(link.changes.map(change => [change.field,change]));
        const rows = Object.entries(link.values).filter(([field]) => !link.unknown.includes(field)).map(([field, item]) => {
          const change = changes.get(field);
          return [fieldName(field), change ? value(change.before) + " → " + value(change.after) : value(item)];
        });
        if (rows.length) content.append(facts(rows));
        if (link.removed?.length) content.append(warning("已移除 · " + link.removed.join("、")));
        for (const field of link.unknown) {
          const old = link.lastKnown?.[field];
          content.append(warning(fieldName(field) + (old == null ? "" : " · 上次 " + value(old)) + " · 本次未读到"));
        }
        const evidence = node("details");
        evidence.append(node("summary", "查看核对依据"), facts([["宿主版本",link.hostVersion || "未知"],
          ["连接器",link.connectorVersion || "未知"], ["依据",link.evidence || "暂无"]]));
        content.append(evidence);
      } else content.append(hint("尚未读取外部目标。关联仅记录位置。"));
      if (app.enabled) agentAction(app, link);
      else content.append(hint("此应用未启用，只能查看本地记录。"));
      content.append(row(pack, add, !link.pending.length && button("解除关联", () => unlink(link), null, "mf-quiet")));
    }
    if (draft) content.append(button("继续未保存的关联", () => bind(draft), "edit"));
  }
  function back() {
    const item = button("关联工程", () => {
      message();
      render();
      refresh.focus({preventScroll:true});
    }, "back", "mf-quiet");
    item.setAttribute("aria-label", "返回关联工程");
    item.dataset.mcpCancel = "";
    return item;
  }
  function historyView(offset = 0) {
    void run(async () => {
      const list = await query({action:"list", includeInactive:true});
      const page = await query({action:"history", offset, limit:10});
      content.replaceChildren(back(), node("h1","关联历史"));
      if (!page.events.length) content.append(hint("本版本还没有关联记录。"));
      const labels = {bind:"建立关联", unlink:"解除关联", observe:"核对外部状态", candidate:"登记回传候选",
        prepare:"登记外部操作", recover:"核对原请求"};
      for (const event of page.events) {
        const link = list.links.find(v => v.id === event.id);
        const section = node("details");
        section.append(node("summary", [timestamp(event.at), link?.label, labels[event.action],
          outcomes[event.status]].filter(Boolean).join(" · ")));
        const entries = link ? [["目标",[names[link.app],link.projectId,link.targetId].join(" / ")]] : [];
        for (const [key, v] of Object.entries(event.values || {})) entries.push([fieldName(key),value(v)]);
        if (event.unknown?.length) entries.push(["未读到",event.unknown.map(fieldName).join("、")]);
        if (event.removed?.length) entries.push(["已移除",event.removed.map(fieldName).join("、")]);
        if (event.evidence) entries.push(["依据",event.evidence]);
        section.append(facts(entries));
        if (event.requestId) section.append(button("查看目标与回执", () => resultView(event.requestId), "compare"));
        content.append(section);
      }
      content.append(row(offset > 0 && button("较新", () => historyView(offset - 10), "left"),
        offset + page.events.length < page.total && button("更早", () => historyView(offset + 10), "right")));
    }, "正在读取关联历史…", true);
  }
  function resultView(requestId) {
    void run(async () => {
      const {receipt:item} = await query({action:"result", requestId});
      if (!item) throw Error("本版本未找到该请求，请刷新关联记录。");
      if (item.operation === "candidate") {
        content.replaceChildren(back(), node("h1","回传候选 · " + item.assetId),
          hint("登记于 " + timestamp(item.createdAt) + "，当前是否入轨需另行核对。"),
          facts([["原生位置", item.useId],["目标帧区间",interval(item.frameRange)],
            ["素材入点帧",item.sourceInFrame],["素材帧数",item.frames],["核对依据",item.evidence]]),
          button("核对候选入轨", () => returnsView({requestId}), "see"));
        return;
      }
      content.replaceChildren(back(), node("h1",operations[item.operation] || "外部操作"),
        hint([names[item.app],item.projectId,item.targetId].join(" / ")),
        node("h2",outcomes[item.status] || "状态待核对"), hint("操作前 → 目标"),
        facts(Object.entries(item.target).map(([k,v]) => [fieldName(k), value(item.before[k]) + " → " + value(v)])));
      if (item.unresolved?.length) content.append(warning("仍需核对 · " + item.unresolved.map(fieldName).join("、")));
      if (item.status === "pending") content.append(warning("仅登记了操作意图，尚未确认实际结果。请勿重复写入。"));
      content.append(facts([["请求号",item.requestId],["登记时间",timestamp(item.createdAt)],
        ["依据",item.checkEvidence || item.evidence]]));
    }, "正在读取原请求…", true);
  }
  function shotView(link) {
    void run(async () => {
      const shot = await query({action:"shot", id:link.id});
      const target = shot.target;
      content.replaceChildren(back(),node("h1","单镜依赖 · " + link.label),
        hint("仅预检原生版本。未读取 AE，也未创建或导出文件。"));
      const entries = [["使用位置",shot.useId],["工程帧区间",interval(shot.frameRange) + " · " + rate(shot.fps)]];
      if (target?.assetId) entries.push(["素材",target.assetId]);
      if (target?.sourceSeconds) entries.push(["原片秒区间",interval(target.sourceSeconds)]);
      if (target?.loop || target?.remapped) entries.push(["时间映射", "有循环或时间重映射，需单独核对"]);
      for (const [title, ids] of [["声音",shot.audio],["调整条",shot.adjustments],["摄影机",shot.cameras],
        ["共享合成",shot.sharedCompositions]]) {
        if (ids.length) entries.push([title, ids.join("、")]);
      }
      const layers = node("details");
      layers.append(node("summary","查看 " + shot.layers.length + " 个相关图层"),
        facts(shot.layers.map(l => [l.comp + " / " + l.id, [l.assetId || l.type,
          l.parent && "父级 " + l.parent, l.fontId && "字体 " + l.fontId, l.masks && l.masks + " 个遮罩",
          l.effects?.join("、")].filter(Boolean).join(" · ")])));
      content.append(facts(entries),layers,node("h2",shot.ready ? "原生依赖预检通过" : "依赖待补齐"),
        ...shot.missing.map(warning),...shot.warnings.map(hint));
    }, "正在只读核对单镜依赖…", true);
  }
  function returnsView(filter) {
    void run(async () => {
      const result = await query({action:"returns", ...filter});
      content.replaceChildren(back(), node("h1","回传候选"),
        hint("本次仅核对本地素材与原生时间线。已入轨的片段仍需用户确认是否采用。"));
      if (!result.candidates.length) content.append(hint("此版本没有对应的候选。"));
      for (const item of result.candidates) {
        content.append(node("h2",item.assetId + " · " + (uses[item.state] || "待核对")),
          facts([["使用位置",item.useId], ["目标帧区间",interval(item.frameRange) + " · " + rate(item.fps)],
            ["素材入点帧",item.sourceInFrame],["登记帧数",item.frames],["核对依据",item.evidence]]));
        if (item.changed?.length) content.append(warning("登记后已变化 · " + item.changed.map(fieldName).join("、")));
        if (item.warning) content.append(warning(item.warning));
      }
    }, "正在核对本地文件与入轨位置…", true);
  }
  function cancel(action = render) {
    const item = button("取消", () => {
      message();
      action();
      root.querySelector("button[aria-pressed=true]")?.focus({preventScroll:true});
    }, "close");
    item.dataset.mcpCancel = "";
    return item;
  }
  function bind(saved) {
    const form = node("form"), app = node("select"), range = node("select");
    for (const a of model.apps) app.add(new Option(a.name, a.app));
    app.value = saved?.app || host;
    const field = (placeholder, limit = 128) => {
      const input = node("input");
      input.required = true;
      input.maxLength = limit;
      input.autocomplete = "off";
      input.placeholder = placeholder;
      return input;
    };
    const title = field("例如「访谈 · 第二次全景」"), project = field("外部工程的稳定标识");
    const target = field("请使用稳定标识，避免同名误绑"), keep = field("选填，用顿号分隔", 320);
    const targetLabel = label("",target);
    keep.required = false;
    range.add(new Option("整片", ""));
    const options = scope.useId ? [scope.useId] : scope.uses || [];
    for (const key of options) range.add(new Option("当前选区 · " + key,key));
    const original = saved?.useId ?? scope.useId;
    if (original && !options.includes(original)) range.add(new Option("原选区 · " + original,original));
    range.value = original || "";
    title.value = saved?.label || "";
    project.value = saved?.projectId || "";
    target.value = saved?.targetId || "";
    keep.value = saved?.keep || "";
    const change = () => {
      targetLabel.firstChild.textContent = objects[app.value] + " ID";
      draft = {app:app.value, label:title.value, projectId:project.value, targetId:target.value,
        useId:range.value, keep:keep.value};
    };
    change();
    form.oninput = change;
    const save = button("保存关联", null, "link");
    save.type = "submit";
    form.append(label("软件",app), label("关联范围",range), label("显示名称",title), label("外部工程 ID",project),
      targetLabel, label("需要保留",keep), row(save, cancel(() => { draft = null; render(); })));
    const expected = model.revision;
    form.onsubmit = event => {
      event.preventDefault();
      if (!form.reportValidity() || busy) return;
      change();
      const item = {...draft, projectId:draft.projectId.trim(), targetId:draft.targetId.trim(), label:draft.label.trim()};
      void run(async () => {
        const result = await query({action:"bind", ...item, revision:expected,
          keep:item.keep.split(/[、，,]/).map(v => v.trim()).filter(Boolean)});
        model = result;
        draft = null;
        current = result.id;
        rememberLink();
        host = item.app;
        render();
        return "关联已保存，外部工程尚未核对。";
      }, "正在保存关联…");
    };
    content.replaceChildren(node("h1","关联已有工程"),
      hint("仅记录当前版本对应的外部目标。不清楚 ID 时可请已连接的 Agent 先核对。"), form);
    title.focus();
  }
  function unlink(link) {
    const remove = button("确认解除", () => run(async () => {
      model = await query({action:"unlink", id:link.id, revision:model.revision});
      current = undefined;
      rememberLink();
      render();
      return "已解除关联。";
    }, "正在解除关联…"));
    content.replaceChildren(node("h1","解除「" + link.label + "」的关联？"),
      hint("仅解除本版本的关联。外部文件和历史记录会保留，已发出的操作不会撤销。"), row(remove, cancel()));
    remove.nextElementSibling.focus();
  }
  function packageView(app, create = false) {
    const target = selected();
    const media = node("select"), report = node("div"), originals = node("input");
    originals.type = "checkbox";
    const fallback = label("仅本次交接未增强原片",originals);
    fallback.hidden = true;
    media.add(new Option("包含原片", "include"));
    if (app.app === "jianying") media.add(new Option("不含原片 · 换机重连", "relink"));
    const link = node("a", "前往导出设置", "mf-next");
    const preview = () => run(async () => {
      report.replaceChildren();
      link.hidden = true;
      const includeMedia = media.value === "include";
      const check = await query({action:"package", app:app.app, includeMedia, originalsOnly:originals.checked});
      fallback.hidden = !originals.checked && !check.needsOriginalsConsent;
      report.append(node("h2",check.format), hint(check.summary));
      report.append(hint(check.checks.join(" · ")));
      for (const item of check.warnings) report.append(warning(item));
      for (const item of check.missing) report.append(warning(item));
      const params = editorContext();
      params.set("project",scope.project);
      params.set("package",formats[app.app]);
      params.set("includeMedia",String(includeMedia));
      link.href = "/export?" + params;
      link.hidden = !check.ready;
      return "已预检，尚未导出。";
    }, "正在核对工程依赖…", true);
    media.onchange = originals.onchange = preview;
    content.replaceChildren(node("h1",(create?"新建工程":"打包工程") + " · " + app.name),
      ...(create ? [hint(creation[app.app])] : []),
      hint("来源 · MotionForge " + scope.version + " · 整片"),
      warning(target ? "无法直接打包外部工程「" + target.label + "」。以下仅交付原生版本，不含外部手调。" :
        "当前仅支持从原生版本交付文件，不含外部工程的手调。"),
      ...(app.app === "jianying" ? [label("视频原片",media)] : []),
      fallback, report, row(link,button("重新预检",preview,"sync"),cancel()));
    void preview();
  }
  function agentAction(app, link) {
    // The queue accepts only a known link id or an application name here.
    // Titles and observations are untrusted data, never copied into instructions.
    const connected = document.querySelector(".toolbar [data-agent-connect]");
    if (receipt) {
      const actions = row(button("查看核对回执", () => open(true), "sync"));
      if (receipt.uncertain) {
        actions.append(button("结束等待", () => {
          const release = button("已核对对话，结束等待", () => {
            clearReceipt();
            render();
            message("已结束本页等待，未重发消息。");
          });
          content.replaceChildren(node("h1","是否已在接收对话中核对原请求？"),
            hint("结束等待只清除此页的投递提醒。已发出的请求仍可能生效。"),
            row(release,cancel()));
          release.nextElementSibling.focus();
        }));
      }
      content.append(actions);
      return;
    }
    const ask = button("请 Agent 核对", () => {
      const editor = read();
      if (!editor?.destination || connected.dataset.health !== "ready") {
        connected.click();
        return;
      }
      const save = node("input");
      save.type = "checkbox";
      const range = editor.useId ? "当前选区 · " + editor.useId : "整片";
      const optional = !link && !(editor.uses?.length > 1) ?
        [label("目标唯一时，保存本版本的本地关联（" + range + "）",save)] : [];
      const confirm = button("发送核对请求", () => send(app, link, editor, save.checked), "send");
      content.replaceChildren(node("h1","请 Agent 核对"),
        hint((link?.label || app.name) + " · 将发送到当前连接的对话。"),
        hint("请 Agent 只读核对外部目标并回传依据。不授权修改作品、上传、付费或导出。"), ...optional,
        row(confirm, cancel()));
      confirm.nextElementSibling.focus();
    }, "send");
    content.append(row(ask),hint("Studio 未直连。核对需要已连接的 Agent 和可用的授权插件。"));
  }
  function clearReceipt() {
    receipt = undefined;
    try { sessionStorage.removeItem(noteKey()); } catch {}
  }
  async function checkReceipt() {
    try {
      const result = await request(scope.project, "motion/receipt/" + receipt.token);
      receipt.uncertain = Boolean(result.deliveryUncertain);
      if (result.deliveryUncertain) return "送达情况待核对。请先查看接收对话，避免重复发送。";
      if (result.state === "queued" || result.state === "sending") return "核对请求处理中，请稍后刷新记录。";
      if (result.state === "received" || result.state === "failed") {
        clearReceipt();
        return result.state === "failed" ? "投递失败，请查看审阅记录。" : "Agent 已回复，请核对本页记录或审阅回复。";
      }
    } catch {}
    receipt.uncertain = true;
    return "核对请求的回执暂不可用，请检查接收对话。";
  }
  function send(app, link, editor, save) {
    return run(async () => {
      if (receipt) return checkReceipt();
      const latest = await query({action:"list"});
      const now = read();
      if (latest.revision !== model.revision || !latest.apps.find(v => v.app === app.app)?.enabled ||
          editor.destination !== now?.destination || editor.fingerprint !== now?.fingerprint ||
          (save && (editor.useId !== now.useId || editor.useKind !== now.useKind))) {
        throw Error("目标、授权或接收对话已变化，请刷新记录后再核对。");
      }
      const item = link ? latest.links.find(v => v.id === link.id) : null;
      if (link && (!item || !/^[a-zA-Z0-9_-]{1,96}$/.test(item.id))) throw Error("请重新核对关联。");
      const text = "请用 wsmotion_cut 的 action=finishing、options.action=list 核对本版本 " + names[app.app] +
        (item ? " 的关联 " + item.id + "。核对原请求及真实目标后，使用 options.action=" +
          (item.pending.length ? "recover 并沿用待核对的 requestId" : "observe") +
          "，带 revision、id、projectId、targetId、hostVersion、connectorVersion、evidence、values 与 unknown 回传事实。" :
          " 当前工程的身份与可关联目标，回复确认过的 ID。") +
        (save ? "仅当目标唯一时，按" + (editor.useId ? "本轮附带的选区" : "整片") +
          "用 options.action=bind 保存本版本的本地关联，再用 observe 登记事实。不要猜测目标。" : "") +
        "仅使用已启用、已授权且可用的连接。外部工程只读，不上传、不收费、不修改作品、不重投、不导出。无法核验时说明缺项。";
      const selection = save && editor.useId ? editor.useKind === "fx" ?
        {kind:"canvas",cut:{selected:["fx:" + editor.useId]}} : {kind:editor.useKind,clipId:editor.useId} : {kind:"canvas"};
      const token = crypto.randomUUID().replaceAll("-", "");
      receipt = {token};
      try { sessionStorage.setItem(noteKey(),JSON.stringify(receipt)); } catch {}
      try {
        const result = await request(editor.project, "motion/message", {text, requestId:token,
          destination:editor.destination, fingerprint:editor.fingerprint, finishing:true, ...selection, seconds:editor.seconds});
        if (result.queued) {
          render();
          return "核对请求已入队，尚未确认外部状态。稍后刷新记录查看。";
        }
      } catch {}
      const notice = await checkReceipt();
      render();
      return notice;
    }, "正在确认接收对话…");
  }
  addEventListener("storage", event => {
    if (event.key === "motion.app-switch" && !root.hidden) open(true);
  });
  return {open};
}
