---
name: wsmotion-studio
description: MotionForge 制片、短剧模式、逐镜制作决策、剪辑、素材索引、即梦提示词与验收。单纯启动或查状态直接用 MCP。
---

只打开 Studio 用一次 `wsmotion_studio_start`，apiReady 为真即返回 url。无需预查、读工程或开浏览器。

新片获答或续作 handoff 后，新增或改动作按 knowledge/guides/shot-plan.md 跑 shot-plan。尊重判断，效果优先：绝不为省积分用后期硬凑，超额暂停问用户；好素材与精准包装留给 Motion。

制作前遵守根目录 AGENTS.md 和 AGENT-WORKFLOWS.md。先走新片问答或续作 handoff，选镜前运行 video_index.py intake。即梦审稿、改稿或提交前先执行 `python -m motionforge dreamina-guides ad`（人物 drama，补拍 pickup），按专项规范检查授权、额度和提示词。不得泄露密钥。

跨模块优先用 wsmotion_workspace 按 area、path、fields 查动效、三维、调色、音频、素材、审核和导出等。复查传 since，大报告用 report 和 resultId。

剪辑先 inspect summary:true，再按稳定 ID 定向查询，dryRun 后提交。拼图限定改动时间窗。仅操作现有页面用 sessions、state、control。按需查 knowledge/guides/agent-cut-workspace.md。
