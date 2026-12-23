# WsMJ 可选插件

Studio 仅按需调用 controller.py。插件源码、Windows 托盘、提示词技能和依赖清单都在本目录维护。无需独立仓库或用户级 MCP 配置。Windows x64 需要 Chrome、系统 curl.exe、Windows PowerShell 和 .NET Framework 4。第一次启用联网下载私有 Bun 运行时和锁定依赖，按 SHA-512 校验，不运行软件包安装脚本。

## 使用

在 WsMotion 根目录运行 `python -m motionforge mj <操作>`。插件运行目录为 `.motionforge/wsmj/`，传入的相对文件路径以该目录为准。此处的 references、briefs、prompts、logs、outputs 和 .local 仅存本机。旧版独立 WsMJ 的资料不会自动迁入。使用前先退出旧版托盘，避免占用 9222。

| 操作 | 用途 |
| --- | --- |
| status / enable / disable | 只读查询、安装或更新、停用。停用不强退托盘或中断已开始的操作 |
| doctor | 离线验证 MCP 初始化、工具列表和上传确认字段 |
| ensure | 启动或复用专用 Chrome，双击托盘登录，右键退出 |
| plan briefs/项目-v01.json | 离线预检，追加 --archive 另存计划 |
| mcp | 提供插件专用 stdio MCP 服务 |
| call 工具名 | 从标准输入读取 UTF-8 JSON 参数，调用 [允许的工具](upload/config.mjs) |
| prepare / run / review / offline / picks / timing | 参数见 [批次说明](batch/README.md)，例如 `python -m motionforge mj prepare briefs/项目-v01.json` |

## Agent 工作约定

- MJ 提示词、参考图、提交与选片使用 [mj-prompt-hylan](.agents/skills/mj-prompt-hylan/SKILL.md)。撰稿与讨论不触发上传或生成。按本次授权准备参考图，不上传未授权的客户素材。
- 用户明确要求 MJ 出图后才在订阅内提交。默认显式传 version 9，优先 Fast。仅在明确额度耗尽且确认未受理时允许转 Relax 一次。不购买额外时长。保留任务 ID，状态不明先核对，禁止自动重投。遇验证、风控或权限拒绝即停，用户自行登录和验证。
- 通过插件的 call 或批次命令执行。联网时托盘按需启动，后台不得抢焦点、切换账号或绕开专用窗口。参见 [上传](upload/README.md)、[建筑](architecture/README.md) 和 [标准流程](batch/WORKFLOW.md)。核对原图与审阅页后交付，选片洗图另等指令。
- 制片时将选中的原图复制到本次工程的 project/assets/，工程不得引用插件的私有目录。

## 维护与回归

只改仓库中的插件源码。更新 WsMotion 后重启 Studio，插件内容变化会提示更新。先退出托盘再更新，安装器在临时目录编译和握手后替换程序文件，依赖缓存位于 `.motionforge/wsmj-downloads/`。移除插件目录或停用插件不影响主程序。不要把登录目录、账号、凭据或回执放进源码。

在启用后的 `.motionforge/wsmj/` 下运行离线测试。

```powershell
.\bun.exe test ./tray/session.test.mjs ./upload/upload.test.mjs ./architecture/architecture.test.mjs ./batch/batch.test.mjs ./.agents/skills/mj-prompt-hylan/scripts/plan.test.mjs
```
