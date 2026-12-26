---
name: wsmotion-studio
description: MotionForge 制片、剧情、短剧、剪辑、素材索引、即梦逐镜提示词与验收。启动或查状态用 MCP。
---

仅启动用一次 wsmotion_studio_start，apiReady 真即回 URL，禁预查、读工程或开浏览器。

指南均在 knowledge/guides/。增改动作按 shot-plan.md 跑 shot-plan。效果优先，禁为省积分硬凑，超额先问。独立音频默认用 Sound。

制作前遵守 AGENTS.md 和 AGENT-WORKFLOWS.md。新片获答或续作 handoff，选镜前运行 video_index.py intake。即梦审稿、改稿或提交前先执行 `python -m motionforge dreamina-guides ad`（人物 drama，补拍 pickup），按专项规范检查授权、额度和提示词。不得泄露密钥。

跨模块用 wsmotion_workspace，复查传 since，大报告用 report 和 resultId。动效用 wsmotion_cut 的 animate、keyframe、retimeKeys，motion、rhythm、motionCheck 验收。

剪辑先 inspect summary:true，按稳定 ID 查询，dryRun 后提交。拼图限改动窗。现有页面用 sessions、state、control。见 agent-cut-workspace.md。

剧情画布查 story-canvas.md，用 story 读镜头，storyResult 归位。选片与同步分开，意见不授权生成。
