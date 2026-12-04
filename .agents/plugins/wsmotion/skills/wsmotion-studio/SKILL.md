---
name: wsmotion-studio
description: Start, reuse, restart, or check MotionForge Studio Lite in windowless background mode via the wsmotion MCP tools so all Agents share one instance without leaving a terminal window open.
---

# Ws-Motion Studio Lite 后台服务

当需要启动、重启或检查 Studio Lite 时：

1. 优先调用 `wsmotion` MCP 服务的 `wsmotion_studio_start`（传入可选 `project` 任务目录名），由插件宿主在无控制台窗口的后台进程中拉起或复用 `http://127.0.0.1:8765/?project=<任务目录名>`。
2. 修改引擎或服务端源码后，调用 `wsmotion_studio_restart`（或重新运行 `python -m motionforge studio <项目>` 触发 `/api/restart`）原地热更新该实例。
3. 需要查看状态或关闭服务时，分别调用 `wsmotion_studio_status` 与 `wsmotion_studio_stop`。
