# Cinema 离线渲染与声音合成

本地 Python 3.11、OpenGL 4.3 和 FFmpeg。普通工程无需安装额外依赖。仅运行可信 Python 场景，脚本具备当前用户的文件读写权限。命令从仓库根目录执行。

```powershell
.venv/Scripts/python.exe -m pip install -e ".[cinema]"
.venv/Scripts/python.exe -m motionforge cinema scripts/cinema_example.py --duration 2 --samples 4 -o tasks/_cache/cinema-example.mp4
.venv/Scripts/python.exe -m motionforge verify tasks/_cache/cinema-example.mp4
.venv/Scripts/python.exe -m unittest tests.test_cinema
```

默认 1920×1080、25 fps、H.264、无声，时间单位为秒。使用 `--codec h264_nvenc` 选择英伟达硬件编码。`--start 12 --duration 2` 对第 12 至 14 秒试渲。输出路径必须为 MP4，已有文件需要显式 `--replace`。FFmpeg 退出正常、分辨率、帧率、帧数、首帧核对后才会发布文件。

## 品牌动效预设

从奕尚 V04 提炼的四种镜头。每个镜头用一个 UTF-8 JSON 文件描述，可替换素材和节拍。先运行示例，在 `tasks/_cache/cinema-brand/` 查看横竖屏拼图、四份配置和程序生成的示例素材。示例不读取客户工程。重新运行会刷新示例文件，制作时请把所需配置和素材复制到任务的 `02-work/` 下再改。

```powershell
.venv/Scripts/python.exe -m scripts.cinema_brand_example
.venv/Scripts/python.exe -m scripts.cinema_brand_example --portrait
.venv/Scripts/python.exe -m scripts.cinema_brand_example --preset tasks/_cache/cinema-brand/roll.json
.venv/Scripts/python.exe -m unittest tests.test_cinema tests.test_cinema_brand
```

`--preset` 可指向自己的 JSON，支持叠加 `--portrait`。命令按镜头时长抽取四帧，写入同一缓存目录的 `<配置名>-landscape.jpg` 或 `<配置名>-portrait.jpg`，保留输入文件。素材路径以 JSON 所在目录为起点，只能引用本目录和子目录。

| effect | 素材 | 动作与调节 |
| --- | --- | --- |
| `metal` | `logo` | 从轮廓生成带倒角的立体标志，旋转后正面对镜头。透明 PNG 使用透明度，完全不透明的图用黑底亮色轮廓。 |
| `roll` | `cards` | 三排海报交错加速，刹停后推近中排。`travel` 控制中排移动格数，默认 16。`land` 指定停在中心的海报，从 0 开始。 |
| `pulse` | `music`，可选 `background` | 从音乐文件的 `audioStart` 秒开始，每 10 毫秒测量一次响度变化，用它驱动光环。`bpm` 单独控制镜头节拍，需手动设置。 |
| `assemble` | `cards` 和 `logo` | 海报穿过镜头后聚成标志。`seed` 固定飞行轨迹，默认 442。`density` 控制网格密度，默认 120，可设 32 至 320。细笔画可提高密度。 |

两种海报镜头均接收 1 至 128 张图片，按 `cardAspect`（宽除以高，默认 0.5）居中裁切。共用 `accent` 设置主色，`intensity` 调节运动强度，范围 0 至 1.5。镜头时长为 `beats × 60 / bpm` 秒，默认 8 拍、120 BPM，即 4 秒。例如，让第三张海报落在正中可用这份配置。

```json
{
  "effect": "roll",
  "cards": ["study0.png", "study1.png", "study2.png", "study3.png", "study4.png", "study5.png"],
  "bpm": 120, "beats": 8, "travel": 16, "land": 2,
  "cardAspect": 0.5, "accent": "#F9B23B", "intensity": 1
}
```

### 剪辑与验收

