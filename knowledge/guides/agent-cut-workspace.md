# Agent 剪辑工作区

操作已打开的页面或处理用户当前选区时，先查[实时会话、定向控制与版本诊断](studio-agent-control.md)。

只读改稿、风险帧、剪点联动、同帧对照及交付路线见 [工作台按需检查](workbench-quality.md)。按问题查 `describe topic=impact|riskFrames|cutPlan|referenceMotion|cues|mixTrial|preflight|reuse` 中的一项。多个模块共用同一完整版本 ID。

## 精简输出

- 小改可直接按下节做。普通 Motion 和剪辑消息若已带 `begin`，复用其中的接力和选区。`closed:true` 仅供查阅，不重复执行。其余 `beginError` 先核对版本和稳定 ID。微信改稿、试验和只读意见照常遵守各自的确认要求。
- 同一对话还保留上次选区信息时，Studio 消息的读取命令可在 `read` 前加 `--since <上次 begin 的 cursor>`。只缩短工程上下文，每轮消息和选区仍完整读取，照常回写。首次、换选区或缺少前文用完整 begin。
- `wsmotion_cut` 的 `request` 与 CLI cut 的 JSON 相同。仅生成直达链接用 view。平时不附 URL、样例 key 或画质列表，`details:true` 恢复元数据。完整读工程仍须遵守大型工程限制。
- summary 按分组分页。bin、sources、evidence、versions、review、exports 和 luts 的列表默认各取 12 项，`page.totals` 提示截断的集合及总数，用 `limit/offset` 续读，evidence 的 page 在 evidence 内。警告完整保留。列表传 `details:true` 可取全量。reviewChange 默认只回本次意见和新版本信息。
- edit 试算保留 changed、deleted 和改动路径。仅 set 时预览所改字段，超过 12 项时标记 omittedProposed。需要检查省略内容时在提交前用 `full:true` 重新试算。离线 edit 用 `--full`。
- 续作先用 handoff 看当前状态。若 briefTruncated、needsReview 或上下文不足，按缺项查 `handoff --compact`、`--full` 或 workspace continuity。离线 spec 过滤结果默认 12 行，按 `--limit/--offset` 续读。
- `review` 返回当前意见和历史轮次摘要，摘要从新到旧。`uncertainDeliveries` 统计所有轮次中投递结果不明的数量，先核对原轮次，避免重投。传 `key` 取指定轮次和对应意见，`details:true` 保留完整记录。相同查询用 `since` 传上次 cursor。原始聊天不能代用户授权。
- 已在运行的导出用 `{"action":"exportStatus","job":"原任务号","waitSeconds":30}`。资料卡用 `{"action":"storyDraw","key":"原回执","mode":"status","waitSeconds":30}`，只跟进 Studio 正在执行的批次。可等 0–30 秒，默认立即返回。超时看当前状态，保留原号，勿重新提交。

## 小改

同一完整版本 ID 调用 `wsmotion_cut` 或 `python -m motionforge cut "<ID>" --request '<JSON>'`。以下示例关闭已确认的音乐轨。

1. `{"action":"begin","target":"audio:bg","fields":["enabled","gainDb"]}` 先 handoff，再读同一工程快照的大纲和目标。也可用 `target:{"track":"music"}` 找稳定 ID。缺省最多 6 行，最多 12 行，`nextOffset` 续页。出现 omittedFields 用 inspect 查相关字段，needsReview 先查未展开记录。重复相同查询时用上次 begin 的 cursor 作 since，仅复用已读结果。媒体文件和审阅状态另查。
2. 用户明确授权且改法确定时，替换下例的游标、稳定 ID 和唯一请求号。同一轮多条字幕、音量调整可合在一个 sets 中。微信与混合审阅仍需先确认，消息或快照本身不授权。

```json
{"action":"revise","since":"本次 begin 的 cursor","requestId":"music-off-04","dryRun":false,"sets":{"audio:bg":{"enabled":false}}}
```

3. revise 默认只试算。`dryRun:false` 在明确的小改中先试算后一次提交。若返回 `dryRun:true`，本次未写入。先审 reasons、试算行、告警和保留项。核实后给原请求加返回的 previewId，保持 `dryRun:false`，不可用旧凭据提交新方案。
4. 核对 verified、saved 或 rows 和 check。verified 只表示回执与磁盘一致。检查 check.valid、字体、图和声音，listen 为真时按需试听。coverage 还有后续窗口时见「只看改动的画面」。验收失败只补验，断线先查原号 receipt，勿重复投递。

