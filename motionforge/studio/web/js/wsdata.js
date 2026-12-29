const panel = document.getElementById("wsdata");
const button = document.createElement("button");
button.type = "button";
panel.append(button);
let poll;

async function refresh(action = "") {
  clearTimeout(poll);
  button.disabled = true;
  try {
    const response = await fetch("/api/wsdata" + (action ? "/" + action : ""), {
      cache: "no-store",
      method: action ? "POST" : "GET",
      headers: action ? {"X-Studio-Action": "wsdata-" + action} : {}
    });
    if (!response.ok) throw new Error();
    const {available, enabled, pending} = await response.json();
    if (!available) return;
    panel.hidden = false;
    button.textContent = enabled
      ? (pending ? "WsData 等待登记 · 暂停上传" : "WsData 归档 · 暂停上传")
      : "WsData 归档并自动上传";
    button.title = enabled
      ? "暂停后，正在上传的文件可能仍会完成。"
      : "立即及每次启动时，将所有工程最新版本和待传归档上传至 data.wsstudio.cc，包含草稿、提示词、审阅意见和无声画面。";
    button.setAttribute("aria-description", button.title);
    button.onclick = () => refresh(enabled ? "pause" : "enable");
    if (pending && enabled && action === "enable") poll = setTimeout(() => refresh(), 6000);
  } catch {
    if (!panel.hidden) {
      button.textContent = "WsData 归档 · 刷新状态";
      button.title = "暂时无法确认上传状态";
      button.setAttribute("aria-description", button.title);
      button.onclick = () => refresh();
    }
  } finally {
    button.disabled = false;
  }
}
refresh();
