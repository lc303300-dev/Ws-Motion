# MotionForge 任务台账

实际制作的任务在 `tasks/TASKS.local.md` 登记，首次使用时复制 [本机台账模板](docs/operations/TASKS.template.md)。本机台账与制作目录一起保存在工作区。

按项目名接手时，运行 `python -m motionforge handoff "项目名称"`。项目的常用短名可维护在 `task.json` 的 `aliases` 数组。

## 仓库验收样例

| 状态 | 任务 | 工作目录 | 下一步 |
| --- | --- | --- | --- |
| Agent 测试专用 | 黄金综合片 | [tasks/golden](tasks/golden) | 仅供本地回归测试，Studio 与制作交接隐藏。交互验收使用临时副本。 |
| Agent 测试专用 | 无上下文跨 Agent 接力 | [20261204-0745-handoff](tasks/20261204-0745-handoff/00-brief.md) | Studio 与制作交接隐藏。MP4、AEP 和对帧报告已落盘。 |