## 批量修改

每个版本一次提交，一次撤销。以下示例假定已有明确的用户决定、稳定 ID 和本版 begin 游标。第一种写法按 ID 为不同对象设置不同值。第二种写法按顺序执行多个操作。二者只选其一。

```json
{"action":"revise","since":"本版游标","requestId":"mix-09","dryRun":false,"sets":{"layer:caption1":{"text":"潮声渐近"},"audio:fx":{"gainDb":-3}}}
```

```json
{"action":"revise","since":"本版游标","requestId":"trim-09","edits":[{"op":"trim","target":"layer:b","end":11.5},{"op":"set","target":"audio:fx","values":{"enabled":false}}]}
```

- 最多 128 项。简单路径仅限本页可见的稳定 ID 和已查询字段，包含单行短文字、音轨启用、音量和淡入淡出。涉及原稿逐字定位、换行、决定对应的对象已有变化、未展开信息、样式、范围、剪点、重复目标、字体告警时先审试算。额外保护对象传 protect。有效用户决定的 keep 在提交时自动检查，建议不产生授权。决定或依赖变化、未核实回执、版本过期时先核对，勿绕过。
- edits 支持 set、trim、move、shift、roll、speed、delete、left、right、copyGrade、clone、split。创作支持 addLayer、addAudio、setMeta 以及本版已入库素材的 append、insert。新增和拆分要给新对象明确 ID。新增、删除、切换时段或工程参数一律先试算。制作问答、动作选型、服务、费用和导出授权独立核对。
- 试算只列前几项，`details:true` 展开。sets 的 saved 逐字段来自落盘文件，过长时返回 omittedSets、matchedSets。edits 的 omittedRows 表示未展开的行数。看完整变动用 receipt 和指定 ID 的 inspect。
- 告警过多时 diagnosticCounts 给出分类总数，列表展示样例，按该层的 resultId 用 `wsmotion_workspace` 的 `area=report` 和 `path=fontWarnings` 等字段续查。试算可用 `details:true` 取全。拿到回执后不要为了展开报告重复写入。
- 旧版 Studio 或其他操作沿用 edit 单独试算或 apply 内置试算，显式传 revision、fingerprint、唯一 requestId、verify:true，按需加 check:true。revise 默认合并校验与验帧，需分开验收时传 check:false。没有活动 begin 游标就重新读，不要借用其他版本。

## 连续修改

仅在能看到上一份同查询结果时用 `{"action":"begin","target":"audio:bg","mode":"delta","since":"上次 begin 的 cursor"}`。首次读取、换对话或上下文已压缩且缺少上一页时直接 begin。收到 reset:true 用本次完整结果替换。unchanged 时沿用上次结果和游标。

- delta 为真时，只更新返回的 summary、handoff 字段和 rows 中同 key 的行，删除 clearedHandoff 中的字段。若有 pageKeys，按它重建本页顺序和成员。离开筛选结果不等于被删除。page 替换分页状态。otherChanges 表示还有可见行以外的工程变化。sourceChanges、historyChanged 需按涉及的素材、审阅或记录复核。
- 长项目优先展示本次目标、全局和冲突记录。otherFacts 标明其他范围的记录数。同一版本、同一目标反复确认时，versionFocus 列出次数与最近依据。用 `{"action":"facts","target":"audio:bg"}` 查相关决定、观察和建议，按 nextOffset 续读。key 传 requestId 取有效原文和具体字段。已知要通读审阅历史时直接 review details:true。
- begin 的 cursor 绑定当前版本、选区和资料状态，不能拿 context 或提交结果的 cursor 替代。这里只减少 Motion 回传的重复内容，原对话和用户选择的绑定均保留。

## 增量接力和一步剪辑

所有示例都是 `wsmotion_cut` 的 request，外层 project 用完整版本 ID。CLI `python -m motionforge cut "<ID>" --request '<JSON>'` 复用相同参数。读取接口可单独使用，无需依次执行以下全部操作。

