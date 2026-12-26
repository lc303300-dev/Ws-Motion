const $ = id => document.getElementById(id);
const selfKey = "motionforge.wechat.self";
let me = "";
try { me = localStorage.getItem(selfKey) || ""; } catch { /* session only */ }

function node(tag, cls, text = "") {
  const el = document.createElement(tag);
  el.className = cls;
  el.textContent = text;
  return el;
}

function messages(text, urls, videos = [], documents = []) {
  const rows = [], used = new Set();
  const header = /^([^\n]+)\n(\d{4}年\d{1,2}月\d{1,2}日\s+\d{1,2}:\d{2}(?::\d{2})?)\n/;
  for (const block of text.replaceAll("\r", "").split(/\n\n(?=[^\n]+\n\d{4}年\d{1,2}月\d{1,2}日\s+\d{1,2}:\d{2})/)) {
    const [, name = "", time = ""] = header.exec(block) || [];
    for (const part of block.replace(header, "").split(/(\[(?:图|视频|文档) \d+\])/)) {
      const doc = documents[Number(/^\[文档 (\d+)\]$/.exec(part)?.[1]) - 1];
      if (doc) {
        rows.push({ name, time, doc });
        continue;
      }
      const ticket = videos[Number(/^\[视频 (\d+)\]$/.exec(part)?.[1]) - 1];
      if (ticket) {
        rows.push({ name, time, ticket });
        continue;
      }
      const index = Number(/^\[图 (\d+)\]$/.exec(part)?.[1]) - 1;
      if (urls[index]) {
        used.add(index);
        rows.push({ name, time, url: urls[index] });
      } else if (part.trim()) rows.push({ name, time, text: part.trim() });
    }
  }
  urls.forEach((url, i) => { if (!used.has(i)) rows.push({ url }); });
  return rows;
}

const platforms = [
  ["小红书", "xiaohongshu.com", "xhslink.com"],
  ["哔哩哔哩", "bilibili.com", "b23.tv"],
  ["视频号", "channels.weixin.qq.com"],
  ["公众号", "mp.weixin.qq.com"],
  ["抖音", "douyin.com"], ["快手", "kuaishou.com"],
  ["微博", "weibo.com", "weibo.cn"], ["腾讯视频", "v.qq.com"],
];

function share(text) {
  const marker = /^\[(链接|小程序|视频号|公众号|文章|小红书|哔哩哔哩|B站|抖音|快手)\]/.exec(text);
  const link = text.match(/https?:\/\/[^\s<>]+/i)?.[0].replace(/[，。！？；）】]+$/, "");
  let host = "", platform;
  if (link) {
    try {
      const url = new URL(link);
      host = url.hostname;
      platform = platforms.find(([, ...domains]) =>
        domains.some(d => host === d || host.endsWith("." + d)))?.[0];
      if (host === "weixin.qq.com" && url.pathname.startsWith("/sph/")) platform = "视频号";
    } catch { /* Keep malformed share text intact. */ }
  }
  if (!marker && !host) return null;
  const label = platform || marker?.[1] || "链接";
  const title = text.slice(marker?.[0].length || 0).replace(link || "", "").trim();
  return { label, title, host, marker: marker?.[0] || "", platform };
}

function isChatText(value) {
  const text = value.replaceAll("\r", "").trim();
  if (!text || /^Motion (微信反馈|审阅意见) ·/.test(text)) return false;
  if (/^[^\n]+\n\d{4}年\d{1,2}月\d{1,2}日[ \t]+\d{1,2}:\d{2}(?::\d{2})?\n/.test(text)) return true;
  const info = share(text);
  return !!(info?.marker || info?.platform || /^\[(图片|视频|文件)\]/.test(text));
}

function shareCard(info) {
  const card = node("div", "wx-bubble wx-share");
  card.append(node("strong", "", info.label));
  if (info.title) card.append(node("div", "", info.title));
  card.append(node("small", "", info.host || "微信未附网址，请补发链接"));
  return card;
}

