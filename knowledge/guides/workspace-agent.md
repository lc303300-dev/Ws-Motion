# WsMotion 全工作区按需查询

只打开 Studio 仍用一次 `wsmotion_studio_start`。其他查询用 `wsmotion_workspace`，也可以在仓库根目录用 Python 3.11 执行下列命令。已有 MCP 会话需重新连接以加载新工具。修改工程、提交生成、调用服务或应用前，仍须遵守 [专项规范](../../AGENT-WORKFLOWS.md)。

## 选模块

```powershell
python -m motionforge workspace areas
python -m motionforge workspace projects --query 片名 --fields id,title
python -m motionforge workspace overview --project ID
```

项目用任务目录名或完整版本 ID。工作区查询读取磁盘，尚未保存的页面状态请查 Studio 会话。

| 范围 | area | 可查内容 |
| --- | --- | --- |
| 全局 | commands、guides、search | CLI 参数、指南章节、灵感库检索 |
| 全局 | capabilities | 原生能力、应用开关、精修入口、额度与可选的 CLI 分工。无宿主探测 |
| 全局 | projects、settings、neural、report | 项目库、本机应用与 API 池开关、神经增强状态、报告 |
| 工程 | overview、versions、references、review | 工程概要、版本、项目参考、审片记录 |
| 工程 | intake、history | [开工答复与保留项](intake-credits.md)、本版请求回执摘要，最新在前 |
| 工程 | continuity、sequence | 用户决定、分镜与实际入轨位置。前者定位，后者整片选列 |
| 工程 | finishing | [MCP 专业精修](finishing.md)的本机关联、已回传信息与版本变化 |
| 工程 | motion、three、audio、timeline | 合成与图层、三维场景、音轨、时间轴 |
| 工程 | story | [剧情画布](story-canvas.md)的镜头、参考资料、候选、采用结果及时间线关联 |
| 工程 | ad、drama | [广告片](ad.md)和[短剧](drama.md)按作品名分别查看脚本、素材与分组。广告片可按 `片名/ad/rows` 分页读取 |
| 工程 | grade、color | 调色工作台方案、工程调整及主合成图层调色 |
| 工程 | assets、fonts、bin | 工程资源、字体、素材库 |
| 工程 | music、backgrounds、blender | 任务目录下的配乐和背景生成记录、Blender 工作文件。文件清单不代表应用已获授权 |
| 工程 | exports、deliveries | 导出记录、当前版本交付目录中的媒体及 AE 等文件 |
| 在线 | gradeJob、exportJob、sessions | 调色作业、最近导出、当前项目的 Studio 会话 |

在线查询需正在运行的同一工作区 Studio，可传 `--port`。查文件、查命令和读任务记录不启动外部应用，不发起生成。查应用开关用 `settings --path apps`，查 API 池用 `settings --path pool`，按需翻页确认服务已开启且可用。

## 定位到字段

```powershell
python -m motionforge workspace motion --project ID --path main/layers/title/transform/x/k --fields t,v --limit 2
python -m motionforge workspace three --project ID --path product/camera/fov
python -m motionforge workspace audio --project ID --path tracks/0/gainDb
python -m motionforge workspace color --project ID --path layers/shot/grade
python -m motionforge workspace grade --project ID --path shots --limit 3
python -m motionforge workspace deliveries --project ID --query after-effects
python -m motionforge workspace commands --path blender
python -m motionforge workspace guides --path production-workflow
python -m motionforge workspace guides --path production-workflow/1
python -m motionforge workspace search --query 逆光
```

MCP 示例为 `{"area":"motion","project":"ID","path":"main/layers/title/transform/x/k","fields":["t","v"],"limit":2}`。请换成实际项目、图层和场景名。路径中的键若含斜杠或波浪号，分别写成 `~1` 或 `~0`。数组从 0 开始，motion 的 layers 用图层 ID。指南先查标题再按从 0 开始的序号读，子目录用冒号分隔，例如 `blender:agent-workflow`。

- 普通查询每页默认 8 项，最多 50 项，按返回的 `nextOffset` 传 `--offset` 继续。字符串按字符翻页。复杂对象只展示大小或部分字段，继续追加路径可读原值。
- 同一查询复查时带上 `--since CURSOR` 或 MCP 的 `since`。查询内容不变只回 `{"unchanged":true}`。不同项目、字段或分页参数需重新获取游标。
- 影像索引 `scripts/video_index.py next` 和 `find` 可传 `--fields`、`--offset`、`--limit`，保留定位和核实状态。三维素材索引 `scripts/index_local_assets.py search` 可配合 `--json` 使用这些参数。选镜前仍需先做 intake。

## 换窗口接着改

续作先用 `python -m motionforge handoff "项目名"`。同一原片重复使用时，项目、版本、素材和实际使用位置分别核对。取完整版本 ID，查看 `versionFocus` 中有明确依据的位置。多个版本或目标仍有歧义时只问能区分它们的那一点。示例均为虚构项目。

