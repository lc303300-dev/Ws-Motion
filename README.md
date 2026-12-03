# MotionForge

MotionForge 在 Windows 上用 `spec.json` 驱动 Skia 渲染、Studio Lite 和原生 After Effects 工程。项目使用 Python 3.11、FFmpeg 和浏览器原生模块，画布渲染、编码和验帧均在本地运行。

## 启动

在仓库根目录运行 PowerShell。FFmpeg 和 FFprobe 需能从 `PATH` 调用。

```powershell
$env:PYTHONUTF8 = '1'
& 'C:/Users/A/AppData/Local/Programs/Python/Python311/python.exe' -m venv .venv
& ./.venv/Scripts/python.exe -m pip install -e .
& ./.venv/Scripts/python.exe scripts/make_golden.py
& ./.venv/Scripts/python.exe -m motionforge studio tasks/golden/project
```

Studio 地址为 `http://127.0.0.1:8765`。在画布点选图层后可拖移、缩放和旋转，按 Shift 等比缩放。双击文字原地编辑，Ctrl+Enter 保存。时间轴支持拖动播放头、入出点和关键帧。空格启动或暂停带分轨音频的 RAM 预览。

## 本地 CLI

```powershell
$py = './.venv/Scripts/python.exe'
& $py -m motionforge validate tasks/golden/project
& $py -m motionforge render tasks/golden/project --format mp4
& $py -m motionforge render tasks/golden/project --format mov
& $py -m motionforge render tasks/golden/project --format webm
& $py -m motionforge verify tasks/golden/04-deliver/motion.mp4 --project tasks/golden/project
& $py -m motionforge export-ae tasks/golden/project --verify
& $py -m motionforge inspire --query '地图 科技' --top 5
```

AE 脚本模式在空闲的独立本机 After Effects 进程中启动。默认优先 AE 2025，可用 `MOTIONFORGE_AE_SUPPORT` 指向该安装的 `Support Files`。导出包在任务的 `04-deliver/after-effects/`，内含 AEP、同目录素材、原生图层审计及可选八点实拍报告。

## 资料迁移和片级批导

```powershell
& $py -m motionforge extract ai 'D:/design/slides.ai' --pages-spec 'D:/design/extracted/pages.spec.json' --animate -o tasks/slides
& $py -m motionforge extract pdf 'D:/design/poster.pdf' --page 1 --width 1440 -o tasks/poster/project
& $py -m motionforge extract psd 'D:/design/poster.psd' -o tasks/poster/02-work
& $py -m motionforge batch tasks/slides tasks/poster/project --workers 3 -o tasks/poster/04-deliver/batch
```

PDF 兼容的 `.ai` 可直接从内嵌画板提取。有旧 `pages.spec.json` 时可一并迁移实测文字坐标、可用的分层图形与字体。PDF 工程保存矩阵与字形轨迹，复杂绘制保留为底图与原始文字墨迹，改字继续使用原行起点及完整字体回退。旧输入路径按只读使用。

## 工作区验收

- [Phase 0 环境与探针](probes/phase0/README.md)
- [Phase 1–5 本机验收报告](ACCEPTANCE.md)
- [任务台账](TASKS.md) 和 [接力规范](AGENTS.md)
- [分镜索引与配方来源](knowledge/NOTICE.md)
