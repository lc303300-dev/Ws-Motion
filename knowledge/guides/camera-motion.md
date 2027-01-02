# 测量和对照单镜头运镜

想确认“主体是否始终靠近原位置”“横移与放大同时发生了多久”或“本片比参考更早停稳吗”，可用 `wsmotion_cut` 的 `cameraMotion`。指定完整工程版本和待测镜头。此操作可离线读取，不需要先打开 Studio，不修改工程、不导出媒体、不分析声音。

```json
{
  "action": "cameraMotion",
  "options": {
    "reference": {"assetId":"takeA", "start":1.2, "end":4.8, "subject":[0.37,0.25,0.2,0.45]},
    "target": {"timeline":true, "start":9, "end":12.6, "exclude":[0,0.82,1,0.18]}
  }
}
```

## 选择画面

- `reference` 和 `target` 每段只选一种输入。两段均可使用本工程已登记的视频 `assetId` 或主合成 `timeline:true`。链接素材读取登记原片。只测一段时省略 `target`。传顶层 `fingerprint` 可锁定预期工程版本。
- 只有 `target` 可指定已收录的案例动作。用 `"options":{"reference":{"timeline":true,"start":9,"end":12.6},"target":{"case":"R001","move":1}}` 可直接把本片与案例摘要对照，无需原研究视频。动作序号从 1 开始，以库中实际编号为准。此时差值为案例减本片。
- 换成 `"target":{"match":2}` 时，先测本片，再按归一化轨迹、方向、运动顺序及画幅检索 `examples`，上限可选 1–3。返回仍为 `measured`。优先寻找环境参照，明确排除仅有主体证据的示例。同片最多一条，轨迹相悖、复核偏差过大、跟丢主体或无相近样本时可为空。`delta` 顺序同 `endDelta`。相近轨迹可以服务完全不同的叙事。
- 两段可各选 0.25–12 秒的 `[start,end)`。尽量只含一个连续镜头，在动作前后各留一小段静止画面。主合成按时间线帧率和工程变速、叠层、遮挡等设置，用 Skia 渲染最终构图。素材按原片实际显示时间戳测量，校正像素宽高比、直角旋转和镜像。
- 可在两段分别指定 `[x,y,w,h]`。均相对显示画面归一化，左上为原点。`exclude` 固定排除字幕、水印等区域。`subject` 框住首帧中希望跟踪的主体，之后跟踪初始特征，尽量隔开主体与背景。选择有纹理的内部区域，保留足够分散的背景细节。

## 阅读结果

单段成功为 `measured`，双段成功为 `compared`。先看画面中的运动，再结合场景判断机位。背景向左既可能来自向右摇摄，也可能来自后期平移。画面放大也无法单独区分推进、光学变焦和数字裁切。

| 字段 | 读法 |
| --- | --- |
| `screen` | 追踪首帧中心得到的净位移 `dx,dy`，分别以显示宽、高为单位，向右和向下为正。`scale` 是倍率，`rollDeg` 以顺时针为正 |
| `axes`、`turns`、`overlap` | 明显运动方向、换向的相对时点及新方向、至少两轴同时活动的时长占比。方向均描述画面 |
| `phase`、`duration` | 起动、峰速、停稳在实测首尾帧之间的相对位置。缺少余量或峰值不明确时对应项为 `null`。乘以首尾帧相隔秒数 `duration` 可得相对秒数 |
| `curve`、`travel` | 九个等间隔相位上的 `[dx,dy,ln(scale),rollDeg]`。累计路程综合了平移、半对数倍率变化和一半的旋转弧度，仅供屏幕运动对照 |
| `subject` | `tracked` 时有主体净位移 `screenDelta`、最大偏离 `maxDrift` 和扣除背景运动后的 `vsBackground`。跟踪丢失时不推测主体位置 |
| `evidence`、`flags` | 相邻帧对数及特征内点数、支持比例、空间覆盖的中位数。留意多种运动混杂 `mixed`、透视变化线索 `perspective` 和主体丢失 `subjectLost` |
| `comparison` | `endDelta` 为目标减参考，`curveRmse` 为各轴均方根偏差，维度同 `curve`。`phaseDelta` 正值表示在目标内所处的相位更晚。`durationRatio` 和可用时的 `travelRatio` 为目标除以参考。画幅或运动轴不同时先核对 `flags` |

