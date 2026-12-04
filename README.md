# MotionForge

MotionForge 在 Windows 上用 `spec.json` 驱动 Skia 渲染、Studio Lite 和原生 After Effects 工程。项目使用 Python 3.11、FFmpeg 和浏览器原生模块，画布渲染、编码和验帧均在本地运行。

## 制作任务与版本管理

将 `Ws-Motion` 选为 Agent 工作区。Agent 按 [落盘规范](AGENTS.md#制作文件落盘) 在 `tasks/<YYYYMMDD-HHMM-slug>/` 为每项制作建目录，将需求、工程、素材和交付收在同一个任务下，并更新本机台账 `tasks/TASKS.local.md`。

新片先核对资料，再在当前聊天调起一轮 [制作前选择题](AGENTS.md#制作前问答)，确认底图处理、时长、画幅、配乐和音效。用户提交选择后开始制作。

制作任务默认交付可直接预览和编辑的 Studio Lite 项目链接。用户明确要求 MP4 或 AE 时，才从该项目导出对应文件。

Git 默认忽略制作任务、本机台账和归档。仓库跟踪引擎源码、维护文档、空白模板和两个验收样例的基线文件。项目推送用于同步这些版本文件。任务换机或备份时复制整个任务目录与本机台账，需要保留任务时避开会删除忽略文件的 `git clean -x` 和 `git clean -X`。

## 启动

在仓库根目录运行 PowerShell。先用 Python Launcher 创建 Python 3.11 虚拟环境，再用版本库中的空白模板验收安装。

```powershell
$env:PYTHONUTF8 = '1'
py -3.11 -m venv .venv
$py = './.venv/Scripts/python.exe'
& $py -m pip install -e .
& $py scripts/configure_mcp.py
& $py -m motionforge validate tasks/_template/project
& $py -m motionforge studio tasks/_template/project --detach
Invoke-RestMethod 'http://127.0.0.1:8765/api/health'
(Invoke-WebRequest 'http://127.0.0.1:8765/api/project').StatusCode
```

MCP 配置按本机路径生成到 `.mcp.json`、`.codex/config.toml` 和 `.agents/plugins/wsmotion/mcp_config.json`。生成后重载已安装的本地插件或重启客户端，让客户端重新读取它实际使用的配置。换机时重新生成这三份文件。若配置脚本提示已有自定义 Codex 配置，按提示更新其中的 `wsmotion` 表后再运行脚本。

## DeepSeek Harness 插件

本仓库同时是一个 DSH bundle（[`dsh/`](dsh/package.json)），与 ws-media 同构：把 `motionforge.studio.mcp_server` 以 stdio MCP 服务器注册到 DSH，并随包分发 `wsmotion-studio` 技能。安装后 Agent 直接拿到六个 `mcp__wsmotion__*` 工具，不必依赖客户端各自的 MCP 配置文件。

装进 DSH profile（Desktop 或 Web 的 Plugins 面板「Add plugin」选目录亦可）：

```text
plugin_manager install_bundle  target: <仓库绝对路径>/dsh
```

**包内不含任何绝对路径。** 仓库根目录与 Python 解释器由 [`dsh/index.js`](dsh/index.js) 在运行时推导：

1. 环境变量 `WSMOTION_ROOT`（显式覆盖时使用）
2. 本包目录及其各级父目录中第一个含 `motionforge/studio/mcp_server.py` 的目录

因为本包以 link 方式安装在 `<仓库>/dsh`，父目录就是仓库根，**默认无需任何配置**。把仓库整体挪走或改用非 link 安装时，设置 `WSMOTION_ROOT` 指向新位置即可。解释器优先取 `<仓库>/.venv` 下的 python，缺失时回退到 `PATH` 上的 `python` 并记一条警告。

找不到仓库根时只记一条可执行的诊断并跳过注册，不抛异常：DSH 照常启动，只是不出现那六个工具。

DSH、Codex 和 Claude Code 三套入口可以并存：`.mcp.json`、`.codex/config.toml` 供各客户端直连，`dsh/` 供 DSH 走 bundle 安装。

默认端口是 `8765`。如果 Windows 排除了该端口或端口已被占用，先用 `netsh interface ipv4 show excludedportrange protocol=tcp` 和 `Get-NetTCPConnection -State Listen` 检查端口，再显式指定一个可用端口。例如 `./start-studio.bat tasks/_template/project --port 18765`，或向 MCP 启动工具传入 `port: 18765`。使用命令返回的实际 URL 访问 Studio 和两个验收接口。后台失败时检查错误中列出的子进程输出和 `tasks/_cache/studio-<端口>-*.log`。

无参启动优先选最近的任务。换机时若选中缺素材的接力工程，启动错误会列出项目与素材路径，并给出显式启动空白模板的命令。接力验收须从原机复制完整任务目录，再对恢复后的工程运行 `validate`。

macOS（需 Python 3.11 与 `brew install ffmpeg`；Mac 端暂禁用 After Effects 原生导出，其余预览、编辑、图片/视频导出功能均可用）：

```bash
python3.11 -m venv .venv
.venv/bin/pip install -e .
.venv/bin/python scripts/configure_mcp.py
./start-studio.sh
```

Studio 地址为 `http://127.0.0.1:8765`。左侧可折叠列表显示 `tasks/` 中的项目及归档，点击即可切换。可用 `http://127.0.0.1:8765/?project=<任务目录名>` 直接打开对应制作任务。在画布点选图层后可拖移、缩放和旋转，按 Shift 等比缩放。双击文字原地编辑，Ctrl+Enter 保存。时间轴支持拖动播放头、入出点和关键帧。空格启动或暂停带分轨音频的 RAM 预览。

合成预览右上角可选 1/4、1/2 或清晰画质，长边上限分别为 480、960 和 1440 像素，默认使用 1/4。时间标尺的绿条标出当前画质已缓存的区段。首批画面缓冲后即可播放，后续帧随播放补充。暂停或拖动播放头停手后恢复全分辨率画面。

## 本地 CLI

从仓库内的黄金样例规范复建含图片、视频和音频的验收工程。生成与导出前，用 `Get-Command ffmpeg,ffprobe` 确认两个程序都在客户端使用的 `PATH` 上。黄金样例的中文字族为微软雅黑（Microsoft YaHei），回退字族为 Noto Sans SC。

```powershell
$py = './.venv/Scripts/python.exe'
$demo = 'tasks/golden'
& $py scripts/make_golden.py
& $py -m motionforge validate "$demo/project"
& $py -m motionforge contact-sheet "$demo/project"
& $py -m motionforge snapshot "$demo/project" -o "$demo/project/.cache/preview.png"
& $py -m motionforge studio "$demo/project" --detach
& $py -m motionforge inspire --query '地图 科技' --top 5
```

### 按需导出

在 Studio Lite 选定格式并点击「导出」，或按需要运行相应命令。

```powershell
& $py -m motionforge render "$demo/project" --format mp4
& $py -m motionforge render "$demo/project" --format mov
& $py -m motionforge render "$demo/project" --format webm
& $py -m motionforge verify "$demo/04-deliver/motion.mp4" --project "$demo/project" --json "$demo/04-deliver/motion.verify.json"
& $py -m motionforge export-ae "$demo/project" --verify
```

AE 脚本模式在空闲的独立本机 After Effects 进程中启动。默认优先 AE 2025，可用 `MOTIONFORGE_AE_SUPPORT` 指向该安装的 `Support Files`。导出保留源工程的原生预合成，并按图层的 `group` 分层路径（或扁平多幕工程的命名与 Z-order 连续区间）自动拆分为局部时间轴的分镜与组件预合成，同步整理 Project 文件夹、`Shy` 隐藏辅助控制层与语义色标（极简扁平工程仍兜底放入「主画面」预合成）。导出包在任务的 `04-deliver/after-effects/`，内含 AEP、同目录素材、原生图层审计及可选八点实拍报告。

## 资料迁移和片级批导

### 动态参考

文本配方与分镜索引随仓库交付。换机后如需检索本地案例原片和动态示意，从维护者处恢复 OpenMotion 只读素材库，并在启动客户端或 CLI 前把 `OPENMOTION_CATALOG` 设为该素材库的 `library/templates/catalog` 绝对路径。重建索引时，向 `scripts/ingest_openmotion_knowledge.py` 传入 `--source`，指向该素材库的 `library` 目录。OpenMotionWork 是旧资产迁移来源，按需恢复为只读副本。维护工作另需从维护者处取得 [AGENTS.md](AGENTS.md) 所述的架构蓝图。

在 Studio Lite 顶栏打开「动态参考」，用题材、构图和镜头动作搜索。页面优先提供任务 `01-ref/` 内的视频和 OpenMotion 案例原片，动作示意另有独立播放和时间滑杆。原片以来源媒体流播放，动作示意从本机 OpenMotion 只读素材库加载。

```powershell
$task = 'tasks/golden'
& $py -m motionforge inspire --query '建筑 地产 室内 镜头 横移' --dynamic --top 4 --json "$task/02-work/动态参考候选.json"
& $py -m motionforge dsh-check
```

观看后在任务 brief 记下可复查的案例时间段与实际借鉴点。DSH 检查用于确认外部工作进程能运行 headless profile；默认探测 `headless`，Desktop 的 `desktop` profile 由 Electron 独占、不能从 CLI 进程探测（脚本会返回对应提示）。`dsh-check --smoke` 可另行验证已配置模型的实际应答，制作时记录实际分工。

### 逐画板底图

逐画板底图命令使用包含 `pNN/spec.json` 的工程目录。开工记录的 `shots` 按画板编号设置 `static`、`camera` 或 `generate`，生成镜头还需要 `prompt`。使用即梦时，`--gfx` 指向含 `pNN/bg_pure.png` 和 `pNN/gfx.json` 的分层素材目录，默认采用 **2.0 Fast**（`seedance_2.0_fast_vip`）与 **720p** 分辨率。待确认积分会记录在报告中，获批后将该镜的 `creditCeiling` 写入方案并用相同工作目录续跑。成功素材回写工程，未取得生成素材的镜头可用本地运镜预览。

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

## 工作区验收

- [Phase 0 环境与探针](probes/phase0/README.md)
- [Phase 1–5 本机验收报告](ACCEPTANCE.md)
- [任务台账](TASKS.md) 和 [接力规范](AGENTS.md)
- [分镜索引与配方来源](knowledge/NOTICE.md)
