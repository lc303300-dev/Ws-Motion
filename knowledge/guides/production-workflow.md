# 新片制作与执行细则（按需读取）

开工记录兼容、整批核价与恢复见[问答与积分](intake-credits.md)。换窗口通过[工作区](workspace-agent.md)核实决定和实际入轨。

本指南承接从 `AGENTS.md` 拆出的完整流程细节，在**新片开工、生成式视频/配乐、AI 神经增强检查或存量奇数画布修复**时按需读取，避免每轮对话重复占用常驻上下文。

## 1. 更新后的 AI 神经增强检查

用户安装、拉取更新或迁移工作区后，主动按 [Windows 部署与 GPU 验收](../../WINDOWS-DEPLOYMENT.md) 检查 AI 神经增强。新版 Studio 已运行时可读取 `/api/neural/setup`。只更新时无需重启，直接在仓库根目录执行下方命令。

```powershell
.venv/Scripts/python.exe -X utf8 -c "from motionforge.studio.neural_setup import status; print(status())"
```

普通剪辑不依赖此项。按返回状态处理：

- `missing`：按清单补环境。旧版可能仅缺 `preview.exe`。向用户说明社区 DLL、VE 来源、许可和下载量；已有明确授权可沿用，未授权时先确认再运行社区安装。不要覆盖自定义 VE 或正在使用的组件。
- `verify`：运行 `.venv/Scripts/python.exe -X utf8 scripts/dlss5/verify.py`。失败时按实际报错排查，不能将文件存在或三维可用当作完整验收。
- `verified`：表示本机已有匹配的验收记录。更换显卡后主动复测。交接时说明实际通过的路径和未解决项，引导用户在原片版本的「Agent 剪辑 → AI 增强」试用。

## 2. 制作前问答

用户发起新视频制作、衍生新片，或要求「读取资料，准备开始制作」时，先只读核对需求、画板、参考片和已有音视频，再在当前任务聊天调起一轮原生选择题。资料已给出的规格作为推荐项，仍由用户提交确认。续作已确认工程时复用原答案，只有本次变更涉及的新决定需要补问。

普通执行使用 `functions.request_user_input_async`，Plan 模式使用 `functions.request_user_input`。按资料填写题目和选项，一轮确认下面四类决定：

| 决定 | 选项 |
| --- | --- |
| 底图处理 | 按[逐镜制作决策](shot-plan.md)只读预判并推荐。现有素材缺目标动作时优先推荐即梦整镜生成或补拍，说明涉及镜号及本地包装范围。也可沿用已有素材或按用户要求只做本地运镜。 |
| 成片时长 | 推荐资料中的实际时长或按内容估算的时长，提供有意义的替代时长。 |
| 成片画幅 | 推荐设计稿画幅，提供适合本次交付的替代画幅。 |
| 声音 | 仅确认未指定的配乐来源。视频默认随片生成音效、不生成音乐，直接记录 audio.generateSoundEffects=true，不再询问音效。用户明确静音时记录 false。 |

- 工具限制题数时，合并时长与画幅，声音只列配乐来源，给出针对任务的完整组合，允许自由填写。工具不可用或用户看不到问答时，在聊天中一次给出同样的选项。
- 异步问答提交后在本轮等待用户实际答复。等待期间可继续只读核对，收到完整答案后才开始制作、上传或发起生成。部分答复只补问缺项。建议选项、预选状态和等待超时都不算答复。审计已完成的任务不触发新片问答。
- 开工后将确认结果写入任务的 `02-work/intake.json` 和 brief：记录 `confirmed`、`backgroundMode`（`provided`、`camera` 或 `dreamina`）、`videoBackground`（是否授权生成视频底图）、`duration`（秒）、`ratio`，以及 `audio.musicProvided`、`audio.generateMusic`、`audio.generateSoundEffects` 三个布尔值。选择生成时记录对应镜头和素材来源。新片默认交付 Studio Lite，问答中的素材生成决定和成片导出分别遵循各自的用户授权。

## 3. 动态参考与执行路线

创作经验可跳过。用户目标和手头资料优先。workspace `guides` 按问题查[工作台](av.guide.json) `av/index`，已知任务直取如 `av/use/board`，`fields=try,avoid,check`。需要再查[画面](av-visual.guide.json) `av-visual/index`、[声音](av-sound.guide.json) `av-sound/index`、[剪接](av-edit.guide.json) `av-edit/index`。查[证据](av-cases.guide.json)用 `av-cases/find` 的 `visual,edit,sound` 字段或指定案例。只迁移符合当前资料的关系，原片时间和测量值不可当预设。

### 即梦生成额度、模型与补帧

核实视频超清能力用 `python -m motionforge dreamina model upscale --kind post_edit --type video`。在 `data.matches[].postEdit.params` 中找到 `name=model_name`，检查 `rule.stringValues`。这是后处理参数，提交时用 `--model`。生成模型的 `model find` 返回空列表不能判定超清不可用。

