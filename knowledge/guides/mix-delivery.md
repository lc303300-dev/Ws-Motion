# 混音、同期声和交付复测

在 `wsmotion_cut` 用 `begin` 获取稳定 ID。以下是 `edits` 中的单项。先试算，再回读目标音轨、试听相关短区间，确认后按当前版本提交。同一批改动共用撤销记录。导出仍需用户明确提出。

## 手绘音量

```json
{"op":"set","target":"audio:bed","values":{"gainEnvelope":[{"t":0,"db":0},{"t":0.8,"db":-6},{"t":1.3,"db":0}]}}
```

`t` 是从音轨片段开头算起的时间线秒数，严格递增，允许取到 `dur`。首尾之外沿用最近值，段内按 dB 线性插值。每条曲线最多 8192 点。手绘增量 `gainEnvelope` 支持 −144 至 +48 dB。让位增量 `duckEnvelope` 支持 −144 至 0 dB。两者与静态 `gainDb` 相加，再乘原有线性淡入与淡出。清空某条曲线只需把它设为 `[]`。

移动片段保留局部时刻。修剪和分割保留对应区间的曲线，切口按原曲线插值。范围试听和导出沿用原播放时钟。剪映和 Premiere 的可编辑增益采用关键点与变化段逐帧取样，帧内变化可能有差异。

## 让背景声给对白留空间

```json
{"op":"duckAudio","target":["audio:bed","audio:room"],"voices":["audio:lineA","audio:lineB"],"depthDb":8,"attack":0.08,"hold":0.12,"release":0.25,"thresholdDb":-42}
```

显式指定已启用、互不重叠的两组音轨 ID。背景可以是单条或列表，人声用非空列表。示例数字也是默认值。`depthDb` 为正数衰减量，最多 144 dB。后三段时间单位为秒。对白开始前按 `attack` 下降，结束后保持 `hold`，再按 `release` 回升。相邻让位段重叠时连续保持，减少短暂停顿时的音量起伏。

按每条指定人声经过增益和淡化后的双声道信号，在 20 毫秒窗口计算 RMS，与 `thresholdDb` 的 dBFS 阈值比较。环境噪声也可能触发。优先选对白干声，试听后可手调。命中时只更新目标的 `duckEnvelope`，没有命中的目标保持原样。曲线写入后独立可改，对白换位或静音后按需清除或重算。

### 只降低人声占用的频段

```json
{"op":"duckAudio","target":"audio:bed","voices":["audio:lineA"],"bandHz":[450,3200],"depthDb":4}
```

加入 `bandHz` 时只写入 `bandDuck`，保留手绘和原有全频让位。两种让位可以叠加。只需频段处理时可先清空已有的 `duckEnvelope`。手动范围为 120–12000 Hz，带宽至少 300 Hz。也可用 `"bandHz":"auto"`，从所选人声的有效窗口中估算 150–5200 Hz 内的能量分布，读回 `bandDuck.lowHz`、`highHz` 和 `envelope` 检查实际结果。背景噪声、多人声和乐器也可能影响估算。

频段包络同样使用片段局部秒和非正 dB 增量。可通过 `set` 独立修改，`"bandDuck":null` 关闭。滤波使用 FFmpeg 的 `firequalizer`，已补偿对称 FIR 的 16 毫秒延迟。让位区间外保留原采样，频率边界附近有自然过渡。建议对比响度接近的两次试听，检查清晰度、背景质感和停顿处的音量变化。原生工程保留参数，试听、范围导出和配乐版本共用同一处理。AE、剪映和 Premiere 的可编辑交换暂不能保留该滤波，交接前需处理为独立音轨。

## 让同期声跟随画面

```json
{"op":"syncAudio","target":"audio:onset","layer":"layer:camera","mediaStart":0.35}
```

绑定主合成视频和一条 SFX。音轨起止对齐该画面。可用 `mediaStart` 指定画面首点对应的音频文件源秒，省略时沿用音轨原入点。此后音源位置等于音频入点加上画面已经走过的源时间。独立配乐和未绑定的音轨各走自己的时钟。

