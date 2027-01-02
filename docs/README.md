# MotionForge 文档导航

双击根目录的 `studio-quick.bat` 启动或复用 Studio。需要看实时日志时用 `start-studio.bat`。工程、素材和各版交付物都在 [tasks](../tasks/) 下，命令示例默认从仓库根目录运行。

## 按工作查找

| 要做什么 | 从这里开始 |
| --- | --- |
| 打开项目、切换版本、连接 Agent 或导出 | [使用说明](../README.md) · [工作区查询](../knowledge/guides/workspace-agent.md) |
| 接手项目、选镜和剪辑 | [制作流程](../knowledge/guides/production-workflow.md) · [素材索引](studio/VIDEO-INDEX.md) · [剪辑工作区](../knowledge/guides/agent-cut-workspace.md) |
| 动画、关键帧和分层 AEP | [动效制作](../knowledge/guides/motion-authoring.md) · [预览与 AE 支持](studio/ANIMATION-SUPPORT.md) |
| 调色和增强 | [参考片调色](../knowledge/guides/agent-grading.md) · [神经渲染](studio/NEURAL-RENDERING.md) |
| 三维制作 | [三维工作室](studio/THREE-STUDIO.md) · [Blender](studio/BLENDER.md) · [Cinema](studio/CINEMA.md) |
| 本机部署和台账 | [Windows 安装](../WINDOWS-DEPLOYMENT.md) · [OAR](operations/OAR-DEPLOYMENT.md) · [任务台账](../TASKS.md) · [空白模板](operations/TASKS.template.md) |
| 开发和维护 | [架构](../architecture_blueprint.md) · [开发与制作规范](../AGENT-WORKFLOWS.md) · [视频参考研究](engineering/reference-study.md) · [性能与验收](engineering/performance.md) · [回归测试](../tests/) |
| WsData归档 | [归档命令与使用说明](engineering/wsdata/local.md) · [WsData 1.0 规范](engineering/wsdata/README.md) · [本机模拟报告](engineering/wsdata/pilot.md) · [核心数据示例](engineering/wsdata/example.json) |

## 目录分工

- `tasks/<任务>/` 保存制作资料。`project/` 放主工程、`spec.v-*.json` 命名版本及共享素材，`02-work/` 放过程资料，`04-deliver/` 放交付。`tasks/_trash/projects/` 存放项目回收站和恢复记录，`tasks/_archive/` 存放归档。`outputs/` 单独存放工作区报告和临时输出。
- `knowledge/guides/` 收录制作步骤，`docs/studio/` 收录各模块说明，`docs/operations/` 存放部署资料与模板。
- `motionforge/` 是引擎和 Studio，`scripts/` 是工具与验收脚本，`tests/` 是自动回归，`scripts/probes/` 存放早期环境探测脚本。`fonts/`、`plugins/`、`dsh/` 和 `WsMusic/` 分别保留字体、插件与本机集成。
- `.venv/` 和 `.motionforge/` 分别保存 Python 环境与本机工作状态。隐藏目录中可能有设置、缓存或未归档的工作资料。

## 历史记录

这些文件保留各自验收时的结论。当前行为以功能手册和回归测试为准。

[早期验收](history/ACCEPTANCE.md) · [AE 交换差异](history/AE-INTEROP-GAPS.md) · [动画字段审计](history/ANIMATABLE-FIELDS-AUDIT.md) · [部署问题](history/DEPLOYMENT-ISSUES.md) · [动效复盘](history/MOTION-REVIEW.md)