例如，两段的停稳相位分别为 0.70 和 0.80，差为 +0.10。若两段实测时长均为 3 秒，目标约晚 0.30 秒。若时长不同，分别用相位乘各自时长后再相减。差异仅提供复核线索，不作审美评分。

## 案例与复核

用 `wsmotion_workspace(area="experience",path="av-camera/R003")` 看同片的 `moves`。`seen` 是具体地标的观察，`use` 是可选迁移思路，`risk` 是该判断会失效的地方。`basis` 为环境支持 `scene`、主体主导 `subject` 或多层变化 `layered`。各自可用于规划环境、角色调度和视差。`limitedBackground` 提醒不能把单一主体或分层运动当作全景机位。

`av-camera/R003/1` 读取第一段曲线。`av-camera/R003/flow/1` 按该片主体镜头顺序给出粗筛结果，每页 40 镜。`+` 表示镜内出现多方向，可能分先后。`partial` 或 `unknown` 说明存在缺测，`brief` 表示过短，`mixed` 表示运动混杂，`small` 表示整体变化小。只有精选的动作单独做了地标复核。详见 `guides av-camera/index`。

`evidence.cross` 来自最多四段独立的跨帧特征匹配。`strong` 表示至少三段通过较严复核，`partial` 至少两段通过较宽复核，`sparse` 证据有限，`disagree` 表示有明显冲突。`driftOrLayers` 时检查视差、移动物、字幕和累计误差。可排除遮挡后重测。`detail=true` 时 `checkpoints.at` 为从 0 起的采样序号，`difference` 为空表示该段匹配不足。重复格纹可能让相邻特征错认周期，`repeated_texture` 时改查非重复地标。

经验库的 `evidence.replay` 是原片重新解码后的跨帧复核结果。`sparseReplay` 表示第二次复核的远间隔特征不足。`axisSensitive` 表示部分轴随分析尺寸变化，具体见 `variableAxes`。自动检索忽略这些方向。两次观测未能复现的事件时机保留为空值。峰速是窗内观察值，靠近边界时需留意动作是否超出窗口。

## 已知焦距时

标定方法、坐标方向及几何证据的限制见 [相机几何核验](camera-geometry.md)，也可按 `guides` 的 `path=camera-geometry` 读取。

可在某一段中传 `focalWidth`，等于校正后焦距像素数除以该段显示宽度。若 1920 像素宽的画面经标定焦距为 1440 像素，可传 0.75。切勿直接填毫米数或用参考段的值代替另一段。要求已去畸变、方形显示像素、主点居中、全程固定焦距，裁切后需重新核对。未知时省略。

二维测量成功后，在最多 16 个按时间均布的实测点做独立几何核验。`geometry.status=relative` 时，`cameraUnitXYZ` 给出以首帧相机右、下、前为正的单位位移方向，`scale` 始终未知。平面场景、纯旋转、视差太小、主体覆盖画面等情况可能无法区分机位和物体运动。遇到 `unknown` 看 `reason`，保留二维结果。弧线线索也无法确认拍摄设备或真实轨道。

## 复核与失败处理

每段灰度长边不超过 480 像素，最多 240 个实测时点，覆盖窗口首尾。含回溯关键帧、倒放和叠层在内，每段最多解码 1536 帧。`clock` 记录抽样前后数量 `available/samples`、解码数 `decoded`、分析尺寸 `pixels` 和首尾刻度 `first/last`。传 `options.detail=true` 另取 `clock.ticks` 和逐点 `samples`，后者每行在四个曲线值前加距首帧秒数。素材秒数用 `(tick-originPts) × timeBase[0] / timeBase[1]` 回查，合成秒数为 `tick / fps`。

遇到 `inconclusive` 时查看 `reason` 或 `code`。切断、闪光、长缺口或跟踪中断时，`lost` 记录失效原因，`rangesSec` 给出可复核段的首末实测秒数，重新选窗时给末帧留出显示时间。原片离线、时间戳不明、超出解码量或涉及神经增强时先核对来源或缩短窗口。参考本身无效时跳过目标。短暂变化可能落在两个抽样点之间，具体切点可再用 `motionCheck` 或逐帧复核。
