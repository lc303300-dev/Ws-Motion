---
name: wsmotion-blender
description: 仅用于用户指定 Blender、已有 .blend 工程或确需 bpy 且已授权的制作。普通三维、厚卡片、透视和投影优先 wsmotion-studio 内置 Three.js。
---

先用 `python -m motionforge workspace settings --path apps` 核实 Blender 授权。关闭时禁止搜索安装、探测或调用，普通三维转内置 THREE-STUDIO。仅用户指定 Blender 或确需其独占能力时提示开启，禁止自授或绕行。仓库根目录工作，分发版用 WSMOTION_ROOT 定位。遵守 AGENTS.md、AGENT-WORKFLOWS.md 和 docs/studio/BLENDER.md。只用原生模式，原件只读，保留可编辑工程。

制作、复原或评审前必读 knowledge/guides/blender/agent-workflow.md，按参考片核对造型、材质、摄影、运动和成片质感。

只查命令用 `python -m motionforge workspace commands --path blender`，查工作文件用 `python -m motionforge workspace blender --project ID`。大报告用 `python -m motionforge workspace report --result-id ID --path 字段`，避免重复渲染。