视频超清默认用 **火山快速超清 2K**。通过 `python -m motionforge dreamina node upscale video --node-id <节点ID> --dry-run` 验参，省略时分别补入 `--model video_upscale_mediakit_fast` 和 `--resolution 2K`。手动指定优先。验参不报价，提交前仍须核对整批积分。需支持 `--model` 的即梦 CLI（已验证 1.6.1），旧版不支持时停止，不改用其他计费模型。普通生成、图片超清和导出不自动套用此设置。

- 本工作区即梦生成任务的免询问额度为每批合计 **100 积分（含）**。用户已授权在此额度内按实际报价执行，服务端要求凭证时按官方流程办理。超过上限或报价不明时整批暂停，列明分项、合计，获用户明确同意后再执行。不得拆单绕过上限。免费补帧仍限定 0 积分。
- 即梦视频与动态底图默认使用 **Seedance 2.6 Flash**（`seedance_2.6_flash`），分辨率 **`720p`**，除非用户明确指定其他模型或分辨率；执行前另按当前即梦 CLI 的实际模型、报价与积分批准规则处理。
- **即梦时长按生成任务计算**　只支持整数秒，最短 4 秒。同组分镜按帧合计，连续底片按实际覆盖区间计算，后期叠加部分不重复计时。需要生成的秒数为 `max(4, ceil(所需帧数 / 项目帧率))`。独立 1.5 秒镜头生成 4 秒，合成一组的 1.5、2、1.5 秒三拍共生成 5 秒。7.5 秒生成 8 秒，余量供剪辑选用。生成参数与报价按整秒，成片按原定帧数，不为取整变速或补帧。
- **即梦原片与工程帧率**　以即梦为主素材时先按 24 fps 排镜。收片用 ffprobe 查看视频流的 `r_frame_rate`、`avg_frame_rate`、`time_base`、实际解码帧数和逐帧显示时间戳。先核对首末帧之间的间隔数与经过时间，再用实际节奏设置工程、分镜与合成帧率。不同来源逐条复核，按时间戳原速采样，重算累计切点，保持音画时长。
- **样片记录**　2026-10-07-2242 样片共 241 帧，首末显示时间分别为 0 和 10 秒。相邻帧间隔为 50 毫秒与 33⅓ 毫秒交替，120 对共 240 个间隔，平均节奏 24 fps。`r_frame_rate=60/1`，`avg_frame_rate=14460/601`，这条样片为变帧率。后续文件以各自实测为准。
- **补帧仅用于后期慢放**　普通速度用原片，默认关闭补帧。只有剪辑已确定将素材降速播放，才为对应镜头去即梦生成单独的补帧版。慢推、慢动作提示、`"slowMotion": true`、正常速度预览卡顿、帧率对齐均不触发补帧。排查播放和时间戳问题时保持原片。单镜头补帧不改变全片帧率。
- **单独启用并对比验收**。先核对有效帧率，已满足需求则跳过。确需即梦 60 fps 版本时，仅给对应的 `shots.pNN` 设置 `"interpolate60": true`（默认关闭）。只用 0 积分权益，需付费或权益不可用时暂停补帧并告知用户，不复制帧充数。保留原片，另存补帧版。按相同速度对比播放并检查连续帧，重点查看运动边缘、遮挡处和人物细节，核对帧率、时长与音画同步。只有流畅度明显改善且无明显伪影才采用，否则回退原片或调整剪法。

### 即梦审稿与提示词规范

- 编写或审查即梦视频提示词前，按题材按需读取对应分册（`python -m motionforge dreamina-guides ad`、`drama`、`pickup`，可组合；输出截断时分段补读）。
- 编写、改写或审查即梦视频和动态底图提示词时，读取 [dreamina-prompts.md](dreamina-prompts.md) 及对应分册（`dreamina-ad.md`、`dreamina-drama.md` 或 `dreamina-pickup.md`）。先做空间层次、机位光学、节奏与时长匹配及光材物理因果设计，再用正向视觉语言成稿，避免堆砌负面禁令；按镜头需要自由选择 `m2v`、`first_last_frame` 或 `t2v`；人物戏按需读 `dreamina-drama.md` 融入情绪、潜台词与机位调度。正文按内容用【画面】【表演与对白】等抬头分段，末尾用【声音】统领声音要求与备注。模板仅供 Agent，直接交付中文成稿，不把模板发给模型，不写入学习材料名称、出处和时间码。
- 使用即梦 AI 等生成式 AI 编写或提交视频、动态底图及音效提示词时，默认在每条提示词末尾单独加一行「备注：仅生成音效，不生成音乐」。已有同义备注时不重复添加。用户明确要求静音或不生成音效时，改为「备注：不生成音效，不生成音乐」。配乐按用户确认的方案单独处理，独立配乐任务不加这条备注。
- 多段首尾帧视频串联、连续运镜或修复接点跳动和停顿时，先读 [首尾帧串联指南](首尾帧串联.md)，分别检查构图、运动速度、重复动作和播放时序，按接点前后连续帧验收。

### 配乐、动态参考与逐画板底图

