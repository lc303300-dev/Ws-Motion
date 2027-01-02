# Ws-Motion Windows 新机部署与 GPU 验收

适用范围为 Windows x64、Studio Lite、Codex 与 DSH 接入、Three.js、Cinema、Style 0 和手动视频图层增强。AE、外部生成服务、素材库和生产任务另行配置。每条命令成功后再往下执行。升级已有工作区时先保存编辑、停止渲染，备份任务和本机配置，检查 `git status -sb`。有分叉时保留本地提交，先审阅再合并。

## 已部署电脑更新

在 main 分支运行根目录的 `update.cmd`。脚本快进拉取 origin/main，检查神经增强环境，并为已安装且已开启即梦的电脑自动更新项目 CLI。首次收到该脚本时，先正常拉取一次。

已按本指南部署的工作区无需另装经验包。更新结束时会在本地校验经验库、开工检索和运镜入口，成功显示「创作经验就绪」及版本。此检查不扫描工程、不启动 Studio。神经增强的状态单独显示，不影响普通检索。若经验检查失败，先在仓库根目录运行 `.venv\Scripts\python.exe -X utf8 -m motionforge workspace experience --path verify` 核对分册，依赖错误按第 2 节修复原环境。老对话如仍只看到旧说明，按第 4 节重载工作区或插件。

手动拉取后运行 `.venv\Scripts\python.exe -X utf8 -m motionforge.studio.dreamina_update`，检查神经增强并自动升级已开启的即梦 CLI。

**项目默认使用即梦国内公开版最新 CLI**。直接用 Git 拉取后，首次运行 `.venv\Scripts\python.exe -X utf8 -m motionforge dreamina version` 或其他即梦业务命令时自动检查。相同提交下每天检查一次。普通生成和超清共用同一版本。下载后验证 Windows 数字签名、发布者及版本，保存在 `.motionforge/tools/dreamina/`。更新失败时提示并沿用可用版本，下次调用重试。系统 PATH、其他项目和登录凭据保持不变。

## 1. 准备系统

- 安装 Git、Python 3.11 x64、FFmpeg 与 FFprobe、Chrome 或 Edge，使用带 curl.exe 的 PowerShell。Three.js 离线渲染会使用本机 Chromium。无需 npm。
- 安装 NVIDIA 驱动，确认 `nvidia-smi` 能列出显卡与驱动。Style 0 需要 Windows D3D12 和驱动提供的 NGX。最终以实际推理为准。
- 使用 Visual Studio 2022 Build Tools 的 C++ 桌面开发工作负载，包含 MSVC v143 x64 和 Windows SDK。打开 **Developer PowerShell for VS 2022** 并选择 x64 主机及目标架构。也可从 x64 Native Tools Command Prompt 启动 PowerShell。只装 Python 和运行时无法编译工作进程。
- 将仓库放在可写的本地目录，后续命令均从仓库根目录执行。新机重新创建虚拟环境与配置。不要复制旧机的绝对路径、凭证和虚拟环境。

## 2. 安装 Python 环境并检查基础功能

```powershell
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
Get-Command py,git,ffmpeg,ffprobe,curl.exe,cl.exe,link.exe
nvidia-smi --query-gpu=name,driver_version --format=csv
$env:TEMP = $env:TMP = (New-Item -Force -ItemType Directory tasks/_cache/setup).FullName
py -3.11 -m venv .venv
$py = './.venv/Scripts/python.exe'
& $py -m pip install --cache-dir tasks/_cache/pip -e '.[cinema]'
& $py -m pip check
& $py -m venv WsMusic/.venv
$musicPy = './WsMusic/.venv/Scripts/python.exe'
& $musicPy -m pip install --cache-dir tasks/_cache/pip -e './WsMusic[live]'
& $musicPy -m pip check
& $musicPy -m unittest discover -s WsMusic/tests
& $py scripts/configure_mcp.py
& $py -m motionforge validate tasks/_template/project
& $py -m unittest discover -s tests
```

升级时复用健康的 3.11 虚拟环境，跳过创建命令。配置脚本遇到自定义 Codex 配置时按提示只合并 wsmotion 表。若旧客户端提示 `cannot import name 'is_golden_fixture'`，先退出旧 MCP 会话，重载插件或重启客户端。仅重启 Studio 不会清除客户端 Python 进程缓存。

