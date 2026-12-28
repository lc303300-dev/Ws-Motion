---
name: wsmotion-blender
description: 在 WsMotion 中用原生 Blender 制作、复原、修改或评审三维镜头。适用于参考片质感分析、资产与工具选择、造型材质、摄影动画、已有 .blend 工程、渲染与验帧。
---

从仓库根目录工作，分发版用 WSMOTION_ROOT 定位。遵守 AGENTS.md、AGENT-WORKFLOWS.md 和 docs/studio/BLENDER.md。先用 `python -m motionforge workspace settings --path apps` 核实 Studio 已开启 Blender，未开启请用户开启，禁止自行授权或绕行。只用原生模式，原件只读，保留可编辑工程。

制作、复原或评审前必读 knowledge/guides/blender/agent-workflow.md，按参考片核对造型、材质、摄影、运动和成片质感。

只查命令用 `python -m motionforge workspace commands --path blender`，查工作文件用 `python -m motionforge workspace blender --project ID`。大报告用 `python -m motionforge workspace report --result-id ID --path 字段`，避免重复渲染。
