# MotionForge 工作区

项目根目录为本仓库。施工顺序和验收标准以仓库内的架构蓝图 [architecture_blueprint.md](architecture_blueprint.md) 为准，先完整阅读第 0 节。

- 使用 Python 3.11 和原生零构建网页。After Effects 原生构建使用 ExtendScript，调度与验帧使用 Python。项目无 Node.js/npm 依赖。
- `OpenMotionWork` 与 `OpenMotion` 是只读来源。按 [README](README.md) 配置本机素材库路径。所有新代码、缓存、迁移副本和产物写入本工作区。执行旧脚本前先迁移所需代码并检查其输出目录。
- PowerShell 中多行 Python 写入 `.py` 后执行。文本文件与文本子进程 I/O 显式使用 UTF-8，禁止用 PowerShell 管道改写中文文件。二进制媒体使用原始字节读写。

## 更新后的 AI 神经增强

用户安装、拉取更新或迁移工作区后，主动按 [Windows 部署与 GPU 验收](WINDOWS-DEPLOYMENT.md) 检查 AI 神经增强。重启新版 Studio 后读取 `/api/neural/setup`，或在仓库根目录用 `.venv/Scripts/python.exe -X utf8 -c "from motionforge.studio.neural_setup import status; print(status())"`。普通剪辑不依赖此项。

- `missing` 按清单补环境。旧版可能仅缺 `preview.exe`。向用户说明社区 DLL、VE 来源、许可和下载量，已有明确授权可沿用，未授权时先确认再运行社区安装。不要覆盖自定义 VE 或正在使用的组件。
- `verify` 运行 `.venv/Scripts/python.exe -X utf8 scripts/dlss5/verify.py`。失败时按实际报错排查，不能将文件存在或三维可用当作完整验收。
- `verified` 表示本机已有匹配的验收记录。更换显卡后主动复测。交接时说明实际通过的路径和未解决项，引导用户在原片版本的「Agent 剪辑 → AI 增强」试用。

## Agent 优先

- 所有剪辑功能优先提供 Agent 原生调用、修改和回读能力。新增剪辑操作时同步维护 `python -m motionforge cut`、`wsmotion_cut`、参数说明和无浏览器回归。网页服务于预览和手调，常规剪辑不依赖模拟点击。
- 先读取明确版本的时间轴和 revision。按稳定 ID 试算及提交，通过同一 Studio 历史撤销、重做。试听、独奏、分屏与视图设置不应改写成片。操作说明见[Agent 剪辑工作区](knowledge/guides/agent-cut-workspace.md)。

## 剪辑开工与素材预读

- 按本次成片对原声的依赖选择 `intake --mode`，用户明确要求优先。建筑展示、航拍、配乐混剪默认 `visual`，只验画面。访谈、口播或对白主导用 `dialogue`，核实有声原片，准备新段加 `--audio`。混合片用 `mixed`，选镜后用可重复的 `--sound-key` 指定保留同期声的段。模式写在任务 brief，不修改共享素材库的事实记录。