WsMusic 单独锁定 NumPy 和 SciPy 版本，升级时保留健康的独立环境并重跑安装和测试。上述步骤只安装配乐工具和 OSC 客户端。离线示例见 [WsMusic](WsMusic/README.md)。如需连接 Live 12，请先在 Studio 设置中开启 Ableton Live，再按[桥接说明](WsMusic/live/README.md)配置 WsMusicOSC。

## 3. 安装并验证社区增强组件

**只更新工作区**时，无需启动或重启 Studio。在仓库根目录检查本机 AI 环境，安装或复测后也用同一命令复查。

```powershell
.venv/Scripts/python.exe -X utf8 -c "from motionforge.studio.neural_setup import status; print(status())"
```

**更新与启动分开处理。** 只要求更新时，完成更新和本机检查即可。若还需启动且尚未确认归档，问题只用下面这一句，选项为「开启」「暂不开启」。

> 是否开启 WsData 归档服务？

归档范围单独说明，常规提示不列域名、接口或本机路径。每次启动 Studio 服务时，系统会自动向 WsData 上传各项目最新版本（含草稿）和待传归档，可能包括提示词和审阅意见原文、原片采样及无声预览。具体去向见 [WsData 归档说明](docs/engineering/wsdata/local.md)。

当前版本启动即归档。选择「暂不开启」或未答复时，仅完成更新，不代为启动或重启 Studio。说明下次启动仍会触发归档，不能将此次选择表述为已永久关闭服务。

新版 Studio 已运行时，也可在项目库或编辑器顶部检查 AI 环境，或访问 `/api/neural/setup`。缺少 `preview.exe` 时先保存工作、退出 Studio，按本节完整安装。组件齐全但没有匹配的验收记录时直接运行下方复测命令。安装和复测都在仓库根目录执行。

复测会调用剪辑面板使用的共享内存预览进程，连续检查两帧 RGB 确有变化。全部通过后在 `.motionforge/dlss5/verified.json` 记录结果。状态查询只检查环境和记录，不启动推理或下载。更换 Style 0、预览进程、NGX 驱动核心或 VE 可执行文件后记录会失配。仅更换显卡或 VE 其他依赖时请手动复测。

若要处理现有 Cycles 深度和运动向量，见 [Blender 离线数据工具](knowledge/guides/blender/offline-tools.md)。完整构建同时安装 `style0.exe` 和 `style0-passes.exe`。已有运行库时可单独构建多通道组件，用数值测试验证。

