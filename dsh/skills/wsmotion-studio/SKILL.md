---
name: wsmotion-studio
description: >-
  Agent-first MotionForge workflow through the wsmotion MCP tools or the
  equivalent CLI: validate spec.json, assets, and font coverage; render a
  labeled multi-timestamp Skia contact sheet for frame review without opening
  a browser; and keep Studio Lite running in the background only for human
  delivery and editing.
whenToUse: >-
  Load when a task touches a MotionForge project under tasks/, when the user
  asks to validate, preview, check frames, or deliver a spec.json project, or
  when Studio Lite must be started, restarted, inspected, or stopped.
---

# Ws-Motion Agent 主导工作流

**核心原则：Agent 通过本地文件、MCP 与 Skia CLI 主导创作与验帧；Studio Lite Web 端是交付给人类用户的交互画布，普通制片任务严禁为此启动浏览器。**

## 1. Agent 校验与视觉验帧（零浏览器）

- 已挂载 `wsmotion` MCP 时：
  - 调用 `mcp__wsmotion__wsmotion_project_validate` 核验 `spec.json` / 素材 / 字库覆盖；
  - 调用 `mcp__wsmotion__wsmotion_project_contact_sheet` 生成多时间点标注拼图，默认落在
    `project/.cache/agent-contact-sheet.jpg`，随后**直接用看图工具打开它**，不要打开 Studio Lite 拖时间轴。
- 未加载 MCP 时，运行本地 CLI：

  ```powershell
  # Windows
  .venv\Scripts\python.exe -m motionforge validate <任务目录>/project
  .venv\Scripts\python.exe -m motionforge contact-sheet <任务目录>/project
  ```

  ```bash
  # macOS
  .venv/bin/python -m motionforge validate <任务目录>/project
  .venv/bin/python -m motionforge contact-sheet <任务目录>/project
  ```

拼图约 1.5 秒出一版，可反复迭代；`validate` 的 `fontWarnings` 为空才代表字库覆盖完整。

## 2. 启动 / 复用 Studio Lite 并交付链接

- 优先调用 `mcp__wsmotion__wsmotion_studio_start`（可选传 `project` 任务目录名）。
- 未加载 MCP 时：

  ```powershell
  .venv\Scripts\python.exe -m motionforge studio <任务目录>/project --detach
  ```

- 确认 `apiReady` 为真（或 `/api/project` 返回 200 且含 `spec`）后，把工具返回的**实际 URL** 交给用户。

### 端口注意

默认端口 `8765` 可能落在 Windows 的 TCP 排除区间内，此时绑定失败并报超时。先检查：

```powershell
netsh interface ipv4 show excludedportrange protocol=tcp
```

若 `8765` 在排除区间或已被占用，显式传备用端口（例如 `port: 18765`），并把该端口写进交付链接。

## 3. 热重启与运维

- 改了引擎或服务端源码后，调用 `mcp__wsmotion__wsmotion_studio_restart` 原地更新实例。
- 查询状态用 `wsmotion_studio_status`，关闭服务用 `wsmotion_studio_stop`。
- 这三个工具都接受 `port`，需与启动时使用的端口一致。

## 4. 不要做的事

- 不要在普通制片、改 `spec.json` 或检索参考时派浏览器子代理去点开 Studio Lite 或 `/references` 页面。
- 仅当本次任务直接修改了 `motionforge/studio/web/` 前端代码或排查 UI 交互 Bug 时，才用浏览器验证 Web 端。
