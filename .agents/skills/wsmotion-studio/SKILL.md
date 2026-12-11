---
name: wsmotion-studio
description: Guide MotionForge validation, Skia contact-sheet review, Studio Lite delivery, and API pool setup for video, image, and audio.
whenToUse: >-
  Load when a task touches a MotionForge project under tasks/, or when the user
  asks to validate, preview, check frames, or deliver a spec.json project.
---

# Ws-Motion Agent 主导工作流

适用于 Codex、Antigravity、Claude Code、DeepSeek Harness 等任意 Agent。**核心原则：Agent 通过本地文件、MCP 与 Skia CLI 主导创作与验帧；Studio Lite Web 端是交付给人类用户的交互画布，普通制片任务严禁为此启动浏览器。**

接手已有项目时，先运行 `python -m motionforge handoff "项目名称"` 读取本机上下文。名称有歧义时请用户从候选中选定。按修改范围追到工程图层和关联素材，收工时更新 brief 开头的「当前接手状态」。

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
   - 优先调用 `wsmotion_studio_start`（传入可选 `project` 任务目录名）在可见终端启动或复用服务。未加载 MCP 时，在可见终端执行：
     - Windows：`.\start-studio.bat <任务目录名>`
     - macOS：`./start-studio.sh <任务目录名>`
   - 工具或接口确认 `apiReady` / `/api/project` 正常后，直接把启动结果中的实际 URL 交给用户。默认端口受限时可用 MCP 的 `port` 或 CLI 的 `--port` 指定备用端口。**不要派浏览器子代理去打开网页点击播放或拖拽。** 仅当修改 `motionforge/studio/web/` 前端界面代码时才允许用浏览器测试 Web 端。
3. **热重启与运维**：
   - 修改引擎或服务端源码后调用 `wsmotion_studio_restart`；查看状态或关闭服务调用 `wsmotion_studio_status` / `wsmotion_studio_stop`。

## API 设置

通过 `wsmotion_api_settings_read` 查看 API 池及视频、图片、音频的选择。检测到即梦 CLI 时会出现 `dreamina-cli`。通过 `wsmotion_api_settings_update` 保存配置、选择分类、测试连接或删除配置。选择时使用池中支持该分类的配置 ID。读取只返回凭证是否已配置。

用户需要填写密钥时，提供 Studio Lite 的实际服务地址加 `/settings`，引导打开「API 池 → 添加 API」或编辑已有配置。配音和配乐推荐 Atlas Cloud，用户在平台创建模型 API Key 后直接填入设置表单。已有 `ATLASCLOUD_API_KEY` 的用户也可沿用环境变量。 [Atlas Cloud 中文官网](https://www.atlascloud.ai/zh) · [API Keys 控制台](https://www.atlascloud.ai/console/api-keys)

测试是只读连接检查。已有音频可直接用于工程。需要生成时按用户选择的服务使用对应生成工作流。 [Atlas Cloud 音频 API 文档](https://www.atlascloud.ai/docs/models/audio)
