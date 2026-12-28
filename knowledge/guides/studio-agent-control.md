# Studio 实时会话与定向控制

## 启用与诊断

1. 存量 MCP 不具备新调度逻辑。在客户端重连一次 `wsmotion`，或重载本地插件并重新获取工具列表。入口仍是工作区 `.venv\Scripts\python.exe -m motionforge.studio.mcp_server`。以后代码变化会在请求之间切换到独立进程。若客户端缓存旧参数表，刷新工具列表。
2. 用 `wsmotion_studio_status` 传 `{"details":true}` 对照 `mcp.loadedSignature`、`mcp.diskSignature`、`health.signature` 与 `health.diskSignature`。核对解释器、工作区及端口。旧服务缺少 diskSignature 时用下方 CLI 比对。签名覆盖 motionforge 包内 Python、JS、HTML、CSS 内容和路径，包括 CLI、模型和剪辑模块。外部依赖更新后应重新启动相应进程。
3. **重启 Studio 会丢失内存撤销历史。** 服务过旧时先保留运行实例，待用户明确允许重启后再用 `wsmotion_studio_restart`，刷新目标标签页并重新查询。仅重连 MCP 不会更新 Studio。命令报结果未知时，先 inspect 或查 state，禁止自动重放写入。

```powershell
$env:PYTHONUTF8 = '1'
$py = '.\.venv\Scripts\python.exe'
$id = '20261220-2211-zhonghuan-talk/versions/灰片可编'
& $py -m motionforge cut $id --request '{"action":"diagnostics"}'
& $py -m motionforge cut $id --request '{"action":"describe"}'
& $py -m motionforge cut $id --request '{"action":"sessions"}'
```

## 能力与验收范围

