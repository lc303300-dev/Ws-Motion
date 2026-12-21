# Agent 调色台

工作台把锁剪工程里的分区底片、神经渲染结果、参考片和跟踪遮罩放在同一时间位置比较。它使用已有的相机计划和 Visual Enhancer 本地执行器。入口是 Studio 工具栏「调色台」，也可直接访问 `/grade?project=<基准版本ID>&t=<时间线秒数>`。从精修成片进入时会打开基准版本的当前配方，已交付版本的配方快照跟随验收报告单独保存。

## 适用范围

- 先按 [相机原片流程](camera-grading.md) 完成分区调色。需要同任务的 sony-finish-v1 计划，带 editHash、人物区域、参考时间和遮罩缓存。旧计划缺少 editHash 时先确认剪辑和源素材映射。工作台读取实际参考片并检查摘要。
- 主时间线可用同一素材的多个剪口，要求所有启用视频来自相机计划。16:9、25p、10 位 BT.709 限幅 4:2:0、无随片音轨。独立声音、字幕、剪口和包装保留。预览取未合成底片的单帧，完整运动和字幕在 Studio 剪辑页看。
- 需要 grading 可选依赖、本地 OpenGL 4.3、HEVC Main10 NVENC。首次神经处理还需要配置 [Visual Enhancer](../../WINDOWS-DEPLOYMENT.md)。请从分区调色后另存副本，避免对已增强素材再次推理。合成时读取缓存中的实际遮罩，清理缓存后需要按原相机计划重建。
- 不接受 HDR、可变帧率、嵌套视频或随片音频。已有 Studio 单层增强若使用 8 位中间件，请回到分区调色版建立独立 10 位基准。

## 在命名版本上执行

```powershell
$camera = "tasks/任务ID/02-work/grading/分区调色/分析目录/plan.json"
python -m motionforge version "任务ID/versions/分区调色" --create "神经基准"
python -m motionforge grade "任务ID/versions/神经基准" --neural-master $camera
$plan = "tasks/任务ID/02-work/grading/神经基准/workbench/plan.json"
python -m motionforge version "任务ID/versions/神经基准" --create "光影精修"
python -m motionforge grade "任务ID/versions/光影精修" --develop $plan
python -m motionforge grade "任务ID/versions/光影精修" --compare-grade $plan
```

已存在带 neural.sourceId 的匹配 10 位神经基准时跳过首次推理。运行 `grade "任务ID/versions/神经基准" --workbench $camera` 即可建台。计划保存在任务内，Agent 可调整 assets 下每个底片的 mix，也可由人在工作台微调、保存并另存新版本。页面渲染期间保持服务运行。命令行和页面不要同时向同一计划写入。

## 看图与决策

「镜头轴」按剪辑顺序展示每镜中间帧。滚轮横向浏览，点击缩略图的不同位置定位到镜内对应时间。聚焦缩略图后可用左右键切镜，Home 和 End 跳到首镜或末镜。下方按真实时长分段的进度条可跨镜拖动，上方短滑杆用来逐帧检查当前镜头。进度条止于最后一个视频镜头，不含片尾图文。缩略图按已保存的精修配方在本地生成，黄点标记未保存修改，保存后更新。缓存位于 project/.cache/grade-shots。

基准采用材质优先单遍、B、风格 0、高光流、强度 100%、局部光调 15%、结构 100%、原片混合 0%。精修计算调色与神经两张 10 位底片的信号差。明度低频用 5×5 三角核分离，细节用剩余变化，皮肤区域按跟踪遮罩限制纹理和色相旋转。所有配方数值为 0 至 100 的整数。

| 控制 | 调整范围 |
| --- | --- |
| detail / light / color | 保留新增的细节、局部明暗、色度，三者全为 0 回到分区底片 |
| skin / skinTone | 皮肤细节与色相保护、皮肤明暗保护。后者为 0 时保留 light 选择的脸部光影 |
| highlights / shadows | 只减弱亮部继续变亮与暗部继续变暗的变化 |

自动初值从每段使用时刻的中间样本估计。多个剪口共用一段底片设置。「同步到同场景」仅复制至同一 look 的素材。先看参考和实际遮罩，试高光物体、脸、手、衣料与快动作。矢量图、波形与表格取精修编码前的 10 位信号，画面使用 JPEG 预览，编码误差另行验收。真实高光已裁切时，无法据此确认真实纹理。

## 三版复核

`--develop` 核对命名副本、流标签、逐帧时间戳、帧数、编解码误差、画面对齐和新增近白比例。技术失败阻止切换版本素材。报告 neural-finish.json 中的参考提示沿用相机计划最早的基线。请结合 three-way.json 区分分区底片、神经基准和精修的变化。比较用相同脸框和相同源时间，缓存按文件摘要、取样时间和脸框隔离。

若 fromNeural 提示脸部亮度或明暗分离度回退，可在当前精修版执行 `grade "任务ID/versions/光影精修" --refine-grade $plan`。该命令存档旧配方并调整工作台，不改交付成片。接着从神经基准另存新版本、重新 develop 和 compare-grade。复核所有提示和实际观感，保留仍存在的差距。最后执行 validate、contact-sheet 和 Studio API 验收。
