# 冻结批次的运镜复核

开发端先按[视频参考研究](reference-study.md)登记授权本地视频并冻结批次。选好单镜头窗口后，在同一批次目录 `outputs/reference-studies/B02/` 新建私有的 `camera-windows.json`。只列本次要研究的片号，保留冻结计划。以下时间和框仅作格式示例。

```json
{
  "version": 1,
  "batch": "B02",
  "items": {
    "B02-0001": [
      {"start": 0.8, "end": 2.2},
      {"start": 4, "end": 6, "subject": [0.3, 0.2, 0.2, 0.5], "exclude": [0, 0.9, 1, 0.1], "focalWidth": 1.2}
    ]
  }
}
```

按第一路视频的起始显示时间戳计秒，含起点、不含终点，每窗 0.25–12 秒。可选的 `subject` 与 `exclude` 分别表示首帧主体框和固定排除区，按显示画面的左、上、宽、高归一化。已知有效焦距时才填 `focalWidth`，单位为画面宽度。窗口内只收这些参数。

```powershell
.venv\Scripts\python.exe -X utf8 scripts/reference_camera.py B02 --only B02-0001
.venv\Scripts\python.exe -X utf8 scripts/reference_camera.py B02
```

省略 `--only` 会处理窗口表里的全部片号。每次先核冻结摘要，每个选中片号只读首个登记副本，核对大小及 SHA-256。全库变动另用 `reference_study.py check B02` 核验。拒绝远程路径、链接和重解析点。原片旁的工程路径仅作内存参数。工具逐窗调用[本地分析接口](../../motionforge/studio/camera_analysis.py)，每窗最多解码 1536 帧、采样 240 帧，分析长边至多 480 像素。

每片完成即更新本工具的 `camera-results/<片号>.json`，保留当前各窗参数和原始测量结果。来源摘要、窗口参数、引擎代码和主要依赖版本一致时复用已完成窗口。失败、离线或解码异常下次重试。独立上下文可按片分工，避免同时改同一份结果。批次外不分发这些私有文件。

标准输出只含数量。`clips` 按片计，`measured`、`inconclusive`、`failed` 按窗口计，`reused` 已计入对应状态。退出码 0 仍可能有不确定窗口，应查看 `reason`、`code` 和实际采样时间。退出码 1 表示有失败项，按 `source`、`invalidWindow` 或 `analysis` 排查。退出码 2 时核对冻结文件、片号、窗口格式及目录权限。屏幕运动不能单独确认相机的物理运动，主体跟踪或几何估计也可能各自证据不足。分析结果不自动进入经验库。