| 能力 | MCP wsmotion_cut 与 CLI cut 共用 action | 本轮证据 |
| --- | --- | --- |
| 诊断、发现 | diagnostics、describe | 实测 CLI、stdio、工具参数覆盖及进程切换 |
| 版本内页面 | sessions、state | 实测双版本、同版双标签、过期、断线及重连 |
| 视图控制 | control | 模拟 WS 实测定位、选区、面板、缩放、播放拒绝、暂停、刷新、超时和重复请求 |
| 选区编辑 | extendSelected、undo | 临时工程实测 25 fps 延长 12 帧、提交一次、刷新回执、撤销、改选冲突 |
| 无页面编辑 | inspect、edit、undo、redo、listen | 实测版本隔离、带片段输入 LUT 试算与 WAV 试听 |
| 版本与审阅 | versions、compareVersion、saveVersion、review、reviewChange | 实测另存、列表、跨帧率对比、意见新增、读取与旧 revision 拒绝 |
| 共享素材 | bin、binImport、binEdit | 素材接口实测移除、恢复。移除应先向用户确认，保留原文件和时间线引用 |
| 导出 | export、exports、exportStatus、cancelExport | 导出须用户明确要求。可交付[视频选段或未增强原片](interview-edit.md#agent-调用-studio-导出)，提交时同时检查版本和指纹 |
| 仅 HTTP 或页面 | /api/versions/delete、/api/versions/restore、/api/exports/pick-folder | 仅核对路由。目录选择需本机交互授权。未开放通用请求转发 |
| 仅页面 | 框选拖拽、系统弹窗、浏览器媒体权限 | 未做真实浏览器交互、焦点或有声播放验收 |

## 读取和控制

MCP 示例使用完整版本 ID。CLI 的 `--request` 只传其中的 request 对象。可选端口在外层传 port，CLI 用 `--port`。

核对改动时先用 `versions` 取同一项目下的版本 ID，再用 `{"action":"compareVersion","versionId":"项目/versions/对照稿"}`。`before` 是对照版，`after` 是当前版。`items` 按稳定 ID 比较主时间线，`sections` 汇总素材库、分镜等其他变化。复用子合成会定位到每次使用它的主时间线片段。两侧的首末帧都包含在内，各自使用本版帧率。默认返回 12 项，`limit` 最大 100。翻页时用 `offset`，沿用首批返回的 `fingerprint` 并将 `before.fingerprint` 作为 `referenceFingerprint`，避免混入新修改。只对比工程记录，不读素材内容。

```json
{"project":"20261220-2211-zhonghuan-talk/versions/灰片可编","request":{"action":"sessions"}}
```

`sessions` 返回本版本的连接，空数组代表无页面。状态由页面约每 200 ms 检查变化，静止时约 1.5 秒心跳。updatedAt 为服务器 Unix 秒，6 秒未更新标为 stale。重连会换 sessionId。多个页面时不要依据 focused 自动选定，须明确目标。state 中 frame 是从 0 开始的帧号，seconds 只供展示。state 查询不加载工程文档。control 只发给指定页面，4 秒内等待回执。以 ok 和 state 中的实际结果为准。

下列各行是独立 request 示例。将占位值换为实时返回的值，每次命令生成新的 commandId，下一条使用最新 seq。select 与 panel 仅在剪辑台可用。允许的面板为 shot、grade、lut、neural、speed。

```jsonl
{"action":"state","sessionId":"SID"}
{"action":"control","sessionId":"SID","seq":1,"commandId":"seek-01","op":"seek","value":20}
{"action":"control","sessionId":"SID","seq":2,"commandId":"select-01","op":"select","value":["layer:one"]}
{"action":"control","sessionId":"SID","seq":3,"commandId":"panel-01","op":"panel","value":"grade"}
{"action":"control","sessionId":"SID","seq":4,"commandId":"zoom-01","op":"zoom","value":4}
{"action":"control","sessionId":"SID","seq":5,"commandId":"play-01","op":"play"}
{"action":"control","sessionId":"SID","seq":6,"commandId":"pause-01","op":"pause"}
```

409 表示状态过期、版本或目标不符、忙碌、重复命令或试算失效。422 表示参数不合法。504 表示结果未知。页面拒绝时返回 ok=false 与 reason。暂停或刷新失败时重新读取状态，切勿据此重复剪辑。

## 延长选中片段

若用户已明确要求执行，直接传 `{"action":"extend","frames":12}` 即可一次完成读选区、试算、复核、写入和刷新确认。下文保留分步试算流程。跨版本记忆与增量验帧见[增量接力和一步剪辑](agent-cut-workspace.md#增量接力和一步剪辑)。

先读取 state，要求剪辑台暂停、非忙碌、仅一个选中的视频且原片时长已知。用 inspect 核对稳定 key、源片和相邻剪点。以下示例对应临时工程，真实操作必须替换全部标识。沿用 trim 的原片、相邻重叠与序列末尾检查。需要腾空时另行确认处理方式。

```jsonl
{"action":"extendSelected","sessionId":"SID","seq":2,"revision":0,"fingerprint":"FP","key":"layer:one","frames":12,"dryRun":true}
{"action":"extendSelected","sessionId":"SID","seq":2,"revision":0,"fingerprint":"FP","key":"layer:one","frames":12,"dryRun":false,"previewId":"PREVIEW"}
{"action":"inspect","target":"layer:one","fields":["mediaStart","playbackRate"]}
{"action":"state","sessionId":"SID"}
{"action":"control","sessionId":"SID","seq":3,"commandId":"refresh-01","op":"refresh"}
```

检查 proposed 后才能提交。previewId 绑定会话、序号和操作摘要，提交前页面必须再次确认选区快照。服务端锁内复核 revision 和 fingerprint，调用同一 ProjectStore.edit。页面不另写一次。刷新后比对回执中的 revision 和 fingerprint。需要撤销时使用最新工程值调用 `{"action":"undo","revision":1,"fingerprint":"NEW_FP"}`。

## 版本、审阅与素材

```jsonl
{"action":"versions"}
{"action":"saveVersion","name":"备选","revision":0,"fingerprint":"FP"}
{"action":"review"}
{"action":"reviewChange","change":{"action":"add","revision":0,"fingerprint":"FP","id":"review01","text":"核对切点","frame":12}}
{"action":"bin"}
{"action":"binEdit","op":"restore","key":"从 removed 读取的素材 ID"}
{"action":"exportStatus","job":"JOB_ID"}
{"action":"cancelExport","job":"JOB_ID"}
```

reviewChange 使用 review 返回的意见 revision 与工程 fingerprint，支持 add、edit、resolve、reopen、delete。saveVersion 使用工程 revision。取消任务前核对 job 和版本。

## 本轮复验

工作区 D:\AI\CK\WsMotion，解释器 .venv\Scripts\python.exe。升级前连接的 MCP 和 CLI 均能 inspect 灰片可编版本，58.88 秒为 layer:story12，revision 0。已连接 MCP 的 edit 试算成功，未复现历史 153 条校验错误。旧 MCP 仅报告磁盘签名 478ef7c8a686e490，不能倒推启动签名或解释器。8765 的 PID 29760 报告签名 bb4d30dbce7b2676，未重启。升级后 CLI 加载与磁盘签名均为 428fdfc5e5baaa05。新旧算法不同，历史签名仅用于定位当次环境。独立测试进程在复制包中修改 describe 后返回新增字段，连续未更新请求保持同一 PID。

在[交接文档](studio-agent-upgrade-handoff.md)的 37 项基线上补跑以下 9 项，共 46 项通过。模拟回执从选区读取、定位至帧 20、2.00 秒延长至 2.48 秒、刷新 revision 1，再撤销还原。副版、字幕、音轨和其他片段未变。未对真实工程提交、导出或重启服务。

```powershell
$env:TEMP = "$PWD\tasks\_cache"
$env:TMP = $env:TEMP
& $py -m unittest tests.test_agent_sessions tests.test_token_efficiency.TokenEfficiencyTests.test_mcp_compact_output_tool_names_and_status_limit tests.test_token_efficiency.TokenEfficiencyTests.test_docs_anchors_and_cut_parity
```
