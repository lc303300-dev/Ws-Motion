# MotionForge 任务台账

实际制作的任务在 `tasks/TASKS.local.md` 登记，首次使用时复制 [本机台账模板](TASKS.template.md)。本机台账与制作目录一起保存在工作区。

按项目名接手时，运行 `python -m motionforge handoff "项目名称"`。项目的常用短名可维护在 `task.json` 的 `aliases` 数组。

## 仓库验收样例

| 状态 | 任务 | 工作目录 | 下一步 |
| --- | --- | --- | --- |
| 验收基线 | 黄金综合片 | [tasks/golden](tasks/golden) | 核心、Alpha、AE、Studio 的回归入口 |
| 已验收 | 无上下文跨 Agent 接力 | [20261204-0745-handoff](tasks/20261204-0745-handoff/00-brief.md) | MP4、AEP 和对帧报告已落盘 |
