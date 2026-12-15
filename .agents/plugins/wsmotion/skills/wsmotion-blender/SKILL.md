---
name: wsmotion-blender
description: 在 WsMotion 工作区使用原生 Blender 和 bpy 制作或修改三维镜头，检查 .blend 场景，查本机节点与 API，做多视角预览、动画连续性诊断、修正复验及成品回填。适用于指定 Blender、Cycles、几何节点或已有 Blender 工程的任务。
---

# 原生 Blender 镜头制作

从仓库根目录工作，分发版可按 WSMOTION_ROOT 定位。沿用 AGENTS.md 的任务边界、授权与交付规则。命令详见根目录 BLENDER.md。保持原生工程的编辑能力，制作方法由镜头决定。仅在需要合成时交给 Studio 成品媒体。

## 按镜头取用经验

只读取与任务有关的仓库资料。

- 建筑、产品造型和近景细节用 `knowledge/guides/blender/modeling.md`。
- PBR、灯光、反射、色彩管理与合成用 `knowledge/guides/blender/lookdev.md`。
- 写实资产按 BLENDER.md 的 Fab 章节执行。先用 `blender fab search` 查本地，缺少时 `blender fab cloud` 搜索、看缩略图，核实 owned。用 `blender fab files` 核对体积，`blender fab fetch` 仅下载已持有的所需格式与精度。通过后台接口完成，不操控桌面下载。授权失效时让用户在 fab login 独立窗口登录。勿分享会话目录。用 `fab stage` 选变体和 LOD，复制到任务内后用 fab_native 导入。无 Fab 时继续原生制作。
- 几何节点、粒子、布料、流体与缓存用 `knowledge/guides/blender/procedural.md`。
- 分镜、运镜、动作、剪辑和动态验收用 `knowledge/guides/blender/camera.md`。
- 遇到历史问题或记录可复用经验时用 `knowledge/guides/blender/lessons.md`。
- 长任务用 `workflow` 保存阶段与复验记录，历史摄影机和多视角测量用 `match`。先读 `knowledge/guides/blender/workflow.md`，也可按需用其中的 optics 摄影与材质、landmarks 标点跟踪、performance 骨架关键帧和人群工具。接续前读状态、检查旧进程与输入版本，仅运行已核实的本地脚本。
- 地理数据按 BLENDER.md 的 `geo-raw` 或 `geo` 核对覆盖与插值。错缝排布、共享网格、材质、分块精度和断点续渲按需用 `motionforge.blender.native`。多层 EXR 可先用 `passes` 检查。
- 阅读 review 的 checks 和同条件复验的 issueChanges。需要水平接地检查时同时传 --subject 和 --ground-z。逐项看原图确认再修正，保留有意的明暗和构图。

## 工作方式

1. 先确定画面中必须看见什么、什么可以被遮挡、哪个时刻最容易出错。接手工程先用 `blender inspect` 看场景、依赖、相机和动作，按需用 `blender api` 查询本机 RNA。原始文件只读，在任务的 02-work/blender 保存可重跑脚本及分版工程。仅执行可信代码。
2. 用 `python -m motionforge blender run --work <目录> -- -b -P build.py` 或加载既有工程，用原生 bpy 编辑。脚本内保存新版本，保留链接和缓存关系。先验证空间、节奏和主光，再投入细节。无界面不支持的扩展按原生需求使用 Blender 窗口。
3. 用 `blender review` 选起止、动作极值、接触、遮挡和切换前后的帧，必要时加正交视角。直接打开拼图和问题帧。把视觉问题定位到对象、节点、灯具或相机，结合数值证据修改源工程。用同帧同视角 `--previous` 复验，保留更符合目标的版本。仅在检查发现问题时继续迭代。普通镜头不强制跑所有检查。
4. 正式渲染前从保存的工程重新打开抽帧。对实际视频用 `blender motion` 找可疑帧，再看相邻帧和整段节奏，区分设计停顿与意外卡帧。技术完整性由 `blender receive` 或 `verify` 核对。确认透明、音频和输出规格。仅在用户要求入轨或任务确实需要时指定 `--project`。
5. 在任务内记录版本、镜头时间、证据、修正和复验结果。保留脚本、依赖、可编辑源工程及授权的交付格式。报告实测范围和未检查项。
