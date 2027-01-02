# 复用本版结果与经验

用完整工程版本调用 `wsmotion_cut`，以下 JSON 都是 `request`。离线查询不启动 Studio、外部服务或导出。只有 `record`、`learn`、`withdraw` 显式向原生日志追加一条记录。它们需要唯一 `requestId` 和当前 `fingerprint`，均不授予制作权限。

## 先查依赖

```json
{"action":"reuse","options":{"mode":"plan","steps":[
  {"id":"words","type":"transcript","targets":["asset:voice"],"tool":"asr","toolVersion":"1","params":{"language":"zh"}},
  {"id":"layout","type":"captionCheck","targets":["layer:title"],"tool":"layout","toolVersion":"2","dependsOn":["words"]}
]}}
```

每步显式指定结果类型、稳定对象、工具和版本。可附 `params`、左闭右开的秒数 `range`。原音转写绑定 `asset:ID`，字幕排版另绑 `layer:ID`。还支持 `audio:ID`、`fx:ID`、`shot:ID`、`duration` 和范围较大的 `project`。版式另受画幅、引用和字体影响时，把所有相关使用实例都列入目标。素材位置变动按本版登记及内容回查。

- `reuse` 表示输入与依据匹配。多份都匹配时返回 `ambiguous`，用步骤内的 `use` 指定原结果 ID。同类结果迭代用 `previous` 明确引用旧结果。相依步骤按 `dependsOn` 顺序核对，缺项和循环返回原因。
- 缺结果时按 `effect` 列出 `localCheck`（默认）、`edit`、`delivery`、`external`。后者还需 `service`，可传 `quotedCredits` 和 `expiresAt`。估算只覆盖列出的步骤，即梦按整批核对。关闭、报价未知或超限均不能据此执行。开关与估算也不能证明当前可用、已登录或已获授权。
- 计划没有执行功能。按需要自行选工具、本地核验或走原来的试算和授权。上一步完成后再查下游，不为补依赖自动生成或导出。

## 保存与回查

先用 `{"action":"reuse","options":{"type":"transcript","target":"asset:voice"}}` 获取当前指纹。已有可留存的本地结果时再记录，例如

```json
{"action":"reuse","options":{"mode":"record","requestId":"words-v1","fingerprint":"当前指纹","type":"transcript","targets":["asset:voice"],"tool":"asr","toolVersion":"1","params":{"language":"zh"},"evidence":{"file":"02-work/checks/voice.srt"},"summary":"两段待核对人名"}}
```

结果 ID 就是 `requestId`。下一步的记录用 `requires:["words-v1"]` 绑定已匹配结果。文件保留在任务中，日志只存定位指纹与内容摘要。复制任务时保持任务内部结构。短查询缓存淘汰不影响这份索引。

- `evidence` 三选一。用 `file` 指向本任务 `02-work` 已有的文本检查文件，用 `receipt` 指定本版已核实且触及该目标的编辑回执，或用 `delivery` 指定通过原检查并与当前版本和文件哈希相符的交付编号。
- `matched` 只证明声明范围内的输入与对应依据仍匹配。文件字节一致不能证明转写正确或人工验收通过。摘要、类型和工具版本由记录者说明。无依据的摘要标为 `reported`，采用默认值时传 `default:true`。空文件为 `emptyFile`，不能解释成分析后没有发现。以上三类均不自动复用。
- `list` 是默认模式，支持 `key`、`type`、`target`、`range`。先筛选再查，避免重复读取整片。查询按顶层 `limit`、`offset` 分页，默认每页 6 条。列表计数限本页，计划计数覆盖全部步骤。`full:true` 查依据与失效原因，`since` 传上次 `cursor`。

## 项目内经验

先用 `remember` 记录本版观察、建议或用户决定，再引用有效来源。经验条目是有条件的建议，例如

```json
{"action":"reuse","options":{"mode":"learn","requestId":"speaker-rule","fingerprint":"当前指纹","sources":["speaker-note"],"when":"发言人身份尚未明确","action":"保留说话人的画面","counterexample":"身份明确且要解释工艺时可切空镜","check":"核对声音连续、指代清楚"}}
```

可附公共经验条目 `guideId`，仅作检索线索。`mode:"lessons"` 可按条目 `key` 或原记录 `source` 查。目标有变化会提示 `checkScope`。来源被新决定取代或撤回时，停止列出相关经验。显式撤回本版结果或经验用 `{"action":"reuse","options":{"mode":"withdraw","requestId":"withdraw-1","fingerprint":"当前指纹","key":"speaker-rule"}}`。

不保存原稿、路径、账号、签名链接或媒体。不要将单次选择升级为全局偏好。此处不写公共知识库。
