# MotionForge

[文档导航](docs/README.md) · [工程与素材](tasks/) · [交付记录](TASKS.md) · [Windows 部署](WINDOWS-DEPLOYMENT.md) · [性能与验收](docs/engineering/performance.md)

[剧情画布](knowledge/guides/story-canvas.md)与 Motion、剪辑共用工程。按剧情看参考和候选，停在要改的一帧写意见，确认后把选中的版本同步到剪辑。

MotionForge 在 Windows 上用 `spec.json` 驱动 Skia 渲染、Studio Lite 和原生 After Effects 工程。项目使用 Python 3.11、FFmpeg 和浏览器原生模块，画布渲染、编码和验帧均在本地运行。

编写关键帧前可查阅[动画字段、预览模式与 AE 导出方式](docs/studio/ANIMATION-SUPPORT.md)。

[参考片调色](knowledge/guides/agent-grading.md)使用 `python -m motionforge grade` 分析 SDR 视频，先生成对照图和参数，再将通过回读检查的调色素材写入命名版本。

[Sony 原片分区调色](knowledge/guides/camera-grading.md)使用 `grade --finish` 从锁剪工程回到 10 位 S-Log3 原片，分区控制皮肤、服装和环境，支持光流跟踪、回读复测及失败后继续。

三维镜头可从 [Three.js 独立脚本或 Studio 三维工作室](docs/studio/THREE-STUDIO.md) 制作。运行 `python -m motionforge render-3d` 可直接输出 MP4 或透明 ProRes 4444 MOV。

[Blender 原生制作](docs/studio/BLENDER.md)为可选功能。通过 `python -m motionforge blender run` 调用本机 Blender 原生命令、工程和脚本。可直接交付 Blender 产物，也可将成片作为普通视频入轨。没有 Blender 的机器能接收视频并使用其余功能。

