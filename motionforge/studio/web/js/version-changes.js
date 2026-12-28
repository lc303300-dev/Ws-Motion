// Compare on demand. A version can belong to a related task with a different
// frame rate, so neither side borrows the other timeline's frame numbers.
const $ = id => document.getElementById(id);
const kinds = {video:"视频", image:"图片", precomp:"子合成", text:"文字", shape:"形状",
  null:"空对象", solid:"纯色", BGM:"音乐", SFX:"音效", lut:"调色", neural:"神经增强"};
const states = {added:"新增", removed:"移除", changed:"修改"};
const seconds = n => Number(n.toFixed(3)) + " 秒";
let request = 0;

function node(tag, text, css) {
  const el = document.createElement(tag);
  if (css) el.className = css;
  el.textContent = text;
  return el;
}

export function showChanges(item, {manager, api, getProject, prepareNavigation, navigate, seek}) {
  const dialog = $("version-changes"), list = $("changes-rows"), summary = $("changes-summary");
  if (dialog.open) return;
  const ticket = ++request, current = getProject();
  const active = () => dialog.open && manager.open && ticket === request;
  const options = { versionId:item.id, revision:current.revision, fingerprint:current.fingerprint };
  const stale = () => getProject()?.fingerprint !== options.fingerprint || getProject()?.projectId !== current.projectId;
  $("changes-title").textContent = item.name + " → " + current.versionName;
  $("changes-close").onclick = () => dialog.close();
  summary.textContent = "正在对比时间线…";
  summary.dataset.error = "false";
  list.replaceChildren();
  dialog.showModal();
  list.scrollTop = 0;

  function failed(error) {
    if (!active()) return;
    list.replaceChildren();
    summary.textContent = error.message;
    summary.dataset.error = "true";
  }

  async function locate(side, frame, button) {
    button.disabled = true;
    try {
      await prepareNavigation();
      if (!active()) return;
      if (stale()) throw Error("当前工程已有变化，请重新对比。");
      await api("versions/compare", {...options, limit:1});
      if (!active()) return;
      if (stale()) throw Error("当前工程已有变化，请重新对比。");
      dialog.close();
      manager.close();
      const at = frame / side.fps;
      if (side.id === current.projectId) seek(at);
      else navigate(side.id, false, at);
    } catch (error) { failed(error); }
    finally { button.disabled = false; }
  }

  function row(change, data) {
    const entry = node("article", "", "version-change");
    const tag = node("span", states[change.status], "change-status");
    tag.dataset.kind = change.status;
    const caption = node("div", "", "change-caption");
    const title = node("strong", change.name);
    title.title = change.key;
    const detail = [kinds[change.type] || change.type, ...change.changes];
    if (!(change.after || change.before).enabled && !detail.includes("停用")) detail.push("已停用");
    caption.append(title, node("span", detail.join(" · "), "minor"));
    entry.append(tag, caption);
    const times = node("div", "", "change-times");
    for (const key of ["before", "after"]) {
      const span = change[key], side = data[key];
      if (!span) continue;
      const {firstFrame, lastFrame} = span;
      const name = key === "before" ? "对照版" : "当前版";
      const button = node("button", name + " " + seconds(firstFrame / side.fps), "quiet");
      button.type = "button";
      button.dataset.side = key;
      button.disabled = lastFrame < firstFrame;
      button.title = button.disabled ? "该段不在有效画面区间内" :
        side.name + " · 第 " + firstFrame + "–" + lastFrame + " 帧 · " + seconds((lastFrame+1-firstFrame)/side.fps);
      button.onclick = () => locate(side, firstFrame, button);
      times.append(button);
    }
    entry.append(times);
    return entry;
  }

  async function load(offset) {
    try {
      const data = await api("versions/compare", {...options, offset});
      if (!active()) return;
      if (stale()) throw Error("当前工程已有变化，请重新对比。");
      options.referenceFingerprint = data.before.fingerprint;
      const {added, removed, changed} = data.counts;
      const counts = data.total ? "新增 " + added + "　修改 " + changed + "　移除 " + removed : "主时间线没有条目变化";
      const notes = data.sections.slice();
      if (data.before.duration !== data.after.duration) notes.push(seconds(data.before.duration)+" → "+seconds(data.after.duration));
      summary.textContent = counts + (notes.length ? "　·　" + notes.join("、") : "");
      list.append(...data.items.map(item => row(item, data)));
      const next = offset + data.items.length;
      if (next < data.total) {
        const more = node("button", "继续查看（剩余 " + (data.total-next) + " 项）", "quiet");
        more.type = "button";
        more.onclick = () => {more.remove(); void load(next);};
        list.append(more);
      }
    } catch (error) { failed(error); }
  }

  void load(0);
}
