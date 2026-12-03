# MotionForge 本机验收 · 2026-12-04

工作区根目录 `F:\LiuCan\AI\CK\Ws-Motion`。环境为 Windows、Python 3.11.9、FFmpeg 9.0-full 和 After Effects 25.6x101 中文版。

## Phase 1 · 协议、渲染与质检

- 6 秒黄金工程包含动态视频、斜切相纸与父子级联、虚线路径生长、中文逐字入场、斜向扫光、BGM 和 3 段 SFX。
- 1920×1080、30 fps 的 H.264 实测 25.001 Mbps。180 帧通过全量解码，时间戳异常 0，静止窗 `maxDiff=3`、`px>8=0`，音画时长差 0。该轮渲染 8.415 秒、质检 1.485 秒。
- 1920×1080 ProRes 4444 MOV 与 VP9 Alpha WebM 渲染分别为 **8.802 秒**与 **8.196 秒**，均通过 180 帧全量解码及静止窗校验。含实际半透明像素的独立样本中，两种编码的 Alpha 最大误差均为 1，黑白底合成 RGB 误差 P99 最大为 4.11。

[黄金 MP4 质检](tasks/golden/04-deliver/verify-mp4.json) · [MOV 质检](tasks/golden/04-deliver/verify-mov.json) · [WebM 质检](tasks/golden/04-deliver/verify-webm.json)

## Phase 2 · After Effects 原生工程

- AE 实际构建 `0 FAILED`。原生审计确认可编辑文字、Text Animator、Trim Paths、Alpha track matte、分开的 BGM 与 SFX 预合成，属性关键帧个数中位数为 2。
- 中文 TIFF 模板逐点实拍 8 帧。关闭 AE 工作空间转换后，对帧均值 **SSIM 0.98932**，最低 **0.970664**。原始素材以内容哈希命名，收集到 AEP 同层的 `assets/`，与 Skia 共用 `spec.json`。

[黄金 AEP](tasks/golden/04-deliver/after-effects/project.aep) · [工程原生审计](tasks/golden/04-deliver/after-effects/native_audit.txt) · [八点对帧](tasks/golden/04-deliver/after-effects/verify/compare.json)

## Phase 3 · Studio Lite

- 以真实 Edge 浏览器验证本地 SVG 图层拖拽、时间轴关键帧拖动、撤销、重做及双击改字。SVG 重绘延迟 1.1 ms，外部改写 `spec.json` 后在 522 ms 同步完整画面。
- 停手后 PNG 在浏览器画布上的 RGBA 哈希与相同渲染时点的 Skia 输出完全一致。将子集标题改成含「龘」后触发完整字体接管。半分辨率 RAM 预览和本地音轨加载通过。
- 热代理的 WebSocket 半帧端到端往返中位 33.91 ms，最慢 45.34 ms。画布的 SVG 拖拽与后端半帧刷新分开计时。

[Studio 验收数据](tasks/golden/04-deliver/studio-verify.json)

## Phase 4 · 真实源稿与批导

- 真实样本为 `packaging_20261122.pdf` 的两页，以及 `1127 论坛ppt-李教授-定稿.ai` 的八页。Illustrator 同时使用既有 `pages.spec.json` 和已提取图形，PDF 保留图像矩阵与逐字轨迹。
- 三个片级进程批导并全量验收 10 条高清 MP4，耗时 **23.028 秒**，全部通过。编码后静止末帧最大均差 **2.168**，各可测文字行的最大墨迹漂移 **0 px**。两份设计稿的第一页原生 Skia 对照，整页逐像素最大通道差的均值分别为 PDF **0.019**、AI **0.251**。
- 同一 8 页 `.ai`、每页 6 秒、1920×960、30 fps 的本机批导与质检为 **18.262 秒**。旧工作区历史渲染记录为 **211.77 秒**，约 **11.6 倍**。这是同源稿、同分辨率、同帧率和时长的历史对照，两版的动效编排和成片组织有差异。
- 仅使用 `.ai` 内嵌画板的第一页也通过原生图像验收，整页差值均值 0.880、文字行漂移 0 px。Seedance 适配使用本机 834×1112 原片和离线运镜回退，两个分支均通过渲染。

[10 条批导总报](tasks/_cache/phase4/exports-optimized/batch-report.json) · [8 页同源批导](tasks/_cache/phase4/ai-baseline/batch-report.json)

## Phase 5 · 知识库与接力

- 提纯 104 份配方及 Markdown 卡片、287 份分镜，全部分镜含源时间表或 `narrativeStages`。`inspire --query '地图 科技' --top 5` 返回 5 条可检索参考。
- 无聊天历史的 Agent B 仅读取四份接力文件，3 步完成标题和相纸镜头修改并通过校验。其后以真实浏览器输入模拟人工微调，标题右移 **20 px**，路径关键帧推后 **0.2 秒**。
- Studio 分别导出 MP4 与 AEP。MP4 180 帧齐全、音画时长差为 0，AEP 构建 `0 FAILED`、8 点平均 **SSIM 0.988931**。

[交接日志](tasks/20261204-0745-handoff/00-brief.md) · [浏览器操作结果](tasks/20261204-0745-handoff/04-deliver/studio-handoff.json) · [最终 AE 对帧](tasks/20261204-0745-handoff/04-deliver/after-effects/verify/compare.json)
