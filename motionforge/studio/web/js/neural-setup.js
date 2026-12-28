const trigger = document.getElementById("ai-setup");
const guide = document.createElement("dialog");
guide.className = "confirm-dialog";
guide.setAttribute("aria-labelledby","ai-title");
guide.style.cssText = "width:590px;max-width:94vw;max-height:85vh;overflow:auto;line-height:1.65";
guide.innerHTML = `
  <form method="dialog" style="float:right"><button autofocus data-icon="close" data-icon-only title="关闭" aria-label="关闭">关闭</button></form>
  <h2 class="confirm-title" id="ai-title">DLSS</h2>
  <p role="status" style="color:var(--accent)"></p>
  <details id="ai-install">
    <summary>安装或修复增强组件</summary>
    <section>
    <strong>1　准备电脑</strong>
    <p>保存编辑、停止渲染并退出 Studio。在仓库根目录使用 Windows x64、Python 3.11 虚拟环境、NVIDIA 驱动与 D3D12、FFmpeg / FFprobe 和 Chrome 或 Edge。</p>
    <div data-command="&amp; ./.venv/Scripts/python.exe -m pip install --cache-dir tasks/_cache/pip -e '.[cinema]'">用 PowerShell 补齐 Python 依赖</div>
    <strong>2　首次安装或补齐旧版组件</strong>
    <p>已有完整组件可直接复测。安装需 curl 和 VS 2022 的 x64 开发者 PowerShell（C++ 桌面开发、MSVC v143、Windows SDK）。确认接受
    <a href="https://github.com/SAOG0721/Magpie/releases/tag/v0.6.14-experimental" target="_blank" rel="noopener">Magpie 社区修改版 DLL</a> 和
    <a href="https://github.com/Merserk/dlss5-visual-enhancer/releases/tag/v28.0" target="_blank" rel="noopener">Visual Enhancer v28</a>
    的来源和许可后执行。首次约 1.17 GB，会校验下载、更新本地组件并自动验收。</p>
    <div data-command="&amp; ./.venv/Scripts/python.exe scripts/dlss5/install.py --community"></div>
    </section>
  </details>
  <details id="ai-verify">
    <summary>已有组件或更换驱动后单独复测</summary>
    <div data-command="&amp; ./.venv/Scripts/python.exe scripts/dlss5/verify.py"></div>
    <p>显卡检测失败时检查 NVIDIA 驱动与 NGX。若设置过 MOTIONFORGE_VE_CLI，请确认 Studio 和复测终端使用同一份 VE。安装器要求使用仓库指定版本。</p>
  </details>
  <p id="ai-restart">命令成功后重启 Studio，再点「重新检查」。暂时跳过仍可普通剪辑。</p>
  <strong>如何看效果</strong>
  <p>打开原片版本 → 剪辑 → DLSS → 添加。先用 B 均衡、单遍，拖动紫色效果条调整范围，用「精校当前帧」检查细节。三维烘焙已增强的画面请避免重复处理。</p>
  <button id="ai-check" data-icon="sync">重新检查</button>
  <a style="margin-left:1em" href="https://github.com/lc303300-dev/Ws-Motion/blob/main/WINDOWS-DEPLOYMENT.md" target="_blank" rel="noopener">完整部署与排错</a>`;
document.body.append(guide);
for (const row of guide.querySelectorAll("[data-command]")) {
  const code = document.createElement("code"), copy = document.createElement("button");
  code.textContent = row.dataset.command;
  code.style.cssText = "display:block;overflow-wrap:anywhere;background:var(--well);padding:9px;margin:6px 0";
  copy.textContent = "复制命令";
  copy.onclick = async () => {
    try { await navigator.clipboard.writeText(code.textContent); copy.textContent = "已复制"; }
    catch { copy.textContent = "请手动复制上方命令"; }
  };
  row.style.marginBottom = "16px";
  row.append(code, copy);
}
for (const link of guide.querySelectorAll("a")) link.style.color = "var(--accent)";
const check = guide.querySelector("#ai-check");
async function refresh() {
  if (check.disabled) return;
  check.disabled = true;
  const info = guide.querySelector("[role=status]");
  info.textContent = "正在检查本地组件…";
  try {
    const result = await fetch("/api/neural/setup", {cache:"no-store"});
    if (!result.ok) throw Error();
    const {state, missing} = await result.json();
    const ok = state === "verified";
    trigger.textContent = ok ? "AI 环境" : state === "verify" ? "AI 待验收" : "配置 DLSS";
    trigger.style.color = ok ? "" : "var(--accent)";
    guide.querySelector("#ai-install").open = state === "missing";
    guide.querySelector("#ai-verify").open = state === "verify";
    guide.querySelector("#ai-restart").hidden = ok;
    info.textContent = ok ? "已通过本机验收 · 实时预览、Cinema、Three.js 和 VE 视频增强"
      : missing.length ? "需要检查：" + missing.join("、") : "已检测到组件，请运行 GPU 复测确认效果。";
    trigger.title = info.textContent;
  } catch {
    info.textContent = "无法读取环境状态，请重启更新后的 Studio 再检查。";
  } finally { check.disabled = false; }
}
const initialCheck = setTimeout(refresh, document.getElementById("preview") ? 1200 : 0);
trigger.onclick = () => { clearTimeout(initialCheck); guide.showModal(); refresh(); };
check.onclick = refresh;
