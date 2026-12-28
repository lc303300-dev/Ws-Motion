# Studio Agent 原生控制升级交接

交接日期 2026-12-23 · 工作区 `D:\AI\CK\WsMotion` · P0–P3 已实现并完成无浏览器回归。见[能力覆盖、启用步骤与复验记录](studio-agent-control.md)。下文保留原始交接基线。

## 新窗口启动指令

> 请接手 Studio Agent 原生控制升级。先读根目录 AGENTS.md、architecture_blueprint.md 第 0 节和本文。先复测 MCP 旧连接兼容问题，再实现实时状态读取、定向控制和能力补齐。直接在当前工作区增量开发，每阶段做无浏览器回归并记录结果。保护已有未提交改动、用户工程和撤销历史。此次任务是升级 Studio，无需重新剪片或导出。

## 目标和边界

Studio 主要服务于 Agent。用户在页面上选中一个片段，说“把这段延长 12 帧”，Agent 应能获取精确版本、选区和播放头，检查源片余量及相邻剪点，试算后通过现有编辑事务提交，用户在原页面看到结果并可撤销。上下文不足时明确返回缺失信息，不能猜测目标。

- 优先使用 MCP、CLI、本地 API。常规剪辑和回归不打开浏览器，不靠截图、剪贴板或模拟鼠标定位。只有用户明确要求，或界面特有行为无法通过接口和测试验证时，才做最小界面检查。
- 保持 Python 3.11、原生零构建前端和 UTF-8。使用工作区 `.venv\Scripts\python.exe`，不增加 Node/npm。PowerShell 多行 Python 落盘为 .py。
- 当前工作区有多项未提交改动。先检查 Git 状态和相关差异，不整树还原、不批量暂存。用户此前的重启授权已用于当次操作。开发优先使用临时工程、独立端口，避免清空 8765 的撤销历史。
- 无页面连接时，显式指定工程和版本的读取、剪辑、预览、试听与导出仍须可用。页面连接仅用于实时上下文和控制。

## 已知基线

| 能力 | 审计结果 |
| --- | --- |
| 剪辑 | `wsmotion_cut` 和 `python -m motionforge cut` 共用 `cut_agent.execute`。支持摘要、定位、试算、原子提交、撤销、重做。 |
| 素材库 | 已有 `bin`、`binImport`、`binEdit`。移除和恢复使用 `op=remove/restore` 与素材 key。各版本共享素材库，原文件和时间线引用保留。不要重复实现。 |
| 调色与声音 | 支持片段输入 LUT、调色、增强、预览和音频试听。启用神经增强时，剪映和 Pr 需明确选择「仅本次交接未增强原片」，保留原工程并随包附上参数。 |
| 页面状态 | `view` 生成带 `t`、`zoom`、`desk` 等参数的初始链接。现有 `/ws/viewport` 处理帧请求、缓存和刷新。尚无可靠接口获取已打开标签页的实时选区，或在原标签页执行定向命令。 |
| 其他能力 | 版本、审阅、素材、导出已有多条 HTTP 接口。MCP 工具参数声明未完整列出所有 action 的字段。部分导出目录依赖本机文件夹选择器。 |

上轮 37 项无浏览器测试通过。真实工程只做了读取、试算和缓存输出。旧 MCP 在编辑试算与试听时报告 153 个模型校验错误，首个为 `grade.inputLut` 额外字段。相同请求在新 CLI 和新启动的 MCP 标准输入输出进程中成功。优先排查常驻进程加载旧代码，尚未证实唯一根因。不要删除调色字段或放宽模型校验来掩盖错误。

## 开工检查

在工作区根目录运行以下 PowerShell。命令中的工程仅作只读样本。若服务未运行，先确认目标环境，避免无意启动或替换用户服务。

```powershell
$env:PYTHONUTF8 = '1'
$py = '.\.venv\Scripts\python.exe'
$id = '20261220-2211-zhonghuan-talk/versions/灰片可编'
git status --short --untracked-files=all
Invoke-RestMethod 'http://127.0.0.1:8765/api/health'
& $py -m motionforge cut $id --request '{"action":"describe"}'
& $py -m motionforge cut $id --request '{"action":"inspect","summary":true}'
& $py -m motionforge cut $id --request '{"action":"inspect","target":{"track":"video","at":58.88},"fields":["id","grade","mediaStart","playbackRate"],"limit":1}'
```

该版上轮为 25 fps、298.56 秒、51 镜、6 条原片，58.88 秒命中 `layer:story12`。这些只是历史对照。每次重新读取稳定 ID、revision 和 fingerprint，禁止复用旧值。不要整读大型 spec.json。若需续作视频任务，另按 AGENTS.md 先跑 handoff。

## 实施顺序与验收

以下接口名均为建议，先核对现有实现。未开发的功能不得写进已支持列表。

### P0 · 消除常驻 MCP 与工作区版本漂移

