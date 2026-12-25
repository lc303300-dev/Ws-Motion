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

function messages(text, urls) {
  const rows = [], used = new Set();
  const header = /^([^\n]+)\n(\d{4}年\d{1,2}月\d{1,2}日\s+\d{1,2}:\d{2}(?::\d{2})?)\n/;
  for (const block of text.replaceAll("\r", "").split(/\n\n(?=[^\n]+\n\d{4}年\d{1,2}月\d{1,2}日\s+\d{1,2}:\d{2})/)) {
    const [, name = "", time = ""] = header.exec(block) || [];
    for (const part of block.replace(header, "").split(/(\[图 \d+\])/)) {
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
    if (url) content.append(picture(url));
    else if (editing) {
      const input = node("textarea", "wx-edit");
      input.value = row.text;
      input.rows = Math.min(8, Math.max(2, row.text.split("\n").length));
      input.setAttribute("aria-label", "编辑" + (name || "") + "消息");
      input.oninput = () => { row.text = input.value; update(); };
      content.append(input);
    } else content.append(node("div", "wx-bubble", row.text));
    msg.append(content);
    line.append(msg);
    group.append(line);
  }
  return group;
}

export function conversation(text, urls) {
  return thread(messages(text, urls));
}

function readFile(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = () => reject(Error("图片读取失败，请重新粘贴。"));
    reader.readAsDataURL(file);
  });
}

export function chatImport({ enabled, pause, read, copy }) {
  const dialog = $("review-chat"), field = dialog.querySelector("textarea");
  const status = dialog.querySelector("[role=status]");
  const send = $("chat-copy"), close = $("chat-close");
  const stream = $("chat-stream"), self = $("chat-self"), edit = $("chat-edit");
  let rows = [], busy = false, editing = false;

  function selected() {
    const images = [], parts = [];
    for (const row of rows) {
      if (row.skip || (!row.url && !row.text.trim())) continue;
      const prefix = row.name ? row.name + "\n" + row.time + "\n" : "";
      parts.push(prefix + (row.url ? "[图 " + images.push(row.url) + "]" : row.text.trim()));
    }
    if (field.value.trim()) parts.push(field.value.trim());
    return { text: parts.join("\n\n"), images, count: parts.length };
  }

  function update(loading = false, message = "") {
    busy = loading;
    field.readOnly = close.disabled = self.disabled = edit.disabled = busy;
    stream.inert = busy;
    const { text, images, count } = selected();
    const problem = text.length > 10000 ? "文字超过一万字，请删减。" :
      text.includes("[图片]") ? "图片缺失，请取消勾选占位消息并补粘截图。" : "";
    send.disabled = busy || !!problem || !count;
    status.textContent = message || problem || (rows.length ?
      "已选 " + count + " 条 · " + images.length + " 张图片 · 不加入审阅列表" : "按 Ctrl+V 粘贴聊天记录或截图");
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
    rows = [];
    editing = false;
    field.value = "";
    preview();
    dialog.showModal();
  }

  async function paste(text, files, native) {
    update(true, "正在读取图文…");
    try {
      const data = native ? await read() : null;
      if (data) rows.push(...messages(data.text, data.images));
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
    if (!enabled() || busy) return;
    busy = true;
    notice.hidden = true;
    try {
      const data = await read();
      if (!enabled()) return;
      if (!data || (!data.text.trim() && !data.images.length)) {
        return notify("未检测到微信消息，请先在微信中多选复制或截图");
      }
      open();
      rows = messages(data.text, data.images);
      preview();
    } catch (e) {
      if (enabled()) notify(e.message);
    } finally {
      busy = false;
    }
  };
  window.addEventListener("paste", event => {
    if (!enabled() || busy || !event.clipboardData || document.querySelector("dialog[open]:not(#review-chat)")) return;
    const files = Array.from(event.clipboardData.files);
    const text = event.clipboardData.getData("text/plain");
    const wechat = /\[图片\]|\d{4}年\d{1,2}月\d{1,2}日 \d{1,2}:\d{2}/.test(text);
    if (!files.length && !wechat && event.target.closest("textarea,input,[contenteditable]")) return;
    if (!files.length && !text) return;
    event.preventDefault();
    const native = (wechat || files.some(f => /^[a-f0-9]{32}\./i.test(f.name)));
    if (!dialog.open) open();
    void paste(text, files, native);
  });
  field.oninput = () => update();
  dialog.oncancel = event => { if (busy) event.preventDefault(); };
  dialog.onclose = () => {
    rows = [];
    field.value = "";
    stream.replaceChildren();
    self.replaceChildren();
  };
  close.onclick = () => dialog.close();
  send.onclick = async () => {
    update(true, "正在复制…");
    try {
      await copy(selected());
      busy = false;
      dialog.close();
    } catch (e) {
      update(false, e.status === 404 ? "当前 Studio 版本较旧，请在新版 Studio 中复制图文。" : e.message);
    }
  };
}
