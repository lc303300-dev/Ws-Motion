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

适用于 Codex、Antigravity、Claude Code、DeepSeek Harness 等任意 Agent。**核心原则：Agent 通过本地文件、MCP 与 Skia CLI 主导创作与验帧；Studio Lite Web 端是交付给人类用户的交互画布，普通制片任务严禁为此启动浏览器。**

1. **Agent 校验与视觉验帧（零浏览器）**：
   - 已挂载 `wsmotion` MCP 时：调用 `wsmotion_project_validate` 核验 `spec.json` / 素材 / 字体；调用 `wsmotion_project_contact_sheet` 生成多时间点标注拼图，并用 `read_file` 直接查看。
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
2. **启动/复用 Studio Lite 并交付链接**：
   - 优先调用 `wsmotion_studio_start`（传入可选 `project` 任务目录名）；未加载 MCP 时执行：
     - Windows：`.venv\Scripts\python.exe -m motionforge studio <任务目录>/project --detach`
     - macOS：`.venv/bin/python -m motionforge studio <任务目录>/project --detach`
   - 工具或接口确认 `apiReady` / `/api/project` 正常后，直接把启动结果中的实际 URL 交给用户。默认端口受限时可用 MCP 的 `port` 或 CLI 的 `--port` 指定备用端口。**不要派浏览器子代理去打开网页点击播放或拖拽。** 仅当修改 `motionforge/studio/web/` 前端界面代码时才允许用浏览器测试 Web 端。
3. **热重启与运维**：
   - 修改引擎或服务端源码后调用 `wsmotion_studio_restart`；查看状态或关闭服务调用 `wsmotion_studio_status` / `wsmotion_studio_stop`。
