---
name: wsmotion-studio
description: >-
  Agent-first MotionForge workflow through the wsmotion MCP tools or the
  equivalent CLI: validate spec.json, assets, and font coverage; render a
  labeled multi-timestamp Skia contact sheet for frame review without opening
  a browser; manage the workspace API pool for video, image, and audio; and
  keep Studio Lite running in the background only for human delivery and
  editing.
whenToUse: >-
  Load when a task touches a MotionForge project under tasks/, when the user
  asks for a motion breakdown from a reference video and PDF artboards,
  wants to validate, preview, check frames, or deliver a spec.json project, or
  when Studio Lite or the workspace API pool must be configured, started,
  restarted, inspected, or stopped.
---

# Ws-Motion Agent 主导工作流

适用于 Codex、Antigravity、Claude Code、DeepSeek Harness 等任意 Agent。**核心原则：Agent 通过本地文件、MCP 与 Skia CLI 主导创作与验帧；Studio Lite Web 端是交付给人类用户的交互画布，普通制片任务严禁为此启动浏览器。**

接手已有项目时，先运行 `python -m motionforge handoff "项目名称"` 读取本机上下文。名称有歧义时请用户从候选中选定。按修改范围追到工程图层和关联素材，收工时更新 brief 开头的「当前接手状态」。

## 参考视频与 PDF 画板复刻

从 Ws-Motion 仓库根目录读取 `knowledge/guides/复刻指导-全模态输入规范.md`，配合参考视频和 PDF 使用。逐画板核对静态版式，按时间码记录运动、遮挡与转场，再对齐两类证据。区分实测值和推断值，按指南第 7 章输出复刻指导中的 JSON，转成工程后再校验。

仅分析资料时保留原工程。进入新片制作时，按仓库 `AGENTS.md` 完成制作前问答，收到用户确认后再创建任务或生成素材。

## 首尾帧串联与接点修复

接手多段连续运镜时，按[首尾帧串联指南](../../../knowledge/guides/首尾帧串联.md)定位重叠动作，先对齐画面，再复查前后速度。用户反馈“还是顿”时，比较渲染帧与素材帧的位移、时间戳和图层切换，保留分层版本及修改前后数据。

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

## 3. 工作区 API 池（视频 / 图片 / 音频）

- `mcp__wsmotion__wsmotion_api_settings_read` 读取 API 池和三类选择；检测到即梦 CLI 时池里会出现 `dreamina-cli`。**读取只返回凭证是否已配置，永远不返回密钥内容。**
- `mcp__wsmotion__wsmotion_api_settings_update` 用一个 `action` 完成管理：
  - `save`：不带 `id` 新建配置，带 `id` 更新既有配置；省略 `apiKey` 表示保留原密钥，空字符串表示清除。
  - `select`：为 `video` / `image` / `audio` 选定池中支持该分类的配置 `id`，传 `null` 清除选择。
  - `test`：按 `id` 做只读连通性检查，不写入、不生成。
  - `delete`：按 `id` 删除配置。
- 用户需要亲自填密钥时，给出 Studio Lite 的实际服务地址加 `/settings`，引导打开「API 池 → 添加 API」或编辑已有配置。配音和配乐推荐 Atlas Cloud：在平台创建模型 API Key 后直接填入设置表单，已设置 `ATLASCLOUD_API_KEY` 环境变量的用户也可沿用。 [Atlas Cloud 中文官网](https://www.atlascloud.ai/zh) · [API Keys 控制台](https://www.atlascloud.ai/console/api-keys)
- 测试只是只读连接检查。已有音频可直接用于工程；需要生成时按用户选定服务的对应工作流执行。 [Atlas Cloud 音频 API 文档](https://www.atlascloud.ai/docs/models/audio)

## 4. 热重启与运维

- 改了引擎或服务端源码后，调用 `mcp__wsmotion__wsmotion_studio_restart` 原地更新实例。
- 查询状态用 `wsmotion_studio_status`，关闭服务用 `wsmotion_studio_stop`。
- 这三个工具都接受 `port`，需与启动时使用的端口一致。

## 5. 新机部署与神经渲染

新机部署、升级或检查 DLSS 5 时先读仓库根目录的 `WINDOWS-DEPLOYMENT.md`。先检查 Studio 的 `/api/three/dlss5`，再用虚拟环境运行 `scripts/dlss5/verify.py` 验证实际 GPU 推理、透明度、Cinema、Three.js 与视频图层增强。三维烘焙的 Style 0 与手动视频增强独立验收，避免对增强过的底片重复处理。安装社区组件需明确来源，按部署文档操作。

## 6. 不要做的事

- 不要在普通制片、改 `spec.json` 或检索参考时派浏览器子代理去点开 Studio Lite 或 `/references` 页面。
- 仅当本次任务直接修改了 `motionforge/studio/web/` 前端代码或排查 UI 交互 Bug 时，才用浏览器验证 Web 端。
- 不要把 API Key 写进对话、提示词、工程文件或日志；只通过 Studio Lite 的 Settings 表单或已有的环境变量提供。
