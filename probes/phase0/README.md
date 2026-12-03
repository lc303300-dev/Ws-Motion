# MotionForge Phase 0 实测

2026-12-04 在 `F:\LiuCan\AI\CK\Ws-Motion` 执行。四个本机探针均通过，当前检查点为 Phase 0 问答。旧工作区素材仅用于只读取样。

## 环境建仓

- Windows、PowerShell、Intel Core i7-11700（8 核 16 线程）、Python 3.11.9、FFmpeg 9.0-full。
- Git `main`、独立 `.venv`，Python 直接依赖版本见 `pyproject.toml`。安装及 `pip check` 通过。
- 参考蓝图 SHA-256 为 `CB3AEED986D38D0B9FEC9B13F4540038F5FB90BEE55E1611A05ED1559FDAF864`。

## A · Skia 中文文本、仿射矩阵和可变字体

- Noto Sans SC VF、Skia 144.1、uharfbuzz 0.57.0。58 px 的中英混排样本整形出 26 个字形，缺字 0，总行进宽度 990.70 px。HarfBuzz 定位后的 glyph ID 和坐标直接传给 `TextBlobBuilder.allocRunPos`。
- 横向 `1.28×`、纵向 `0.80×` 加双轴斜切通过像素复绘校验。矩阵将 `(100, 50)` 映射到 `(142, 26)`，重复绘制的 RGBA 完全一致。
- 1920×1080，预热 10 帧后测 100 帧。清屏加绘制中位 **3.80 ms**、P95 **4.79 ms**。再加全帧直通 RGBA 读回后为中位 **67.37 ms**、P95 **71.97 ms**，像素与 Skia 快照相同。全画幅透明读回是已量化的性能瓶颈。
- `Typeface.makeClone(FontArguments)` 实测读回 `wght=100/900`。对应墨迹 Alpha 总量为 `1,874,364 / 6,652,005`，行进宽度为 `990.70 / 1059.66 px`。本机优先缓存 Skia 原生克隆，同步给 HarfBuzz 设置字体轴。遇到无法原生克隆的字体时采用按字体 SHA-256 和字重缓存的静态实例。

[A 原始数据](results/A/metrics.json) · [仿射渲染图](results/A/affine.png)

## B · PyAV 顺序解码与全关键帧代理

真实样本为 `shishan-caption-motion` 的 Seedance 2.0 Fast VIP `p04.mp4`，生成记录见旧任务 `03-work/pipeline/video-backgrounds.json`。原片为 834×1112、97 帧、单关键帧。1080×1920 负载样本取自该原片，经缩放和居中裁切重新编码为长 GOP H.264。

| 样本 | 纯解码 fps | 解码至 RGBA fps | 随机到 RGBA P50 | P95 | 最慢 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 原片 834×1112 | 133.81 | 107.30 | 788.84 ms | 1571.97 ms | 1670.03 ms |
| 原片代理 720×960 | 507.51 | 398.29 | 7.86 ms | 11.81 ms | 14.93 ms |
| 派生 1080×1920 | 183.47 | 150.17 | 876.61 ms | 1769.84 ms | 2302.88 ms |
| 派生代理 540×960 | 694.07 | 507.92 | 5.66 ms | 6.54 ms | 10.72 ms |

每条样本随机请求全部 97 帧，目标 PTS 全数命中，两组代理与原片时间戳偏差为 0。耗时覆盖热文件上的 `seek`、解码到目标 PTS 和 RGBA 转换。Studio 的 Skia 合成、JPEG 和 WebSocket 另在 Phase 3 计时。后续高清导出走顺序解码，拖动使用长边 960 px、`-g 1` 的代理，搭配任务级缓存和 120 帧 LRU。

[B 原始数据](results/B/metrics.json)

## C · FFmpeg 管道及直通 Alpha

- Skia 直写 RGBA 缓冲，FFmpeg 从 `pipe:0` 编出 1920×1080、30 fps、60 帧 H.264，视频流实测 **25.003536 Mbps**。写入、编码及封装总耗时 **3.99 秒**。平色区源像素 RGB `(240, 108, 46)`，解码后 `(238, 107, 46)`。
- 640×360、30 fps 透明样本的 ProRes 4444 MOV 和 VP9 WebM 均解出 12 帧。对两条渐层的 66,304 个中间 Alpha 像素，以黑底和白底分别合成，ProRes 最大 RGB 通道误差为 **1 / 1**，VP9 为 **2 / 3**（通道值范围 0–255）。首帧 Alpha 最大误差均为 **1**。
- 将预乘像素当作直通像素的对照组，黑白底最大 RGB 通道误差均为 **61 / 255**。透明导出采用 `Surface.readPixels` 明确请求 `kRGBA_8888` + `kUnpremul_AlphaType`。VP9 的 Alpha 回验使用 `libvpx-vp9` 解码器。

[C 原始数据](results/C/metrics.json) · [黑白底合成对照](results/C/composites.png)，左到右为 Skia、ProRes、VP9。

## D · After Effects 25 中文渲染

- `AfterFX.exe` 与 `aerender.exe` 均在 `C:\Program Files\Adobe\Adobe After Effects 2025\Support Files\`。
- `AfterFX.exe -r` 实际创建并保存探针 AEP，返回 `25.6x101` 与 `zh_CN`。在 ExtendScript 内将 `H.264 - 匹配渲染设置 - 15 Mbps` 写入项目渲染队列。
- `aerender -project <aep> -rqindex 1` 实际输出 320×180 H.264，12 帧逐帧可解码。冷启动建工程约 **33.09 秒**，渲染约 **18.30 秒**。Phase 2 可实测沿用队列索引，避免依赖命令行传递中文模板名。

[D 原始数据及产物路径](results/D/metrics.json)

## 在 PowerShell 中复现

```powershell
$env:PYTHONUTF8 = '1'
& 'C:/Users/A/AppData/Local/Programs/Python/Python311/python.exe' -m venv .venv
& ./.venv/Scripts/python.exe -m pip install -e .
& ./.venv/Scripts/python.exe -m pip check
& ./.venv/Scripts/python.exe probes/phase0/probe_a_text.py
$seedanceClip = 'F:/LiuCan/AI/DSH/openmotion-suite/OpenMotionWork/tasks/20261204-0342-shishan-caption-motion/03-work/pipeline/video-backgrounds/p04.mp4'
& ./.venv/Scripts/python.exe probes/phase0/probe_b_pyav.py $seedanceClip
& ./.venv/Scripts/python.exe probes/phase0/probe_c_ffmpeg.py
& ./.venv/Scripts/python.exe probes/phase0/probe_d_ae.py
```

探针 D 在 AE 冷启动状态运行，避免占用用户已打开的工程。每项运行结果保存在 `probes/phase0/results/`，脚本以退出码报告通过或失败。
