# Cinema 离线渲染与声音合成

本地 Python 3.11、OpenGL 4.3 和 FFmpeg。普通工程无需安装额外依赖。仅运行可信 Python 场景，脚本具备当前用户的文件读写权限。命令从仓库根目录执行。

```powershell
.venv/Scripts/python.exe -m pip install -e ".[cinema]"
.venv/Scripts/python.exe -m motionforge cinema scripts/cinema_example.py --duration 2 --samples 4 -o tasks/_cache/cinema-example.mp4
.venv/Scripts/python.exe -m motionforge verify tasks/_cache/cinema-example.mp4
.venv/Scripts/python.exe -m unittest tests.test_cinema
```

默认 1920×1080、60 fps、H.264、无声，时间单位为秒。使用 `--codec h264_nvenc` 选择英伟达硬件编码。`--start 12 --duration 2` 对第 12 至 14 秒试渲。输出路径必须为 MP4，已有文件需要显式 `--replace`。FFmpeg 退出正常、分辨率、帧率、帧数、首帧核对后才会发布文件。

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
