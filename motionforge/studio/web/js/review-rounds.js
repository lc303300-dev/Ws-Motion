import { conversation } from "./review-chat.js";

const $ = id => document.getElementById(id);
function element(tag, text, cls = "") {
  const el = document.createElement(tag);
  el.textContent = text;
  el.className = cls;
  return el;
}

export function chatView(note, project) {
  const url = name => "/api/review/media?" + new URLSearchParams({ project, name });
  const images = note.images.map(name => "/api/review/image?" + new URLSearchParams({ project, name }));
  const videos = (note.videos || []).map(name => ({ url: url(name) }));
  const docs = (note.documents || []).map((name, i) => ({
    url: url(name), type: name.split(".").pop(), name: "文档 " + (i + 1)
  }));
  return conversation(note.text, images, videos, docs);
}

export const inFlight = r => r.state === "sending" && Date.now() - Date.parse(r.createdAt) < 360000;
export const awaitingReply = r => (r.state === "queued" || r.deliveryUncertain) &&
  Date.now() - Date.parse(r.createdAt) < 900000;

export function messageCount(note) {
  if (note.seconds !== null || note.messageCount > 1) return note.messageCount || 1;
  // Earlier imports stored the conversation as a single note without a count.
  return Math.max(1, note.text.match(/^\d{4}年\d{1,2}月\d{1,2}日[ \t]+\d{1,2}:\d{2}(?::\d{2})?\s*$/gm)?.length || 0);
}

export function noteSummary(note) {
  if (note.seconds !== null) return note.text;
  const lines = note.text.replaceAll("\r", "").split(/\n\n(?=[^\n]+\n\d{4}年\d{1,2}月\d{1,2}日)/)
    .map(part => part.replace(/^[^\n]+\n\d{4}年\d{1,2}月\d{1,2}日[ \t]+\d{1,2}:\d{2}(?::\d{2})?\n/, "").trim());
  const counts = [[note.images, "张图"], [note.videos, "个视频"], [note.documents, "份文档"]]
    .filter(([files]) => files?.length).map(([files, unit]) => files.length + " " + unit);
  const line = lines.find(s => s && !/^\[(图|视频|文档) \d+\]/.test(s));
  return [...counts, line].filter(Boolean).join(" · ") || "查看微信消息";
}

export function sentKeys(sheet) {
  return new Set((sheet?.rounds || []).filter(r => ["received", "queued"].includes(r.state) || inFlight(r))
    .flatMap(r => r.notes.map(n => n.id + "/" + n.updatedAt)));
}

// Count only explicit list entries, never timestamps, source messages or attachments.
function splitReply(text) {
  const items = [], notes = [];
  let current = null;
  for (const line of text.split(/\r?\n/)) {
    const match = line.match(/^\s*(?:\*\*)?(\d{1,3})\s*(?:[、)）]|[.．](?!\d))\s*(?:\*\*)?\s*(.+)$/);
    if (match && Number(match[1]) === items.length + 1) {
      current = [match[2]];
      items.push(current);
    } else if (current && /^\s+\S/.test(line)) current.push(line.trim());
    else {
      current = null;
      notes.push(line);
    }
  }
  return { items: items.map(parts => parts.join("\n")), note: notes.join("\n").trim() };
}

function renderReply(body, round, reply) {
  const { items, note } = reply;
  const heading = element("h3", items.length ? "修改清单" : "Agent 回执");
  if (items.length) {
    heading.append(element("span", items.length + " 项"));
    const list = element("ol", "", "change-list");
    for (const [index, text] of items.entries()) {
      const row = element("li", "");
      row.append(element("b", String(index + 1).padStart(2, "0")), element("p", text));
      list.append(row);
    }
    body.append(heading, list);
    if (note) body.append(element("p", note, "round-comment"));
  } else {
    body.append(heading, element("p", note ||
      (round.acknowledged ? "Agent 已读取本轮意见，等待回复。" :
        round.state === "queued" ? "已加入 Codex 对话队列。" :
        inFlight(round) ? "正在提交，尚未收到回执。" : "任务中断，可在主窗口重新发送。"), "round-answer"));
  }
}

