# MotionForge 工作区

项目根目录为本仓库。施工顺序和验收标准以用户提供的[架构蓝图](<C:/Users/A/.gemini/antigravity/brain/93b99a63-da60-4dae-ade2-c31e6e6ca1ec/architecture_blueprint.md>)为准，先完整阅读第 0 节。

- 使用 Python 3.11 和原生零构建网页。After Effects 原生构建使用 ExtendScript，调度与验帧使用 Python。项目无 Node.js/npm 依赖。
- `F:/LiuCan/AI/DSH/openmotion-suite/OpenMotionWork` 与 `F:/LiuCan/AI/DSH/openmotion-suite/OpenMotion` 是只读来源。所有新代码、缓存、迁移副本和产物写入本工作区。执行旧脚本前先迁移所需代码并检查其输出目录。
- PowerShell 中多行 Python 写入 `.py` 后执行。文本文件与文本子进程 I/O 显式使用 UTF-8，禁止用 PowerShell 管道改写中文文件。二进制媒体使用原始字节读写。

## 任务与接力

1. 从 `TASKS.md` 找到目标任务，读任务的 `00-brief.md`、`task.json` 和 `project/spec.json`。核对交付件、用户确认过的习惯和任务当前阶段。
2. 工程在任务的 `project/`，引用素材收拢到相对 `assets/`，缓存写入 `.cache/` 或 `tasks/_cache/`。精确版式保留原坐标与 `baseMatrix`，改字通过 FontRegistry 校验完整字体和回退链。
3. 用 `python -m motionforge` 校验、预览和导出，在 `04-deliver/` 保存成片、报告与 AE 工程包。接手时按 spec 与 brief 校验，收工时更新 brief 日志、`task.json` 和台账。

- [本地快速开始](README.md)
- [Phase 0 探针](probes/phase0/README.md)
