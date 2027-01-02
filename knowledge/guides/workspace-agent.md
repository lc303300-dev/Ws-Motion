# WsMotion 全工作区按需查询

只打开 Studio 仍用一次 `wsmotion_studio_start`。其他查询用 `wsmotion_workspace`，也可以在仓库根目录用 Python 3.11 执行下列命令。已有 MCP 会话需重新连接以加载新工具。修改工程、提交生成、调用服务或应用前，仍须遵守 [专项规范](../../AGENT-WORKFLOWS.md)。

## 选模块

制片先读核心硬约束。创作时用 `wsmotion_workspace(area="guides",path="core",query="当前要解决的问题")`，一次带回规则和一条[经验](#创作经验)。已收到相应经验或只执行明确指令时省略 query。专项用 `文档名/标题`，例如 `agent-cut-workspace/小改`。重名时用序号。同一查询完整读过后传 since，新增内容按 nextOffset 续读。

需同时查应用开关与 API 池时用 `settings --path access`，一次返回与 settings/apps 相同的 apps 和精简服务列表 pool。可用 `--query dreamina-cli` 按 ID 精确筛选。缺项不能推断有权限。按返回的 nextOffset 续页，核对 enabled 和 available 后再查所需模型与报价。

```powershell
python -m motionforge workspace areas
python -m motionforge workspace projects --query 片名 --fields id,title
python -m motionforge workspace overview --project ID
```

项目用任务目录名或完整版本 ID。工作区查询读取磁盘，尚未保存的页面状态请查 Studio 会话。

| 范围 | area | 可查内容 |
| --- | --- | --- |
| 全局 | commands、guides、search、experience | CLI 参数、指南章节、灵感库检索、创作经验与工具入口 |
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

剪辑已知完整版本 ID 时优先用 `wsmotion_cut begin`，复用返回的 handoff、决定、大纲和目标。需要定位项目时先用 `python -m motionforge handoff "项目名"`。同一原片重复使用时，项目、版本、素材和实际使用位置分别核对。取完整版本 ID，查看 `versionFocus` 中有明确依据的位置。多个版本或目标仍有歧义时只问能区分它们的那一点。示例均为虚构项目。

同一窗口仍有上次结果时，begin 的同一查询可带 `mode=delta`、`since=上次 begin 的 cursor`。新窗口先取完整摘要。按目标查 `facts`，确认改法后用 `revise` 合并试算、提交、回读、校验和验帧。操作与续页见[连续修改](agent-cut-workspace.md#连续修改)和[批量修改](agent-cut-workspace.md#批量修改)。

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

## 查看磁盘占用与清理旧预览

执行 `python -m motionforge workspace storage` 或调用 `wsmotion_workspace(area="storage")`。只在请求时扫描 `tasks/` 与 `.motionforge/` 的文件元数据。用 `--path groups --limit 50` 展开分类。容量以字节计，freeBytes 是当前盘剩余空间，uniqueBytes 将硬链接去重后计算文件长度，不能直接当作可释放空间。多链接文件单计在 sharedFiles，最大目录和其他分类不再重复计算。skipped 表示跳过的链接或无法访问的条目。interruptedDeletion 是旧版删除中断、仍可恢复的工程。_cache 可能含模型、资源库和工具。

Studio 自动预览直接使用长边不超过 960 像素的兼容 H.264 或 VP8/VP9 WebM 原片。后台转码按项目共用 1 GiB 的代理预算，达到预算时保留已有文件，停止为该素材生成后台副本。播放必须转码的素材时可以按需超出项目预算。两种转码都按剩余空间预留 2 GiB，空间不足时回退到原片，浏览器可能无法直接播放部分编码。原片与导出画质不变。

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
## 创作经验

策划、分镜、生图与视频提示词、动效、三维、运镜、剪辑、调色、声音或创作复核出现新取舍时，主动取一条。用短问题、已知 ID 或中英文线索，不传私有路径、整篇简报或素材。明确改字、固定数值、纯导出、启动和用户拒绝参考时跳过。不要按题材给整条片归类。

| 已有上下文 | Agent 的下一步 |
| --- | --- |
| Studio 创作消息 | 读本轮回执，已有合用的 `experience` 就复用。仍须遵守核心规则。 |
| 首次开工 | `area=guides path=core query=跟拍`，首屏 `experience` 附一条建议和可选工具。 |
| 已读 core，有新取舍 | `area=experience path=auto query=跟拍`。同一问题不按镜头、素材或尝试次数重复查。 |
| 误匹配或无命中 | 从 `other` 或 `paths` 按语义选 ID，例如 `av-camera/follow`。需要释义时查 `experience path=map`，可用 `fields=av-sound` 缩小目录。 |

结合素材、任务和已确认的决定，采用、调整或拒绝建议。选一项有意义的检查验证结果。工具名供发现，是否测镜头、试排或试混由 Agent 决定。建议不写入用户决定，不改变只读、确认、授权或费用边界。仅在确有必要时测相关片段。不要自动整批扫描。

`auto` 每次只给一个结果。例行操作可返回 `skipped`。过长的分册条目按 `fallback` 直达。若返回 `unavailable`，按已有规则和用户要求继续，安装排障时再用 `verify`。工具失效不能代替原有的授权和核价检查。按需从 `packs` 的分册查 `guides 分册名/index`。

```powershell
python -m motionforge workspace guides --path core --query "相机跟拍"
python -m motionforge workspace experience --path auto --query "声音先入"
python -m motionforge workspace experience --path map
python -m motionforge workspace experience --query "先听见脚步，再看见人"
python -m motionforge workspace experience --path av-visual/crop --fields when,try,check
python -m motionforge workspace experience --path map --fields av-camera
python -m motionforge workspace experience --path av-camera/R003 --fields moves
python -m motionforge workspace experience --path av-camera/R003/1 --fields axes,phase,curve
python -m motionforge workspace experience --path verify
```

中英文问题按本地线索检索，默认只返回一条完整选择和少量其他 ID。`data=null` 表示没有足够线索。明确的 `path` 可直接读，分册路径可配 `query` 限定范围。按 `nextOffset` 换一条，同条件复查用 `since`。`fields=obs,check` 可取案例依据和复核方法。`guides av/quick` 或 `guides av/index` 适合先看可用范围。单条经验不改变创作要求，不自动给工程分类或触发制作。实际工具按 [工作台按需检查](workbench-quality.md) 查询。

`fields=try,check,tools` 可以一起取可选工具名。`tools.workspace` 为本机可查的 area，`tools.cut` 为查询或试算入口，用 `describe` 查用法。`tools.guide` 指向完整工作台中的按需指南。独立经验包只提供检索，不启动这些工具。缺少专用入口可返回 `tools=null`。

`av-camera/R003` 按同一公开号读取运镜片段。`/1` 是动作序号，`/flow/1` 是按原镜头序号起算的第一页观察，每页 40 镜。单位和证据边界见 `guides av-camera/units` 与 `av-camera/coverage`。按需在本机用 [cameraMotion](camera-motion.md) 核对素材、主合成或已收录轨迹。画面运动不直接指认拍摄设备或机位。

`verify` 用于发布和迁移验收，正常制作跳过。返回逻辑版本、记录数、决策数、独立案例数、运镜覆盖、可选图和扩展分册数量。批次流程见 [视频参考研究](../../docs/engineering/reference-study.md)。
