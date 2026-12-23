---
name: wsmotion-studio
description: >-
  Start video editing and source indexing (剪辑开工、素材预读、索引交接).
  Prepare new videos from scripts, storyboards or production packs, including
  即梦视频、动态底图、逐镜提示词编写与审稿. Agent-first MotionForge workflow:
  handoff/spec summaries, wsmotion_cut incremental edits, validate, windowed
  Skia contact-sheet review without a browser, API pool management, and
  Studio Lite background delivery.
whenToUse: >-
  Start at video intake, including packages with existing prompts and direct Dreamina CLI use.
  Load when a task touches a MotionForge project under tasks/, asks for a motion
  breakdown, validates/reviews/delivers a spec.json project, or manages Studio
  Lite or the workspace API pool.
---

# Ws-Motion Agent 主导工作流

硬红线（UTF-8、100 积分上限、Seedance 2.6 Flash 720p、免费 60 fps 补帧、制作前问答、单任务版本、画布 1920 偶数 / 25 fps）以仓库 `AGENTS.md` 为准；完整细则按需读 `knowledge/guides/production-workflow.md`。**常规制片严禁开浏览器。**

## 即梦制作包开工检查

涉及即梦视频或动态底图（即使已有逐镜提示词）时，在首次审稿、改稿或上传报价前：

1. 在仓库根目录执行 `python -m motionforge dreamina-guides ad`（人物戏用 `drama`，补拍加 `pickup`，可组合）；若输出截断分段补读。
2. 对照原图和动作逐镜复核，在任务 brief 记录实际读完的分册和审过镜号。
3. 用 `python -m motionforge dreamina-prompt` 离线预览单镜成稿。模板仅供阅读，严禁直接提交。

## 极简 Token 读写与验帧闭环

1. **接手与大纲（禁整文件读大 `spec.json`）**：续作先跑 `python -m motionforge handoff "项目名称" --compact`；离线探查用 `python -m motionforge spec <工程> --summary`（可加 `--group`/`--track`/`--type`/`--range`/`--fields`/`--assets`），离线校验写入用 `python -m motionforge edit <工程> --dry-run`。
2. **原生剪辑（MCP `wsmotion_cut` / CLI `python -m motionforge cut`）**：先 `{"action":"inspect","summary":true}` 拿大纲与 `revision`，再按 `target:{group,track,type,range,at,search}`、`fields:[...]` 或 `limit/offset` 精查；用 `edit` + `revision` + `dryRun:true` 试算后提交（支持 `shift`、`addLayer`、`clone`、`addAudio`、`setMeta`）。详表见 `knowledge/guides/agent-cut-workspace.md`。
3. **校验与窗口拼图（零浏览器）**：调用 `wsmotion_project_validate`（检查 `fontWarnings` 为空）和 `wsmotion_project_contact_sheet`（局部修改传 `start`/`end` 缩小窗口，默认 `maxEdge: 1536` 控制看图 Token）；任意参考片抽帧用 `python -m motionforge frames <视频> --start/--end`。灵感检索先用 `inspire --query "..." --brief`，命中后再用 `--id <ID>` 取全表。
4. **交付 Studio Lite**：调用 `wsmotion_studio_start`（或 `studio --detach`），确认 `apiReady: true` 后把实际 URL 交给用户。端口 `8765` 若在 Windows TCP 排除区间，先查 `netsh interface ipv4 show excludedportrange protocol=tcp` 再传备用 `port`（如 `18765`）。热重启/状态/停止分别用 `wsmotion_studio_restart`、`wsmotion_studio_status`（默认返回最近 20 个工程）、`wsmotion_studio_stop`。

## 专项流程路由

- **参考视频 + PDF 复刻**：读 `knowledge/guides/复刻指导-全模态输入规范.md`，新片仍须先过制作前问答。
- **剪辑开工与素材索引**：按 `VIDEO-INDEX.md` 执行 `python scripts/video_index.py intake "<素材根目录>" --mode visual|dialogue|mixed`；缺索引转交 DSH 或轻量模型窗口。
- **实拍访谈与剪映交接**：读 `knowledge/guides/interview-edit.md`；锁剪后跑 `python -m motionforge interview <spec>`（仅授权时加 `--jianying`）。
- **参考调色与 S-Log3 分区**：读 `knowledge/guides/agent-grading.md` 与 `knowledge/guides/camera-grading.md`。
- **首尾帧串联与接点修复**：读 `knowledge/guides/首尾帧串联.md`。
- **AI 神经增强与 GPU 验收**：读 `WINDOWS-DEPLOYMENT.md`，检查 `/api/neural/setup` 或 `/api/three/dlss5` 并跑 `scripts/dlss5/verify.py`。

## 生成式 AI 提示词

按 `knowledge/guides/dreamina-prompts.md` 及对应分册（`drama`/`ad`/`pickup`）写作与复核，用【画面】【表演与对白】等抬头分段，末尾【声音】统领备注（默认「备注：仅生成音效，不生成音乐」；静音改「备注：不生成音效，不生成音乐」）。

## 工作区 API 池

- 确认生成 BGM 用 `python -m motionforge music <任务目录> --prompt "..."`（Atlas Cloud Suno Chirp 纯器乐，核对 `https://www.atlascloud.ai/docs/models/audio`）。
- `wsmotion_api_settings_read` 查看 API 池，每次调用前确认对应配置的 enabled 和 available 均为 true。关闭时请用户在设置中开启，不自行授权或绕行。更新工具支持 save、test、delete，测试仅限已开启的服务。需要手填 Key 时引导打开 `<Studio URL>/settings`。

## 禁区

- 普通制片、改 `spec.json` 或查参考禁止唤起浏览器子代理；仅改 `motionforge/studio/web/` 前端代码或排查 UI Bug 时允许。
- 严禁把 API Key 写入对话、提示词、工程文件或日志。
