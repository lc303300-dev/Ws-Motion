---
name: wsmotion-studio
description: Guide MotionForge validation, Skia contact-sheet review, Studio Lite delivery, and API pool setup for video, image, and audio.
whenToUse: >-
  Load when a task touches a MotionForge project under tasks/, or when the user
  asks to validate, preview, check frames, or deliver a spec.json project.
---

# Ws-Motion Agent 主导工作流

**核心分工原则：Agent 负责工程修改、本地校验与拼图验帧；Studio Lite Web 端（`http://127.0.0.1:8765`）是交付给人类用户的交互界面。**

接手已有项目时，先运行 `python -m motionforge handoff "项目名称"` 读取本机上下文。名称有歧义时请用户从候选中选定。按修改范围追到工程图层和关联素材，收工时更新 brief 开头的「当前接手状态」。

1. **Agent 校验与验帧（严禁为此启动浏览器）**：
   - 校验 schema、素材与完整字库：调用 `wsmotion_project_validate`（或 CLI `python -m motionforge validate <project>`）。
   - 检查动效布局与多时间点画面：调用 `wsmotion_project_contact_sheet`（或 CLI `python -m motionforge contact-sheet <project>`），直接用 `read_file` 查看生成的拼图（默认在 `project/.cache/agent-contact-sheet.jpg`），不要打开 Studio Lite 网页拖时间轴看帧。
2. **前台终端与用户交付链接**：
   - 调用 `wsmotion_studio_start`（传入 `project` 任务目录名）在可见终端启动或复用 Studio Lite。确认 `apiReady` 后，把工具返回的实际 URL 交给用户。默认端口受限时可通过 `port` 指定可用的备用端口。
   - **不要在普通制片、修改 `spec.json` 或参考检索时派浏览器子代理去打开 Studio Lite 或 `/references` 页面。** 只有当本次任务直接修改了前端网页代码（`motionforge/studio/web/`）或排查 UI 交互 Bug 时，才需要用浏览器验证 Web 端。
3. **服务热更新与运维**：
   - 修改引擎或服务端源码后，调用 `wsmotion_studio_restart` 原地更新实例；需要查询状态或关闭服务时调用 `wsmotion_studio_status` / `wsmotion_studio_stop`。

## API 设置

通过 `wsmotion_api_settings_read` 查看 API 池及视频、图片、音频的选择。检测到即梦 CLI 时会出现 `dreamina-cli`。通过 `wsmotion_api_settings_update` 保存配置、选择分类、测试连接或删除配置。选择时使用池中支持该分类的配置 ID。读取只返回凭证是否已配置。

用户需要填写密钥时，提供 Studio Lite 的实际服务地址加 `/settings`，引导打开「API 池 → 添加 API」或编辑已有配置。配音和配乐推荐 Atlas Cloud，用户在平台创建模型 API Key 后直接填入设置表单。已有 `ATLASCLOUD_API_KEY` 的用户也可沿用环境变量。 [Atlas Cloud 中文官网](https://www.atlascloud.ai/zh) · [API Keys 控制台](https://www.atlascloud.ai/console/api-keys)

测试是只读连接检查。已有音频可直接用于工程。需要生成时按用户选择的服务使用对应生成工作流。 [Atlas Cloud 音频 API 文档](https://www.atlascloud.ai/docs/models/audio)