- 新剪辑或续作需要从素材目录选镜头时，先按[剪辑开工流程](VIDEO-INDEX.md#剪辑开工)运行只读检查 `python scripts/video_index.py intake "<素材根目录>"`。续作先 handoff 核对版本。已明确素材和时间的局部修改、纯调参及导出不重复建库。
- 索引完整直接复用。需要补读时，默认把返回的 `handoff` 原文作为可复制文字交给用户，建议发给其他 Agent（如 DSH），也可在同一工作区另开窗口选择 Luna 级轻量模型执行。主剪窗口不自动全量看片、不自动派单。负责索引的 DSH 主 Agent 可以组织一层子 Agent 并行看图。
- 交接与新片制作问答可同时进行，沿用已有确认。收到回执后复查索引，再按原片时间定位候选。所有 Agent 只向索引写入可复核的视听事实和来源，未核实部分保留待办。审美、创意、评分、选段与剪辑决策均不得写入共享索引。
- 索引执行窗口按[索引执行规范](VIDEO-INDEX.md#索引执行规范)使用 `scripts/video_index.py`。首次或素材变化时 `scan`、`dedupe`。DSH 默认 `prepare <库名> --agents 12`，每轮约 60 段，可调到 24 组。主 Agent 按 `dispatch.json` 分派，按可用名额分轮执行。每个子 Agent 只看本组全部拼图，只写本组答案，不再分派。主 Agent 独自执行 `check`、复核异常、`accept` 和下一轮准备。仅重做失败组。不能并行时主 Agent 自行完成各组。不另造脚本、不安装模型。未听声音保留待办，遇 `no_fresh_windows` 就运行 `status` 汇报并停止。`review` 只补核有新证据的待办，找镜头直接用 `find`。

- 标注与抽查遵循[画面复核](VIDEO-INDEX.md#画面复核)。主体动作、背景位移和画面状态分开记录。主 Agent 用 `audit` 查时间与跨段称谓，用 `frame` 看原尺寸画面。不能确认的细节只放 `uncertain`，不作检索事实。

## 任务与接力

- **一个视频任务只占一个项目标签。** 同一条片子的换配乐、试剪、节奏、调色、文案、音效、时长等备选稿都在原项目内做版本。明确要比较、试一版或保留原稿时，先用 `python -m motionforge version "<当前项目或版本 ID>" --create "短版本名"`，只改返回的 `path`，按该文件校验、验帧，交付返回的版本链接。普通修改继续写用户选中的版本。用户指定新片或独立任务、从受保护验收样例衍生创作时再建任务。
- `handoff` 返回 `projectId`、`currentVersion` 和 `versions`。以当前打开链接或用户指明的版本为准，版本 ID 可直接用于 `handoff`、`version` 和 `studio`。同任务版本共享素材，换素材用新文件名，禁止覆盖其他版本依赖的文件。沿用已有 brief、确认结果和台账行，记录本轮版本名、来源、版本 ID 和变更。生成脚本若写死主版路径，先改为接受目标版本路径。
- 用户说「修改『项目名称』」时，在 `Ws-Motion` 运行 `python -m motionforge handoff "项目名称"`（Windows 可用 `./.venv/Scripts/python.exe`）。命令只读，按任务名、Studio 工程名、台账名称、别名或任务 ID 查找在制及归档工程。若有多个候选，列出名称让用户选定。若找不到，查 `TASKS.md` 和本机台账。
- 接手时用摘要核对当前阶段、已确认规格、工程位置、时间轴与已有交付。按本次修改打开涉及的图层、素材、脚本和验收报告。若摘要标记 brief 截断，读取原文补齐相关约束。仅收到项目名时，先说明已接手哪一个工程，再确认本次改动。续作沿用原制作决定和此前用户确认的约束。
- 首次制作时，把 `tasks/_template/` 复制到 `tasks/<YYYYMMDD-HHMM-slug>/`，填写 brief 与 `task.json`，并登记到本机台账。台账首次使用时从 `TASKS.template.md` 初始化。从验收工程衍生创作时，也先建自己的任务目录并复制需要的工程文件和素材。
- 精确版式保留原坐标与 `baseMatrix`。改字通过 FontRegistry 校验完整字体和回退链。用 `python -m motionforge` 校验并在 Studio Lite 预览，收工时更新该任务的 brief、`task.json` 和本机台账。
- 每轮收工时在 brief 开头更新「当前接手状态」，写清当前成片状态、已确认且继续适用的约束、常改镜头时间和图层组或生成脚本、最近验收与下一步。涉及历史版本的过程放在后部。把用户常用的短名登记在 `task.json` 的 `aliases` 数组，工程实际参数以 `project/spec.json` 为准。

## 制作前问答

- 用户发起新视频制作、衍生新片，或要求「读取资料，准备开始制作」时，先只读核对需求、画板、参考片和已有音视频，再在当前任务聊天调起一轮原生选择题。资料已给出的规格作为推荐项，仍由用户提交确认。续作已确认工程时复用原答案，只有本次变更涉及的新决定需要补问。
- 普通执行使用 `functions.request_user_input_async`，Plan 模式使用 `functions.request_user_input`。按资料填写题目和选项，一轮确认下面四类决定。

  | 决定 | 选项 |
  | --- | --- |
  | 底图处理 | 沿用现有素材、只做本地运镜、用即梦补齐缺失镜头。根据素材完整度推荐一项。 |
  | 成片时长 | 推荐资料中的实际时长或按内容估算的时长，提供有意义的替代时长。 |
  | 成片画幅 | 推荐设计稿画幅，提供适合本次交付的替代画幅。 |
  | 声音 | 分别询问配乐来源（使用已提供音乐或参考片配乐、生成音乐、无配乐）和是否生成新音效。 |

- 工具限制题数时，合并时长与画幅，并把配乐与音效作为一个声音选择，给出针对任务的完整组合，允许自由填写。工具不可用或用户看不到问答时，在聊天中一次给出同样的选项。
- 异步问答提交后在本轮等待用户实际答复。等待期间可继续只读核对，收到完整答案后才开始制作、上传或发起生成。部分答复只补问缺项。建议选项、预选状态和等待超时都不算答复。审计已完成的任务不触发新片问答。
- 开工后将确认结果写入任务的 `02-work/intake.json` 和 brief。记录 `confirmed`、`backgroundMode`（`provided`、`camera` 或 `dreamina`）、`videoBackground`（是否授权生成视频底图）、`duration`（秒）、`ratio`，以及 `audio.musicProvided`、`audio.generateMusic`、`audio.generateSoundEffects` 三个布尔值。选择生成时记录对应镜头和素材来源，即梦生成动态底图默认使用 **2.6 Flash**（`dreamina-canvas` canonical model：`seedance_2.6_flash`）和 **720p**（`--resolution 720p`），除非用户明确指定其他模型或分辨率；执行前另按当前即梦 CLI 的实际模型、报价与积分批准规则处理。新片默认交付 Studio Lite，问答中的素材生成决定和成片导出分别遵循各自的用户授权。

## 动态参考与执行路线

- 本工作区即梦生成任务的免询问额度为每批合计 **100 积分（含）**。用户已授权在此额度内按实际报价执行，服务端要求凭证时按官方流程办理。超过上限或报价不明时整批暂停，列明分项、合计，获用户明确同意后再执行。不得拆单绕过上限。免费补帧仍限定 0 积分。

- 即梦视频与动态底图默认使用 Seedance 2.6 Flash（`seedance_2.6_flash`），分辨率 `720p`。慢放、慢推等需要流畅运动的镜头，默认先在即梦原视频节点免费补到 **60 fps**（`node interpolate video --node-id <原节点> --fps 60 --wait`），完成后下载补帧产物，再剪辑。使用 MotionForge 时为这些生成镜头在 `shots.pNN` 记录 `"slowMotion": true` 以启用自动补帧。先核对有效帧率，已达目标则复用。若需扣积分或免费权益不可用，暂停并告知用户，禁止擅自付费或以复制帧代替。保留原片，另存新素材，核对实际帧率、连续帧、时长及音画同步。此类整片默认使用 60 fps 时间轴，按秒保留剪辑点和图文动画。用户另有明确要求时按其要求执行。

- 接收含现成逐镜提示词的制作包也触发即梦审稿。完成只读盘点和制作问答后，在首次审稿、改稿或准备上传和报价前，按 wsmotion-studio 开工检查走导演流程，用 `python -m motionforge dreamina-guides ad` 读取当前总则和实景广告分册。人物戏选 `drama`，补拍加 `pickup`，可组合。直接用即梦 CLI 时同样执行。若输出截断，分段补读原文。只记录实际读完的分册和复核过的镜号。
- 多段首尾帧视频串联、连续运镜或修复接点跳动和停顿时，先读[首尾帧串联指南](knowledge/guides/首尾帧串联.md)。分别检查构图、运动速度、重复动作和播放时序，按接点前后连续帧验收。

- 确认生成背景音乐时，默认执行 `python -m motionforge music <任务目录> --prompt "配乐风格、乐器、节奏与段落"`，通过 Studio 音频 API 池调用 Atlas Cloud 最新已核实的 Suno Chirp 纯器乐模型。提交前核对 [音频模型目录](https://www.atlascloud.ai/docs/models/audio)，若有更新的兼容正式版，用 `--model` 指定其准确 ID。试听 `02-work/music/` 下的候选，将选中曲复制到 `project/assets/` 并编入时间轴。用户另有指定时按其要求执行，沿用音乐或无配乐时不调用。

- Blender 只使用[原生制作模式](BLENDER.md)。按 [wsmotion-blender](.agents/skills/wsmotion-blender/SKILL.md) 制作。在用户目标和授权范围内自主选技术、工序与试验，保留可编辑的 `.blend`，通过本机 Blender 和可信 `bpy` 脚本执行。合成时只接收成品媒体。常规命令、Studio 启动和其他渲染器不探测或依赖 Blender。[本地素材库入口](knowledge/guides/blender/local-assets.md)。
- **三维镜头的成品标准**。用户指定的成片参考贯穿试做、修改和交付，按指定用途对照原片的代表镜头与连续动作。复原项目另用[原始资料核验还原度](knowledge/guides/blender/reconstruction.md)。按可见差距决定下一步。生图按需、依授权使用，不能据此宣布达标。在 brief 分开记录还原依据、参考片时间码与成片差距、实际审看范围、技术结果及用户确认。

- 编写、改写或审查即梦视频和动态底图提示词时，Agent 先走视频导演提示词流程并读取仓库 `knowledge/guides/dreamina-prompts.md`。人物戏把贯穿表演的情绪、关系与潜台词直接写入提示词正文，保留关键动作，给自然反应留出空间。无人物时从观看感受与展示目标出发。Agent 根据视频继承要求、是否切镜及明确同步点自行选用 T1–T5，只有总时长时不强拆秒数。局部改稿优先沿用原结构，正文按内容用【画面】【表演与对白】等抬头分段，末尾用【声音】统领声音要求与备注。按任务读取同目录 `dreamina-drama.md`、`dreamina-ad.md` 或 `dreamina-pickup.md`，核对动作因果、空间连续性与镜尾状态。交付前按总则的「成稿复核」检查实际发送的正文，尤其是精简、静音和补拍后的版本。模板仅供 Agent，直接交付适合本镜的中文成稿，不让用户填表，不把模板发给模型。模板只保留通用写作规则，学习材料的名称、出处和时间码不写入模板。
- 使用即梦 AI 等生成式 AI 编写或提交视频、动态底图及音效提示词时，默认在每条提示词末尾单独加一行「备注：仅生成音效，不生成音乐」。已有同义备注时不重复添加。用户明确要求静音或不生成音效时，改为「备注：不生成音效，不生成音乐」。配乐按用户确认的方案单独处理，独立配乐任务不加这条备注。
- 核对素材时，从题材和镜头动作提炼三到五个关键词，用 `python -m motionforge inspire --dynamic --json` 检索 OpenMotion 案例并直接抽帧看关键画面（或通过 `av`/Pillow 对 `01-ref/` 参考片出多帧拼图），**不要专门开浏览器去 `/references` 网页点播视频**。以项目参考原片和案例原片判断气质、镜头运动和剪辑完成度，记录参考片段及可借鉴点。
- 开工后把候选写入任务的 `02-work/动态参考候选.json`。在 brief 记录看过的案例、关键时间段，以及实际采用的构图、转场或节拍。没有合适案例时记下检索结果和选择依据。便于接手者用同一入口复查动态。
- 用本地 MotionForge 负责工程、预览和交付。确有适合委派的批量工作时，可用 [全局 OAR MCP](OAR-DEPLOYMENT.md) 调用 DSH，并在 brief 记下实际执行路线。已有素材可直接进入本地合成。逐画板需要底图处理时，用 `python -m motionforge backgrounds` 读取已确认的方案、接入即梦或应用本地运镜。分镜提示词按视频导演提示词线路准备。遇到即梦要求积分批准时记录待确认状态，收到批准后复用原提交。

## 默认交付

- **Agent 主导校验与交付（禁止无意义打开浏览器）**：每次制作或修改工程/后端源码后，Agent 应通过 `wsmotion_project_validate`（或 `python -m motionforge validate`）核验 schema、素材与字体，通过 `wsmotion_project_contact_sheet`（或 `python -m motionforge contact-sheet` / `snapshot`）生成关键时间点 Skia 拼图并用 `read_file` 直接看图验帧，再调用 `wsmotion_studio_start` / `wsmotion_studio_restart`（或在可见终端运行 `python -m motionforge studio`）确认 Studio Lite 前台服务及 `/api/project` 可正常加载，并在最终回复中直接提供面向用户的 Studio Lite Web 链接（`http://127.0.0.1:8765/?project=<任务目录名>`）。**Studio Lite Web 端是给用户预览和手调的界面——普通视频制作、修改 `spec.json` 或导出/渲染代码变更时，严禁唤起浏览器子代理去打开或点击 Web 页面；只有直接修改 `motionforge/studio/web/` 前端 UI 代码或排查前端界面 Bug 时，才允许使用浏览器验证。**
- 只有用户明确要求 MP4 或 AE 时，才输出其指定格式。Studio Lite 的预览和交付无需渲染 MP4 或启动 After Effects。制作多镜头或复杂组件时，应为图层标注 `group` 分层路径（如 `"04_爱马仕"`、`"05_府系进化/主文案文字组"`，逐字切片与实景序列必须成组），既保持 Studio Lite 单层可点选编辑，又让 AE 导出按连续区间安全拆分为局部时间轴的原生分镜与组件预合成，并将辅助空对象/遮罩自动 Shy 隐藏、按文件夹与色标整理。未标注 `group` 的多幕工程由编译器按前缀与 Z-order 区间兜底拆分；仅极简扁平工程保留「主画面」预合成。

## 画布与编码规范

- **新工程和视频输出默认按最长边 1920 建渲染画布，且两边必须为偶数。** `meta.designCanvas` 保留设计稿原始画板像素（1125×2000、1080×1440 都照录），`meta.renderCanvas` 由 `motionforge/core/canvas.py` 从设计画板等比推出最长边 1920 并按偶数向上取整：1125×2000 → 1080×1920，1080×1440 → 1440×1920，1920×1080 → 1920×1080。
- 导入器（`extract ai` / `extract pdf`）已默认按此规则建工程，`--long-edge` 可改目标长边，`--width` 仍是显式覆写。图层坐标继续用设计画板像素，只把底图按渲染尺寸绘制，不要为了偶数去改画板坐标。
- MP4 为 yuv420p、WebM 为 yuva420p，奇数边长会直接报 `requires even render canvas dimensions`。接手存量的奇数工程时先跑 `python -m motionforge canvas <任务或工程目录>` 只读核对，确认后再加 `--write` 就地规范化；`validate` 的 `canvasIssues` 提示奇数边长，`canvasAdvisories` 提示偏离默认长边的情况。
- **原生制作默认 25 fps。已有视频加字幕、包装、叠加或再合成时，优先沿用主视频帧率。** 建工程前用 ffprobe 或 PyAV 核对主片帧率、时间戳、时长与帧数，在 `meta.fps` 和导出时沿用源帧率。保留 30000/1001 等分数帧率的精度。多条源片分别交付时逐条核对，同一时间轴混合多种帧率时以主片为准。遇到可变帧率时按时间戳对齐，若必须转为固定帧率，记录转换选择并核对音画同步。单纯导入参考片或局部素材不改变工程帧率。
- 用户明确指定的规格优先。导出沿用工程的 `meta.renderCanvas` 和 `meta.fps`，已有工程保留已定规格。云海洲 BGM01 参考片为 1440×1920、50 fps、HEVC，视频平均码率约 21.67 Mbps，总码率约 21.93 Mbps，供同类成片参考。

## 制作文件落盘

| 位置 | 内容 |
| --- | --- |
| `01-ref/` | 本次制作留存的原始设计稿、参考素材和参考片 |
| `02-work/` | 提示词、分镜、辅助脚本、中间产物和候选稿 |
| `project/spec.json`、`project/spec.v-<版本名>.json` | 主版本和命名版本各自唯一的工程文件，素材路径均相对同一 `project/` |
| `project/assets/` | 工程引用的图片、视频、音频和字体，使用相对 `project/` 的路径 |
| `project/.cache/`、`tasks/_cache/` | 可重新生成的任务预览、代理文件和共享缓存 |
| `04-deliver/` | 主版成片和验收报告。命名版本放在 `04-deliver/versions/v-<版本名>/`，各版本的完整 AE 工程包放在对应交付目录下的 `after-effects/` |

导入、生成、渲染和导出前，确认工具的下载、临时输出和最终路径都落在对应目录。需要显式指定 `-o`、`--frames` 或 `--json` 时传入任务内的路径。共享字体文件可以放在 `fonts/`，单任务引用的字体随 `project/assets/` 保存。仓库根目录留给软件源码和维护文件。

制作任务及台账默认由 Git 忽略，归档到 `tasks/_archive/YYYY-MM/` 后也继续留在本机。`TASKS.md`、`tasks/_template/` 和两个验收样例的已跟踪文件用于维护仓库基线。制作收工前用 `git status --short --untracked-files=all` 检查是否有文件落到规定目录之外，版本提交只暂存这次有意修改的维护文件。任务的迁移或备份以完整任务目录为单位。

- [本地快速开始](README.md)
- [Phase 0 探针](probes/phase0/README.md)