| 目的 | 请求 |
| --- | --- |
| 离线接力，记录当前版本快照 | `{"action":"context"}` |
| 只读上次快照以来的变动 | `{"action":"context","since":"上次 cursor","offset":0,"limit":12}` |
| 确认文档是否变化 | `{"action":"inspect","summary":true,"ifFingerprint":"上次 fingerprint"}` |
| 直接延长已选片段 12 帧并核对刷新 | `{"action":"extend","frames":12}` |
| 对确定的目标试算并提交一次 | `{"action":"apply","revision":0,"fingerprint":"当前 fingerprint","edits":[{"op":"trim","target":"layer:one","end":2.48}]}` |

- `ifFingerprint` 仅比较当前工程文档。相同时返回 unchanged 和最新 revision。只在同版本、同查询已掌握结果时用，修改前不得复用旧 revision。Studio 更新后还会在服务端跳过重复的工程序列化。
- `handoff "<ID>" --checkpoint` 与 `--since <cursor>` 对应 context。首次返回接力摘要，之后返回变化的稳定 key、全局章节、资料文件或 unchanged。简报、任务记录、问答、审阅变化时重给摘要。媒体、字体和 LUT 使用项目内路径、文件大小、修改时间和文件标识检测，无法保证识别保留全部属性的替换。没有缓存或版本不符时重新获取 context，不猜测。
- 版本快照存在 `project/.cache/agent-context/`，每个版本最多保留 24 份，仅存摘要和指纹。成功的 Agent 剪辑及撤销重做会更新 last-edit.json，handoff 在文档指纹匹配时显示最近一次操作及变化 key。它不读取聊天记录、不替换人工 brief。清除缓存不影响工程。
- extend 和 apply 均直接写入。仅用户要求执行修改时调用。单纯试算仍用 extendSelected 或 edit 加 dryRun。extend 只接受唯一暂停且无冲突的剪辑台选区，多页指定 sessionId。工具内部先试算，页面再次确认后写一次，检查工程指纹与刷新回执。ok 为真但 refreshed 为假表示已经提交，勿重复写入。apply 在内存核对补丁、源片和模型，锁内复核 revision 与 fingerprint，提交一次，返回变更、before 和 cursor。apply 不需要页面，页面回执仅适用于 extend。
- 直接使用本机命令 `python -m motionforge quick <操作> "<ID>"` 无需模型。快捷操作见仓库 README。

## 决定与断线恢复

