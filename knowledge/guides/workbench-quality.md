# 工作台按需检查

入口用 `wsmotion_cut(project=完整版本 ID,request=单个对象)` 或 `python -m motionforge cut "ID" --request '<JSON>'`。以下请求均为本地只读。使用已有素材时根据问题选一项，缺证据才扩查。按原流程做接手、试算和授权，导出仅限用户明示。`describe` 的 `topic` 可填 action 或编辑操作名。

## 改稿

```json
{"action":"impact","options":{"episode":"展会","key":"badge"}}
{"action":"riskFrames","target":"layer:bar","limit":3}
{"action":"riskFrames","options":{"cards":["badge"],"episode":"展会","scan":true,"budget":12}}
```

先区分已选、在途、备用、交付。`riskFrames` 默认仅排检查窗口，可用 `since` 接 `context` 的游标，也可传 `edits` 试算。显式目标会限定范围。`frames=[a,b)` 使用项目帧号。扫描按本页预算隔离图层，`unscannedOnPage` 和 `nextOffset` 表示未查部分。出界可能是刻意离场，遮挡、字义、合成过渡及听感另核。原任务和草稿见 [影响清单](story-impact.md)，批注随动见 [审片区间](review-intervals.md)。

## 剪点

```json
{"action":"cutPlan","target":"layer:A","options":{"minLeft":42,"minRight":36,"window":[48,55],"events":[50,52],"preferred":52},"protect":["layer:outro"]}
{"action":"cutPlan","target":["layer:label","audio:hit"],"options":{"shiftFrames":3}}
{"action":"cutPlan","edits":[{"op":"transition","target":"layer:A","to":"layer:B","frames":9}]}
```

三种模式分开使用。第一种针对相邻正向恒速视频。先给出对白、动作与阅读需要保留的完整帧数和可移动窗口，再考虑事件帧。可指定 `audio:"audio:ID"` 仅对可行区间找起音。`minLeft/minRight` 在没有声明时仅保证各留一帧。检查 `constraints`、`rightSourceIn`、`reviewFrames` 和文字语义。`state=conflict` 不执行。对照 `items` 中前后区间及父子影响，最终由原编辑事务单独提交。双轨叠放、跨剪点叠图、定帧过渡三者的时长与源余量不同，见 [局部快门和转场](temporal-visuals.md)。

[参考动作](reference-motion.md) 用归一化区域和时间比较可辨识的平移。[源字幕](source-cues.md) 处理同源纠错、单版覆写、保护词和可逆删段建议。[声音](mix-delivery.md) 按需试算同期声、对白让位、各版混音和真峰值。

## 运镜与构图

```json
{"action":"cameraMotion","options":{"reference":{"assetId":"take","start":4,"end":6.5,"subject":[0.35,0.2,0.25,0.5]}}}
{"action":"cameraMotion","options":{"reference":{"timeline":true,"start":6,"end":8},"target":{"match":2}}}
{"action":"cameraMotion","options":{"reference":{"timeline":true,"start":6,"end":8},"target":{"case":"R003","move":1}}}
```

任选一条。先读画面变化和干扰，再看相位、相近案例或实测差值。可用于分镜、生成描述、动效、空间构图及合成复核。无参考片时可按 `experience path=av-camera/R003` 查观察、做法与反例。已知校正焦距时可追加相对机位检查。见[单镜头测量](camera-motion.md)和[相机几何](camera-geometry.md)。

## 同帧对照

```json
{"action":"riskFrames","options":{"compare":{"frames":[10,11,12],"scale":0.5,"proxies":true}}}
{"action":"riskFrames","options":{"compare":{"frames":[11],"delivery":"同版.mp4"}}}
```

单独调用。原画幅最多四帧、合计 33554432 像素。`previewVsEncoderInput` 对照 Skia 原图预览和编码前画面。`scaleVsArea` 比较缩放渲染和原图面积缩小。`proxyVsOriginal` 仅读已有代理。没有代理会返回 `availableProxies=0`。未启动浏览器，未测客户端 GPU。

指定交付会核对本版整份文件摘要、画面设置和帧时钟。仅限留有画面快照的同规格 BT.709 4:2:0 MP4。`bt709RoundTrip` 估算矩阵与色度抽样的影响，`deliveryVsRoundTrip` 还可能包含原片变化。`mae8` 为每通道平均绝对差，`peak8` 为最大差，`changedPct` 为任一通道变化的像素百分比。不能据此单独判断视觉质量。

## 交付前

```json
{"action":"preflight","options":{"route":"mp4","resolution":"1080","firstFrame":0,"lastFrame":89,"media":true,"resumeMiB":2048}}
{"action":"preflight","options":{"route":"premiere"}}
```

默认只查文件和路线。`media:true` 读视频头和转场余量。`colorTrial:true` 仅为视频路线在本机跑合成中性灰阶，独立于源片诊断。[BT.2100](https://www.itu.int/rec/R-REC-BT.2100/en) 的 PQ、HLG 信号通过 [FFmpeg](https://ffmpeg.org/ffmpeg-filters.html#tonemap) 浮点线性光路径检查参考白、单调性和中性。无滤镜会标明不可用。结果不验证色域、肤色、透明通道或调色组合。实际输出仍为 SDR，遇到 HDR 需单独处理和复核。

`blocked` 表示所选路线存在明确缺项。`review` 需核对。`planned` 只说明当前已查项目未发现问题。编辑宿主按开关和能力表提示，不探测应用。视频范围入参项目帧 `firstFrame,lastFrame` 均含端点，返回 `frames` 为输出时钟左闭右开。可编辑交接无法还原部分原生效果，需另选保真方案。

## 开销与恢复

`resources` 给出本机并发和共享缓冲上限。长且复杂的渲染可用实际前几帧复核内存压力，必要时降低并行度。`phaseSeconds.stream` 含图像计算和写入阻塞，不能单独代表编码耗时。

只有用户已明示导出时才考虑 `export.options.resumeMiB` 或 `render --resume-mib`。默认 0，最大 65536。预算按工程目录共享。中断后原参数重试，可复用本机 `.cache/render-resume` 已封口且通过校验的画面段，原时间线连续编码和混音。输入、字体、LUT、参数或实现变化会失效。缓存可能含画面内容，不应随工程迁移。成功编码后清除本次片段，超过七天的旧段在下次启用时清理。神经增强、单块短片、磁盘余量不足或同目录占用时可跳过缓存。`resume.reusedFrames` 只统计重放画面，不保证墙钟时间节省。

## 经验和证据

```json
{"area":"guides","path":"core","query":"横版改竖版，保住两人视线"}
{"area":"experience","path":"av-visual/crop","fields":["when","obs","check"]}
{"area":"guides","path":"av-cases/R025/stats","fields":["body_s","shots"]}
```

这三条使用 `wsmotion_workspace`。首先[主动取一条](workspace-agent.md#创作经验)，后两条只在需要核对依据时使用。建议、观测、原项目决定分别处理。案例时间属于原片，按新工程实际事件和帧率重算。需要在本项目保留试验结论时，见 [复用证据与撤回](reuse.md)。跨项目转成公共经验按 [开发批次](../../docs/engineering/reference-study.md) 审定。