1. 比较已连接 MCP、新进程 MCP、CLI 和 Studio 健康信息，记录解释器、工作区、进程启动时加载的版本标识和磁盘当前标识。检查 `studio_signature()` 的覆盖范围。区分 Studio 服务过旧与 MCP 过旧。
2. 在临时工程复现带片段 LUT 的 inspect、edit dryRun、listen。优先评估保留 MCP 连接并由可更新的独立 Python 工作进程处理请求。更新只在请求之间切换，避免热重载半套模块。若无法安全切换，返回明确诊断和 CLI 可用路径。
3. 验收新旧版本一致时不重复启动，代码更新后下一次请求能加载新实现或明确报错。不得自动重放结果未知的写请求、杀掉其他会话或重启用户 Studio。存量旧 MCP 首次切换所需的重连步骤须写清。

### P1 · 读到用户当前上下文

1. 在现有 WS 通道扩展结构化消息或新增轻量通道。页面按标签页注册临时 sessionId，报告完整 projectId（含版本）、revision、模式、播放头帧、帧率、选区稳定 key、当前工具、播放状态、焦点、更新时间和递增序号。只传必要状态，避免逐帧写盘。
2. 提供会话列表与状态查询。区分无连接、状态过期、多标签页歧义、断线重连和版本切换。时间轴位置以帧为准，秒数用于展示。标签页切换后不能沿用旧选区。
3. 验收同一工程两个版本及同版双标签页。只有目标明确且状态新鲜时允许基于“当前片段”编辑。无页面时显式版本操作不受影响。状态查询不能修改 spec 或撤销栈。

### P2 · 控制已打开的页面

1. 支持定位到帧、选中片段、切换面板、缩放、播放与暂停。使用目标 sessionId、projectId、命令 ID 和执行回执。返回实际位置、选区或拒绝原因，不能把消息已发送当作已完成。
2. 用户正在拖拽、输入、切换版本或处理弹窗时，拒绝冲突命令。处理超时、断线、重复请求、过期序号和浏览器媒体播放限制。不得把任意脚本执行暴露给 Agent。
3. 视图操作不进入编辑历史。内容修改继续通过 `cut_agent` 和统一事务执行，先 dryRun，再核对版本、选区和工程指纹，提交后读取结果。禁止同时通过前端和 API 各写一次。
4. 验收使用模拟 WS 客户端覆盖定向投递、错误目标、回执、超时和重连。浏览器真实播放或焦点行为若未验证，单独标注。

### P3 · 补齐 Agent 能力与可发现性

- 对照 `describe`、MCP inputSchema、CLI 和实际 HTTP 路由，列出已覆盖、仅 HTTP、仅页面和需用户授权的能力。补齐 `view`、`fingerprint`、`op`、`key`、`file`、`folder`、`at`、`seconds`、`options`、`job` 等参数说明。
- 优先统一版本列表与另存、审阅读写、素材恢复、导出状态和取消。保留已有素材移除确认语义、目录授权与导出限制。避免暴露泛用任意 HTTP 或文件写入工具。
- 每个新增操作同步维护 MCP、CLI、参数示例、错误返回及无浏览器测试。实测过的能力与仅阅读代码确认的能力分开展示。

## 代码导航

| 位置 | 用途 |
| --- | --- |
| [Agent 剪辑工作区](agent-cut-workspace.md) | 现有操作、选择器、试算和预览参数 |
| [MCP 服务](../../motionforge/studio/mcp_server.py) · [CLI](../../motionforge/__main__.py) | 工具声明、调用分发、启动与版本检查 |
| [剪辑入口](../../motionforge/studio/cut_agent.py) · [剪辑编译](../../motionforge/studio/cut_edits.py) | ACTIONS、describe、Studio.url/run、execute、事务 |
| [Studio 服务](../../motionforge/studio/server.py) · [素材库](../../motionforge/studio/source_bin.py) | workspace、health、viewport、版本和素材管理 |
| [WS 客户端](../../motionforge/studio/web/js/ws.js) · [视图初始化](../../motionforge/studio/web/js/cut-view.js) | 通信和初始 URL 解析 |
| [应用状态](../../motionforge/studio/web/js/app.js) · [剪辑台](../../motionforge/studio/web/js/cut.js) · [时间轴工具](../../motionforge/studio/web/js/cut-tools.js) | 播放头、选区、工具、用户交互状态 |

## 验收命令与交付

以下为上轮 37 项基线。增补 MCP 跨进程、模拟 WS、并发冲突和无页面回归后再跑。临时文件留在本工作区。

```powershell
$env:PYTHONUTF8 = '1'
$env:TEMP = "$PWD\tasks\_cache"
$env:TMP = $env:TEMP
& .\.venv\Scripts\python.exe -m unittest tests.test_cut_agent tests.test_cut_fx tests.test_studio_editorial tests.test_studio_review tests.test_studio_versions tests.test_preview_gpu_api tests.test_export_perf.ExportPerfTests.test_originals_native_grades_and_pr tests.test_export_perf.ExportPerfTests.test_portable_draft_uses_snapshot_and_relative_media tests.test_export_perf.ExportPerfTests.test_studio_reuses_only_intact_verified_exports
git diff --check
git status --short --untracked-files=all
```

交付一份能力覆盖表、可复制的 MCP/CLI 示例、测试结果、未验证边界和必要的启用步骤。最终演示用临时工程串起“读取用户选区 → 定位 → 试算延长 12 帧 → 提交一次 → 接收刷新回执 → 撤销还原”。验证不串版本、不改无关音轨和字幕，并在前端完全离线时单独跑通显式版本剪辑。