- 支持 0.1–10 倍正向恒速、分段线性和 Studio 生成的正向变速曲线。速度和音高一同变化。对白需要保持音高时，保留独立声音并另行处理。冻结、倒放、循环、非单调或其他缓动会明确报错。
- 用 `speed` 调速，用画面 ID 做 `trim`、`left`、`right` 或 `roll` 可一并修剪同期声。曲线向外延伸仍受原画面修剪限制。运动变化后请检查起点、转折与尾音。手绘增益按播放秒计时。
- 分割前先 `{"op":"syncAudio","target":"audio:onset","layer":null}` 解绑，分割后分段指定音源入点重新绑定。解绑保留当前音轨区间，恢复原速。需要交换工程时先核对目标格式能否保留绑定。

## 看编码后实际听到的声音

查看 `verification.audio.delivery` 或交付旁的 `.verify.json` 中 `audio.delivery`。多配乐也可逐项读 `render.variants[].audioDelivery`。用已有解码采样计算 R128 综合响度 `integratedLufs`，并从至少 192 kHz 的过采样浮点信号估计真峰值 `truePeakDbtp`。默认 −1 dBTP 是复听参考线，超过时 `overReference` 为真。测量只提供建议，不改母版、重新渲染或改变 `pass` 和 `playable`。原有缺轨、解码和音画时长检查继续生效。

| status | 含义 |
| --- | --- |
| measured | 两项均有读数 |
| noTrack | 文件没有音轨 |
| silent | 有音轨，解码采样全静音 |
| tooShort | 不足一个 400 毫秒响度块，可能仍有峰值 |
| belowGate | 有信号，综合响度未越过绝对门限 |
| unavailable / failed | 本机滤镜或元数据不可用，或测量失败，详见 error 和 fullDecode.audioError |

无可靠读数的数值为 `null`。同一 Studio 会话复用已验证影片时，旧测量版本可只补测音频，结果留在本次回执，原交付报告保持原样。

## 只试算混音峰值

需要修正建议时单独调用 `mixTrial`，可附当前 `fingerprint`。它按项目源音轨生成浮点混音，分块测量，同时只试编码同一混音的 AAC 音轨。每版临时文件用完清理。没有视频渲染、发布或工程写入。正式导出和默认检查都不会自行触发试算。

```json
{"action":"mixTrial","options":{"targetDbtp":-1,"maxReductionDb":6,"bgmVariants":[{"name":"当前"},{"name":"第二版","tracks":["alternate"]}]}}
```

省略 `bgmVariants` 时测当前混音。版本用与 MP4 导出相同的名称和配乐选择，外部素材须先登记或放入工程内。可传从 0 计数、包含两端的 `firstFrame` 和 `lastFrame`。选段未覆盖的峰值仍须全片检查。

- 默认目标 −1 dBTP，`targetDbtp` 可取 −60 至 0。默认最多再减 6 dB，`maxReductionDb` 可取 0 至 60，设 0 仅测量。只提出整体衰减，不提高电平或压缩动态。
- `variants[].before` 和 `after` 各含 `floatMix`、`aac` 的真峰值及综合响度。按两个峰值中较高者估算，每次从原音轨重新混合，至多试减两次。`reductionDb` 为本次累计试减量，已有版本增益另记在 `mixGainDb`。
- `withinTarget` 表示当前读数在目标内。`suggested` 表示试减后两项均在目标内。确认后将对应版本的 `mixGainDb` **替换**为 `suggestedMixGainDb`，同一版所有启用音轨一起衰减。该导出参数只作用于本版，移除即可恢复。需要长期修改单一工程时，整片且未指定版本的试算可返回 `sets`，最多 128 轨。通过 `revise` 试算、提交和撤销。不要同时应用两种修正。
- `limited` 表示已到上限，`unresolved` 表示已试两次仍未达目标。没有可靠读数时查看 `silent`、`noTrack`、`unavailable` 或 `failed`。这些情况不生成可套用的修正建议。

试算不能恢复源文件里已经削掉的波峰。交付仍以各版实际编码后的报告为准。
