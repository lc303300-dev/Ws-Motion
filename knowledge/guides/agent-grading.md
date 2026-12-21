# 用参考片给剪辑版本调色

完成相机分区调色后，可进入 [Agent 调色台](agent-grade-workbench.md) 建立 10 位神经渲染基准、分开控制肤质与面部明暗，并对照三个版本复核。

锁剪工程若能追溯到全范围 10 位 50p Sony S-Log3 / S-Gamut3.Cine 原片，请先看 [Sony 原片分区调色](camera-grading.md)。原片路线使用 `grade --finish`，本页的 `--reference` 路线用于已转换的 SDR 视频。两种新计划均可用 `--audit` 复测。

在本地用 Python 3.11、FFmpeg 和项目依赖运行。命令取自 [Colourway](https://github.com/Gadfly-Yang/Colourway/tree/1c755f5007601de139ddb8da69221cfb63be8c0e) 的部分是逐像素变换、分亮度区的色相和色度特征及距离函数。代码与 MIT 许可见 [colourway.py](../../motionforge/grading/colourway.py)。MotionForge 负责从工程取样、寻参、保护肤色、生成 LUT、编码回读和版本写入。无需调色软件、在线服务或模型密钥。

## 输入和边界

- 素材与参考片都要是已做技术转换、适合显示的 SDR 视频。检查 BT.709 矩阵标记，拒绝已知 HDR 和其他色域。允许部分传递函数和原色信息缺省，标签不足以识别误标 Log。先核对摄影机来源和技术转换，勿重复套转换 LUT。
- 推荐恒定帧率、方形像素、无旋转元数据、有帧数和时长的 MP4。输出为 H.264 BT.709 8 位 4:2:0 素材，随片音轨尝试直接复制。仅处理每个素材的第一路视频。10 位母版、高动态范围、透明视频以及带特殊元数据的素材应另走专用流程。
- 对所有合成里启用的视频层分组，同一 assetId 共用一套颜色，包括它未剪入的部分。采样不计算遮罩、遮挡和嵌套合成的实际可见区。不同场景混在同一文件且需要分别处理时，应先分成独立素材。调色写进新的媒体文件，Studio 里可切版本对比。再次试验请从调色前的版本开始。

## 分场景分析与同剪辑复测

对有多个机位、场景或照明条件的片子，先按灯光和拍摄机位分组。每组选择与景别和人物关系相近的参考帧。每组素材共用同一套曲线和强度。只有列入配置的素材会参与调色。将以下示例改成工程中的实际素材 ID 和参考秒数，存入任务的 `02-work/scenes.json`。

```json
{
  "version": 1,
  "scenes": [
    {"id": "interview", "assets": ["camA_1", "camA_2"], "times": [12.3, 27.8], "requireFaces": true},
    {"id": "exterior", "assets": ["garden"], "times": [83, 94.2]}
  ]
}
```

```powershell
python -m motionforge grade "任务ID/versions/试色" --reference "D:\片源\参考片.mp4" --scenes "tasks/任务ID/02-work/scenes.json" --face-model "tasks/任务ID/02-work/yunet.onnx"
$plan = "tasks/任务ID/02-work/grading/试色/分析目录/plan.json"
python -m motionforge grade "任务ID/versions/试色" --apply $plan
python -m motionforge grade "任务ID/versions/旧调色" --audit $plan
python -m motionforge grade "任务ID/versions/试色" --audit $plan
```

- `--scenes` 与 `--times` 互斥。场景 ID 要唯一，素材 ID 不能跨组重复。需要人脸的组须指定模型，参考中至少检出一帧人脸，每个素材的拟合和复核样本也各需至少一帧有人脸。检查 `faceFrames` 与 `frames`，没有人脸时不报告面部亮度。如果同一素材横跨两种完全不同的光线，先分开。
- 计划格式 v2 留存参考、模型、素材和工程摘要，以及源帧时刻、脸框、各帧测量值和复核记录。场景配置的 version 1 与计划版本独立。旧 v1 计划仍可按原规则应用，需要新版光影检查时重新分析。
- 场景模式从 Colourway 获取有限度的色彩调整，按人脸亮部与框外暗部的参考差距推导亮度曲线。训练和复核分开，每个成员都要满足安全约束。全组在编码回读时一起通过或保留原片。手调需要同步改同组全部成员的 `params` 和 `strength`。默认单素材模式继续使用下节的颜色距离拟合，并增加曝光否决。两种模式都按像素应用 LUT，脸框只用于测量，不能独立重打光。
- 审计使用同一任务的 v2 计划，在相同视频图层、剪口和时间映射下读取候选素材，校验原文件摘要、流参数及相对时间戳，沿用原片脸框。请先确认画面内容和几何关系相同。仅改变视频路径而换入同长度的其他画面，时间检查无法识别内容变化。审计不改工程，返回 JSON 报告路径。退出码 0 表示未发现规定的光影退化，2 且有 `violations` 表示检出退化，执行错误需看标准错误。

### 读懂光影报告

亮度采用显示编码 RGB 加权值，量程 0 至 255。脸框取检测区域中心，`faceP50` 是各框亮度中位数的中位数，`faceP90` 是各框亮度第 90 百分位数中的最大值。框外排除扩展脸框及画面顶部约 5%、底部约 10%，包含衣物和环境，不能当作背景分割。`outsideP25`、`outsideP50` 表示框外亮度分位数，`darkFraction` 是框外亮度低于 30.6 的比例。`separation` 为脸部和框外中位数之差。报告按素材汇总各帧中位数。

逐帧和汇总均检查相对参考的绝对偏差增量。框外 P25 容差 3，暗部占比 3.5 个百分点，两项人脸亮度各 5，明暗差 6。若原有明暗差已比参考大 12 以上，继续扩大超过 2 时触发 `excessSeparation`。这些阈值用于发现回退，无法证明画面已达到期望。实际审看还要检查构图、运动、噪点、肤色和相邻剪口。

运行 `python -m unittest discover -s tests -p test_grading.py` 复测。含真实编解码的用例需要 FFmpeg，缺少时会标为跳过。

## 单素材操作

以下用示例 ID，实际用 version 返回的 ID 和 grade 返回的 plan 路径。

```powershell
python -m motionforge version "任务ID/versions/精剪" --create "参考调色"
python -m motionforge grade "任务ID/versions/参考调色" --reference "D:\片源\参考片.mp4" --times 22 95 127.4 158 248 260.8 268 --face-model "tasks/任务ID/02-work/face_detection_yunet_2023mar.onnx"
python -m motionforge grade "任务ID/versions/参考调色" --apply "tasks/任务ID/02-work/grading/参考调色/分析目录/plan.json"
```

1. 先看参考片和原剪辑。选择光线、肤色、景别有代表性的时刻，避开黑场和大字幕。不指定时间时在片长 6% 至 94% 间均取 12 帧。人像建议提供本地 OpenCV YuNet ONNX 文件。省略模型时只有暖色软保护，人脸变动值 0 也可能是未检出。
2. 分析只在任务的 `02-work/grading/<版本>/<分析目录>/` 写文件。查看 `preview.jpg` 及 `plan.json`。左列轮流展示参考样本，计算目标取所有样本的汇总特征，各行不代表一对一配对。中列是源素材，右列是预测。参考色相用色度加权圆均值，其余统计用中位数。
3. 每段剪口在 23%、50%、77% 处按时间映射取源帧，去重排序后交替用于拟合和复核。尝试五档强度，拟合样本的距离至少改善 2%，复核样本不能变差。只有一帧、无改善或越界时保留原色。特征距离只衡量色彩分布，不能代替观看。
4. 需要手调时可在同一分析目录复制计划，修改 `assets.<素材ID>.strength` 为 0 至 1，0 跳过。偏黄时可在该项的 `params` 中加 `"yellowBalance": 0.5`，可调范围 0 至 1。它对黄绿色做柔和选择，收饱和并向琥珀色偏移，保留灰色和高饱和物体的辨识度。计划中的拟合数据和原对照图不会随手调更新。手调后应复核实际样片与回读报告。
5. 应用只接受对应命名版本工作目录下的计划。检查工程及源文件摘要。默认 libx264，可加 `--encoder h264_nvenc`。按素材生成 45³ LUT，FFmpeg 以四面体插值处理。检查分辨率、帧数、时间戳、帧率、时长和音轨数量，复查所有采样帧。回读结果保存在 `apply-*/report.json` 和 `verified.jpg`。人脸框内各 RGB 通道差值中位数的最大绝对值限 12，平均亮度变化限 14，任一通道接近端点的像素占比增加限 1 个百分点，预测与回读的平均绝对误差限 4。数值按 8 位计。这些是工程保护阈值。
6. 画面越界的素材保留原文件，检查 `unchanged` 和报告。编码或时间检查失败时不写工程。检查过关后仅替换对应的素材路径，使用唯一文件名。收工对目标 spec 运行 validate、contact-sheet，直接看图，确认 Studio 接口返回新版本。重点看肤色、亮窗、灯具、衣物、暗部和相邻剪口。