确认后按[逐镜制作决策](shot-plan.md)执行。即梦未取得视频时保留该镜工程原状，报告中的 `applied: unchanged` 表示尚未完成。只有明确选用 `camera` 才写入本地运镜。

- 新增独立音频默认选 Agent 自带的 Sound，按 `audiogen:generate-audio` 执行，保留用户指定的素材、声音和制作方式。视频生成仍附同步音效。先听已有声轨，只为需要补充或替换的部分制作独立声轨，避免动作音效重复。静音、沿用原声和无配乐选择优先。
- 需要单独的音效、环境声或已确认的原创器乐，用 Sound 的 `generate_audio`。旁白、对白按技能语音指南分角色用 `extend_audio` 生成干声，单独混音。制作前按工作区要求核对 API 池和工具可用性，不自行开启配置。不可用或任务状态不明按技能恢复，禁止自动转交其他模型。
- 确认新配乐后可运行 `python -m motionforge music <任务目录> --prompt "风格、乐器、节奏与段落"`。默认返回 `agent_required` 和按片长准备的 Sound 请求，尚未提交。Agent 调用插件并检查结果。超过 180 秒先按技能规划长音频。仅当用户明确指定具体 Suno 模型，才在 Atlas 音频池已开启且可用时加 `--model <用户指定模型ID>`。
- 配乐存入 `02-work/music/sound/`，其余独立音轨放在 `02-work/audio/`。按技能保留续作文件，工程只引用选定的音频。试听后复制到 `project/assets/`，用稳定 ID 编入时间轴，试算、提交、回读并核听起落点、动作同步、对白清晰度和混音。
- 需要寻找同类动效灵感或构图参考时（按需参考，已有明确创意方案或用户参考片时无需强查或强套案例），可从题材和镜头动作提炼 3–5 个关键词，用 `python -m motionforge inspire --query "..." --dynamic --brief --json` 先看精简候选列表，命中后再用 `python -m motionforge inspire --id <ID>` 取完整配方/分镜表。参考片 `01-ref/` 直接用 `python -m motionforge frames <视频> --start <秒> --end <秒> --count 8 --max-edge 1536` 出多帧拼图看画面，**不要专门开浏览器去 `/references` 网页点播视频**。
- 确有适合委派的批量工作时，可用 [全局 OAR MCP](../../docs/operations/OAR-DEPLOYMENT.md) 调用 DSH，并在 brief 记下实际执行路线。逐画板需要底图处理时，用 `python -m motionforge backgrounds` 读取已确认方案、接入即梦或应用本地运镜。遇到即梦要求积分批准时记录待确认状态，收到批准后复用原提交。

### 三维镜头优先内置工具

优先[三维工作室与 Three.js](../../docs/studio/THREE-STUDIO.md) 或 [Cinema](../../docs/studio/CINEMA.md)。三维卡片、真实厚度、透视相机、灯光和动态投影用 Three.js 脚本。先读 workspace settings --path apps，关闭时不得查找、检测或调用外部应用。

### Blender 三维镜头

Blender 只使用[原生制作模式](../../docs/studio/BLENDER.md)与 [wsmotion-blender](../../.agents/skills/wsmotion-blender/SKILL.md)，保留可编辑 `.blend`，通过本机 Blender 和可信 `bpy` 脚本执行，合成时只接收成品媒体。[本地素材库入口](blender/local-assets.md)。用户指定的成片参考贯穿试做、修改和交付；复原项目另用[原始资料核验还原度](blender/reconstruction.md)。在 brief 分开记录还原依据、参考片时间码与成片差距、实际审看范围、技术结果及用户确认。

## 4. 画布与编码细节

- `meta.designCanvas` 保留设计稿原始画板像素（如 `1125×2000`、`1080×1440`），`meta.renderCanvas` 由 `motionforge/core/canvas.py` 等比推出最长边 1920 并按偶数向上取整（`1125×2000 → 1080×1920`，`1080×1440 → 1440×1920`，`1920×1080 → 1920×1080`）。导入器 `extract ai` / `extract pdf` 默认按此规则建工程，`--long-edge` 可改目标长边，`--width` 仍是显式覆写。图层坐标继续用设计画板像素。
- 奇数边长会直接导致 MP4 (`yuv420p`) / WebM (`yuva420p`) 编码失败。接手存量奇数工程时先跑 `python -m motionforge canvas <任务或工程目录>` 只读核对，确认后再加 `--write` 就地规范化。`validate` 的 `canvasIssues` 提示奇数边长，`canvasAdvisories` 提示偏离默认长边。
- 原生制作默认 25 fps。已有视频加字幕、包装、叠加或再合成时，先用 ffprobe 或 PyAV 核对主片帧率、时间戳、时长与帧数，在 `meta.fps` 和导出时沿用源帧率（保留 `30000/1001` 等分数精度）。遇到可变帧率时按时间戳对齐，若必须转固定帧率则记录并核对音画同步。云海洲 BGM01 参考片（`1440×1920`、50 fps、HEVC，视频平均码率约 21.67 Mbps，总码率约 21.93 Mbps）供同类成片参考。