- 先找音乐重拍，再定镜头入点。把 `audioStart` 对到该入点在原曲中的位置。跳到镜头中段复查时，`--start` 按镜头内时间计，保留原来的 `audioStart`。声音提前结束时，剩余部分按静音处理。
- 海报在镜头约 73% 处达到最高速度，约 86.5% 处停下。要把刹停卡在重拍上，从重拍往前数 `0.865 × 镜头时长`。高速段先试 `--samples 8 --shutter 0.32`，查看海报边缘、文字拖影和最后居中的作品。
- 重组时先固定种子，在 75% 处看海报疏密，末帧核对标志方向、留白与细笔画。相同配置按绝对时间计算，补渲时可直接跳到目标位置。
- 需要离线底片时，`motionforge cinema` 接收上述 JSON。`--duration` 只决定截取长度，完整镜头需填入计算出的秒数。输出为无声视频，放入任务的 `project/assets/` 后在 Studio Lite 合成。配乐和文案分轨保留，调整着色器参数需修改 JSON 并重新渲染。

## 镜头接口

把场景与 GLSL 源文件放在任务的 `02-work/` 中。Python 场景提供 `setup(stage)`，返回接受绝对时间秒数的绘制函数。通过 `Path(__file__).resolve().parent` 定位同目录文件。按时间求值并固定随机种子，确保从任意入点渲染时姿态一致。

- `stage.ctx` 是独立 ModernGL 上下文。每次调用绘制函数时，主 HDR 缓冲和深度已清空。按需开启深度测试、设置混合方式、绑定贴图。纹理单元 0、1 会被后处理复用。
- `stage.mesh(vertex, fragment, cols, rows)` 提供索引 UV 网格。顶点入口为 `in vec2 st`。按 UV、时间与 `gl_InstanceID` 求曲面及姿态，通过 `.render(instances=N)` 批量绘制。可用于变形翼面、丝带、花瓣及群集。
- `stage.particles(vertex, fragment, count=150000, seed=1)` 提供 `in vec4 rand4`。用 `gl.POINTS` 渲染，在着色器中计算轨迹、点大小和颜色。
- `with stage.nested("portal") as target:` 中绘制内景。退出时恢复外层目标并生成多级纹理。用 `target.color.use(4)` 绑定后在外景采样。内外层分别设置自己的深度和混合状态。不同递归层使用不同的固定名称，避免反复分配。
- `stage.fx` 控制曝光 exposure、光晕 bloom、景深 aperture 和 focus、色散 dispersion、颗粒 grain、全局叠加光 flare。使用标准透视深度，按投影设置 nearZ、farZ。背景深度为 1。在线性空间写入 HDR，输出已做色调映射和伽马处理。
- `--samples 8 --shutter 0.46` 在帧中心前后采样 8 次，曝光时长为帧间隔的 46%。将 `stage.jitter` 加到归一化设备坐标，在裁剪空间写为 `gl_Position.xy += jitter * gl_Position.w`。只需空间抗锯齿时用 `--shutter 0`。

## 配乐与拟音

```python
from pathlib import Path
from motionforge.cinema.score import Score

music = Score(2, seed=11)
music.note(0., 62, 1.9, .35, "harp", -.25)
music.note(.42, 69, 1.5, .2, "bow", .25)
music.swell(.16, 1.6, .04)
music.impact(.81, .22)
music.room(2.5, .23)
music.write(Path("tasks/_cache/example.wav"))
```

`note` 接受起点、MIDI 音高、时长、电平、声部及声像。内置 harp、glass、bass、bow、air。自定义波形用 `put` 加入。声音为程序化合成，可通过 `room` 加入卷积混响。每条轨独立生成 48 kHz 双声道 WAV，再按事件时间与影像对齐。

## Studio 与交付

将已渲染镜头、音乐和拟音放入 `project/assets/`，在 `spec.json` 引用 video 和 audio 素材，分组并添加可编辑文字。使用常规 validate、contact-sheet、Studio 与 verify 流程。Studio 可调整剪辑和音量。修改几何或相机要重新执行场景脚本。Cinema 当前输出烘焙画面，不携带 Three.js 的 AE 摄像机快照。
