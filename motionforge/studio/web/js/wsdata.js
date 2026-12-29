const panel = document.getElementById("wsdata");
const body = document.createElement("div");
const heading = document.createElement("strong");
const message = document.createElement("p");
const button = document.createElement("button");
button.type = "button";
heading.setAttribute("role", "status");
body.append(heading, message);
panel.append(body, button);

async function refresh(action = "") {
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
    heading.textContent = "WsData 自动归档" + (enabled ? (pending ? " · 等待登记" : " · 已开启") : "");
    message.textContent = enabled
      ? "每次启动上传各工程的最新版本至 data.wsstudio.cc。暂停后，正在上传的文件可能仍会完成。"
      : "开启时和每次启动时，所有工程的最新版本及待传归档都会上传至 WS Studio 的 data.wsstudio.cc。内容包括草稿、提示词、审阅意见和无声画面。请确认你有权共享这些内容。";
    button.textContent = enabled ? "暂停上传" : "同意并开启上传";
    button.onclick = () => refresh(enabled ? "pause" : "enable");
    if (pending && enabled && action === "enable") setTimeout(() => refresh(), 6000);
  } catch {
    if (!panel.hidden) {
      heading.textContent = "暂时无法确认上传状态";
      button.textContent = "刷新状态";
      button.onclick = () => refresh();
    }
  } finally {
    button.disabled = false;
  }
}
refresh();
