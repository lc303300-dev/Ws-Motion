# WsMotion 插件新机部署问题汇总

记录日期为 2026-12-04。环境为 Windows、PowerShell、Python 3.11 和 Codex 中的 `wsmotion` MCP 插件。仓库位于 `D:/AI/CK/WsMotion`。

## 当前恢复状态

Studio Lite 已通过备用端口 [18765](http://127.0.0.1:18765/) 启动。`/api/health` 返回 `motionforge-studio`，`/api/project` 返回 HTTP 200，空白模板通过 schema 校验。本轮验证覆盖插件调用、后台服务和空白工程加载。接力工程预览、动态参考、MP4 与 AE 导出仍待在新机验收。

## 实际启动故障

| 问题 | 现象与证据 | 本次处理 |
| --- | --- | --- |
| 默认工程缺少素材 | 无参调用 `wsmotion_studio_start` 选中 `20261204-0745-handoff`，随后报 `assets.plate.src: [WinError 3]`。工程引用的 `project/assets/map-plate.mp4` 在本机缺失，且该文件被 Git 忽略。 | 显式传入 `tasks/_template/project` 验证服务。接力工程仍需从原机恢复完整任务目录并重新校验。 |
| 默认端口被 Windows 排除 | 传入空白模板后，MCP 与 CLI 后台启动在 `8765` 超时。前台等效启动日志显示绑定 `127.0.0.1:8765` 时报 `[Errno 13]`。`netsh` 列出的 TCP 排除范围 `8607–8706` 覆盖该端口。 | MCP 显式传入 `port: 18765` 后后台启动成功，健康与工程接口均可访问。 |
| 后台启动错误缺少诊断信息 | 调用端只收到“Studio Lite 启动超时（端口 8765）”。本次需要单独收集子进程日志才能看到绑定错误。 | 排障时可前台运行相同目标，或采集子进程标准错误，再检查 Windows 排除端口。 |

## 换机时核实的配置与资料缺口

| 检查项 | 本机证据 | 部署处理 |
| --- | --- | --- |
| Python 3.11 安装路径 | README 的 Windows 命令指向旧账号 `C:/Users/A/.../Python311/python.exe`，本机该路径不存在。`py -0p` 能发现当前账号安装的 3.11，裸 `python` 由 WindowsApps 提供。 | 用 `py -3.11` 创建本机虚拟环境，后续显式调用 `.venv/Scripts/python.exe`。 |
| 三份 MCP 配置包含旧机绝对路径 | Git 基线的 `.mcp.json`、`.codex/config.toml`、`.agents/plugins/wsmotion/mcp_config.json` 指向旧机 `F:/LiuCan/AI/CK/Ws-Motion`。当前工作区这三份配置已指向 `D:/AI/CK/WsMotion`，且 MCP 已能调用。 | 在本机虚拟环境就绪后运行 `scripts/configure_mcp.py`。此脚本会整体重写三份文件，先检查是否有独立配置需要保留。 |
| Windows 快捷启动脚本固定使用默认端口 | `start-studio.bat` 固定传入 `--port 8765`，缺少虚拟环境时回退到裸 `python`。 | 本机使用可显式指定 Python 和端口的 CLI 或 MCP 调用。 |
| README 的黄金样例输入缺失 | Windows 快速开始依赖 `tasks/golden/project/spec.json`。本机没有 `tasks/golden`，当前 Git 索引也没有该目录。 | 先用受版本跟踪的空白模板验收启动。有素材的端到端验收需恢复黄金样例或完整任务。 |
| FFmpeg 与 FFprobe 在当前 PATH 中不可见 | PowerShell 的 `Get-Command ffmpeg,ffprobe` 无结果。 | 按 README 将两者加入运行客户端时使用的 PATH，再验证媒体生成与导出。 |
| 维护蓝图与旧动态参考库缺失 | `AGENTS.md` 引用的旧用户目录架构蓝图，以及 `F:/LiuCan/AI/DSH/openmotion-suite/` 下的 `OpenMotion`、`OpenMotionWork` 均不存在于本机。 | 单独恢复可访问的蓝图副本与只读参考库，并按新机路径核对相关配置。 |

## Windows 快速复验

从仓库根目录执行。已有可用的 `.venv` 时可跳过创建与安装。MCP 配置已经指向当前仓库时可跳过生成步骤。

```powershell
$env:PYTHONUTF8 = '1'
py -3.11 -m venv .venv
$wsPython = './.venv/Scripts/python.exe'
& $wsPython -m pip install -e .
& $wsPython scripts/configure_mcp.py

& $wsPython -m motionforge validate tasks/_template/project
netsh interface ipv4 show excludedportrange protocol=tcp
& $wsPython -m motionforge studio tasks/_template/project --port 18765 --detach

Invoke-RestMethod 'http://127.0.0.1:18765/api/health'
(Invoke-WebRequest 'http://127.0.0.1:18765/api/project').StatusCode
```

`18765` 是本次实测可用端口，其他机器使用前需检查监听与排除范围。通过 MCP 启动时，向 `wsmotion_studio_start` 传入空白工程的本机绝对路径及所选端口。若后台启动仍超时，在确认没有运行实例后去掉 `--detach` 复跑以查看绑定错误。恢复旧工程后，先对该工程运行 `validate`，再使用其任务 ID 检查 `/api/project?project=<任务目录名>`。

## 建议的维护优先级

1. **启动诊断与备用端口。** 后台启动失败时返回子进程错误和日志路径。让 Windows 快捷脚本接受端口，并确保返回的 Studio URL 使用实际端口。
2. **稳定的安装验收入口。** 提供空白模板的启动命令，以及一份可随仓库获取或复建的含素材样例。默认项目校验失败时，返回项目与缺失素材路径，并给出可显式启动的模板入口。
3. **移除安装文档和发布配置中的旧机依赖。** Windows 快速开始使用 Python Launcher，统一说明 MCP 配置生成和客户端重载步骤，将维护蓝图与参考库的来源、路径配置方式及依赖功能写清楚。
4. **补齐新机端到端验收。** 从干净检出验证插件注册、空白工程、有素材工程、动态参考与 MP4 导出。有 After Effects 的 Windows 环境再单独验收原生 AEP 导出。

## 插件更新后复验

- 当前会话可调用 `wsmotion_studio_start`。显式指定空白模板和端口 `18765` 后，MCP 返回 `action: reused`、`apiReady: true` 和 `validation.valid: true`。`/api/project` 再次返回 HTTP 200。本次验证使用现有服务实例。
- 无参启动仍选中接力工程并返回 `assets.plate.src: [WinError 3]`。Windows 当前的 TCP 排除范围仍覆盖 `8765`，继续使用 `18765`。
- 仓库提交 `1008538` 已删除黄金样例的 `spec.json`，README 的 Windows 启动示例仍引用该路径。部署文档需改用现行样例。

## 同步修复提交后的复验

远端 `0e7c187` 已快进至本机，原本机配置有 Git stash 备份，并按当前路径重新生成。本节更新前文的旧版诊断和样例状态。

- 初次复验时本机仍是 `44ba879`。同步后，新启动的 MCP 进程无参调用会给出失败的工程路径、缺失素材和空白模板启动命令。已运行的聊天 MCP 仍使用旧启动处理逻辑，完整诊断已在新进程验证。重新加载插件或重启客户端可让聊天使用新进程。
- 使用新 MCP 进程显式指定空白模板和 `18765`，返回 `action: started` 与 `apiReady: true`，工程接口返回 HTTP 200。
- 显式使用 `8765` 会立即报告子进程退出、绑定错误、日志位置和备用端口提示。Windows 的 TCP 排除范围仍覆盖该端口。
- 黄金样例规范已恢复，Windows README 已改用 Python Launcher、空白模板和备用端口说明。接力工程素材仍需从原机恢复，黄金样例媒体生成与导出本轮未验收。
