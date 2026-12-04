---
name: wsmotion-studio
description: >-
  Agent-first MotionForge workflow via wsmotion MCP tools or the local CLI:
  validate spec.json, assets, and font coverage; render Skia contact sheets for
  visual review without launching a browser; and keep Studio Lite running in
  the background solely for human delivery and editing.
whenToUse: >-
  Load when a task touches a MotionForge project under tasks/, or when the user
  asks to validate, preview, check frames, or deliver a spec.json project.
---

# Ws-Motion Agent 主导工作流

**核心分工原则：Agent 负责工程修改、本地校验与拼图验帧；Studio Lite Web 端（`http://127.0.0.1:8765`）是交付给人类用户的交互界面。**

1. **Agent 校验与验帧（严禁为此启动浏览器）**：
   - 校验 schema、素材与完整字库：调用 `wsmotion_project_validate`（或 CLI `python -m motionforge validate <project>`）。
   - 检查动效布局与多时间点画面：调用 `wsmotion_project_contact_sheet`（或 CLI `python -m motionforge contact-sheet <project>`），直接用 `read_file` 查看生成的拼图（默认在 `project/.cache/agent-contact-sheet.jpg`），不要打开 Studio Lite 网页拖时间轴看帧。
2. **后台服务与用户交付链接**：
   - 调用 `wsmotion_studio_start`（传入 `project` 任务目录名）在后台启动或复用 Studio Lite。确认 `apiReady` 后，把工具返回的实际 URL 交给用户。默认端口受限时可通过 `port` 指定可用的备用端口。
   - **不要在普通制片、修改 `spec.json` 或参考检索时派浏览器子代理去打开 Studio Lite 或 `/references` 页面。** 只有当本次任务直接修改了前端网页代码（`motionforge/studio/web/`）或排查 UI 交互 Bug 时，才需要用浏览器验证 Web 端。
3. **服务热更新与运维**：
   - 修改引擎或服务端源码后，调用 `wsmotion_studio_restart` 原地更新实例；需要查询状态或关闭服务时调用 `wsmotion_studio_status` / `wsmotion_studio_stop`。