```powershell
python -m motionforge workspace continuity --project coast --fields key,shotIds,neighbors,sourceIn,sourceOut,handles
python -m motionforge workspace continuity --project coast --query asset:wave --fields key,transform,decisions,keep
python -m motionforge workspace sequence --project coast --fields key,track,startFrame,endFrame,assetId,shotIds,selectedMatch,issues
python -m motionforge workspace history --project coast --limit 5
python -m motionforge workspace settings --path credits
```

- `continuity` 默认按用户明确指向的 `focus` 查。可改查 `layer:ID`、`audio:ID`、`fx:ID`、`shot:ID` 或 `asset:ID`。看 `resolution`、`matches`、`facts[].differences` 和 `pending`。目标被删除、换源、同一素材出现多次时，不能凭片名、序号或最近修改时间猜。无决定时可以直接按稳定 ID 查。
- `sequence` 返回主合成时间线的 `columns` 和逐行 `data`。这两种查询均一次返回全部匹配项，不用 path 或 offset。读 `total`、`complete`、`issues` 和未入轨的 `unplaced`。要查整片意见、外部关联、叠加层、调色可分别加 `review`、`external`、`overlaps`、`grade`。分镜选片与实际使用不符时核对 `selectedMatch`。嵌套合成细节另查 motion。
- 时间线从第 0 帧起，区间含入点不含出点。帧率用分子和分母表示。线性播放的源入出点以秒计，`handles` 是换算后的首尾整帧余量。未知用 null，循环和重映射查 `mapping` 与 `timeRemap`，不推算未知片尾。结果来自已保存工程，查未保存选区用 sessions。
- 带 `since` 复查同一查询。字段、工程、关联等变化后重新返回当前结果。没有游标也能直接读取。写入、恢复和核实依据见[剪辑接手与恢复](agent-cut-workspace.md#决定与断线恢复)。

## 可选的 CLI 文字核对

由主 Agent 判断直接完成、程序计算、并行核查或合并请求。授权范围内的独立文字核对可以使用 `python -m motionforge delegate check` 查看登录、可用模型及推理档。普通读工程、切页和查能力不调用模型。无可用 CLI 时直接完成，不转付费 API。

`python -m motionforge delegate run check-01` 从标准输入读取一个 UTF-8 JSON 对象。由调用方用 Python 的 subprocess 输入 JSON，避免经 PowerShell 管道处理中文。只交给它已获准的最少事实，勿传聊天、路径、客户素材、密钥或链接。例如

```json
{"objective":"核对移动切点后的帧数与总长","base":"sample-v1","facts":[{"id":"R1","left":144,"right":144,"delta":8}]}
```

以 `delegate status check-01` 查原号，以 `delegate cancel check-01` 请求停止本机等待并丢弃晚到结果。中断后先查原回执，`started` 或 `unconfirmed` 不能证明未受理。重复同号同内容只读旧结果。取消不保证远端停止或退回用量。

本地 `.motionforge/agent-runs` 保存输入指纹、用量、耗时与核对结果。`reviewRequired` 时主 Agent 对照原版、证据和最新指示验收 observations、evidence 与 unknowns，再由唯一执行方写入。当前入口以目录描述选择经济模型和最低可用档位。用量和墙钟时间分别比较，不能直接推算账单。

## 清理旧预览

需要节省磁盘时，在仓库根目录执行 `python -m scripts.clean_preview_cache`，默认只统计当前任务里超过 7 天的本地视频代理。先结束相关预览和转码，核对 count、bytes，确认要清理后传 `--clear 本次返回的token`。清单有变化时不会沿用旧确认。可用 `--days` 指定保留天数，两次使用相同参数。

只处理 `project/.cache/proxy` 下能与本项目可读视频源匹配的自动预览，跳过链接和共享硬链接。需要 FFmpeg，下一次预览可能重新转码。不要整删任务缓存、工作文件、项目回收站或 Agent 接手记录。统计共享文件时，多个文件名的标称字节数不等于清理后磁盘增加的空间。

## 大报告与兼容性

通过通用报告器返回的渲染、检查、批处理等 JSON 超过 2400 字符时，默认输出摘要。优先检查状态、异常数量、审批或额度提示。摘要只列部分问题，需核对整批报价和每条异常时用报告 ID 继续读。禁止为恢复报告而再次执行收费或写入操作。

```powershell
python -m motionforge workspace report --result-id RESULT_ID
python -m motionforge workspace report --result-id RESULT_ID --path shots/98
```

MCP 用 `{"area":"report","resultId":"RESULT_ID","path":"shots/98"}`。报告存放在本地 `tasks/_cache/agent-results`，按内容去重，通常保留最近 32 份。常见凭据字段和内嵌二进制会被过滤，报告仍可能含本机路径、提示词和项目资料，请勿公开。缓存过期后查原始交付文件。

依赖完整通用报告的脚本用 `python -m motionforge --raw <命令>` 或环境变量 `MOTIONFORGE_RAW=1`。支持 `--json 文件` 的报告命令仍写入完整文件。专用分页、指令文本、交互协议保留各自约定，`--raw` 不取消它们自己的分页和字段选择。

同一会话首次阅读即梦指南可用 `python -m motionforge dreamina-guides ad --receipt`。完整读过后复查用 `python -m motionforge dreamina-guides ad --if-read GUIDE_ID`，内容变化时重新返回全文。新会话不可复用未阅读的 ID。
