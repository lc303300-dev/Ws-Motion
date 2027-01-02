# 按区间复查审阅意见

持续遮挡、闪烁或声音问题可以用一条批注覆盖。先用完整工程版本的 `wsmotion_cut` 查询 `{"action":"review"}`，从结果取审阅的 `revision` 与工程 `fingerprint`。新增时可用以下 `request`，示例中的版本值需替换为实际回读值。

```json
{"action":"reviewChange","change":{"action":"add","revision":0,"fingerprint":"本版指纹","id":"interval1","target":"layer:two","frame":50,"endFrame":100,"text":"铭牌被遮挡"}}
```

- 帧号从 0 开始。上例覆盖第 50 至 99 帧，右端 100 不包含。省略 `endFrame` 标记单帧。`duration` 仍是创建批注时的工程总时长。
- `target` 可用主时间线中唯一的 `layer:ID`、`audio:ID` 或 `fx:ID`。整个区间须落在该目标和工程范围内。也可只标整个画布上的区间。
- 改稿后再查 `review`，或离线调用 `wsmotion_workspace`，指定完整 `project` 并传 `{"area":"review","path":"notes","fields":["id","frame","endFrame","target","relocation"]}`。

`relocation` 只给出建议复看位置，原始批注不移动。目标和时钟未变时为 `original`。如果示例目标向后平移 25 帧，`moved` 会建议复看 `[75,125)`。目标消失、换源、裁剪、变速、非整帧平移或缺失定位依据时，`ambiguous` 返回原因。未绑定目标的区间在改版后需重新定位。定位检查使用工程记录和本地文件状态，不能证明素材逐字节一致或问题已解决。

用同一个意见 ID 和当前审阅版本执行 `edit`、`resolve` 或 `reopen`。这些操作保留原始区间。导入的聊天意见仍不绑定帧，新增、解决或重开意见均不授予改稿或生成权限。
