# 源字幕与口播核对

已有带时间的原文时，按素材登记一次，在多个剪辑实例上复用。字幕为可见的原生文字层，跟随主画面视频或 SFX 对白音轨。全程可离线执行，不调用转写模型。

## 登记和绑定

先查资产 ID、素材版本、时长、视频帧率和实例 ID。以下是 cut 的 `edits` 示例。源起止用原片秒数，区间左闭右开。先试算，再按同一工程版本提交。

```json
[
  {"op":"cueSource","source":"talk","asset":"camera","version":"take-01","language":"zh","checkMedia":true,"synopsis":"讲述抵达时间","entries":[
    {"id":"a","start":1,"end":3,"text":"嗯……","status":"checked","paragraph":"p1"},
    {"id":"b","start":3.5,"end":4,"text":"陈晓说，不是十五号。","protected":true,"paragraph":"p1"}
  ]},
  {"op":"cueBind","target":"layer:shot-a","source":"talk","style":{"fontId":"body","fontSize":48}},
  {"op":"cueBind","target":"layer:shot-b","source":"talk"}
]
```

- 条目 ID 在该源内唯一，按时间升序且不重叠。原文保留标点，不为中文分词擅加空格。状态为 `pending`、`checked`、`uncertain` 或 `failed`。失败且无原文时留空并标记 failed。可记 `confidence`、`paragraph` 与 `protected`。
- `version` 标明具体素材版本。系统另核对 sourceKey 或工程相对路径、类型、时长及帧率。同路径同参数替换文件时需另设版本和源 ID。每个实例同时绑定一份源字幕，绑定的资产 ID 要相同。未指定字体时沿用项目首个字体，空字体库登记微软雅黑并回退到 Noto Sans SC。跨机请显式指定已随工程携带的字体。
- 片段拆分、复用、移动、裁切、正向恒速或单调曲线变速后重算可见帧。倒放、冻结、循环及跳变须先解除绑定或改用独立对白。跨剪口保留同一句话时，把带时码的原文登记在连续对白素材，绑定 `audio:voice`。无同期声关联的音轨按自身时钟走，已关联音轨跟随画面变速。

## 核对原片

原片在线时建议在登记时加 `checkMedia:true`。不超过 1 MiB 的文件取完整摘要，更大的原片等距读取 15 段、每段 64 KiB，覆盖首尾和中部。抽样无法发现未采样区域的所有修改。只保存方法、大小和摘要，不保存机器路径。离线登记时可省略该选项。

普通列举、查句和待核规划不读原片。用 `{"action":"cues","options":{"source":"talk","checkMedia":true}}` 可单独比对，返回 `mediaCheck.status`、方法和读取字节数。已登记摘要的源在 `map` 产生候选删段时自动复核，原片离线或摘要不符会拒绝试算。未登记摘要时仅作文本试算并提示人工核实。迁机重连时，工程包先匹配原片大小和首尾摘要，若另有字幕摘要则一并比对。只有旧素材版本仍有效且原片匹配的关联才更新 sourceKey 和版本戳。

## 区分共同校对和单镜调整

```json
[
  {"op":"cueFix","source":"talk","entry":"b","text":"陈晓说，不是十五日。","status":"checked"},
  {"op":"cueOverride","target":"layer:shot-b","entry":"b","text":"陈晓说，\n不是十五日。","style":{"y":860}}
]
```

`cueFix` 保留原文，改动校对稿并更新未覆写的实例。改字后默认待核。传 `text:null` 恢复原文。单实例用 `cueOverride`，可设 `hidden:true` 或用 `clear:true` 恢复跟随。文字层上的普通位置和样式微调可保留。需要在裁掉又恢复的句子上保留局部样式时，用覆写记录。勿单独删改生成层的文字、ID 或时长。用 `cueBind` 传 `source:null` 解除实例绑定，全部解绑后可用 `cueSource` 传原源 ID 和 `clear:true` 移除登记。

## 离线按段核对

`{"action":"cues"}` 只列摘要。用 `options` 选择模式，`limit` 默认 12、最多 64，接续用 `nextOffset`。

- `{"mode":"entries","source":"talk","range":[1,4]}` 查原文、校对稿和实例的半开帧区间。也可按 `entry` 精查。每句至多列六个实例，按 `target` 可单查。
- `{"mode":"plan","source":"talk","context":1,"terms":["陈晓"]}` 只把待核条目列为处理目标。每侧邻文 0–4 句，`contextOnly` 只作参考。摘要只出现一次，正文与摘要同页不超过 8192 字，不截断句子。需要复核已校对稿可加 `includeChecked:true`。用 `terms` 或源条目的 `protected` 明示人名和重要陈述。
- 以下为可撤回的删段试算。使用条目决定，传当前 `version` 和 `revision` 可防止套用旧意见。仅已校对、明确确认且未触发保护的整句进入候选删段。未处理、重复或异常决定、识别存疑、否定词、数字、受保护词一律保留。自动词项提示不能穷尽人名与语义。

```json
{"action":"cues","options":{"mode":"map","source":"talk","decisions":[{"entry":"a","action":"remove","confirmed":true}],"times":[0.999,1,2.999,3,3.5],"outputTimes":[1,1.5]}}
```

`removed` 为源删段，`kept` 给出源区间和拼接后区间。源时刻落在删段中时 `output` 为 null。拼接点反查取后一保留段的开头。示例中源 3.5 秒对应输出 1.5 秒。改回 `keep` 或撤掉该决定即可重算。该查询不会写入工程或删素材，真正剪辑前须回听字头、尾音与停顿，核对人名、否定和数字。
