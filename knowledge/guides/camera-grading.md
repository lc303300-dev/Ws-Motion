# Sony 原片分区调色

这条路线用于已锁剪、声音单独编排的采访或走访素材。先在命名版本保留原剪口和各段显示用的 SDR 底片，再从对应机内原片重新取像。工程的素材路径是唯一会变化的字段。输出是工程引用的 10 位 HEVC 素材，整片导出另行处理。

## 支持范围

- Python 3.11，项目 `grading` 可选依赖，OpenGL 4.3 计算着色器，PyAV 的 hevc_nvenc 和支持 Main10 编码的 NVIDIA 显卡。模型在本机推理，CPU 做分割与光流，GPU 做像素变换和编码。普通 SDR 项目不加载这些推理和 GPU 依赖。
- 输入为全范围 50p、10 位 YUV 4:2:2，尾部 Sony XML 的 CaptureGammaEquation 为 s-log3-cine、CaptureColorPrimaries 为 s-gamut3-cine。缺少标签、画幅不匹配、越界、其他伽马或格式都应停下核实。色度解码采用 BT.709 系数。这是针对实测相机素材的输入假设。查阅 [Sony 技术说明](https://pro.sony/s3/cms-static-content/uploadfile/06/1237494271406.pdf) 和 [Colour 的 Sony 色域资料](https://colour.readthedocs.io/en/v0.3.8/colour.models.rgb.dataset.sony.html)。
- 时间轴的每个输入文件是同宽高、25p、无内嵌音轨、逐帧对应的单段画面。跨文件剪辑、文字和单独音轨由工程保留。源片内有硬切时先拆段。first 是相机原片从 0 开始的**帧号**，stride 取 2 为正常速度，1 为 50p 逐帧按 25p 播放。50p 的 12 秒位置对应 first 600。
- 模型采用 [MediaPipe Selfie Multiclass](https://huggingface.co/litert-community/MediaPipe-ImageSegmenter-Selfie-Multiclass) 的 [ONNX 转换](https://huggingface.co/senty-au/selfie_multiclass_256x256-ONNX/tree/6db8421a7150ac20558f2c24675078eb3a1a04d0)。实测 onnx/model.onnx 的 SHA-256 为 `35ec1ecd9ee7f85073c99c00020b7f6751b69506eeacf683bc8665f6117f85b0`。输入为 NHWC RGB 浮点 0 至 1，输出是 6 类 logits，需做 softmax。另备 OpenCV YuNet 人脸检测 ONNX。命令不会自动下载模型或上传镜头。

## 清单与命令

将清单保存在任务的 02-work 下。下面的路径、参考秒数、素材 ID 和参数为示例。模型和原片用本机路径。每个 look 对应一组灯光条件，多个 take 可复用。

```json
{
  "version": 1,
  "camera": "slog3-sgamut3cine-422-full",
  "reference": "D:/media/ref.mp4",
  "model": "D:/workspace/tasks/example/02-work/selfie.onnx",
  "faceModel": "D:/workspace/tasks/example/02-work/yunet.onnx",
  "looks": {
    "interview": {
      "references": [45.2, 62.4],
      "exposure": 1.05,
      "balance": [1.0, 1.02, 1.06],
      "saturation": 1.02,
      "yellowBalance": 0.1,
      "grain": 0.6,
      "skin": {"mids": 0.012, "highlights": -0.04, "saturation": 0.96},
      "clothes": {"shadows": 0.025},
      "environment": {"shadows": 0.032, "warmth": -0.002}
    }
  },
  "assets": {
    "angle1": {"path":"D:/media/cam.MP4","first":600,"stride":2,"look":"interview","peopleBounds":[0.2,0.0,0.72,1.0]}
  }
}
```

```powershell
python -m motionforge version "任务ID/versions/精剪" --create "分区调色"
python -m motionforge grade "任务ID/versions/分区调色" --finish "tasks/任务ID/02-work/finish.json"
$plan = "tasks/任务ID/02-work/grading/分区调色/分析目录/plan.json"
python -m motionforge grade "任务ID/versions/分区调色" --apply $plan
python -m motionforge grade "任务ID/versions/分区调色" --audit $plan
```

1. 先看实拍和参考的代表画面，明确主体、光线和相似景别。Agent 在清单中写出创作选择。参考帧提供光影目标和回归检查，程序不会从红墙推断室内该涂成红色。检查 preview.jpg、源帧位置和配置后再应用。分析预测使用单帧遮罩，最终以 tracked mask 和编码回读为准。
2. 默认用工程的同名素材做人像遮罩和对照输入。重做时优先从调色前的命名版本创建新版本。也可用 take 的 `plate` 指定 project 内已验证同内容同剪口的 SDR 素材相对路径。原片只读，文件变动检测用长度、修改时间与头中尾各约 1 MiB 的采样摘要。模型与 SDR 底片用完整摘要。
3. 写入前先解码回读，验证帧数、帧率、分辨率、时间戳、输出标签、画面边缘相关度、编码误差、高光和[人脸及框外光影](agent-grading.md)。边缘相关度要求至少 0.72，缩小帧 RGB 平均绝对误差至多 4 个 8 位级，近白像素比例增量低于 1 个百分点。任一项退化会保留整批旧引用，查看 camera-*/report.json 和 verified.jpg。退出码 2 且有 failed 表示未写入工程。修改清单、重新分析后，应用时可追加 `--resume "上轮未发布的报告路径"`。只考虑同版本、输入和参数一致且上次通过的文件，并重新计算采样预测和解码验收。
4. 在 Studio 看同一剪口几秒内的运动和色彩变化。HEVC 原件用于工程，浏览器可走 H.264 预览代理。还需用 validate、contact-sheet 和原件回读检查，代理不能用于鉴定原片量化精度。

## 变换与限制

S-Log3 还原至线性光，95 码值映射到 0，420 映射到 18% 灰。exposure 是线性增益，balance 为 RGB 乘数。由 S-Gamut3.Cine 的 D65 原色变换至 BT.709，使用自定义单调曲线压缩高光、控制明暗色偏。生成 65³ 浮点 3D LUT，由 GPU 三线性插值。最终输出 BT.709 限幅 10 位 4:2:0，色度降采样，不能替代 4:2:2 归档原件。

皮肤包含脸和裸露肢体，衣物、背景另设参数。头发与其他物品保留基础变换。shadows、mids、highlights 为显示域软权重亮度偏移，warmth 改变红蓝平衡，saturation 默认为 1。grain 为 8 位量纲的峰峰值，逐帧确定性变化。每四帧推理一次，以双向光流插值。遮罩为 256×144 的柔边控制信号，适合 16:9 小幅调光，无法精准抠发丝。侧身、遮挡、反光和远处小脸可能误分。固定机位可用 peopleBounds 限定人物范围，顺序为左、上、右、下，0 到 1，有柔边。使用前要看完整动作范围。遮罩缓存位于 project/.cache/grading-mattes，每千帧约 106 MiB，可重建。