export function renderRounds(list, sheet, player, update, start = 0) {
  const dialog = $("review-round"), body = $("round-body");
  if (!sheet) return;
  const scroll = list.scrollTop;
  const current = new Map(sheet.notes.map(n => [n.id, n]));
  const project = sheet.projectId;
  for (const [index, round] of (sheet.rounds || []).entries()) {
    if (index < start) continue;
    const chats = round.notes.filter(n => n.seconds === null);
    const frames = round.notes.filter(n => n.seconds !== null);
    const mixed = chats.length > 0 && frames.length > 0;
    const chatCount = chats.reduce((sum, n) => sum + messageCount(n), 0);
    const done = round.notes.every(n => current.get(n.id)?.status === "resolved");
    const status = round.state === "queued" ? (round.acknowledged ? "Agent 已收到 ✓" : "已入队 · 等待回执") :
      inFlight(round) ? "提交中" : round.deliveryUncertain ? "待确认送达" : round.state !== "received" ? "未送达" :
      done ? "已解决" : "已回复";
    const title = "第 " + (index + 1) + " 轮";
    const story = round.motion?.kind === "story";
    const drama=round.motion?.kind==="drama";
    const source = round.motion?.finishing ? "MCP" : drama?"短剧":round.motion?.kind==="storyImages"?"画布生图":story ? "剧情" : round.motion && (round.motion.cut || frames[0]?.text.includes("\n\n【剪辑】") ? "剪辑" : "Motion");
    const reply = splitReply(round.reply || "");
    const date = new Date(round.createdAt).toLocaleString("zh-CN", { hour12: false });
    const card = element("button", "", "round-card");
    card.setAttribute("aria-haspopup", "dialog");
    card.append(element("strong", title));
    if (reply.items.length) card.append(element("small", reply.items.length + " 项修改", chats.length ? "round-chat" : "round-text"));
    else if (frames.length) {
      const question = frames[0].text.split("\n\n【剪辑】")[0].trim().replace(/\s+/g, " ");
      card.append(element("small", (source ? source + " · " : "") + question, "round-text round-question"));
    }
    if (!reply.items.length && chats.length) card.append(element("small", "微信 " + chatCount, "round-chat"));
    card.append(element("span", status));
    const preview = notes => notes.map(noteSummary).join(" · ").replace(/\s+/g, " ").trim().slice(0, 90);
    card.title = [date, frames.length && preview(frames), chats.length && preview(chats)].filter(Boolean).join("\n");
    function show() {
      const y = body.scrollTop;
      const expanded = new Set([...body.querySelectorAll("details[open]")].map(el => el.dataset.note));
      $("round-title").textContent = title;
      $("round-status").textContent = status;
      $("round-date").textContent = date;
      body.replaceChildren();
      renderReply(body, round, reply);
      const sources = element("h4", "原始反馈");
      sources.append(element("small", [frames.length && ("文字 " + frames.length + " 条"),
        chats.length && ("微信 " + chatCount + " 条")].filter(Boolean).join(" · ")));
      body.append(sources);
      if (round.motion) {
        const { kind, group, name, id, assetId } = round.motion;
        const label = kind === "layer" ? "图层" : kind === "audio" ? "音轨" : "画布";
        const cut = round.motion.cut;
        if(round.motion.finishing){
          const link=element("a","查看 MCP 关联工程","toolbar-link");
          link.href="/?"+new URLSearchParams({project,mode:"mcp"});
          body.append(link);
        }else if(drama){
          const link=element("a",round.motion.episode+" · "+name,"toolbar-link");
          link.href="/?"+new URLSearchParams({project,mode:"story",production:"drama",
            episode:round.motion.episode,stage:round.motion.stage,round:round.id});
          body.append(link);
        }else if (story) {
          const take = round.motion.take;
          const original=!!round.motion.sourceKey;
          const link = element("a",original?"回看即梦原片":"在画布定位","toolbar-link");
          link.href = "/?" + new URLSearchParams({project,mode:"story",round:round.id,
            ...(original?{production:"dreamina"}:{shot:id})});
          body.append(link, element("p", [take?.label, take?.id, take?.prompt].filter(Boolean).join("\n")));
          const part=round.motion.segment;
          if(part)body.append(element("strong",part.title+" · "+part.start+" – "+part.end+" 秒"));
            if(round.motion.protect)body.append(element("p","保留 · "+round.motion.protect));
          }else if(kind==="storyImages"){
            const link=element("a","查看生图批次","toolbar-link");
            link.href="/?"+new URLSearchParams({project,mode:"story",production:"images"});
            body.append(link,element("p",round.motion.taskIds.length+" 张 · "+round.motion.ratio));
        }
        body.append(element("p", [source, label, group, name, id, assetId !== id && assetId].filter(Boolean).join(" · ")));
        if (cut) body.append(element("p", [cut.source,
          cut.selected?.length && "选中片段 " + cut.selected.join("、")].filter(Boolean).join("\n")));
      }
      for (const n of mixed ? [...frames, ...chats] : round.notes) {
        const section = element("section", "");
        if (n.seconds === null) {
          const pack = element("details", "", "round-pack");
          pack.dataset.note = n.id;
          const label = element("summary", "");
          label.append(element("strong", "微信消息 · " + messageCount(n) + " 条"),
            element("span", preview([n])));
          pack.append(label);
          const load = () => {
            if (pack.open && pack.childElementCount === 1) pack.append(chatView(n, project));
          };
          pack.open = expanded.has(n.id);
          pack.ontoggle = load;
          load();
          section.append(pack);
        } else {
          section.append(element("strong", (story ? "候选片内 " + n.seconds.toFixed(3) + " 秒" : player.timecode(n.seconds)) + " · 第 " + n.frame + " 帧"),
            element("p", n.text));
        }
        const live = current.get(n.id);
        if (live && live.text === n.text && round.state === "received") {
          const closed = live.status === "resolved";
          const action = element("button", closed ? "重新打开" : "标为已解决", "quiet");
          action.onclick = async () => {
            action.disabled = true;
            try { await update(closed ? "reopen" : "resolve", n.id); }
            finally { action.disabled = false; }
          };
          section.append(action);
        }
        body.append(section);
      }
      body.scrollTop = y;
    }
    card.onclick = () => {
      player.pause();
      const position = list.scrollTop;
      dialog.dataset.id = round.id;
      show();
      dialog.showModal();
      body.scrollTop = 0;
      $("round-close").onclick = () => dialog.close();
      dialog.onclose = () => {
        body.replaceChildren();
        list.scrollTop = position;
      };
    };
    if (dialog.open && dialog.dataset.id === round.id) show();
    list.append(card);
  }
  list.scrollTop = scroll;
}
