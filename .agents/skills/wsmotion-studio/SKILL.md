---
name: wsmotion-studio
description: Start, reuse, restart, or check MotionForge Studio Lite in windowless background mode via the wsmotion MCP tools (or --detach CLI) so Codex, Antigravity, and other Agents share one instance without leaving a terminal window open.
---

# Ws-Motion Studio Lite 后台服务

适用于 Codex、Antigravity、Claude Code 等任意 Agent：

1. 若当前环境已挂载 `wsmotion` MCP 工具，优先调用 `wsmotion_studio_start`（传入可选 `project` 任务目录名）在无窗口后台拉起或复用 `http://127.0.0.1:8765/?project=<任务目录名>`；修改引擎/服务端源码后调用 `wsmotion_studio_restart` 原地热更新。
2. 若当前 Agent 未加载 MCP 工具，执行无窗口后台 CLI 命令（立即返回，不阻塞、不留前台窗口）：
   ```powershell
   # Windows
   .venv\Scripts\python.exe -m motionforge studio <任务目录>/project --detach
   ```
   ```bash
   # macOS
   .venv/bin/python -m motionforge studio <任务目录>/project --detach
   ```
3. 如需手动查询状态或停止，调用 `wsmotion_studio_status` / `wsmotion_studio_stop`。
