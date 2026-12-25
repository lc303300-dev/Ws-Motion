# MotionForge 专项工作规范

从 AGENTS.md 按任务进入对应章节。下列路径均相对仓库根目录。

- **技术基线**：Python 3.11 + 原生零构建网页 + After Effects ExtendScript（无 Node.js/npm）。`OpenMotionWork` 与 `OpenMotion` 只读；所有新代码、缓存和产物写入本工作区，执行旧脚本前先迁移并检查输出目录。
- **编码红线**：PowerShell 多行 Python 写入 `.py` 再执行；文本文件与子进程显式 UTF-8，禁用 PowerShell 管道改写中文文件；二进制媒体用原始字节读写。
- **AI 神经增强**：用户安装、拉取更新或迁移后，按 [WINDOWS-DEPLOYMENT.md](WINDOWS-DEPLOYMENT.md) 检查 `/api/neural/setup` 或 `neural_setup.status()`；`missing`/`verify`/`verified` 完整处理步骤见 [production-workflow.md](knowledge/guides/production-workflow.md#1-更新后的-ai-神经增强检查)。普通剪辑不依赖此项。

## Token 极简与 Agent 优先

- 跨模块用 wsmotion_workspace 或 python -m motionforge workspace areas，按 path/fields/since/resultId 查。见 [指南](knowledge/guides/workspace-agent.md)。现有页用 sessions/state/control，明确延长选区可用 extend（内置试算）。复查用 inspect 的 ifFingerprint 或 context 的 since。

- **Studio 主要服务于 Agent**。默认通过 MCP、CLI 和本地 API 读取状态、执行操作和验收，优先用无浏览器回归测试。开发新功能时同步提供 Agent 可调用的入口。避免通过截图、鼠标点击或模拟拖拽操作 Studio。仅在用户明确要求，或必须核验界面特有的交互且无法通过接口或测试验证时，才做最小范围的界面检查。

- **严禁整文件读取大型 `spec.json`**：先用 `handoff`、离线 `python -m motionforge spec <工程> --summary`，或 `wsmotion_cut` 的 `{"action":"inspect","summary":true}` 获取分组与轨道大纲；再按 `target:{group,track,type,range,at,search}`、`fields:[...]` 或 `limit/offset` 精查目标片段。
- **增量编辑与统一入口**：按稳定 ID 试算（`dryRun:true`）并提交，批量平移优先用 `shift`，通过同一 Studio 历史撤销/重做。新增剪辑操作同步维护 `python -m motionforge cut`、`wsmotion_cut`、参数说明和无浏览器回归。试听、独奏、分屏与视图设置不应改写成片。
- **低成本验帧**：用 `contact-sheet`（局部修改传 `--start`/`--end` 窗口，默认长边上限 `1536` px）出拼图后 `read_file` 看图，严禁常规制片开浏览器。

## 核心硬约束

- **逐镜决策**：新片先只读对照素材与目标动作，据此推荐制作方式。确认后、写脚本或提交生成前，按 [逐镜制作决策](knowledge/guides/shot-plan.md) 记录并运行 `shot-plan`。续作、改稿、补拍先 handoff，再复核受影响镜头。尊重 Agent 结合画面目标的判断，在免询额度内放心选用效果最好的手段；涉及真实表演、接触、遮挡、形变、光影、视差的缺失运动优先即梦整镜，已有合格运动素材与精确字标/包装留给 Motion（不误送生成）。**绝不为了替用户省积分或图写代码方便而选择效果更差的本地硬凑**，超额或未授权时直接停下问用户而非自行降级。验收检查动作与因果，出现明显人工感先重选方案。

- **API 池授权**：调用即梦 CLI、Atlas Cloud 或池中其他服务之前，先读取 API 池，限用用户已开启且可用的配置。关闭时提示用户在设置中开启，不自行修改开关或绕行。

- **本机应用授权**：Blender、Ableton Live 和 WsMJ 仅在用户于 Studio 设置中开启对应开关后才能调用。关闭时提示用户开启，不自行更改开关或绕行外部命令。

- **剪辑开工与素材预读**：从素材目录选镜前按 [VIDEO-INDEX.md](VIDEO-INDEX.md#剪辑开工) 运行只读 `python scripts/video_index.py intake "<素材根目录>" --mode visual|dialogue|mixed`（建筑/航拍/混剪默认 `visual`，访谈/口播用 `dialogue` 并加 `--audio`，混合片用 `mixed` + `--sound-key`）。缺索引时把返回的 `handoff` 原文交给用户转发给 DSH 或轻量模型窗口；主剪窗口不自动全量看片、不自动派单。索引只写可复核视听事实，严禁写入审美、评分或选段决策。
- **任务与接力**：一个视频任务只占一个项目标签，备选稿用 `python -m motionforge version "<ID>" --create "短版本名"` 在原项目内另存，共享素材不覆盖旧依赖。续作先跑 `python -m motionforge handoff "项目名称"`；首次制作复制 `tasks/_template/` 到 `tasks/<YYYYMMDD-HHMM-slug>/` 并登记台账。收工更新 `00-brief.md` 开头「当前接手状态」、`task.json` 的 `aliases` 和台账。
- **新片制作前问答**：新片制作、衍生新片或「准备开始制作」时，先只读核对资料，再发一轮原生选择题确认底图处理、时长、画幅和配乐来源。视频默认同步生成音效、不生成音乐，不再单问音效；未收到用户实际答复前不得开工、上传或发起生成，确认结果写入 `02-work/intake.json`。完整题表与字段见 [production-workflow.md](knowledge/guides/production-workflow.md#2-制作前问答)。
- **即梦与音画生成**：默认 **Seedance 2.6 Flash**（`seedance_2.6_flash`）+ **`720p`**；每批免询额度 **≤100 积分**，超限或报价不明整批暂停（禁拆单）；默认用原片，慢放、慢推不自动补帧。仅在目标速度下明显卡顿且常规调整无效时局部试补，按[补帧规则](knowledge/guides/production-workflow.md#即梦生成额度模型与补帧)对比验收，保留时间轴帧率。审稿/改稿/提交前先跑 `python -m motionforge dreamina-guides ad`（人物戏 `drama`、补拍 `pickup`）。提示词末行默认加「备注：仅生成音效，不生成音乐」（静音改「不生成音效，不生成音乐」）。确认生成配乐用 `python -m motionforge music`（Atlas Cloud Suno Chirp）。动态参考用 `inspire --dynamic --json`，不进浏览器点播。Blender 仅走原生模式（[BLENDER.md](BLENDER.md)）。
- **默认交付与画布规范**：校验用 `validate` + `contact-sheet` + 启动 Studio 并确认 `/api/project`，直接交付 `http://127.0.0.1:8765/?project=<任务目录名>`；仅用户明确要求时才导 MP4/AE。多镜头与复杂组件必须标 `group` 分层路径。渲染画布默认最长边 **1920** 且两边偶数（`meta.designCanvas` 保留原坐标），原生默认 **25 fps**（包装/字幕沿用主片帧率）。

## 制作文件落盘

| 位置 | 内容 |
| --- | --- |
| `01-ref/` | 原始设计稿、参考素材和参考片 |
| `02-work/` | 提示词、分镜、辅助脚本、中间产物和候选稿 |
| `project/spec.json` / `spec.v-<版本名>.json` | 主版/命名版本工程真源（素材相对 `project/`） |
| `project/assets/` | 图片、视频、音频和字体 |
| `project/.cache/`、`tasks/_cache/` | 可再生预览、代理与共享缓存 |
| `04-deliver/` | 主版成片与报告；命名版在 `versions/v-<版本名>/`，AE 包在 `after-effects/` |

制作任务及台账由 Git 忽略，收工前用 `git status --short --untracked-files=all` 检查无越界文件；提交仅暂存有意修改的维护文件。

## 按需文档路由

用户明确要求 MJ / Midjourney 时，统一使用内置 [WsMJ 插件](plugins/wsmj/README.md) 和其中的提示词技能。以 `python -m motionforge mj` 为入口，不再调用同级 WsMJ 或全局技能中的旧绝对路径。普通制片不依赖此插件。

| 场景 | 文档 |
| --- | --- |
| 新片问答、即梦积分/补帧/提示词、配乐、动态参考、AI 增强细则、画布修复 | [knowledge/guides/production-workflow.md](knowledge/guides/production-workflow.md) |
| Agent 原生剪辑、`wsmotion_cut` 与离线 `spec` 命令 | [knowledge/guides/agent-cut-workspace.md](knowledge/guides/agent-cut-workspace.md) |
| 素材索引开工与 DSH 并行标注 | [VIDEO-INDEX.md](VIDEO-INDEX.md) |
| Blender 原生三维与复原标准 | [BLENDER.md](BLENDER.md) |
| 多段首尾帧串联与接点修复 | [knowledge/guides/首尾帧串联.md](knowledge/guides/首尾帧串联.md) |
| AI 神经增强部署与 GPU 验收 | [WINDOWS-DEPLOYMENT.md](WINDOWS-DEPLOYMENT.md) |
| 本机安装、CLI 与导出参数 | [README.md](README.md) · [probes/phase0/README.md](probes/phase0/README.md) |

## 即梦制作包开工检查

涉及即梦视频或动态底图（即使已有逐镜提示词）时，在首次审稿、改稿或上传报价前：

1. 在仓库根目录按题材按需执行 `python -m motionforge dreamina-guides ad`（人物戏用 `drama`，补拍加 `pickup`，可组合）；若输出截断分段补读。
2. 对照原图和动作逐镜构思，自由选用适合镜头的生成模式（`m2v`/`first_last_frame`/`t2v`）。
3. 用 `python -m motionforge dreamina-prompt` 离线预览单镜成稿。模板仅供阅读，严禁直接提交。

## 极简 Token 读写与验帧闭环

1. **接手与大纲（禁整文件读大 `spec.json`）**：续作先跑 `python -m motionforge handoff "项目名称"`；离线探查用 `python -m motionforge spec <工程> --summary`（可加 `--group`/`--track`/`--type`/`--range`/`--fields`/`--assets`），离线校验写入用 `python -m motionforge edit <工程> --dry-run`。
2. **原生剪辑（MCP `wsmotion_cut` / CLI `python -m motionforge cut`）**：先 `{"action":"inspect","summary":true}` 拿大纲与 `revision`，再按 `target:{group,track,type,range,at,search}`、`fields:[...]` 或 `limit/offset` 精查；用 `edit` + `revision` + `dryRun:true` 试算后提交（支持 `shift`、`addLayer`、`clone`、`addAudio`、`setMeta`）。详表见 `knowledge/guides/agent-cut-workspace.md`。
3. **校验与窗口拼图（零浏览器）**：调用 `wsmotion_project_validate`（检查 `fontWarnings` 为空）和 `wsmotion_project_contact_sheet`（局部修改传 `start`/`end` 缩小窗口，默认 `maxEdge: 1536` 控制看图 Token）；任意参考片抽帧用 `python -m motionforge frames <视频> --start/--end`。灵感检索先用 `inspire --query "..." --brief`，命中后再用 `--id <ID>` 取全表。
4. **交付 Studio Lite**：调用 `wsmotion_studio_start`（或 `studio --detach`），确认 `apiReady: true` 后把实际 URL 交给用户。端口 `8765` 若在 Windows TCP 排除区间，先查 `netsh interface ipv4 show excludedportrange protocol=tcp` 再传备用 `port`（如 `18765`）。热重启/状态/停止分别用 `wsmotion_studio_restart`、`wsmotion_studio_status`（默认只返回状态，项目列表传 limit）、`wsmotion_studio_stop`。

## 专项流程路由

- **参考视频 + PDF 复刻**：读 `knowledge/guides/复刻指导-全模态输入规范.md`，新片仍须先过制作前问答。
- **剪辑开工与素材索引**：按 `VIDEO-INDEX.md` 执行 `python scripts/video_index.py intake "<素材根目录>" --mode visual|dialogue|mixed`；缺索引转交 DSH 或轻量模型窗口。
- **实拍访谈与剪映交接**：读 `knowledge/guides/interview-edit.md`；锁剪后跑 `python -m motionforge interview <spec>`（仅授权时加 `--jianying`）。
- **参考调色与 S-Log3 分区**：读 `knowledge/guides/agent-grading.md` 与 `knowledge/guides/camera-grading.md`。
- **首尾帧串联与接点修复**：读 `knowledge/guides/首尾帧串联.md`。
- **AI 神经增强与 GPU 验收**：读 `WINDOWS-DEPLOYMENT.md`，检查 `/api/neural/setup` 或 `/api/three/dlss5` 并跑 `scripts/dlss5/verify.py`。

## 生成式 AI 提示词

先按 `knowledge/guides/dreamina-prompts.md` 及对应分册（`ad`/`drama`/`pickup`）做空间层次、机位光学、节奏匹配与物理因果设计，再用正向视觉语言成稿（少堆负面禁令），自由选用 `m2v`/`first_last_frame`/`t2v`，【】抬头分段，末尾【声音】统领备注（默认「备注：仅生成音效，不生成音乐」；静音改「备注：不生成音效，不生成音乐」）。

## 工作区 API 池

- 确认生成 BGM 用 `python -m motionforge music <任务目录> --prompt "..."`（Atlas Cloud Suno Chirp，默认纯器乐，需人声加 `--vocal`；核对 `https://www.atlascloud.ai/docs/models/audio`）。
- 已开启的 AI 服务会按勾选的分类（视频/图片/音频）和已选模型自动汇总进调用库 `catalog`（`wsmotion_api_settings_read` / `workspace settings`）。**图片默认使用 Agent 内置模型，仅在 Agent 内置模型不可用时才回退调用 `python -m motionforge image`（使用已授权 `image` 分类 API）**。
- `wsmotion_api_settings_read` 查看 API 池，每次调用前确认对应配置的 enabled 和 available 均为 true。关闭时请用户在设置中开启，不自行授权或绕行。更新工具支持 save、test、delete，测试仅限已开启的服务。需要手填 Key 时引导打开 `<Studio URL>/settings`。

## 禁区

- 普通制片、改 `spec.json` 或查参考禁止唤起浏览器子代理；仅改 `motionforge/studio/web/` 前端代码或排查 UI Bug 时允许。
- 严禁把 API Key 写入对话、提示词、工程文件或日志。
