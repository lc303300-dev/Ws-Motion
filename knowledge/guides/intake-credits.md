# 开工问答与即梦积分

用户决定成片方向、是否允许上传与生成、是否保留审批。Agent 选工具、汇总实际报价并核对原任务。新片仍按[制作前问答](production-workflow.md#2-制作前问答)取得实际答复。**即梦整批报价上限为 100 积分，含 100。** 报价不明或超限暂停整批。免费补帧限 0 积分。不能拆批、换账号或减配绕过限制。

## 续作与旧记录

先 `handoff`。用 `python -m motionforge workspace intake --project "<版本 ID>"` 查看当前任务的开工记录。此查询只读，同一任务的版本共享 `02-work/intake.json`。返回规格、决定、来源、分项范围和可能需确认的缺项。未确认建议不产生授权。换窗口不必重复询问已确认事项。只讨论时停在建议，用户要求先看时仅做约定的预览。

旧格式继续读取 `confirmed` 原值。投影不会改写文件，原文件可直接供旧版使用。不批量迁移历史项目。只做本地底图运镜时无需补写音乐或音效字段。制作独立配乐时只核对答复、片长和配乐选择。缺少原始答复不能用推测补足。实际视频生成另核对视频授权、同步音效与逐镜素材，独立配乐遵循现行 Sound 规则。

如需分项记录，可使用第二版。以下为**虚构的已获答复后**的本地运镜示例。

```json
{
  "intakeVersion": 2,
  "specification": {"duration": 8, "ratio": "16:9"},
  "decisions": {
    "backgroundMode": "camera",
    "videoBackground": false,
    "audio": {"musicProvided": false, "generateMusic": false, "generateSoundEffects": true}
  },
  "authorization": {"source": "user", "answered": true, "backgrounds": true},
  "shots": {"p01": {"mode": "camera"}}
}
```

第二版按本次真实答复记录范围。视频生成另需 `decisions.videoBackground=true`、`authorization.videoPages` 指定画板号、`authorization.upload=true` 确认本轮底图上传。换镜、换参考或变更素材用途时重新核对实际授权。独立配乐另需 `authorization.musicModel` 与本次真实选择一致，默认使用 `sound`。不写凭据、聊天原文或客户素材。来源记录由 Agent 按原答复核实，单独一份 JSON 无法证明用户意图。

`intent="discuss"`、`reviewFirst=true`、`targetAmbiguous=true`、`creativeChoice=true` 可分别记录仅讨论、先看、目标含糊、需要用户审美取舍的情形。保留问题时先核实受影响范围。回答后更新相应项。命令不会自动取消这些保留项。

## 先判断费用还是故障

`python -m motionforge workspace settings --path credits` 查看工作区当前上限。实际执行仍须先查 API 池、用户已选账号、真实报价和操作授权。资料卡的 `wsmedia-dreamina-explicit-paid-max-100` 和本集视频的 `generate-this-episode-with-quoted-total-at-most-100` 分别限对应回执。较窄的回执优先。逐镜 `creditCeiling` 也不能提高整批上限。

| 结果 | 处理 |
| --- | --- |
| `within-limit` | 金额在限额内。另核验创作、上传、账号及用户保留的确认。 |
| `batch-blocked` | 查 `batchBlockedBy` 和对应失败项。其他镜头报 20 分不需要用户再批钱。 |
| `quote-unknown`、`quote-expired`、`quote-changed` | 缺报价、过期或确认时涨价。核实完整新报价后再判断。 |
| `over-limit`、`over-shot-limit` | 一次列出整批合计、各项实际报价、已批准范围及推荐处理。 |
| `account-mismatch`、`check-original`、`duplicate-target` | 核实原账号、提交号与实际受理状态，不改号重发。 |
| `budget-exhausted`、`budget-expired`、`budget-scope` | 核对项目预留、实扣、有效期和允许镜头。 |

`backgrounds` 自动核对整批、收齐需要的确认、原子预留并记录原提交号，再尝试发送。单项报价、实际扣费和未结算预留分别记录。已提交任务先查原操作。原提交状态不明时保留预留，只有观察到明确的实际金额才自动结算。用 `workspace backgrounds --project "<版本 ID>"` 查看最近底图报告。手工对账后以积分账本查询为准。

## 其他外部批次的本地核对

`dreamina-credits` 只处理本机记录。它不会发起生成、自动拦截原始即梦命令、查询远端余额或验证外部回执真实性。先用工作区原有的合规入口取得实际报价，再把**同一次委托的全部节点**一起核价。原始即梦仍只用 `python -m motionforge dreamina`。已由 `backgrounds` 管理的提交不再手工登记预留或启动。

以下为本地 `quotes.json` 的合成样例。只核价时可只给 `quotes`，每项提供 `totalMaxCredits` 或官方报价的 `data.totalMaxCredits`。如服务给出 `expiresAt`，保留带时区的 ISO 时间或 Unix 时间戳。仅记录需要核实的数字和身份，不复制签名地址、令牌或提示词。

```json
{
  "operation": "video",
  "projectId": "demo",
  "quotes": [
    {"page": "p01", "submitId": "demo-1", "nodeId": "node_1", "input": "revision-7", "totalMaxCredits": 42},
    {"page": "p02", "submitId": "demo-2", "nodeId": "node_2", "input": "revision-3", "totalMaxCredits": 58}
  ]
}
```

```text
python -m motionforge dreamina-credits check quotes.json
python -m motionforge dreamina-credits status --work "tasks/<任务>/02-work"
```

可按需登记同一项目的并行预留。每条记录用原始画布、节点、提交号和输入修订或指纹标识。本地操作不会授予远端执行权限。

- `reserve quotes.json --work "<02-work>"` 一次预留整批，按当前设置里的账号绑定。仅接受整数积分。报价文件可另带原画布的 `accountKey` 作交叉核对，不得改写设置或换号继续。
- `begin quotes.json --work "<02-work>" --submit-id "<原号>"` 在确认可以投递后、实际调用前领取该提交号一次。此后断线先查原结果。查询用 `status --work "<02-work>" --submit-id "<原号>"`。领取本身不能证明已受理。
- `reconcile receipt.json --work "<02-work>" --submit-id "<原号>"` 只在人工核实实际回执后使用。实扣记录含相同的 `submitId`、可信的 `actualCredits` 和证据来源 `evidence`（`operation` 或 `statement`）。确证未发送、未受理或取消已生效且没有扣费时分别记录 `not-submitted`、`rejected` 或 `cancelled`，不填实扣。超时、未知扣费、账号不符均不能释放。

通用视频、超清、补帧的操作名分别为 `video`、`upscale`、`interpolation`。剧情视频或付费图片用 `story-video`、`paid-images`，另带本轮原始 `permission` 和金额上限 `maxCredits`。资料卡 manifest 只代表准备好输入，必须按已有 job 查询是否已受理。

只有用户明确给出项目预算时才配置 `02-work/dreamina-budget.json`。字段包括 `accountKey`（原账号指纹）、`operation`（底图管线用 `backgrounds`）、`pages`（获批镜号数组）、`limit`（整型积分）、`validUntil`（Unix 秒）。同一任务的版本共用 `02-work/dreamina-credits.json`，预算限制只覆盖此账本已登记的操作。可用余额按限额减去实扣与未结算预留计算。项目预算不能替代单批限额、重试许可或原授权。历史未登记费用需另核对。