[wsmotion-blender 技能](.agents/skills/wsmotion-blender/SKILL.md)支持本机 API 查询、场景检查、多视角预览、同帧对照和动态检查。[检查命令与示例](docs/studio/BLENDER.md#agent-检查与复验)中的 `motion` 可直接检查其他来源的视频。

复杂程序化镜头另有 [Cinema 离线渲染与声音合成](docs/studio/CINEMA.md)。可用 `python -m motionforge cinema` 渲染 Python + GLSL 场景，支持深度景深、多次时空采样、嵌套场景和 GPU 粒子。

## Agent 按需查询

创作时直接说明素材和目标即可。Agent 会在读取开工规则时[检索一条相关经验](knowledge/guides/workspace-agent.md#创作经验)。从 Studio 发出的创作消息也会在读取回执时本地匹配。建议和检查工具由 Agent 按素材取舍，无需原始研究视频。纯改字、指定参数和单纯导出跳过检索。

用 `python -m motionforge workspace areas` 或 `wsmotion_workspace` 查询项目库、动效、三维、调色、音频、素材、审核和导出等模块。大报告默认显示摘要，按 `resultId` 补读。依赖完整输出的脚本用 `python -m motionforge --raw <命令>`。详见[全工作区指南](knowledge/guides/workspace-agent.md)。

## 制作任务与版本管理

在 Motion 或剪辑的版本列表里，点另一个版本旁的「对比」，可以查看从对照版到当前版新增、修改或移除的条目。点击时段可直接定位到对应版本。每版独立按自己的帧率定位。对比读取工程记录和引用关系，不播放或扫描原片。

在 Motion、剪辑、剧情画布或审阅页点「连接 Agent」，选本工作区的 Codex 对话。连接不会发送消息。需要跨版本接力时勾选「本项目其他未单独绑定的版本也使用所选对话」。已单独绑定的版本保持原接收人。发送失败会保留输入，回执不确定时先核对对话再重试。

如果同时开着两个 Studio，发给 Agent 的任务会注明非默认端口。两个窗口可能指向同一个工程文件，每个服务的撤销记录各自独立，请在同一个窗口继续剪辑。重新打开对话列表可以核对接收人，刷新列表不会重发消息。

同一条片子的试剪或调色稿都放在同一个项目下。只换配乐出多份 MP4 时，直接让 Agent 在当前版本批量导出。左侧「版本」点选切换，顶部版本名可展开或收起列表。点「另存为新版本」可从当前稿继续试做。点击版本行右侧的垃圾桶并确认后，可从列表底部「已删除」恢复。主版本保留。删除版本只记录状态，保留源文件、素材和导出。各版本独立保存时间轴、导出记录和编辑历史，重启 Studio 后撤销历史清空。版本共用素材，替换时请用新文件名。

项目库里的垃圾桶会将整组任务移到 `tasks/_trash/projects/`。在「回收站」可以跨重启恢复，原位置已有同名目录时会停止。要释放磁盘空间，在回收站选择「永久删除」并确认。所列任务目录中的所有版本、素材和交付文件都会被清除，无法撤销。旧版删除中断的项目会标注「文件可能不全」，可恢复现存文件，也可确认永久删除。项目库使用 `POST /api/projects/trash`，回收站使用 `POST /api/projects/purge`。

Agent 可用 `python -m motionforge version "<任务或版本 ID>"` 列出已有版本，加 `--create "木吉他版"` 从指定版本另存。主版保留 `project/spec.json`。新版本用同目录的 `spec.v-木吉他版.json`，默认输出到 `04-deliver/versions/v-木吉他版/`。后续用命令返回的 `path` 校验，用 `projectId` 接手或打开 Studio。

旧任务按 `task.json` 中的 `sourceTask` 归组。可在本机 `tasks/project-groups.json` 用「旧任务 ID → 所属任务 ID」补充或覆盖关系，值为空字符串时独立显示，`labels` 对象可按任务 ID 设定短版本名。旧目录、素材和原链接保持独立。备份这些旧工程时一并保留关联目录和分组文件。

将 `Ws-Motion` 选为 Agent 工作区。Agent 按 [落盘规范](AGENT-WORKFLOWS.md#制作文件落盘) 在 `tasks/<YYYYMMDD-HHMM-slug>/` 为每项制作建目录，将需求、工程、素材和交付收在同一个任务下，并更新本机台账 `tasks/TASKS.local.md`。

换一个 Agent 续作时，可以直接说「修改『观澜』，把主标题写完的时间提前 0.5 秒」。Agent 用 `python -m motionforge handoff "观澜"` 从本机任务文件读取 brief、当前工程规格、图层时间范围、历史与交付记录。名称有歧义时先确认是哪一个项目。接力依赖完整任务目录，跨机器时要先复制该目录。

新片先核对资料，再在当前聊天调起一轮 [制作前选择题](knowledge/guides/production-workflow.md#2-制作前问答)，确认底图处理、时长、画幅、配乐和音效。用户提交选择后开始制作。

当任务多、逐项制作耗时较长时，主 Agent 可通过 [CLI 自动分派](AGENT-WORKFLOWS.md#cli-自动分派) 独立任务，跟踪进度并统一验收。默认选能胜任任务的最便宜模型和最低推理档，主 Agent 可按各项工作的难度和返工风险自行调整。用户无需逐项转发任务。

从视频素材库选镜头时，先走[剪辑开工流程](docs/studio/VIDEO-INDEX.md#剪辑开工)。已有索引直接复用。需要全量预读时，主剪窗口可将任务交给索引主 Agent，完成后复查覆盖情况。索引只保存可复核的视听事实。

制作任务默认交付可直接预览和编辑的 Studio Lite 项目链接。用户明确要求 MP4 或 AE 时，才从该项目导出对应文件。

Git 默认忽略制作任务、本机台账和归档。仓库跟踪引擎源码、维护文档、空白模板和两个验收样例的基线文件。项目推送用于同步这些版本文件。任务换机或备份时复制整个任务目录与本机台账，需要保留任务时避开会删除忽略文件的 `git clean -x` 和 `git clean -X`。

## 启动

**更新已有工作区后**，可按[部署与 GPU 验收](WINDOWS-DEPLOYMENT.md)在本机检查 AI 环境，无需重启。每次启动 Studio 服务时，系统会自动向 [WsData 归档服务](docs/engineering/wsdata/local.md)上传各项目的最新版本（含草稿）和待传归档，可能包括提示词和审阅意见原文、原片采样及无声预览。

Studio 已运行时，在项目库或编辑器顶部点击「配置 AI 增强」「AI 待验收」或「AI 环境」。旧版即使能三维渲染，也可能缺剪辑实时预览组件。按提示完成验收，再从原片版本进入 [Agent 剪辑 → AI 增强](docs/studio/NEURAL-RENDERING.md)。普通剪辑可跳过。下方是基础安装。

在仓库根目录运行 PowerShell。先用 Python Launcher 创建 Python 3.11 虚拟环境，再用版本库中的空白模板验收安装。

```powershell
$env:PYTHONUTF8 = '1'
py -3.11 -m venv .venv
$py = './.venv/Scripts/python.exe'
& $py -m pip install -e .
& $py scripts/configure_mcp.py
& $py -m motionforge validate tasks/_template/project
.\start-studio.bat tasks/_template/project
```

Windows 也可以双击 `start-studio.bat` 打开可见的命令行窗口。窗口显示地址和实时日志。按 Ctrl+C 或关闭窗口即可退出 Studio Lite。Agent 通过 MCP 启动时会打开独立的可见终端，已有的前台实例可直接复用。

启动后可在另一个 PowerShell 窗口验收。

```powershell
Invoke-RestMethod 'http://127.0.0.1:8765/api/health'
(Invoke-WebRequest 'http://127.0.0.1:8765/api/project').StatusCode
```

MCP 配置按本机路径生成到 `.mcp.json`、`.codex/config.toml` 和 `.agents/plugins/wsmotion/mcp_config.json`。生成后重载已安装的本地插件或重启客户端，让客户端重新读取它实际使用的配置。换机时重新生成这三份文件。若配置脚本提示已有自定义 Codex 配置，按提示更新其中的 `wsmotion` 表后再运行脚本。

## DeepSeek Harness 插件

本仓库同时是一个 DSH bundle（[`dsh/`](dsh/package.json)）：把 `motionforge.studio.mcp_server` 以 stdio MCP 服务器注册到 DSH，并随包分发 `wsmotion-studio` 技能。安装后 Agent 直接拿到 `mcp__wsmotion__*` 工具，不必依赖客户端各自的 MCP 配置文件。

**本机快捷入口**。双击 `studio-quick.bat` 启动或复用 Studio，命令行使用 `.\studio-quick.bat status` 查状态。指定任务可用 `.\studio-quick.bat pause "任务ID/versions/版本名"`，同样支持 play、seek、extend、undo、redo、context。seek 和 extend 追加 `--frames N`，分别表示目标帧和延长帧数。extend 与 undo、redo 会立即修改指定版本。多标签页用 sessions 查 ID 后加 `--session ID` 定向。手动运行这些入口无需模型。

默认 MCP 只公布简短的剪辑 JSON 入口。通过 `{"action":"describe","topic":"trim"}` 等请求查询单项，topic 取 schema 时返回完整剪辑参数。若客户端不支持开放 JSON 对象，在 MCP 进程环境设置 `MOTIONFORGE_MCP_FULL=1` 并重连。增量接力、一步剪辑和局部验帧见[操作示例](knowledge/guides/agent-cut-workspace.md#增量接力和一步剪辑)。

只打开 Studio 时直接调用一次 `wsmotion_studio_start`，工具内部校验工程并确认 API 就绪。看到 `apiReady:true` 后使用返回的 `url`，无需再查询状态或读取工程。复用旧服务时会提示 `studioOutdated`，保留撤销记录。重启会丢失撤销历史，仅明确需要时使用 `wsmotion_studio_restart` 或 `--replace`。更新后重连旧 MCP 客户端并刷新工具列表。

MCP 默认精简输出。启动、状态、API 池读取、校验和拼图可传 `details:true` 取完整结果。状态工具显式传 `limit:N` 时附带诊断和工程列表，0 代表全部。剪辑参数见[Agent 剪辑工作区](knowledge/guides/agent-cut-workspace.md)。`handoff` 默认返回当前接手要点，`--compact` 增加版本、路径和近期记录，`--full` 恢复原始长报告。灵感检索默认返回短卡，`--full` 或 `--id` 查看详情，指定 `--json` 时默认保存完整记录，终端只回显短卡和文件路径。

当前版本提供十个工具，包括 `wsmotion_workspace`、`wsmotion_cut`、`wsmotion_project_validate`、`wsmotion_project_contact_sheet`、`wsmotion_api_settings_read`、`wsmotion_api_settings_update`、`wsmotion_studio_start`、`wsmotion_studio_restart`、`wsmotion_studio_status`、`wsmotion_studio_stop`。其中两个 API 池工具与 Studio Lite 的 Settings 共用同一份工作区配置（`.motionforge/api-settings.sqlite3`），读取只回报凭证是否已配置，不回密钥内容。

装进 DSH profile（Desktop 或 Web 的 Plugins 面板「Add plugin」选目录亦可）：

```text
plugin_manager install_bundle  target: <仓库绝对路径>/dsh
```

**包内不含任何绝对路径。** 仓库根目录与 Python 解释器由 [`dsh/index.js`](dsh/index.js) 在运行时推导：

1. 环境变量 `WSMOTION_ROOT`（显式覆盖时使用）
2. 本包目录及其各级父目录中第一个含 `motionforge/studio/mcp_server.py` 的目录

因为本包以 link 方式安装在 `<仓库>/dsh`，父目录就是仓库根，**默认无需任何配置**。把仓库整体挪走或改用非 link 安装时，设置 `WSMOTION_ROOT` 指向新位置即可。解释器优先取 `<仓库>/.venv` 下的 python，缺失时回退到 `PATH` 上的 `python` 并记一条警告。

找不到仓库根时只记一条可执行的诊断并跳过注册，不抛异常：DSH 照常启动，只是不出现wsmotion 工具。

DSH、Codex 和 Claude Code 三套入口可以并存：`.mcp.json`、`.codex/config.toml` 供各客户端直连，`dsh/` 供 DSH 走 bundle 安装。

默认端口是 `8765`。如果 Windows 排除了该端口或端口已被占用，先用 `netsh interface ipv4 show excludedportrange protocol=tcp` 和 `Get-NetTCPConnection -State Listen` 检查端口，再显式指定一个可用端口。例如 `./start-studio.bat tasks/_template/project --port 18765`，或向 MCP 启动工具传入 `port: 18765`。使用终端显示的实际 URL 访问 Studio 和两个验收接口。启动失败时查看终端输出。

无参启动优先选最近的任务。换机时若选中缺素材的接力工程，启动错误会列出项目与素材路径，并给出显式启动空白模板的命令。接力验收须从原机复制完整任务目录，再对恢复后的工程运行 `validate`。

macOS（需 Python 3.11 与 `brew install ffmpeg`。AEP 的旧版引擎仅支持 Windows。）：

```bash
python3.11 -m venv .venv
.venv/bin/pip install -e .
.venv/bin/python scripts/configure_mcp.py
./start-studio.sh
```

Studio 地址为 `http://127.0.0.1:8765`。点击编辑器顶部「返回首页」打开项目库 `/projects`，每个任务显示一张带封面的卡片，可按项目、目录或版本名搜索。切换卡片上的版本会更新封面和打开目标。仓库两份验收样例仅供回归测试，Studio 和制作交接均隐藏。点击编辑器顶部「当前版本」按钮，在版本管理弹窗中切换、另存、删除或恢复本项目的版本。可用 `http://127.0.0.1:8765/?project=<任务目录名>` 直接打开对应制作任务。在画布点选图层后可拖移、缩放和旋转，按 Shift 等比缩放。双击文字原地编辑，Ctrl+Enter 保存。时间轴支持拖动播放头、入出点和关键帧。空格启动或暂停带分轨音频的 RAM 预览。

### Studio 手动微调

- **一键居中**。暂停后点选画面里的元素，右侧点「画布居中」。六个图标分别对齐左边、水平中心、右边、顶部、垂直中心和底部。对齐依据为当前帧变换后选框的外接矩形，素材里的透明留白也计入选框。
- **对齐另一个元素**。先选要移动的元素，再按住 Shift 点参考元素，也可以从「对齐到」下拉框选择。橙色虚线表示参考，参考元素保持原位。Esc 清除参考。拖动时粉色线提示吸附，Alt 暂停吸附。选中画布元素后按方向键移动 1 个设计像素，Shift 加方向键移动 10 个。时间轴获得焦点时左右键逐帧移动播放头。
- **保留动效**。带动画的位置、旋转和缩放默认整段调整，保留原关键帧时刻与缓动。「当前帧」只在已有动画的属性上编辑或插入关键帧。静态属性对整层生效。不透明度和色相等其他已动画属性按当前帧调整。
- **找镜头和元素**。「成片」显示镜头缩略图和当前时刻的画面元素。「全部图层」保留原始画面层序。点左侧小三角展开分组或分属性关键帧。搜索框可跨全片查找。Ctrl 加滚轮或右上角加减号缩放时间轴，点倍率恢复全片。拖动面板顶边可调整高度，双击顶边复原。
- **对照画面调声音**。音轨集中在「声音」面板。顶部保留完整镜头条，点任意镜头跳到该镜头第一帧，已选音轨保持选中。搜索只筛选音轨。切换面板不改变播放头位置和混音。
- **微调和交接**。可编辑文字、位置、等比缩放、旋转和不透明度，选中音轨可改音量、起点、淡入和淡出。替换素材、调色和高级属性修改交给 Agent。点属性栏顶部「复制给 Agent」，将版本 ID、时间和选中项信息粘贴到对话中。

合成预览右上角可选 1/8、1/4、1/2 或清晰画质，长边上限分别为 240、480、960 和 1440 像素。时间标尺的绿条标出当前画质已缓存的区段。首批画面缓冲后即可播放，后续帧随播放补充。暂停或拖动播放头停手后恢复清晰画面。

## 本机应用与后台启动

在「设置 → 本机应用」用每行右侧的开关授权 Agent。Blender 和 Ableton Live 默认关闭，WsMJ 保留已有状态。开关按本机工作区保存，打开设置只读取授权状态，点「重新检测」只检查已开启的应用。三维任务优先使用内置 Three.js 和 Cinema。关闭后 WsMotion 不再检测或调用对应应用，已经运行的任务和应用会保留。开启 Blender 会执行后台自检，开启 Live 只查询连接。

### CLI

「设置 → AI 服务 → CLI」分别管理 Codex CLI 和 Antigravity CLI。关闭后停止新调用。

开启后可在各自的下拉框中指定工作区模型，保存后从下一次调用生效。Codex 的「自动」按任务选择 Agent 模型，手动选择不会改变内置生图工具的模型。仅文本模型无法接收图片。Antigravity 可指定 Gemini 模型，选择「由 Agent 指定」时使用命令行传入的模型。已在设置中指定时，可直接向 `python -m motionforge.antigravity` 的标准输入提供提示词。

**Antigravity CLI** 使用本机已登录的 agy。用户开启后，Agent 可用 `python -m motionforge.antigravity --models` 查询模型，再用 `python -m motionforge.antigravity --model "<Gemini 模型名>"` 从标准输入读取 UTF-8 提示词。仅发送获准交给 Gemini 的内容，使用 Google 账号额度。检测只查询模型，实际请求使用计划模式。

#### Codex CLI

首次使用在「设置 → AI 服务 → CLI」打开 **Codex CLI**。显示「已就绪」表示已检测到本机程序、ChatGPT 登录和可用的图片输入模型。检测不会生图。此开关默认关闭，单张内置生图和「发送给 Agent」始终可以独立使用。

分镜和素材卡选中两张起自动显示批量入口，同一镜头的多个版本也计入总数。可从草稿点「去设置开启」，原页保留选择、画幅和文字。确认生成后使用 ChatGPT 额度，最多同时生成 20 张，无需绑定接收对话。「仅建任务」随时可用。关闭开关会停止未启动的任务，已开始的图片继续回填。重新开启不会补发旧任务，也不会自动切到付费 API。详见[生图批次流程](knowledge/guides/story-canvas.md#生图批次流程)。

### WsMJ · Midjourney

Windows x64 上安装 Chrome，更新 WsMotion 并重启 Studio Lite，在「设置 → 本机应用 → WsMJ」点击「启用」。首次启用从 registry.npmjs.org 获取锁定版本的独立组件，校验完整性，在本机编译托盘并离线验证 MCP。无需另装 WsMJ、Node.js 或 npm。普通剪辑和其他本机应用不加载插件运行环境。

- 「已就绪」表示插件已安装，专用 Chrome 尚未运行。点击「后台启动」或运行 `python -m motionforge mj ensure` 可启动或复用专用浏览器。首次登录请双击托盘图标自行完成。
- 「已连接」表示 WsMJ 确认专用 Chrome 持有本机 9222 端口。登录状态需自行确认，双击 WsMJ 托盘图标可打开登录窗口。端口冲突时不会接管其他浏览器。
- 要生成图片，在项目对话中明确说「用 MJ 生成」并描述画面。选定原图后可用 Studio 的素材导入功能加入工程。启用不会改变图片 API 的默认选择。
- 插件随 WsMotion 一起更新。出现「待更新」时退出托盘后点「更新」。停用阻止新调用，保留本机数据和已打开的托盘。登录资料、任务回执和图片都只保存在本机。详见 [插件命令和维护](plugins/wsmj/README.md)。

### Ableton Live 12 Suite

在 Studio Lite 的「设置 → 本机应用」中查看 Blender 后台自检与 Ableton Live 12 Suite 的实际连接。Windows 上「已就绪」表示找到了默认安装位置的 Live 和 WsMusic 命令，只有收到 Live 12 的 WsMusicOSC 协议 2 回应才显示「已连接」。打开设置和重新检测均不会启动 Live。

本工作区调用 Live 时使用 `python -m motionforge live`，后续参数沿用 [WsMusic](WsMusic/README.md)。按 [Windows 部署指南](WINDOWS-DEPLOYMENT.md) 安装仓库内的 `WsMusic/.venv`。Studio 优先使用该环境，其次查找同级 WsMusic 环境和 PATH。连接 Live 还需在 MIDI 控制界面启用 [WsMusicOSC](WsMusic/live/README.md)。

- `python -m motionforge live ensure` 和设置中的「后台启动」可手动唤起。首次执行 `python -m motionforge live inspect 0` 等宿主操作时会自动唤起并等待握手。已有桌面 Live 保持原样。写入操作仍遵循 WsMusic 的工程校验，不自动重试。
- `status`、`plan`、`stop`、离线制作和普通 Studio 启动均不唤起 Live。直接运行外部 WsMusic 命令保留其原行为。
- 托管的 Live 在 Windows 通知区域显示 Live 图标，可能位于折叠菜单中。双击显示或收起。主窗口右上角 × 和最小化收起到托盘。右键选「退出 Live」请求正常退出，如有保存提示请自行处理。快捷键和应用内退出命令保留原行为。
- 连接超时时双击图标检查启动提示，确认 UDP 11000 和 11001 没有被其他客户端占用。托盘错误日志位于 `tasks/_cache/live-tray.log`。

## API 池

在 Studio Lite 的「设置 → AI 服务」添加配置并通过右侧开关授权 Agent。新配置默认关闭，原先选中的配置保留为开启。多个 Atlas 音频配置同时开启时，配乐优先使用最近开启的一项。

检测到即梦 CLI 后，开启服务并点「指定账号」。选择系统默认浏览器或 Google Chrome，点「用浏览器授权」，在即梦网页核对并授权当前账号，再回到设置核对昵称与尾号，点「确认指定」。每次浏览器授权会新建独立的 CLI 登录配置，保留原登录。若要复用已有 CLI 登录，展开「使用已有 CLI 登录」并填写原配置名。`default` 只代表 CLI 的默认配置。以后点「切换账号」可切换、修改该账号的浏览器或移除绑定。移除不会退出本机登录，移除当前账号后不会自动选其他账号。浏览器选择不隔离网页 Cookie，请在授权页核对身份。

旧配置需首次指定账号。Agent 通过 `python -m motionforge dreamina model list --type video` 等命令调用，MotionForge 每次检查开关、登录配置与用户身份。新建或切换画布时按该账号的浏览器设置打开，已有链接可用 `python -m motionforge dreamina open-canvas "<webUrl>"`。已绑定的底图批次切号后暂停，切回原账号可继续。此限制覆盖 MotionForge 入口，系统终端和外部程序有各自的权限。

独立配音、音效、环境声和已确认的原创配乐默认由 Agent 通过内置 Sound 制作。用户指定的素材和制作方式优先。视频默认随片同步音效，不自动新增配乐。

自定义服务支持 HTTPS、可选的 Bearer Key，以及供测试使用的只读 GET 路径。测试不会提交生成任务。开关状态供 Agent 工作流读取，实际生成由各自的 API 或 CLI 执行。已有音频素材可直接用于工程。 [Atlas Cloud 音频 API 文档](https://www.atlascloud.ai/docs/models/audio)

配置和手动填写的 Key 保存在 Git 忽略的本机工作区数据库 `.motionforge/api-settings.sqlite3`。请将该数据库作为凭证文件保管。Agent 可使用 `wsmotion_api_settings_read` 读取配置及开关状态，用 `wsmotion_api_settings_update` 新增、编辑、删除和测试配置。网页和 MCP 返回 Key 的配置状态，实际 Key 由设置表单录入。

## 本地 CLI

实拍访谈见 [脚本核对、剪辑、调色和剪映交接](knowledge/guides/interview-edit.md)。`python -m motionforge interview <spec>` 检查脚本关键词和时间线。加 `--jianying` 生成本地链接草稿，需安装可选依赖 `jianying`。Studio 支持剪映原片 ZIP 和 Pr XML。时间线开着神经增强时，可勾选「仅本次交接未增强原片」，交接副本附带参数文件，工程设置保持不变。剪映 ZIP 会包含所引用原片的完整内容，分享前请核对范围。

从仓库内的黄金样例规范复建含图片、视频和音频的验收工程。生成与导出前，用 `Get-Command ffmpeg,ffprobe` 确认两个程序都在客户端使用的 `PATH` 上。黄金样例的中文字族为微软雅黑（Microsoft YaHei），回退字族为 Noto Sans SC。

```powershell
$py = './.venv/Scripts/python.exe'
$demo = 'tasks/golden'
& $py scripts/make_golden.py
& $py -m motionforge validate "$demo/project"
& $py -m motionforge spec "$demo/project" --summary
& $py -m motionforge edit "$demo/project" --dry-run --request '[{"op":"setMeta","values":{"title":"预览"}}]'
& $py -m motionforge handoff "golden" --compact
& $py -m motionforge canvas "$demo/project"
& $py -m motionforge contact-sheet "$demo/project" --max-edge 1536
& $py -m motionforge frames "$demo/01-ref/ref.mp4" --count 8 --max-edge 1536
& $py -m motionforge snapshot "$demo/project" -o "$demo/project/.cache/preview.png"
& $py -m motionforge inspire --query '地图 科技' --top 5 --brief
.\start-studio.bat "$demo/project"
```

### 按需导出

点击 Studio Lite 顶部「导出」，搜索项目或版本，核对标题和保存位置。视频可选 MP4、透明 MOV（ProRes 4444）和透明 WebM（VP9）。MP4 低、默认、高三档的目标比特率分别为 10、25、50 Mbps。透明视频可以只在本次导出隐藏底图。分辨率与帧率按格式记忆，原工程保持不变。

工程交接可选全量包、轻量包、AEP、剪映原片 ZIP 和 Pr XML。页面显示进度、取消按钮和历史文件。展开视频详情可查编码、帧率和关键帧间距。移入回收目录后，同一次 Studio 服务期间可在对应版本撤销，刷新页面后仍可恢复。点「返回」回到原播放位置。

「分层 AEP」直接打开可编辑工程设置，确认后才写入。MP4 档位旁的体积按时长和目标码率估算，实际大小随画面和音轨变化。

视频默认导出全片。只交付一个镜头时，在「导出范围」选对应图层或自填首末帧。帧号从 0 起，包含两端。例如在 24 fps 项目中，595 至 906 帧共 312 帧、13 秒。该时段的叠层、调色、转场和音频都会保留。勾选「静音」可另出一版无音轨视频。范围和静音只对当前导出页面有效，不会改动剪辑。

交付无字画面时，展开「隐藏文字或指定图层」，点「隐藏全部文字层」。也可单独勾选要隐藏的字幕、标志或底图。相同子合成的所有引用都会生效，视频素材本身已有的文字保留。提交后图层选择恢复默认，不影响工程或下次导出。

**同画面多版配乐**。可以直接告诉 Agent「导出两版 MP4，A 用当前配乐，B 用第二首，保留对白和音效」。同一批次只制作一次画面，其他版本复制这条视频流，每份成片分别混音和质检。各版按名称保存到同一交付目录，原工程和时间线保持不变。也可以另出仅保留原声和音效的版本。[配乐方案参数](knowledge/guides/interview-edit.md#同画面多版配乐)

同一 Studio 会话内，MP4 切换静音、调整音轨或改名交付时，可以直接复制已通过质检的视频流。系统复核画面设置、选段、素材、字体、调色文件、原成片及报告，重新处理音轨，并对新文件完整质检。原成片移走或不一致时自动重新渲染。启用神经增强的导出不跨批次复用旧画面。

有声版交付后，可从历史记录点开这份成片，选择「另存无声版」。这一步直接复制该文件的视频流，不受后续剪辑影响。仅支持带单条 AAC 音轨、短关键帧间隔的常规 SDR H.264 MP4，原件及原音轨保留。

长片只改局部时，Studio 会检查已通过质检的同版 MP4。若能确认其他画面不受影响，只重绘改动区间覆盖的完整关键帧组。子合成在多处使用时，所有放置位置都会纳入。界面显示实际重绘的帧号。编码参数、图层结构或全局调色发生变化时，系统会整片渲染。每次交付都保留旧版并重新核验成片。

点历史记录中的视频文件名，直接核对磁盘上的成片。MP4 和 WebM 使用浏览器播放，透明 MOV 在棋盘背景上按需读帧。左右方向键逐帧检查，Home 和 End 跳到首尾，Esc 关闭。系统播放器仍可通过右侧的「打开文件」使用。适合优化的旧 MP4 会在预览里提供另存副本的入口，只有明确点击后才写入新文件。

AEP 默认「可编辑分层」，沿用原有合成和层级，保留文字、形状、遮罩、关键帧和独立音轨。循环素材的速度或源时间曲线可在图层效果控件中调整。工程里明确指定 `aeFallback: "bake_png"` 的图层会单独渲染，详见 `export-report.json` 的 `bakedLayers` 和 `notes`。可还原的调色会写入[原生曲线或通道混合器](docs/studio/ANIMATION-SUPPORT.md#默认的可编辑-aep)，对应图层列在 `nativeCurves` 和 `nativeMixers` 中。其他调色和 AI 参数随包交接，AE 不会自动应用。请将 AEP 与同目录的 `assets` 一起移交。需要复杂图层转素材时选「兼容模式」，有本机 AE 时还可选「After Effects 写入并对帧」。

新导出的 MP4 采用 H.264、4:2:0 和前置索引，每约半秒或更短设置一个可独立解码的关键帧。`render` 先校验再交付，遇到同名文件自动编号，含 `-o` 指定的路径。查验时以命令实际返回路径为准。已有影片保持原编码。

**旧片拖动慢**时，打开历史列表里的「视频信息」。系统检查索引和关键帧。符合条件的本地 H.264 SDR 影片可另存副本。只需前置索引时直接复制音视频。关键帧间隔过长时，视频会高质量重编码，画质可能略有变化，音频原样复制。副本会经过全片解码和时间戳检查，原片保持不变。

部分 24 帧素材在 60 Hz 时钟上交替占用 3 和 2 个刻度。系统核对每帧时间戳后，预览、剪辑与渲染按 24 fps 取帧。AEP、剪映与 Pr 交接使用单独的 24 fps 副本，仅调整时间戳，不补帧、不重编码。剪映包附原片和 `aligned-sources.json`，Pr 在配套资源文件夹里保存副本。其他可变帧率素材沿用原时间戳。

```powershell
& $py -m motionforge render "$demo/project" --format mp4
& $py -m motionforge render "$demo/project" --format mov
& $py -m motionforge render "$demo/project" --format webm
& $py -m motionforge render "$demo/project" --format mp4 --frames 0 23 --mute
& $py -m motionforge render "$demo/project" --format mp4 --frames 0 23 --hide-text --mute
& $py -m motionforge verify "$demo/04-deliver/motion.mp4" --project "$demo/project" --json "$demo/04-deliver/motion.verify.json"
& $py -m motionforge export-ae "$demo/project"
& $py -m motionforge export-ae "$demo/project" --verify
```

`export-ae` 默认可编辑分层。CLI 的输出以当前版本交付目录为起点，`-o` 指定工程包目录，重名会另建编号目录。Studio 使用页面选择的目录和标题。

| 模式 | 默认输出 | 用途 |
| --- | --- | --- |
| 默认或 `--direct` | `after-effects/direct/project.aep` | 保留可编辑层与原始合成 |
| `--compat` | `after-effects/direct/project.aep` | 允许复杂图层转为素材 |
| `--legacy` 或 `--verify` | `after-effects/legacy/legacy.aep` | 用本机 AE 脚本写入并审计，`--verify` 另用 aerender 抽帧对比 |
| `--compile-only` | `after-effects/compiled/manifest.json` | 收集脚本引擎的清单与素材 |

仅脚本写入和实机对帧会启动本机 AE，默认优先 AE 2025。可用 `MOTIONFORGE_AE_SUPPORT` 指向安装目录中的 `Support Files`。含调色或 AI 效果的交接使用默认引擎。

用 `python -m motionforge seek-copy "旧片.mp4" --inspect` 检查旧片。返回 `seekCopy` 时，按下表选择另存命令。缺少该字段表示无需处理或格式不支持。可加 `-o "副本.mp4"` 指定副本文件名。另有 `silentCopy: true` 时，可用 `python -m motionforge seek-copy "旧片.mp4" --mute` 无重编码另存无声版。

| `seekCopy` | 命令 | 处理 |
| --- | --- | --- |
| `index` | `python -m motionforge seek-copy "旧片.mp4" --index-only` | 只前置索引 |
| `encode` | `python -m motionforge seek-copy "旧片.mp4"` | 缩短关键帧间隔，音频原样复制 |
| `align` | `python -m motionforge seek-copy "旧片.mp4" --align-24` | 明确选择后校正 24 fps 时间戳并缩短关键帧间隔，尾帧时长可能略变 |

## 资料迁移和片级批导

### 动态参考

文本配方与分镜索引随仓库交付。换机后如需检索本地案例原片和动态示意，从维护者处恢复 OpenMotion 只读素材库，并在启动客户端或 CLI 前把 `OPENMOTION_CATALOG` 设为该素材库的 `library/templates/catalog` 绝对路径。重建索引时，向 `scripts/ingest_openmotion_knowledge.py` 传入 `--source`，指向该素材库的 `library` 目录。OpenMotionWork 是旧资产迁移来源，按需恢复为只读副本。维护工作另需从维护者处取得 [AGENTS.md](AGENTS.md) 所述的架构蓝图。

在 Studio Lite 顶栏打开「动态参考」，用题材、构图和镜头动作搜索。页面优先提供当前版本和主版本 `01-ref/` 内的项目参考视频，标为「参考」或「原片」的视频优先。HEVC 等格式使用含声音的浏览器兼容缓存，「独立打开原片」保留原文件入口。OpenMotion 案例及动作示意从本机只读素材库加载。

```powershell
$task = 'tasks/golden'
& $py -m motionforge inspire --query '建筑 地产 室内 镜头 横移' --dynamic --top 4 --json "$task/02-work/动态参考候选.json"
```

观看后在任务 brief 记下可复查的案例时间段与实际借鉴点。Codex 可通过全局 OAR MCP 委派独立任务给 DSH，安装与验收见 [OAR 部署手册](docs/operations/OAR-DEPLOYMENT.md)。

### 即梦 AI 视频提示词

Motion 的[即梦 Agent 模板入口](knowledge/guides/dreamina-prompts.md)按镜头结构和任务分派[人物戏](knowledge/guides/dreamina-drama.md)、[广告与实景](knowledge/guides/dreamina-ad.md)、[补拍](knowledge/guides/dreamina-pickup.md)。模板由 Agent 读取。只有生成的镜头正文可用于预检与提交。

在开工记录中可用 `"promptFile": "prompts/p01.md"` 代替 `prompt`。文件相对开工记录所在目录。用 `python -m motionforge dreamina-prompt knowledge/guides/examples/dreamina-ad.md --duration 6` 离线预览成稿示例。

按[即梦视频提示词标准](knowledge/guides/dreamina-prompts.md)编写和检查人物戏、一镜到底及商业底图。逐画板 `shots.p01.prompt` 继续接受中文正文，也可以直接放入[结构化镜头对象](knowledge/guides/dreamina-courtyard.json)。以下命令只在本地输出文案，检查节拍、时长和字数。加 `--silent` 可预览静音版。

```powershell
& $py -m motionforge dreamina-prompt knowledge/guides/dreamina-courtyard.json --duration 5
```

### 逐画板底图

`backgrounds` 为即梦视频提示词默认补上「备注：仅生成音效，不生成音乐」。若开工记录中 `audio.generateSoundEffects` 为 `false`，则使用「备注：不生成音效，不生成音乐」。成片配乐单独处理。

确认生成背景音乐后，`python -m motionforge music tasks/<任务名> --prompt "轻柔钢琴与弦乐，90 BPM，渐强后收束"` 校验问答并返回 `agent_required`。Agent 使用 Sound 完成生成、试听和入轨。单独执行命令不会提交音频任务。只有用户明确指定具体 Suno 模型时才使用 `--model` 和已开启的 Atlas Cloud 音频配置。详见[制作流程](knowledge/guides/production-workflow.md)。

本工作区即梦生成任务的免询问额度为每批合计 **100 积分（含）**。用户已授权在此额度内按实际报价执行，服务端要求凭证时按官方流程办理。超过上限或报价不明时整批暂停，列明分项、合计，获用户明确同意后再执行。不得拆单绕过上限。免费补帧仍限定 0 积分。

即梦视频与动态底图默认使用 Seedance 2.6 Flash（`seedance_2.6_flash`），分辨率 `720p`。默认使用原片。慢放、慢推不触发补帧，整片沿用项目帧率。出现明显卡顿时按[制作指南](knowledge/guides/production-workflow.md#即梦生成额度模型与补帧)评估是否需要局部补帧。

新增或修改镜头动作时，先按[逐镜制作决策](knowledge/guides/shot-plan.md)运行 `python -m motionforge shot-plan <任务目录>/02-work/shot-plan.json`，复核素材、制作方式和验收目标。

逐画板底图命令使用包含 `pNN/spec.json` 的工程目录。开工记录的 `shots` 按画板编号设置 `static`、`camera` 或 `generate`，生成镜头还需要 `prompt`。使用即梦时，`--gfx` 指向含 `pNN/bg_pure.png` 和 `pNN/gfx.json` 的分层素材目录。将第二张图放在同一画板目录，填写镜头的 `lastFrame` 文件名即可传入首、尾两帧；需要多模态参考（不锁死起止静帧）时可设为 `"generationMode": "m2v"`。所有即梦底图默认采用 **2.6 Flash**（`seedance_2.6_flash`）与 **720p**，按明确要求可在单个镜头填写 `model` 或 `resolution`。待确认积分会记录在报告中，获批后将该镜的 `creditCeiling` 写入方案并用相同工作目录续跑。成功素材回写工程，未取得生成素材的镜头保持原状，只有明确选择 `camera` 才应用本地运镜。

```powershell
& $py -m motionforge backgrounds "$task/02-work/artboards" --approval "$task/02-work/intake.json" --work "$task/02-work" --gfx "$task/02-work/gfx"
```

### 导入与批导

```powershell
$slides = 'tasks/20261204-1000-slides'
$poster = 'tasks/20261204-1010-poster'
& $py -m motionforge extract ai 'D:/design/slides.ai' --pages-spec 'D:/design/extracted/pages.spec.json' --page 1 --animate -o "$slides/project"
& $py -m motionforge extract pdf 'D:/design/poster.pdf' --page 1 --width 1440 -o "$poster/project"
& $py -m motionforge extract psd 'D:/design/poster.psd' -o "$poster/02-work"
& $py -m motionforge batch "$slides/project" "$poster/project" --workers 3 -o "$poster/04-deliver/batch"
```

示例路径使用各自的任务目录。从任务模板初始化后，逐页提取到对应任务的 `project/`。PDF 兼容的 `.ai` 可直接从内嵌画板提取。有旧 `pages.spec.json` 时可一并迁移实测文字坐标、可用的分层图形与字体。PDF 工程保存矩阵与字形轨迹，复杂绘制保留为底图与原始文字墨迹，改字继续使用原行起点及完整字体回退。旧输入路径按只读使用。

原生制作和独立画板导入默认采用 25 fps。给已有视频加字幕、包装或合成时，先核对主视频帧率，按源帧率设置 `meta.fps`，导入画板时可用 `--fps` 指定。参考片或局部素材不改变工程帧率。视频导出沿用工程的 `meta.renderCanvas` 和 `meta.fps`。

渲染画布默认最长边 1920 像素，两边均为偶数（1125×2000 → 1080×1920）。`meta.designCanvas` 仍记录设计稿原始画板像素，图层坐标不放大。`--long-edge` 可改目标长边，`--width` 是显式覆写。存量工程的奇数画布先只读核对，再加 `--write` 就地修正。

```powershell
& $py -m motionforge canvas "$poster/project"
& $py -m motionforge canvas tasks --write
```

## 工作区验收

- [Phase 0 环境与探针](scripts/probes/phase0/README.md)
- [Phase 1–5 本机验收报告](docs/history/ACCEPTANCE.md)
- [任务台账](TASKS.md) 和 [接力规范](AGENTS.md)
- [分镜索引与配方来源](knowledge/NOTICE.md)