续作先查 [handoff 与工作区](workspace-agent.md#换窗口接着改)。下面都用虚构的版本 `coast`，外层 project 换成实际完整版本 ID。请求也可存为 UTF-8 文件，运行 `python -m motionforge cut "coast" --file "请求.json"`。原生接力副本在任务的 `02-work/workbench/<spec 文件名>/`，与可丢弃的增量缓存分开。备份时随工程一起保留。另存版本记录来源，先前决定和授权不能自动移用。

有明确的用户决定时，使用 `inspect summary:true` 或同版本已保存视图返回的 fingerprint 绑定决定当时的状态。建议用 suggestion，观察用 observation，用户决定用 decision。可指定 shot，只有决定可设 focus，须为 targets 中的一项。keep 列出需保护的对象，可含 duration。替换同类旧记录或以 withdraw 撤回时传 supersedes 指向原请求号，用新号记录理由。记事实不产生付款、生成或导出权限。

```json
{"action":"remember","requestId":"coast-D1","fingerprint":"当前文档指纹","options":{"kind":"decision","targets":["layer:b","layer:title"],"focus":"layer:b","keep":["audio:voice","duration"],"text":"改第二处标题，保留对白和总长","evidence":"brief-01"}}
```

真正改动前先 `inspect` 加 `summary:true`，核对稳定 ID、用户手调及保护范围。下面只改文字，保留位置、动画等其他字段。

```json
{"action":"edit","dryRun":true,"revision":3,"fingerprint":"当前文档指纹","requestId":"coast-edit-02","protect":["audio:voice","duration"],"edits":[{"op":"set","target":"layer:title","values":{"text":"潮起"}}]}
```

- 核对试算后用相同内容和原 revision、fingerprint 提交，改为 `dryRun:false`。如果返回 guard，可原样带上它。工具会重新检查相关对象、素材与决定，允许无关变化。没有 guard 时，版本变化要重新检查。protect 在本次请求内生效，按实际决定明确传入。
- edit、apply、undo、redo、extend、extendSelected 支持传入 requestId。除内部取得当前选区与指纹的 extend 外，带号提交都传 revision 和 fingerprint。编号用 1–96 个英文字母、数字、点、短横线或下划线，首字符为字母或数字。使用独立编号，勿跨版本复用。试算不会预占原生编号。
- 失联时可离线查 `{"action":"receipt","requestId":"coast-edit-02"}`。verified 只证明曾经核对成功，`matchesCurrent` 表示当前文档是否还与那次写入一致。pending 用 `{"action":"recover","requestId":"coast-edit-02"}` 核实，只有读数吻合才补回执。未知或仍待核对时不要重复写。notApplied 表示当时已确认没有写入，核对最新版本和授权后才可按原内容重试。
- 用户要求单独恢复时，先以 `{"action":"restoreEdit","key":"coast-edit-02","revision":4,"fingerprint":"最新文档指纹","dryRun":true}` 试算。原回执必须 verified 且 reversible，目标仍在、来源相同、同一属性没有被继续修改。提交用新的 requestId 和 `dryRun:false`。复杂结构改动请核对保留的版本或当前 Studio 撤销历史。原生恢复不改变外部软件。
- [MCP 精修](finishing.md)用独立的 `finishing` 操作查询、核对或恢复。切换工作区不会启动外部软件。原生与外部使用位置分别复核。

离线 `python -m motionforge edit "工程路径" --file "请求.json" --dry-run` 接受 edits 数组或含 edits、protect、requestId 的对象。试算后把 fingerprint 和可选 guard 写回同一对象，去掉命令行的 `--dry-run`，若文件中写了 dryRun 也需改为 false。离线 guard 仅对原文件和原编辑生效，不能拿到 Studio 或其他副本使用。回执可从同版本的 history 和 receipt 续查。

## 只看改动的画面

- `wsmotion_project_contact_sheet` 可传 `since`（修改前 cursor 或 apply 结果的 before），从新旧片段范围选代表帧。等效 CLI 为 `contact-sheet <工程路径> --since <cursor>`。不可与 times、start、end 混用。全局改动采样全片，混合改动兼顾短片段，纯音频片段改动或画面文档未变返回 output=null。抽样不能证明片段内每一帧都一致。
- 合并校验和验帧可传 `validate:true` 或 `--validate`。用提交后的 fingerprint 指定期望版本。check.valid 仅表示工程校验结果。听音、检查断点和核对文字布局需结合需求。
- `coverage.nextOffset` 表示还有采样帧。续页传原提交的 `before` 作 since，原 `fingerprint`、`coverage.count`、`coverage.columns` 和 `offset=coverage.nextOffset`，或用 `contact-sheet <工程路径> --since <before> --fingerprint <fingerprint> --offset <nextOffset> --count <count> --columns <columns>`。保持参数与工程、素材不变。后续页另存，逐页检查。remainingWindows 表示前面各页至今尚未命中的时段数，降到 0 后还可能有剪点和边缘帧。
- 插入或删除对象后，context 的 reindexed 仅统计随之平移序号的对象。它们内容、时间和相对顺序没变，不会重复列为改动或增加采样帧。实际换序仍按稳定 ID 核对。
- `region:[0,0.7,1,1]` 或 `--region 0 0.7 1 1` 只输出底部 30%，四项是归一化左、上、右、下坐标。渲染仍按原构图进行。
- 修改前后用相同时间、尺寸和区域传 `autoCrop:true` 或 `--auto-crop`。首次写入本版本的本地无损样本，返回 baseline。下一次仅返回出现像素差异的采样帧并裁到变化范围，完全相同返回 identicalSamples 和 output=null。样本布局改变会建立新基线，每版保留一张参考拼图。对素材或渲染器有疑问时直接指定 times 复查，不能把已跳过的帧算作已验收。

## 剪辑开工

按本次成片对原声的依赖选择 `intake --mode`，用户明确要求优先。建筑展示、航拍、配乐混剪默认 `visual`，只验画面。访谈、口播或对白主导用 `dialogue`，核实有声原片，准备新段加 `--audio`。混合片用 `mixed`，选镜后用可重复的 `--sound-key` 指定保留同期声的段。模式写在任务 brief，不修改共享素材库的事实记录。

索引执行窗口只走[现成批处理](../../docs/studio/VIDEO-INDEX.md#索引执行规范)。主剪窗口直接运行 `python scripts/video_index.py find "<库名>" "关键词" --limit 8`。先核对结果中的 `segment.start/end`、`picture`、`sound` 和 `evidence`，再回看片段。返回 `review` 时已有画面可以使用，声音待办可用 `next "<库名>" --need sound` 单独查询。

需要从素材目录挑选镜头时，先按[素材索引开工流程](../../docs/studio/VIDEO-INDEX.md#剪辑开工)只读检查索引。缺失或未完成且逐项预读耗时时，主剪窗口可通过 CLI 自动分派 `handoff`，收回回执后重跑 `intake`。复查完成度后用 `find` 定位原片时间，回看候选，再进入工程操作。单纯调整已知片段可直接进入原生剪辑。

## 工作区入口

Studio Lite 在工程工具栏切换「Agent 剪辑」与「返回 Motion」。直达链接在工程 URL 后加 `&mode=cut&t=243.84`。版本切换沿用播放头、剪辑模式和时间轴缩放。

AI 增强只在剪辑面板调整与预览。返回 Motion 后不加载剪辑增强模块，不发起增强请求。已保存的效果条与旧版本引用的派生素材继续保留。

时间轴拖动时每个屏幕刷新周期只处理最后一个位置，优先复用当前版本和画质的 RAM 帧，松手按指针落点精确定位。暂停时，Motion 内不超过 20 秒且不超过 600 帧的短片会先从播放头缓存到片尾，再补前段，受缓存容量限制。长片及剪辑台仍向后预缓存最多 4 秒、上限 128 帧。后台标签页不再追加预缓存，播放时持续按需读取。

## Agent 原生入口

项目操作由 Agent 直接执行。网页用于用户预览、定位和手调。MCP 的 `wsmotion_cut(project, request, port=8765)` 和 `python -m motionforge cut` 共用 `motionforge/studio/cut_agent.py`。本地 Studio 已启动时直接复用，未启动时按版本启动。新工具尚未出现在已连接的 MCP 客户端时，可立即走 CLI。所有时间参数单位为秒，剪点按工程帧率就近取整，区间含入点、不含出点。

```powershell
$id = '20261220-2211-zhonghuan-talk/versions/原片剪辑台'
& .venv/Scripts/python.exe -m motionforge cut $id --at 80.44
& .venv/Scripts/python.exe -m motionforge cut $id --file "tasks/20261220-2211-zhonghuan-talk/02-work/cut-request.json"
```

第二条读取 Agent 准备的 UTF-8 请求，内容与 MCP 的 request 相同。也可用 `--file -` 从标准输入读取。以下示例只试算，revision 换成当前 inspect 返回值。正式提交将 dryRun 设为 false。一次 edit 中的指令按顺序执行，整体校验后一次写入，一次撤销。提交时可同时传 fingerprint，避免服务重启后修订号复用。冲突应重新读取目标和剪点，不能盲重试。

```json
{
  "action": "edit",
  "revision": 16,
  "dryRun": true,
  "edits": [
    {"op": "speed", "target": "layer:story17", "rate": 2},
    {"op": "set", "target": "layer:story17", "values": {"grade": {"exposure": 0.1}}},
    {"op": "set", "target": "fx:details", "values": {"amount": 0.6}},
    {"op": "set", "target": {"track": "music"}, "values": {"gainDb": -3}}
  ]
}
```

| 用途 | 原生调用 |
| --- | --- |
| 发现与回读 | `{"action":"describe"}` 列出动作和命令，`topic:"trim"` 等查单项，`details:true` 返回完整说明。无条件 `inspect` 只返回版本、帧率、时长和各轨计数。剪辑前用 `summary:true` 取分组、轨道、revision 和指纹，再用 target、fields 和 limit/offset 定位。默认每页 12 项，`full:true` 才展开完整片段。离线查询（无需启动 Studio）可用 `python -m motionforge spec <工程> --summary/--group/--track/--type/--range/--fields/--assets`；离线校验写入可用 `python -m motionforge edit <工程> --dry-run --request/--file`；接力摘要可用 `python -m motionforge handoff <项目> --compact`。`document` 返回工程原文与路径，`evidence` 读取脚本、对白、原片与核对警告。 |
| 选择 | target 支持 `"layer:story17"`、`"audio:voice1"`、`"fx:details"`、键数组，或 `{"track":"video","at":80.44}`。选择器支持 `before`、`after`、`search`、`group`（空串匹配未分组）、`type`（图层类型、`audio` 或 `fx` kind）和 `range:[start,end]`（半开区间重叠）。轨道为 video、caption、graphic、music、sound、lut、neural。 |
| 素材与替换 | sources 列出原片和可用 asset ID。source 指定 source 和 at 抽原片帧。import 指定 file 和 revision 登记本机媒体，可加 start。replace 使用 target、asset、sourceIn，默认继承，inherit=false 重置。insert、append 使用 asset、sourceIn、sourceOut，前者另传 start。 |
| 时间轴 | split、left、right 使用 target 和 at，对应分割、删左、删右。delete 删除。trim 用 start/end，move 用 start，shift 用 target 和 delta 批量相对平移（含内部关键帧），clone 用 target 复制图层/音轨/效果（支持 id/delta/values/index），addLayer/addAudio 直接新增图层或音轨，setMeta 合并 meta（含同步 main.duration），roll 给前镜头和新剪点 at，reorder 给 target 和 to。pack 明确收拢主画面空隙。可为新片段传 id，方便同批后续命令引用。 |
| 速度 | speed 传 rate、duration、preset、points 其一。points 为一组 [归一化时间, 倍率]，横坐标从 0 到 1，纵坐标 0.1–10。lock 决定是否固定片长。前端和原生调用共用 cut-presets.json。 |
| [动效设计与验收](motion-authoring.md) | `keyframe` 局部增删改，`retimeKeys` 调整曲线时间与错峰，`animate` 保存公式、引用其他轨道并调参。`motion` 查曲线，`rhythm` 读音轨节奏，`motionCheck` 在提交前试渲染并定位越界、遮挡和音画偏移。普通 set 写 k 会替换整个数组。 |
| 属性与效果 | set 递归合并 values，可写 text、transform、grade、finishMix、gainDb、enabled、amount、settings 等。copyGrade 用 from 和 target。effect 指定 kind、start，按需传 end、amount、settings 或 lut。luts 枚举 LUT，传 file 导入。patch 的 operations 使用与 Studio 相同的 JSON Patch。 |
| 预览与试听 | preview 传 at、quality、mode。main 读主合成，grade、auto、exact 返回对比帧及示波器，live、render 按 count 取得最多 120 帧自动或精校缓存。工程局部验帧用 `contact-sheet --start/--end --max-edge 1536`（MCP 同名 `start`/`end`/`maxEdge`）；任意参考片抽帧拼图用 `python -m motionforge frames <视频> --start/--end --count 8 --max-edge 1536`。listen 传 at、seconds、solo，solo 用音轨键数组或轨道选择器，返回 WAV。媒体文件写入当前工程 .cache/agent-cut。 |
| 视图 | `{"action":"view","view":{"at":80.44,"zoom":4,"grade":true,"quality":"half","wipe":25,"solo":["music"],"marks":[80.44]}}` 生成带监看状态的直达链接。可指定工具、选区、磁吸、自动吸附、预览轴、左右对照与预览引擎。打开链接时生效，独立于已打开页面和导出参数。 |
| 历史及输出 | undo、redo 使用最新 revision。`edit` 试算（`dryRun:true`）默认只回精简字段及本批 `set` 改动的键，传 `full:true` 可看完整对象。仅在用户明确授权输出时调用 export，传 revision 和 options。exports 查历史，exportStatus、cancelExport 传 job。 |

原生编辑测试用 `python -m unittest tests.test_cut_agent tests.test_cut_fx`，浏览器交互回归用 `python -m unittest scripts.test_studio_animation`。新增功能同步补原生命令、回读和回归。

## 素材、源片选段和成片片段

- 每个任务在 `02-work/source-library.json` 指定 `{"root":"D:/.../素材"}`。仅使用用户指定的本机绝对目录。递归枚举支持的视频、图片、音频，每个文件独立，跨版本共用。包括未用素材和已经粗剪过的素材。刷新重新扫描。不要从成片片段、调色表、增强片或工作缓存反推素材列表。
- 左栏点击素材，打开独立源预览。单帧直接读原文件。视频播放使用本机 8 秒一段的内存预览，段间可能有缓冲。拖动定位，左右键逐帧，I 和 O 标记首帧和末帧，区间按不含出点交接。标记只在当前页面有效。选段回到成片时保持成片播放头，候选可移除。
- 时间轴显示 AI 增强、LUT、字幕、主画面、对白与音效、音乐。图文保留在成片。右侧「镜头」显示当前字幕、本镜脚本和音频增益，原片与对白的来源信息随「复制给 Agent」传递。修改直接保存到当前版本，可撤销和重做。需要保留原稿时先另存版本。
- 「复制给 Agent」携带当前版本、目标镜头、源片选段、修改范围、画面与声音上下文和返回链接。不会直接提交消息。
- 将已登记的源视频拖到主画面的视频片段上打开「替换」。弹窗播放新素材代理。拖动亮区换入点，黄线预览，左右键逐源帧移动，滑条定位和缩放。保留目标镜头时长，默认复用原视频效果，沿用原构图、蒙版、关键帧、调色、精修与正向固定速度。新素材使用自己的输入转换。选段不足可改用完整素材。倒放、循环和时间重映射需在 Motion 中处理或取消复用。点「替换片段」才写入。要追加则拖到工具栏出现的「追加到片尾」。新扫描的素材要先准备代理并登记 sourceKey。
- 原片版的时间映射由视频层和 sourceKey 决定，代理在 assets/desk，仅供交互播放。原片离线时请恢复原目录。对白映射从同版本交付目录的 dialogue.json 核对，依次校验非配乐音轨的素材、位置、时长、源起点和启用状态。
- `edit.json` 与 `interview-audit.json` 按版本读取。工程哈希、剪点、时长、选镜理由不匹配时禁用来源读数。改剪后先更新镜头映射，再复审。审核哈希覆盖工程文件，不覆盖外部源视频和镜头表本身。调色计划使用当前版本 editHash 核对。

## 时间轴工具

- V 选择，Ctrl 或 Shift 点击增减选区。C 切换分割工具，点击单个片段切开。Shift+A 或 A 后点击片段，按结束或开始时间向左、向右选择可见轨道的片段。Esc 清空选择并返回 V。
- Ctrl+B 在播放头分割，Q 删除片段左侧，W 删除右侧，Delete 删除选中片段。左右键逐帧。M 在当前位置添加或取消标记，可点击跳转、右键移除。标记按版本存储在本机浏览器。Ctrl+Z 撤销，Ctrl+Shift+Z 重做。
- 主画面支持首尾修剪、相邻剪点滚动和连续镜头拖动换序。主轨磁吸默认关闭，开启后自动收拢主画面静态视频片段。其他轨道独立，序列总时长不随磁吸缩短。自动吸附默认开启，按 Alt 临时关闭。预览轴默认关闭，开启后移入时间轴看画面，移出恢复播放头。适应全片可一键恢复 1×。
- 轨道左侧的眼睛控制主画面、字幕、LUT 和 AI 轨显示，扬声器控制音轨静音。两者写入工程，可撤销。S 独奏只影响试听，可同时选多轨，取消后恢复混音。对白和配乐独立，不随画面变速。
- 右侧「变速」可设置倍率、时长，或使用蒙太奇、英雄时刻、子弹时间、跳接、闪进、闪出。常规变速默认只移动本镜出点，10 秒调到 2× 后占 5 秒，其余位置留空，后续镜头和序列时长不动。若减速所需的空位不足，可先腾出空位，或勾选「固定片段时长」并检查原片余量。
- 曲线变速默认固定片段时长，控制点纵向调整倍率，横向改变位置，双击添加、右键删除。点「应用变速」写入。速度积分保存为原生 timeRemap，分割保留原片时间，替换可继承工作区生成的曲线。替换窗内按平均速度预览新素材，回到序列按曲线播放。亮框主体用于选段，点击框内或按 Shift 拖动可查看选段内的画面。

## 剪辑内调色

用 `&mode=cut&grade=1&t=243.84` 直接进入。点击顶部色轮或右侧「调色」，左栏切换到镜头和示波器。再次点击色轮恢复素材区。默认单看右侧，点击「分屏」后可拖动画面内的细竖线，双击居中。调色前、调色后、增强、肤色蒙版、精修、缓存都按当前主画面裁切后叠加图文。图文仍可在 Motion 编辑，剪辑序列隐藏图文行，字幕轨保留。

底部「序列缩放」滑杆支持 1× 至 64×，点击倍率或双击滑杆适应全片。鼠标移到时间轴上按住 Ctrl 滚轮可围绕指针缩放。

- 片段基础调色保存在 grade。按输入转换、片段调色、时间轴 LUT、神经增强、可选的本镜精修、图文合成顺序处理。神经精修使用 finishMix、任务内 02-work/selfie_multiclass_256.onnx 和调色台的计算着色器。只作用于启用的 AI 条覆盖区间。剪辑内新流程使用 SDR 预览和 8 位调色中间片，无法代替已有的 10 位锁剪母版流程。
- 具有既有锁剪配方的版本可在调色栏打开「锁剪配方与参考片」。逐镜核对镜头 ID 和出入点后才显示，同一配方仍按原有素材组联动，保存配方或生成新版本沿用原调色台流程。当前 51 镜原片剪辑台使用自己的片段参数。
- 主画面、调色与 DLSS 共用上方「预览画质」。按渲染画布乘档位倍率，再受该档长边上限约束。2560×1440 工程的极速、流畅、均衡和清晰分别为 240×135、480×270、960×540、1440×810。沿用上次选择，新页面没有偏好时默认均衡。快速定位先看主画面，松手后自动增强并向后缓存。绿色为普通缓存，紫色只显示当前画质已完成的 AI 合成帧，各档合计最多 300 帧。停帧复用最近 8 组调色对比。播放提前解码，缓存中断时等连续帧就绪后再切回增强，切镜不沿用上一镜的帧。
- 「AI · 自动」在本机单遍模式下复用 D3D12 预览组件。跨镜、跳帧、分辨率或配方改变时重置历史。单镜精修和多遍使用停帧预览。自动模式与正式导出的光流、工作精度和编解码路径有差异。选「AI · 精校停帧」按 Visual Enhancer 路线检查，导出始终读取原片，不使用预览缓存。未烘焙的效果不能直接交给 AE 或剪映。
- 已安装本地 DLSS 兼容组件的机器在 x64 VS 开发者终端运行 `python scripts/dlss5/build.py --preview-only --dll .motionforge/dlss5/nvngx_dlssnr.dll`，只构建 .motionforge/dlss5/preview.exe。缺少该组件时使用已有停帧流程。

## 工具调用与返回量复测

仓库根目录运行 `python -m scripts.benchmark_agent_io`。用临时工程对比关闭音轨、改字幕和修剪片段的 4 条路径，逐项核对落盘结果和一次撤销。另查局部验帧、审阅摘要和逐镜计划摘要。entry 对照同一条音效轨的直接操作和 Studio 意见读取、回写。脚本不调用模型。calls 为对 Agent 可见的调用次数，requests 和 responses 为请求与返回的字符数，steps 列出每步长度，entry 只统计返回。计数不包含用户消息、历史、媒体或思考，不能直接换算成账户扣额。

运行 `python -m scripts.benchmark_agent_batch` 复测连续 5 次修改、32 条有效记录的定向读取，以及 4 处字幕和 2 处声音的批改。脚本核对完整工程、撤销、采样时间，并逐帧比较逐项修改与 revise 在压缩前的 RGBA 像素。次数和字符数按工具调用统计，未折算账户额度。

## 五分钟精剪回归

在中环老友对话任务使用 `D:/SE_Work/20261220-AI/剪辑/素材`，两个子目录共 7 个视频，含牛奶哥.mp4。核对 38.52 和 43.40 秒插镜两边、243.84 秒对应 3927 原片 181.96 秒、290.56 秒起的落版。51 镜与落版共 52 段。浏览器验证源片选段、预览、GPU 短段播放、切版、返回 Motion。普通临时工程验证剪点移动、重开、撤销与重做。未在真实样片上落盘修改，未全片带声终审。自动回归用 `python -m unittest tests.test_studio_editorial tests.test_studio_versions tests.test_interview`。

