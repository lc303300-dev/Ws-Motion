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
- 用户明确要求 MJ 出图后才在订阅内提交。默认显式传 version 9，在用户允许时优先 Fast。仅在明确额度耗尽且确认未受理时允许转 Relax 一次。不购买额外时长。保留任务 ID，状态不明先核对，禁止自动重投。遇验证、风控或权限拒绝即停，用户自行登录和验证。
- 通过插件的 call 或批次命令执行。联网时托盘按需启动，后台不得抢焦点、切换账号或绕开专用窗口。参见 [上传](upload/README.md)、[建筑](architecture/README.md) 和 [标准流程](batch/WORKFLOW.md)。核对原图与审阅页后交付，选片洗图另等指令。
- 制片时将选中的原图复制到本次工程的 project/assets/，工程不得引用插件的私有目录。

## 请求间隔与停用

- 只有平台明确允许的接入才可联网。以下限制用于控制本地请求量，不能避免封禁。遇到账号警告、验证或封禁，立即停用并在运行目录保留 `.local/network-paused`。停用时不用联网检查，不按日期自动解除。只有确认平台允许、限制已解除、用户明确要求恢复后，才可清除此标记。
- CLI 与 MCP 在同一安装目录共用本地锁。提交和下载操作互斥，冲突直接停止。新提交仅一组，上次提交调用结束后至少 15 秒才能再次提交。Fast 明确失败后的允许回退也受间隔限制。等待任务使用 15 秒轮询间隔，首查即时。原图单路下载，每张完成后至少等 3 秒，HTTP 拒绝即停。
- 意外退出后如有残留锁，先核对本地记录和相关进程，确认没有在途操作且原单已核实后才可人工清理对应的 `.local/*.lock`。禁止以重启或自动清锁重放操作。

## 速度与回执

设置 → 本机应用 → WsMJ · Fast 模式默认关闭。仅用户手动开启后可用 Fast。Agent 先读 settings/apps 的 wsmj-fast，关闭或未知时只用 Relax，跳过 Fast 额度检查。旧计划和显式速度均受此限制。开启后执行下列策略。

批次上传会自动解除空白输入框中的旧图片关联。独立清理可用 `mj call clear_attachments`，标准输入为 `{"confirm":true}`。保留文字草稿与素材库，详见 [附件处理](upload/README.md)。

1. 仅用户指定速度时才在稿件里写速度参数。默认省略 `--fast`，让计划保留 `explicitSpeed=false`。提交前通过 `mj call whoami` 只取 signed_in 与 fast_quota。页面显示 Fast 剩余为零或明确已耗尽时返回 exhausted，unknown 代表看不到明确提示。用户已确认耗尽时本批直接用 Relax，余额恢复后回到默认策略。
2. 提交时先看成功和失败列表，后提取编号。成功列表为空、单条失败明确为 Fast 用尽且无冲突的任务证据时，失败项内的请求 UUID 不算任务。单次调用由插件自动改用 Relax 一次，批处理由调度器负责一次切换及后续未提交镜头。记录回传 speed、fallback 和 prompt_sent，切勿在外层再次补投。
3. 第一次查不到编号就查 get_job、get_queue、list_jobs 和 Fast 状态，不要先空等整轮。用户确认 Fast 用尽且原任务未创建也可作为依据。仅有 404、超时、空队列、402、429、缺 ID 或看到额度为零，均不能证明之前没有创建任务。状态不明记 needs_review。已创建或部分成功只跟踪原任务。Relax 失败、验证、权限拒绝或风控即停，不买时长，不切 Turbo。

## 维护与回归

只改仓库中的插件源码。更新 WsMotion 后重启 Studio，插件内容变化会提示更新。先退出托盘再更新，安装器在临时目录编译和握手后替换程序文件，依赖缓存位于 `.motionforge/wsmj-downloads/`。移除插件目录或停用插件不影响主程序。不要把登录目录、账号、凭据或回执放进源码。

在启用后的 `.motionforge/wsmj/` 下运行离线测试。

```powershell
.\bun.exe test ./tray/session.test.mjs ./upload/upload.test.mjs ./architecture/architecture.test.mjs ./batch/batch.test.mjs ./.agents/skills/mj-prompt-hylan/scripts/plan.test.mjs
```