function documentCard(doc) {
  const card = node("details", "wx-document"), summary = node("summary", "");
  const size = !doc.size ? "已保存" : doc.size >= 1048576 ? (doc.size / 1048576).toFixed(1) + " MB" : Math.ceil(doc.size / 1024) + " KB";
  const previewable = !["doc", "xls", "ppt", "rtf"].includes(doc.type);
  summary.append(node("strong", "", doc.name), node("small", "", doc.type.toUpperCase() + " · " + size +
    (previewable ? " · 点击预览" : " · 仅传原件")));
  card.append(summary);
  if (!previewable) return card;
  const body = node("div", "wx-doc-body"), controls = node("div", "wx-doc-pages");
  const prev = node("button", "", "上一页"), next = node("button", "", "下一页"), label = node("span", "");
  controls.append(prev, label, next);
  controls.hidden = true;
  card.append(body, controls);
  let current = 0, pending = false;
  async function load(page) {
    if (pending) return;
    pending = prev.disabled = next.disabled = true;
    body.textContent = "正在读取…";
    try {
      const response = await fetch((doc.url ? doc.url + "&" : "/api/review/document/" + encodeURIComponent(doc.ticket) + "?") + "page=" + page);
      const data = await response.json();
      if (!response.ok) throw Error(data.detail);
      current = page;
      body.replaceChildren(data.image ? picture(data.image) : node("pre", "", data.text));
      controls.hidden = !(data.pages > 1);
      label.textContent = page + " / " + data.pages;
      prev.disabled = page === 1;
      next.disabled = page >= data.pages;
    } catch (error) {
      current = 0;
      controls.hidden = true;
      body.textContent = error.message;
    } finally { pending = false; }
  }
  card.ontoggle = () => { if (card.open && !current) void load(1); };
  prev.onclick = () => load(current - 1);
  next.onclick = () => load(current + 1);
  return card;
}

function videoPlayer(ticket) {
  const video = node("video", "wx-video");
  video.controls = video.playsInline = true;
  video.preload = "metadata";
  video.src = ticket.url || "/api/review/video/" + encodeURIComponent(ticket);
  video.onerror = () => video.replaceWith(node("div", "wx-bubble", "视频无法预览，请检查文件或重新复制"));
  return video;
}

function picture(url) {
  const btn = node("button", "wx-photo"), img = new Image();
  img.alt = "查看原图";
  img.onerror = () => { img.alt = "图片读取失败"; };
  img.src = url;
  btn.append(img);
  btn.onclick = () => {
    const viewer = $("chat-photo");
    viewer.querySelector("img").src = url;
    viewer.onclick = () => viewer.close();
    viewer.onclose = () => viewer.querySelector("img").removeAttribute("src");
    viewer.showModal();
  };
  return btn;
}

function thread(rows, update, editing = false) {
  const group = node("div", "wx-thread");
  let last = "";
  for (const row of rows) {
    const { name, time, url } = row;
    if (time && time !== last) group.append(node("div", "wx-time", time.replace(/^\d{4}年/, "")));
    last = time;
    const line = node("div", "wx-line");
    if (update) {
      const check = node("input", "wx-check");
      check.type = "checkbox";
      check.checked = !row.skip;
      check.setAttribute("aria-label", "选中" + (name || "") + (url ? "图片" : "消息"));
      check.onchange = () => { row.skip = !check.checked; update(); };
      line.append(check);
    }
    const msg = node("div", "wx-message");
    if (name) {
      msg.dataset.sender = name;
      msg.classList.toggle("mine", name === me);
      const avatar = node("span", "wx-avatar", Array.from(name)[0]);
      avatar.style.backgroundColor = "hsl(" + (name.codePointAt(0) * 47 % 360) + " 35% 37%)";
      msg.append(avatar);
    }
    const content = node("div", "wx-content");
    if (name) content.append(node("div", "wx-name", name));
    if (row.doc) content.append(documentCard(row.doc));
    else if (row.ticket) content.append(videoPlayer(row.ticket));
    else if (url) content.append(picture(url));
    else if (editing) {
      const input = node("textarea", "wx-edit");
      input.value = row.text;
      input.rows = Math.min(8, Math.max(2, row.text.split("\n").length));
      input.setAttribute("aria-label", "编辑" + (name || "") + "消息");
      input.oninput = () => { row.text = input.value; update(); };
      content.append(input);
    } else {
      const info = share(row.text);
      content.append(info ? shareCard(info) : node("div", "wx-bubble", row.text));
    }
    msg.append(content);
    line.append(msg);
    group.append(line);
  }
  return group;
}

