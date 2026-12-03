# MotionForge 工作区

项目根目录为本仓库。施工顺序和验收标准以用户提供的[架构蓝图](<C:/Users/A/.gemini/antigravity/brain/93b99a63-da60-4dae-ade2-c31e6e6ca1ec/architecture_blueprint.md>)为准，先完整阅读第 0 节。

- 使用 Python 3.11 和原生零构建网页。After Effects 原生构建使用 ExtendScript，调度与验帧使用 Python。项目无 Node.js/npm 依赖。
- `F:/LiuCan/AI/DSH/openmotion-suite/OpenMotionWork` 与 `F:/LiuCan/AI/DSH/openmotion-suite/OpenMotion` 是只读来源。所有新代码、缓存、迁移副本和产物写入本工作区。执行旧脚本前先迁移所需代码并检查其输出目录。
- PowerShell 中多行 Python 写入 `.py` 后执行。文本文件与文本子进程 I/O 显式使用 UTF-8，禁止用 PowerShell 管道改写中文文件。二进制媒体使用原始字节读写。
- Phase 0 复现与实测在 [探针报告](probes/phase0/README.md)。按用户约定，Phase 0 汇报后先进行一次问答，问答结束后开始无人值守的 Phase 1–5。