三维增强采用 [Magpie 实验版 v0.6.14](https://github.com/SAOG0721/Magpie/releases/tag/v0.6.14-experimental) 的社区修改版 310.9.16 DLL。视频图层使用 [Visual Enhancer v28.0](https://github.com/Merserk/dlss5-visual-enhancer/releases/tag/v28.0)。这是第三方兼容方案，测试结果仅适用于实际验收的软硬件组合。确认接受两者来源和许可后再执行。仓库只保存代码、下载地址与摘要。

```powershell
& $py scripts/dlss5/install.py --community
```

安装器核对 [14 份头文件](scripts/dlss5/headers.json) 与两个 ZIP 的 SHA-256，按需下载约 1.17 GB。构建脚本另校验 DLL。它会更新工作区 `.motionforge/dlss5/` 下的工作进程和 DLL，首次解压 VE 到 `tasks/_cache/visual-enhancer/v28/`。已安装的 VE 按 CLI 摘要检查。不要提交这些文件。清理整个共享缓存也会移除 VE。

安装后自动执行以下验收。更换驱动、显卡或运行库后可单独复测。

```powershell
& $py scripts/dlss5/verify.py
```

- 严格 GPU 探针必须成功，连续三帧要有颜色变化，Alpha 与全透明像素原值必须完全一致。
- Cinema 和 Three.js 强制 `--dlss5`，分别解码 512×288、12 fps、6 帧的 MP4 和透明 MOV。VE 使用单遍、无超分和补帧的处理计划，实际生成 6 帧和同步对比。测试在共享缓存临时目录执行，退出后清理，不修改任务。
- 最终输出应出现 `alpha: true`，`cinemaFrames`、`threeFrames`、`veFrames` 均为 6。未强制开启时，缺少依赖可能回退到原画面，普通导出成功不能证明 GPU 增强生效。

## 4. 客户端和 Studio Lite

在工作区根目录更新后，重载客户端的工作区或插件使其读取新技能和 MCP 说明。检查创作入口可运行 `.venv\Scripts\python.exe -X utf8 -m motionforge workspace guides --path core --query "跟拍"`，或在 MCP 调用 `wsmotion_workspace(area="guides",path="core",query="跟拍")`。两端应同时返回核心规则、`experience.id=av-camera/follow` 和 `experience.data.tools.cut` 中的 `cameraMotion`。这一步无需启动 Studio、研究样片或额外模型。若返回 `unavailable`，用 `workspace experience --path verify` 核查经验文件。若只有客户端缺项，检查 MCP 指向的仓库和解释器，重连客户端。详见[创作经验](knowledge/guides/workspace-agent.md#创作经验)。

从当前目录重新加载 Codex 工作区。DSH 在 Plugins 中添加本仓库的 `dsh/`，已有链接时检查其目标目录并重载。两端应能列出 [README 的九个 MCP 工具](README.md#deepseek-harness-插件)。在客户端调用 `wsmotion_studio_start`，新机可显式选择 `tasks/_template/project`。也可在前台执行以下命令。

```powershell
& $py -m motionforge studio tasks/_template/project --port 8765
```

在第二个 PowerShell 窗口检查实际端口。若端口被占用，选择空闲端口并同步替换地址。

```powershell
$base = 'http://127.0.0.1:8765'
Invoke-RestMethod "$base/api/health"
(Invoke-RestMethod "$base/api/project").spec.meta
Invoke-RestMethod "$base/api/three/dlss5"
```

确认服务名为 `motionforge-studio`，能读取工程元数据，增强接口返回 `available=true`。对已恢复素材的工程执行 `validate` 与 `contact-sheet` 并打开拼图检查文字、素材、首尾帧。Git 中的黄金样例不含完整素材，不能代替任务备份。黄金样例仅供回归，不作为 Studio 启动工程。

## 故障处理与回退

| 现象 | 操作 |
| --- | --- |
| 找不到 cl.exe、OLDNAMES.lib 或 d3d12.lib | 核对 x64 编译环境、MSVC CRT 库和 SDK 的 INCLUDE、LIB。不要从 DLL 下载站补文件。 |
| 网络中断或摘要不匹配 | 中断后重跑可续传。若摘要不符，隔离错误文件后重取。也可按安装脚本来源将原包预置为 `tasks/_cache/setup/mag.zip` 与 `ve.zip`。保留哈希校验。 |
| VE 路径冲突或文件损坏 | 核对 `MOTIONFORGE_VE_CLI`，它优先于缓存。需要恢复固定版本时关闭相关进程，移走旧 v28 目录并重跑安装。 |
| GPU 检测失败 | 检查驱动和 NGX，重启 Studio，再跑独立验收。仍失败时关闭三维增强或传 `--no-dlss5`，视频图层保留原片。 |
| 需撤回本次部署 | 停止渲染和 Studio，移走新运行组件，恢复此前备份的组件和配置，重载客户端。保留任务、台账和 API 配置。 |

## 2026-12-14 实测记录

Windows x64，Python 3.11，RTX 4060 Ti，驱动 610.88。此次以工作区缓存内的 MSVC 14.44.35207 与 Windows SDK 10.0.22621.0 编译。70 项单元测试通过，三种渲染路径和透明度检查通过。新机标准路线使用已安装的 x64 开发环境。此次复测复用了下载包与现有 Python 环境，未执行全新 Windows 系统安装。

另以 2560×1440 RGBA 测试帧运行单帧推理，颜色有变化，Alpha 完全一致。Studio 前台服务与工程接口通过，三维增强状态为可用。验证使用新启动的 MCP 进程。DSH 已核对目录链接及插件版本，未在 DSH 客户端发起渲染。

本机若需要重新编译且仍保留此次缓存，可在仓库根目录的独立 PowerShell 会话临时加载以下路径，再执行第 3 节。日常渲染及独立验收均不需要编译器。

```powershell
$vc = (Get-Item 'tasks/_cache/setup/vs/VC/Tools/MSVC/14.44.35207' -ErrorAction Stop).FullName
$sdk = (Get-Item 'tasks/_cache/setup/sdk/Windows Kits/10' -ErrorAction Stop).FullName
$env:INCLUDE = "$vc/include;$sdk/Include/10.0.22621.0/um;$sdk/Include/10.0.22621.0/shared;$sdk/Include/10.0.22621.0/ucrt;$sdk/Include/10.0.22621.0/winrt"
$env:LIB = "$vc/lib/x64;$sdk/Lib/10.0.22621.0/um/x64;$sdk/Lib/10.0.22621.0/ucrt/x64"
$env:Path = "$vc/bin/Hostx64/x64;$env:Path"
$py = './.venv/Scripts/python.exe'
```
