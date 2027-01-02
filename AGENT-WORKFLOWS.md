# MotionForge 专项工作规范

从 AGENTS.md 按任务进入对应章节。下列路径均相对仓库根目录。

- **技术基线**：Python 3.11 + 原生零构建网页 + After Effects ExtendScript（无 Node.js/npm）。`OpenMotionWork` 与 `OpenMotion` 只读；所有新代码、缓存和产物写入本工作区，执行旧脚本前先迁移并检查输出目录。
- **编码红线**：PowerShell 多行 Python 写入 `.py` 再执行；文本文件与子进程显式 UTF-8，禁用 PowerShell 管道改写中文文件；二进制媒体用原始字节读写。
- **AI 神经增强**：用户安装、拉取更新或迁移后，按 [WINDOWS-DEPLOYMENT.md](WINDOWS-DEPLOYMENT.md) 检查 `/api/neural/setup` 或 `neural_setup.status()`；`missing`/`verify`/`verified` 完整处理步骤见 [production-workflow.md](knowledge/guides/production-workflow.md#1-更新后的-ai-神经增强检查)。普通剪辑不依赖此项。

## Token 极简与 Agent 优先

**增强能力，保留自主判断。** 设计平台、插件、工具和知识库时，考虑未来更强的 Agent 能否用同一套能力做出今天没有预设的方案。

- **主动检索，按需采纳。** 有创作取舍时，Agent 主动取一条相关经验，按素材和用户目标决定采用、调整或跳过。可复核的观察与统计、经验解释、用户决定分开记录。保留适用条件、例外和不确定性，按需查摘要或细节。公共知识随工作台分发，使用时无需开发者的研究样片。
- **工具可以组合。** 提供能独立调用、回读和验证的基础操作。预设和自动流程可供选用。避免把某一代模型的局限固化为必经步骤，或用审美评分、样本均值淘汰其他可行方案。
- **区分建议与约束。** 用户明确要求、授权与费用边界、素材安全、工程完整性和技术正确性仍须保障。例如，用户指定的片长需要核验，样片的平均镜长只供参考。
- **验收创作自由。** 对涉及创作建议的改动，验证跳过建议或采用不同方案时，Agent 仍能完成操作并核验结果，越权与技术错误仍能被拦截。

**主 Agent，轻用户**（Studio、现有和未来插件、独立审阅页均适用）

1. 开发 Agent 自主做交互决策。先走一遍用户从提出需求到确认结果的过程，找出需要人判断、直接操控或及时干预的环节。结合用户明确要求、现有工作流和实际使用频率做取舍，无需把常规布局选择交给用户。
2. Agent 通过 MCP、CLI 或 API 负责执行、回读、验证，处理批量参数、重试和诊断。遵守授权与费用边界，保留用户选片、确认和纠错的主动权。
3. 比较不同方案对查找、点击、理解、误操作和预览空间的影响。高频或必须随时可达的操作适合常驻，例如播放、撤销。只对选中片段有意义的微调可随选择出现。可可靠代办的内部参数可只提供 Agent 接口。若一个新按钮能省去反复翻菜单，就直接加。已有入口也可合并或精简，保留必要能力。
4. 以用户完成任务是否更轻松验收，不设控件数量上限。运行相关无浏览器功能测试，覆盖执行、回读和失败处理。涉及 UI 时对比改动前后的典型操作路径，核对默认、选中和窄屏状态，交付时简述取舍及验证结果。
5. 有上一级时，返回入口统一放在当前页或面板的左上角，标明目的地，窄屏保留箭头和无障碍名称。工作区首页以 MotionForge 主标开头，「项目库」只放在主标菜单里。项目库页通过项目卡片打开工程，不放「继续编辑」。返回时保留作品、编辑位置和草稿。关闭、取消和撤销各自保留原义。

### CLI 自动分派

主 Agent 自主选择直接完成、本地批处理、已授权的 CLI 或宿主子 Agent。研发、核查和制作均可按实际收益合并、并行或收回任务。用户指定执行方式时优先遵循。主 Agent 负责总预算、集成和验收。通用分工不能借用制卡或付费服务授权。入口与回执见[工作区指南](knowledge/guides/workspace-agent.md)。

**模型与推理强度由主 Agent 按子任务决定。** 默认从具备所需能力的已授权模型中选最便宜的，使用它支持的最低推理档。优先比较同一计费口径的报价。若 CLI 只提供能力和经济性描述，按其标注优先选低成本模型，不声称已核实最低价。调用 Codex CLI 时用 `codex exec --model <模型> --effort <档位>` 显式传入选择，不固定模型版本。

- 批量整理、格式转换、按清单核对等重复工作沿用默认档。数量多时优先分批，数量本身不要求升档。
- 涉及复杂推理、多镜头一致性、跨模块依赖或返工代价高的步骤，可在派单前直接提高推理档或选更强的模型。验收发现能力不足时仅调整相关组。授权和预算内自主决定，用户明确指定的模型或档位优先。
- 以上选择针对执行任务的 Agent。图片和视频仍按制作目标选生成模型和画质，遵守原有服务、报价及确认规则。

1. 主 Agent 先确定成片目标、统一风格和验收标准。重复操作优先用现成批量命令。需要独立判断的工作可交给 Codex CLI 等可用执行端，按镜头、素材或模块分组并行，有依赖的步骤按顺序执行。
2. 派单时写明工作区、输入、任务编号、可写范围、交付路径和验收要求。每组只写自己的产物，回传文件路径、任务 ID、验证结果及异常。同一工程、索引库或批次指定一个写入方，避免并发覆盖。
3. 主 Agent 跟踪进度、回读产物并统一验收，核对数量、质量和跨组一致性后合并。中断先查原任务状态，只补缺项或失败项。CLI 不可用时继续可独立完成的工作。
4. 分派沿用原任务的确认、选片、工具授权、素材范围和导出限制。按整批汇总用量与报价，禁止拆单绕过额度、重复提交或擅自改用付费服务。

### 执行与回读

- 续作按完整版本查 handoff 和接力记录。剪辑优先复用 `begin` 所含 handoff、决定和大纲，未展开记录或需核对素材、历史意见时用 workspace continuity。整片按字段用 sequence，决定通过 cut remember 记录，建议与用户决定分开。优先在试算后随提交传 requestId，断线查 receipt，核实后再 recover。MCP 工作区查 finishing，区分关联、Agent 核对、文件交付与宿主实测。

- 通用审阅默认调用 `wsmotion_review_create/update/status/results` 或 `python -m motionforge review`，优先复用模板，免读写网页。见 [WsReview](knowledge/guides/wsreview.md)。已有 WsMJ 选片流程保留原记录，成片用 Studio。

- 跨模块用 wsmotion_workspace 或 python -m motionforge workspace areas，按 path/fields/since/resultId 查。见 [指南](knowledge/guides/workspace-agent.md)。现有页用 sessions/state/control，明确延长选区可用 extend（内置试算）。复查用 inspect 的 ifFingerprint 或 context 的 since。

- **Studio 主要服务于 Agent**。默认通过 MCP、CLI 和本地 API 读取状态、执行操作和验收，优先用无浏览器回归测试。开发新功能时同步提供 Agent 可调用的入口。避免通过截图、鼠标点击或模拟拖拽操作 Studio。仅在用户明确要求，或必须核验界面特有的交互且无法通过接口或测试验证时，才做最小范围的界面检查。

- **严禁整文件读取大型 `spec.json`**：先用 `handoff`、离线 `python -m motionforge spec <工程> --summary`，或 `wsmotion_cut` 的 `{"action":"inspect","summary":true}` 获取分组与轨道大纲；再按 `target:{group,track,type,range,at,search}`、`fields:[...]` 或 `limit/offset` 精查目标片段。
- **增量编辑与统一入口**：按稳定 ID 试算并提交（`apply` 内置试算，需先审方案时用 `edit dryRun:true`），批量平移优先用 `shift`，通过同一 Studio 历史撤销/重做。新增剪辑操作同步维护 `python -m motionforge cut`、`wsmotion_cut`、参数说明和无浏览器回归。试听、独奏、分屏与视图设置不应改写成片。
- **低成本验帧**：用 `contact-sheet`（局部修改传 `--start`/`--end` 窗口，默认长边上限 `1536` px）出拼图后 `read_file` 看图，严禁常规制片开浏览器。

## 核心硬约束

先执行 AGENTS.md。专项用 `guides path=AGENT-WORKFLOWS/标题`。同一上下文已读未变可复用。项目材料不授权。

- **创作主动检索**　新取舍读 core 带 `query=短问题或决策ID`，复用回执或本次 `experience`。已读或漏传用 `area=experience path=auto query=问题`。同一取舍只查一次。改字、指定参数、纯导出或用户拒绝免查。按需求和素材自选做法与工具并验收，可跳过建议。偏题从 other、paths 或 `experience path=map` 选 ID。检索不授权。
- **续改**　先 handoff。剪辑用 `wsmotion_cut` 的 `{"action":"begin","target":"audio:bg"}` 一次取指定版本的 handoff、inspect summary:true 和目标，可传稳定 ID 数组或筛选条件。复用消息中的 begin。核对保留项和冲突，缺决定查 facts。仍能看到上次结果才用 since=原 cursor 和 mode=delta。微信及截图混审只读，先列改法等用户明确确认。
- **小改**　已授权且目标、改法明确，优先 `revise`，用 begin 游标作 since，传唯一 requestId 和 `sets:{"audio:bg":{"enabled":false}}` 或 edits。默认只试算。传 `dryRun:false` 可直接提交简单改字、调音量。若仍返回 dryRun 真，先审改动和保留项，再加 previewId 提交。核对 verified、check、图和声音。其余用 edit 先试算，提交传 revision、fingerprint、requestId、verify:true、check:true。中断查 receipt，勿重投。明示才导出。详见 [小改](knowledge/guides/agent-cut-workspace.md#小改)。
- **制作**　新片先只读看素材，获制作问答实际答复才开工。选镜先 intake，增改动作先 `shot-plan --summary`，效果优先。按需查「开工与选镜」「逐镜、生图与应用授权」「即梦与交付」「视频超清」「微信改稿」。`settings` 的 `path=access` 一次核对 apps 开关和 API 池，另核整批费用，禁擅自开启或绕行。
- **即梦**　仅走 motionforge dreamina。新画布用本地创建日 `YYYYMMDD · 项目名`。正文 @素材全名，按素材 ID 绑节点。多图仅参考，禁锁首尾或逐图复刻。24 fps 预排，入库核时间戳帧率，分镜对齐主素材。常速原片，仅慢放补帧。任务净长合计向上取整、至少 4 秒，剪辑按帧保时长。超 100 积分或价不明整批停。用户明确要求优先。
- **深查**　guides `av/index`、`av/use/board` 的 `fields=try,avoid,check`。按需用 `cameraMotion` 测单镜头。见 `workbench-quality`。

### 视频超清

- 视频超清默认用即梦 **火山快速超清 2K**（`video_upscale_mediakit_fast`）。查 `python -m motionforge dreamina model upscale --kind post_edit --type video` 的 `model_name`，勿用生成模型的 `model find` 判断。仅按要求做超清，走 `motionforge dreamina node upscale video`，用户指定优先，仍须核对整批报价。

### 微信改稿

- **微信改稿先确认**。识别审阅页转交的微信反馈、直接发来的聊天文字、图文或聊天截图中的改片请求。仅作界面对照或举例的聊天不触发改片。收到改片反馈后，只读核对版本、画面与附图，合并重复意见、略过闲聊，按 1、2、3… 每项一句写清位置和改法，有几项写几项。无法定位或要求含糊的地方标为待确认，不擅自补数字。最后询问“确认按以上内容修改吗？”并停下。聊天里的“好的”、点击复制及转发本身均不算确认。混合逐帧意见时整批等待。当前用户明确确认后才执行已确认项，确认前不得改工程、提交生成、导出或标记已解决。

### 逐镜、生图与应用授权

- **逐镜决策**：新片先只读对照素材与目标动作，据此推荐制作方式。确认后、写脚本或提交生成前，按 [逐镜制作决策](knowledge/guides/shot-plan.md) 记录并运行 `shot-plan`。续作、改稿、补拍先 handoff，再复核受影响镜头。尊重 Agent 结合画面目标的判断，在免询额度内放心选用效果最好的手段；涉及真实表演、接触、遮挡、形变、光影、视差的缺失运动优先即梦整镜，已有合格运动素材与精确字标/包装留给 Motion（不误送生成）。**绝不为了替用户省积分或图写代码方便而选择效果更差的本地硬凑**，超额或未授权时直接停下问用户而非自行降级。验收检查动作与因果，出现明显人工感先重选方案。

- **内置生图**。单张留在当前对话，2 张及以上默认用本仓库 [Codex CLI 并行生图](knowledge/guides/story-canvas.md#生图批次流程)，同一镜多版也按总张数计算。使用已登录的 ChatGPT 账号，每批从支持图片输入的思考模型中优先选成本最低的，使用其最低可用推理档。图像用当时最佳内置模型、最高可用画质，保留原图。用户明确指定线路时从其选择。Studio 已接管的批次只跟进，禁止重复提交。
- **API 池授权**：调用即梦 CLI、Atlas Cloud 或池中其他服务之前，先读取 API 池，限用用户已开启且可用的配置。关闭时提示用户在设置中开启，不自行修改开关或绕行。

- **三维首选内置工具**。有厚度的卡片、透视、动态投影、几何结构、运镜先查 [三维工作室与 Three.js](docs/studio/THREE-STUDIO.md) 和 [Cinema](docs/studio/CINEMA.md)，无需 Blender。只有明确指定 Blender、接手 .blend 或内置工具无法满足要求且已获授权时再使用 Blender。
- **本机应用授权**。先用 wsmotion_workspace 的 settings、path=access 一次读取 apps 实存开关和 API 池。仅查开关可用 path=apps。Blender、Ableton Live、WsMJ 和 Codex CLI 批量生图关闭时禁止搜索安装、检测、启动或调用，禁止改开关、直接执行外部命令绕行。用能满足需求的内置工具，只有确需该应用时才请用户开启。Codex CLI 开关仅控制批量生图，单张内置生图与 Agent 消息独立。

### 开工与选镜

- **剪辑开工与素材预读**。从素材目录选镜前按 [VIDEO-INDEX.md](docs/studio/VIDEO-INDEX.md#剪辑开工) 运行只读 `python scripts/video_index.py intake "<素材根目录>" --mode visual|dialogue|mixed`（建筑/航拍/混剪默认 `visual`，访谈/口播用 `dialogue` 并在 prepare 加 `--audio`，混合片用 `mixed` + `--sound-key`）。缺索引按 `handoff` 执行，默认最多 24 组，已授权 CLI 优先，宿主子 Agent 补缺。完成后重跑 `intake` 验收。索引只写可复核视听事实，严禁写入审美、评分或选段决策。
- **任务与接力**：一个视频任务只占一个项目标签，备选稿用 `python -m motionforge version "<ID>" --create "短版本名"` 在原项目内另存，共享素材不覆盖旧依赖。续作先跑 `python -m motionforge handoff "项目名称"`；首次制作复制 `tasks/_template/` 到 `tasks/<YYYYMMDD-HHMM-slug>/` 并登记台账。收工更新 `00-brief.md` 开头「当前接手状态」、`task.json` 的 `aliases` 和台账。
- **新片制作前问答**：新片制作、衍生新片或「准备开始制作」时，先只读核对资料，再发一轮原生选择题确认底图处理、时长、画幅和配乐来源。视频默认同步生成音效、不生成音乐，不再单问音效；未收到用户实际答复前不得开工、上传或发起生成，确认结果写入 `02-work/intake.json`。完整题表与字段见 [production-workflow.md](knowledge/guides/production-workflow.md#2-制作前问答)。

### 即梦与交付

- **即梦与音画生成**：默认 **Seedance 2.6 Flash**（`seedance_2.6_flash`）+ **`720p`**；每批免询额度 **≤100 积分**，超限或报价不明整批暂停（禁拆单）；即梦主素材预排按 24 fps，收片以逐帧时间戳核验有效帧率，工程与分镜对齐。正常速度一律用原片，仅在已确定后期慢放时对该镜头去即梦生成补帧版，按[补帧规则](knowledge/guides/production-workflow.md#即梦生成额度模型与补帧)对比验收，保留时间轴帧率。审稿/改稿/提交前先跑 `python -m motionforge dreamina-guides ad`（人物戏 `drama`、补拍 `pickup`）。提示词末行默认加「备注：仅生成音效，不生成音乐」（静音改「不生成音效，不生成音乐」）。独立音频默认由 Agent 用 Sound 制作，详见下文。动态参考用 `inspire --dynamic --json`，不进浏览器点播。Blender 仅走原生模式（[BLENDER.md](docs/studio/BLENDER.md)）。
- **即梦生成时长**　每个独立任务至少 4 秒，仅支持整数秒。先合计同任务所需的连续素材时长，生成秒数取 `max(4, ceil(所需秒数))`。按生成时长核价和提交，保留剪辑净长与分镜内部帧级节拍，额外帧作为剪辑余量。
- **默认交付与画布规范**：校验用 `validate` + `contact-sheet` + 启动 Studio 并确认 `/api/project`，直接交付 `http://127.0.0.1:8765/?project=<任务目录名>`；仅用户明确要求时才导 MP4/AE。多镜头与复杂组件必须标 `group` 分层路径。渲染画布默认最长边 **1920** 且两边偶数（`meta.designCanvas` 保留原坐标），即梦主素材预排 **24 fps**，其余原生默认 **25 fps**（包装/字幕沿用主片帧率）。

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

- **MJ 数量**：每张目标图默认对应 1 个任务、4 张候选。两张目标图同批提交 2 个任务，返回 8 张候选。每批最多 10 个任务、40 张候选，按实际需求提交，不凑满批次。超出上限按已授权的任务数分批，已收图和已受理的任务不重投。

- **MJ 速度**：按 [WsMJ 速度规则](plugins/wsmj/README.md#速度与回执) 执行。先读 settings/apps 的 wsmj-fast，关闭或未知只用 Relax，禁止 Agent 自行开启。开启后默认 Fast 不写死 `--fast`。首次失败或编号查无任务立即核对 Fast 余额与创建状态。余额用尽且确认未创建时自动切 Relax 一次，当前批次余下未提交任务沿用 Relax。不要把失败回执里的 UUID 当作成功任务。
- MJ 仅在用户手动开启 Fast 后默认 Fast。额度耗尽未受理，或提交后按 ID、提示词、最近历史和队列复核两次（间隔≥90秒）均无任务，自动原素材原参数转 Relax 一次，记录两次提交并继续查原单，同批后续默认 Relax。匹配只跟踪收图。等待、查询失败、验证或权限拦截不重投。Relax 不重投，不买时长。开关允许范围内用户指定速度优先，此切换规则优先于 WsMJ 文档。

**MJ 审阅页交付**（覆盖插件与技能的默认选片步骤）

- 用户要出图供自己挑选时，保留原图，按组和编号生成审阅页。完整交付时只回复审阅页链接。若有缺图或链接不可用，简述缺项，不将未下载的图片计入本地可选数量。
- 用任务状态、文件数量、文件头和页面引用核对交付。允许程序为页面制作缩略图，禁止把候选原图、缩略图、拼图或审阅页截图送入模型，也不另做视觉评分、排序或推荐。
- 用户提供的输入参考图仍可按需查看。用户描述风格或要求重跑不等于要求评价成图。只有明确要求视觉检查、代选、对比或处理指定图片时，才查看完成该要求所需的图片。

| 场景 | 文档 |
| --- | --- |
| 新片问答、即梦积分/补帧/提示词、配乐、动态参考、AI 增强细则、画布修复 | [knowledge/guides/production-workflow.md](knowledge/guides/production-workflow.md) |
| Agent 原生剪辑、`wsmotion_cut` 与离线 `spec` 命令 | [knowledge/guides/agent-cut-workspace.md](knowledge/guides/agent-cut-workspace.md) |
| 素材索引开工与 CLI、宿主并行标注 | [VIDEO-INDEX.md](docs/studio/VIDEO-INDEX.md) |
| 内置三维、透视和投影 | [Three.js](docs/studio/THREE-STUDIO.md) · [Cinema](docs/studio/CINEMA.md) |
| 已授权的 Blender 专项 | [BLENDER.md](docs/studio/BLENDER.md) |
| 多段首尾帧串联与接点修复 | [knowledge/guides/首尾帧串联.md](knowledge/guides/首尾帧串联.md) |
| AI 神经增强部署与 GPU 验收 | [WINDOWS-DEPLOYMENT.md](WINDOWS-DEPLOYMENT.md) |
| 本机安装、CLI 与导出参数 | [README.md](README.md) · [scripts/probes/phase0/README.md](scripts/probes/phase0/README.md) |

## 即梦制作包开工检查

涉及即梦视频或动态底图（即使已有逐镜提示词）时，在首次审稿、改稿或上传报价前：

1. 在仓库根目录按题材按需执行 `python -m motionforge dreamina-guides ad`（人物戏用 `drama`，补拍加 `pickup`，可组合）；若输出截断分段补读。
2. 对照原图和动作逐镜构思，自由选用适合镜头的生成模式（`m2v`/`first_last_frame`/`t2v`）。
3. 用 `python -m motionforge dreamina-prompt` 离线预览单镜成稿。模板仅供阅读，严禁直接提交。

## 极简 Token 读写与验帧闭环

1. **接手与大纲（禁整文件读大 `spec.json`）**：已知完整版本 ID 的剪辑先用 `begin` 获取 handoff。需定位项目时跑 `python -m motionforge handoff "项目名称"`；离线探查用 `python -m motionforge spec <工程> --summary`（可加 `--group`/`--track`/`--type`/`--range`/`--fields`/`--assets`），离线校验写入用 `python -m motionforge edit <工程> --dry-run`。
2. **原生剪辑（MCP `wsmotion_cut` / CLI `python -m motionforge cut`）**：`begin` 已含 `inspect summary:true` 和可选的 `target` 查询，按需补查缺失字段。明确小改优先用 `revise` 合并试算、回读和校验。其他操作用 `edit dryRun:true` 或 `apply` 内部试算，传 `verify:true`、`check:true`、唯一 `requestId`、`revision`、`fingerprint`。详见 [小改](knowledge/guides/agent-cut-workspace.md#小改)。
3. **校验与窗口拼图（零浏览器）**：提交已返回 check 就直接看拼图和告警，补验用 `wsmotion_project_contact_sheet` 传 `validate:true`，核对 `valid` 和 `fontWarnings`。局部修改用 `since` 传改前游标 `before` 或指定 `start`/`end`。仅校验用 `wsmotion_project_validate`；任意参考片抽帧用 `python -m motionforge frames <视频> --start/--end`。灵感检索先用 `inspire --query "..." --brief`，命中后再用 `--id <ID>` 取全表。
4. **交付 Studio Lite**：调用 `wsmotion_studio_start`（或 `studio --detach`），确认 `apiReady: true` 后把实际 URL 交给用户。端口 `8765` 若在 Windows TCP 排除区间，先查 `netsh interface ipv4 show excludedportrange protocol=tcp` 再传备用 `port`（如 `18765`）。热重启/状态/停止分别用 `wsmotion_studio_restart`、`wsmotion_studio_status`（默认只返回状态，项目列表传 limit）、`wsmotion_studio_stop`。

## 专项流程路由

- **广告片创作、镜头卡与按组提交**：按[广告片创作](knowledge/guides/ad.md)读取创意脚本、盘点素材、分组并回读。制卡参考与视频用图分开，用户选片。

- **短剧模式、诊断、台词、导演与执行脚本、短剧提示词**：优先按 [短剧制作](knowledge/guides/drama.md) 选对应章节。普通人物戏仍用 dreamina-drama。

- **参考视频 + PDF 复刻**：读 `knowledge/guides/复刻指导-全模态输入规范.md`，新片仍须先过制作前问答。
- **剪辑开工与素材索引**。先按 [剪辑开工流程](docs/studio/VIDEO-INDEX.md#剪辑开工) 执行 `intake`，先查在途组。需要建库时默认 `prepare 库名 --agents 24 --dispatch`，使用已授权 Codex CLI。按派单表让宿主看图子 Agent 补 fallback 组，held 先核回执。主 Agent 复核后独自 accept。
- **实拍访谈与剪映交接**：读 `knowledge/guides/interview-edit.md`；锁剪后跑 `python -m motionforge interview <spec>`（仅授权时加 `--jianying`）。
- **参考调色与 S-Log3 分区**：读 `knowledge/guides/agent-grading.md` 与 `knowledge/guides/camera-grading.md`。
- **首尾帧串联与接点修复**：读 `knowledge/guides/首尾帧串联.md`。
- **AI 神经增强与 GPU 验收**：读 `WINDOWS-DEPLOYMENT.md`，检查 `/api/neural/setup` 或 `/api/three/dlss5` 并跑 `scripts/dlss5/verify.py`。

## 生成式 AI 提示词

**即梦引用图片**　正文使用 `@素材全名` 逐张标记用途。按 [广告分册](knowledge/guides/ad.md) 用 `dreamina bind-prompt` 核对，提交时将引用替换为对应图片节点并保留有序 `--ref`。

**即梦多图生成默认只作视觉参考。** 同一视频任务使用两张及以上图片时，按实际图序说明各图提供的造型、环境、材质或动效。保留主体一致性、动作逻辑与节奏，让即梦依动作自然构图、运镜和衔接。不要要求 1:1 复刻、逐张切回原图或把图序当首尾帧。仅在用户明确指定时锁定相应画面。新稿、改稿、补拍和提交前复核均适用。

先按 `knowledge/guides/dreamina-prompts.md` 及对应分册（`ad`/`drama`/`pickup`）做空间层次、机位光学、节奏匹配与物理因果设计，再用正向视觉语言成稿（少堆负面禁令），自由选用 `m2v`/`first_last_frame`/`t2v`，【】抬头分段，末尾【声音】统领备注（默认「备注：仅生成音效，不生成音乐」；静音改「备注：不生成音效，不生成音乐」）。

## 工作区 API 池

- **即梦画布命名**　新建画布时，名称最前面写创建当天的本地日期，格式为 `YYYYMMDD · 项目名`。只保留八位年月日，不附时分秒。例如 `20261227 · 峰回浪起时 · 平安2027第31届高峰会`。核对当前画布的名称、项目 ID 和链接后写入交接，后续按 ID 复用。

- 即梦 CLI 由用户在「设置 → AI 服务 → 即梦 CLI」指定账号和浏览器。Agent 先查池，再用 `python -m motionforge dreamina <命令> …`（如 `model list --type video`），命令在前。创建或切换画布会用指定浏览器打开，已有画布用 `python -m motionforge dreamina open-canvas "<webUrl>"`。不得直接运行原 CLI、自选 profile、代登录、切号或通过设置接口改授权。账号未指定、身份不一致或外部工具无法确保使用指定账号时停止并告知用户。

- **独立音频首选 Agent 自带 Sound**。配乐、音效、环境声、旁白和对白按 [音频制作](knowledge/guides/production-workflow.md#配乐动态参考与逐画板底图) 执行，遵循 `audiogen:generate-audio`。确认生成配乐后，`python -m motionforge music <任务目录> --prompt "..."` 默认仅准备 Sound 请求，Agent 接手生成和验收。只有用户明确指定具体第三方音乐模型时才使用该模型，不自动切换。
- 已开启的 AI 服务会按勾选的分类（视频/图片/音频）和已选模型自动汇总进调用库 `catalog`（`wsmotion_api_settings_read` / `workspace settings`）。图片遵循上方内置生图规则。内置批次不自动转付费服务。另有明确授权的 API 生图请求才使用 `python -m motionforge image`。
- `workspace settings --path access` 或 `wsmotion_api_settings_read` 查看 API 池，每次调用前确认对应配置的 enabled 和 available 均为 true。关闭时请用户在设置中开启，不自行授权或绕行。更新工具支持 save、test、delete，测试仅限已开启的服务。需要手填 Key 时引导打开 `<Studio URL>/settings`。

## 禁区

- 普通制片、改 `spec.json` 或查参考禁止唤起浏览器子代理；仅改 `motionforge/studio/web/` 前端代码或排查 UI Bug 时允许。
- 严禁把 API Key 写入对话、提示词、工程文件或日志。
