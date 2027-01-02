# 分镜改稿、原任务核对和草案续接

用完整工程版本调用 `wsmotion_cut`，以下都是 `request`。可离线查，默认每页 6 条，按 `nextOffset` 续查。顶层 `limit` 可取 1–128，`full:true` 展开字段。三个模式只返回证据与建议，不改工程、选片、续投、结算或导出。

## 资料改动会影响哪些镜头

```json
{"action":"impact","options":{"episode":"展会","cards":["badge"]}}
```

单卡也可用 `key`。不传卡片列全范围，`cards:[]` 表示空范围。跨集同 ID 要指定 `episode`。按造型和音色各自的卡片 ID 查，勿按演员名字猜。重名脚本提及及同素材多卡会警示。只有一张卡、没有独立造型记录时，无法仅凭姓名拆出服装变化。

- `kind` 可筛选 `selected` 已选、`inFlight` 登记等待或生成中、`spare` 未选、`failed` 记录失败、`plan` 分配或脚本提及、`downstream` 下游链接、`timeline` 主合成或音轨、`delivery` 交付快照。合计按关系计数，一个镜头可能出现多次。等待状态不能证明远端已接收。
- `version` 区分当前素材 `current`、替换记录或仍用作输入的旧版 `replaced`、其他候选 `candidate`。`indirect` 表示经下游卡关联。未选素材可能仍在剪辑中，另查 `timeline`。禁用图层仍列出，风险帧仅查已启用区间。
- `start/end` 是项目秒数，`frames` 为左闭右开帧段。`basis` 区分素材本身、关联镜头与候选、同一输出素材复用。这里只核对主合成的显式素材、候选引用和音轨。预合成内部、遮挡、最终像素与听感仍需另查。
- 本版交付默认仅查报告。传 `{"action":"impact","options":{"episode":"展会","key":"badge","kind":"delivery","delivery":"原交付编号或文件名"}}` 才比对原文件哈希。`recorded` 尚未核原文件，`verified` 为字节相符，`sameEdit` 对比工程指纹。`recordedRef` 是导出时保存的输入，旧报告的 `matchedTake` 只能沿镜头、候选和素材 ID 关联当前记录。任何一项都不能单独证明铭牌确实可读。

## 提交响应丢失或下载中断

```json
{"action":"impact","options":{"mode":"recovery","key":"原 taskId、submitId 或资料卡回执 ID"}}
```

分看 `generation` 原任务、`retrieval` 取回、`settlement` 费用和 `adoption` 选用。`unverified` 只证明找到非空文件。用 `verifyLocal:true` 按原任务号核验已有结果。WsMedia 落盘图要传原资料卡回执 ID 和 `job`，只认该批次的已登记槽位。

```json
{"action":"impact","options":{"mode":"recovery","key":"原任务号","verifyLocal":true}}
```

核验只读本机，逐一检查来源、文件指纹、主画面或音频流解码和已登记剪点。文件上限 1 GB。`checkedLocal` 和 `reviewCandidate` 表示可供复核。`candidate.registered:false` 时 `assetId` 是按内容推算的编号，尚未绑定该候选。旧素材没有原始内容指纹时，`sha256` 只能说明当前字节。原片可按提交号查 `storyInbox` 的 `dreamina`，另行用 [storyFiles 回填试算](drama.md)。晚到结果和用户改选均不自动覆盖。此操作不提交、不选片、不写工程或账本。

仅当原提交号、账本目标、原服务、账号和本机开关可核对时，才建议查原任务 `queryOriginal` 或取原结果 `retrieveOriginal`。工作台没有限定为仅取回原任务的供应商接口。这两个字段仅作建议，不探测 CLI、不实际发请求，也不代表服务可用或获得授权。缺依据时按 `reason` 核对原记录。即梦操作仍走 `motionforge dreamina`。链接过期先查原任务，取回失败不代表生成失败。未核实扣费保持预留。确证未发起也要重新核对版本、授权和[整批报价](intake-credits.md)。

## 分组草案中断

```json
{"action":"impact","options":{"mode":"drafts","groups":[{"requestId":"g1","shots":["s1","s2"]},{"requestId":"g2","episode":"展会","cards":["badge"],"dependsOn":["g1"]},{"requestId":"g3","shots":["s3"],"planned":true}]}}
```

独立草案各自试算并带唯一 `requestId` 提交。单笔可用 `key` 查变更目标。组内可传 `shots`，或指定 `episode` 后传 `cards`、`stages`。只在明确尚未发起时标 `planned:true`。用稳定 ID，镜号只供展示。

按 `completed` 已核实写入、`remaining` 尚未执行、`conflict` 内容或依赖变化、`unknown` 证据不足分别处理。已写入不代表已验收。旧回执缺目标摘要时保留未知。断线先查 `receipt`，核对后再明确调用 `recover`。这里只比对工程中的内容与输入记录，外部媒体内容仍需另核。正式联动保持一次原子提交，不拆开重放。