export function conversation(text, urls, videos = [], documents = []) {
  return thread(messages(text, urls, videos, documents));
}

function readFile(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = () => reject(Error("图片读取失败，请重新粘贴。"));
    reader.readAsDataURL(file);
  });
}

export function chatImport({ enabled, pause, read, save, changed, projectId }) {
  const dialog = $("review-chat"), field = dialog.querySelector("textarea");
  const status = dialog.querySelector("[role=status]");
  const send = $("chat-confirm"), close = $("chat-close");
  const stream = $("chat-stream"), self = $("chat-self"), edit = $("chat-edit");
  let rows = [], busy = false, editing = false, owner;

  function selected() {
    const images = [], videos = [], documents = [], parts = [];
    for (const row of rows) {
      if (row.skip || (!row.url && !row.ticket && !row.doc && !row.text.trim())) continue;
      const prefix = row.name ? row.name + "\n" + row.time + "\n" : "";
      if (row.doc) parts.push(prefix + "[文档 " + documents.push(row.doc.ticket) + "] " + row.doc.name);
      else if (row.ticket) parts.push(prefix + "[视频 " + videos.push(row.ticket) + "]");
      else if (row.url) parts.push(prefix + "[图 " + images.push(row.url) + "]");
      else {
        const text = row.text.trim(), info = share(text);
        const label = info ? "[" + info.label + (info.host ? "" : " · 未附网址") + "] " : "";
        parts.push(prefix + label + (info ? text.slice(info.marker.length).trim() : text));
      }
    }
    if (field.value.trim()) parts.push(field.value.trim());
    return { text: parts.join("\n\n"), images, videos, documents, count: parts.length };
  }

  function update(loading = false, message = "") {
    busy = loading;
    field.readOnly = close.disabled = self.disabled = edit.disabled = busy;
    stream.inert = busy;
    const { text, images, videos, documents, count } = selected();
    const problem = text.length > 10000 ? "文字超过一万字，请删减。" :
      text.includes("[图片]") ? "图片缺失，请取消勾选占位消息并补粘截图。" : "";
    send.disabled = busy || !!problem || !count;
    status.textContent = message || problem || (rows.length ?
      "已选 " + count + " 条" + (images.length ? " · " + images.length + " 张图片" : "") +
      (videos.length ? " · " + videos.length + " 个视频" : "") +
      (documents.length ? " · " + documents.length + " 份文档" : "") + " · 确认后加入本轮，暂不发送" : "按 Ctrl+V 粘贴聊天记录或截图");
    changed();
  }

  function preview() {
    const names = [...new Set(rows.map(r => r.name).filter(Boolean))];
    self.hidden = !names.length;
    self.replaceChildren(new Option("谁是🐮🐴？", ""), ...names.map(name => new Option("我是 " + name, name)));
    self.value = names.includes(me) ? me : "";
    edit.hidden = !rows.length;
    edit.textContent = editing ? "完成编辑" : "编辑文字";
    field.hidden = !editing && !!rows.length && !field.value;
    stream.hidden = !rows.length;
    const scroll = stream.scrollTop;
    stream.replaceChildren(thread(rows, update, editing));
    stream.scrollTop = scroll;
    update();
  }

  self.onchange = () => {
    me = self.value;
    try { localStorage.setItem(selfKey, me); } catch { /* session only */ }
    document.querySelectorAll(".wx-message[data-sender]").forEach(el =>
      el.classList.toggle("mine", el.dataset.sender === me));
  };
  edit.onclick = () => { editing = !editing; preview(); };

  function open() {
    pause();
    if (dialog.open) return;
    owner = projectId();
    rows = [];
    editing = false;
    field.value = "";
    preview();
    dialog.showModal();
    changed();
  }

  async function paste(text, files, native) {
    update(true, "正在读取图文…");
    try {
      const data = native ? await read() : null;
      if (data) rows.push(...messages(data.text, data.images, data.videos, data.documents));
      else {
        if (files.some(f => !/^image\/(jpeg|png|webp)$/.test(f.type)))
          throw Error("仅支持 JPG、PNG、WebP，请粘贴截图。");
        if (files.length > 20 || files.reduce((n, f) => n + f.size, 0) > 24 * 1024 ** 2)
          throw Error("请分批粘贴，每次最多 20 张、合计 24 MB。");
        const urls = await Promise.all(files.map(readFile));
        let i = 0;
        const body = text.replace(/\[图片\][^\r\n]*/g, label => i < urls.length ? "[图 " + (++i) + "]" : label);
        rows.push(...messages(body, urls));
      }
      preview();
      if (!rows.length) field.focus();
    } catch (e) {
      update(false, e.status === 404 ? "请先重启 Studio 以启用图文审阅。重启将清空撤销历史。" : e.message);
    }
  }

  const notice = $("wechat-notice");
  let hideNotice;
  function notify(message) {
    clearTimeout(hideNotice);
    notice.textContent = message;
    notice.hidden = false;
    hideNotice = setTimeout(() => { notice.hidden = true; }, 2400);
  }
  $("review-paste").onclick = async () => {
    if (!enabled() || busy || dialog.open) return;
    const source = projectId();
    busy = true;
    changed();
    notice.hidden = true;
    try {
      const data = await read();
      if (!enabled() || projectId() !== source) return;
      const hasFiles = data?.images?.length || data?.videos?.length || data?.documents?.length;
      const text = data?.text?.trim() || "";
      if (!hasFiles && !(text && (data?.multiselect || isChatText(text)))) {
        return notify("未检测到微信消息，请先在微信中多选复制或截图");
      }
      open();
      rows.push(...messages(text, data.images || [], data.videos, data.documents));
      preview();
    } catch (e) {
      if (enabled()) notify(e.message);
    } finally {
      busy = false;
      changed();
    }
  };
  window.addEventListener("paste", event => {
    if (!enabled() || !event.clipboardData || document.querySelector("dialog[open]:not(#review-chat)")) return;
    const files = Array.from(event.clipboardData.files);
    const text = event.clipboardData.getData("text/plain");
    const wechat = isChatText(text);
    if (!files.length && !wechat) return;
    event.preventDefault();
    event.stopPropagation();
    if (busy) return;
    const native = wechat || files.some(f => !f.type.startsWith("image/") || /^[a-f0-9]{32}\./i.test(f.name));
    if (!dialog.open) open();
    void paste(text, files, native);
  }, true);
  field.oninput = () => update();
  dialog.oncancel = event => { if (busy) event.preventDefault(); };
  dialog.onclose = () => {
    if (dialog.open) return;
    rows = [];
    field.value = "";
    stream.replaceChildren();
    self.replaceChildren();
    changed();
  };
  close.onclick = () => dialog.close();
  async function commit() {
    if (!dialog.open || busy || send.disabled) return;
    if (owner !== projectId() || !enabled()) return update(false, "版本已变化，请取消后重新核对。");
    update(true, "正在保存…");
    try {
      await save(selected());
      busy = false;
      dialog.close();
      changed();
    } catch (e) {
      update(false, e.message);
    }
  }
  send.onclick = commit;
  return { get open() { return dialog.open || busy; } };
}
