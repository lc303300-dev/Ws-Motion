---
name: wsmotion-studio
description: >-
  Start video editing and source indexing (剪辑开工、素材预读、索引交接).
  Prepare new videos from scripts, storyboards or production packs, including
  即梦视频、动态底图、逐镜提示词编写与审稿. Load the current directing standards first.
  Agent-first MotionForge workflow through the wsmotion MCP tools or the
  equivalent CLI: validate spec.json, assets, and font coverage; render a
  labeled multi-timestamp Skia contact sheet for frame review without opening
  a browser; manage the workspace API pool for video, image, and audio; and
  keep Studio Lite running in the background only for human delivery and
  editing.
whenToUse: >-
  Start at video intake, including packages with existing prompts and direct Dreamina CLI use.
  Load when a task touches a MotionForge project under tasks/, when the user
  asks for a motion breakdown from a reference video and PDF artboards,
  wants to validate, preview, check frames, or deliver a spec.json project, or
  when Studio Lite or the workspace API pool must be configured, started,
  restarted, inspected, or stopped.
---

# Ws-Motion Agent 主导工作流

## 即梦制作包开工检查

- 本工作区即梦生成任务的免询问额度为每批合计 **100 积分（含）**。用户已授权在此额度内按实际报价执行，服务端要求凭证时按官方流程办理。超过上限或报价不明时整批暂停，列明分项、合计，获用户明确同意后再执行。不得拆单绕过上限。免费补帧仍限定 0 积分。

- 即梦视频与动态底图默认使用 Seedance 2.6 Flash（`seedance_2.6_flash`），分辨率 `720p`。慢放、慢推等需要流畅运动的镜头，默认先在即梦原视频节点免费补到 **60 fps**（`node interpolate video --node-id <原节点> --fps 60 --wait`），完成后下载补帧产物，再剪辑。使用 MotionForge 时为这些生成镜头在 `shots.pNN` 记录 `"slowMotion": true` 以启用自动补帧。先核对有效帧率，已达目标则复用。若需扣积分或免费权益不可用，暂停并告知用户，禁止擅自付费或以复制帧代替。保留原片，另存新素材，核对实际帧率、连续帧、时长及音画同步。此类整片默认使用 60 fps 时间轴，按秒保留剪辑点和图文动画。用户另有明确要求时按其要求执行。

只读盘点文件、规格、账号和制作问答可先做。涉及即梦视频或动态底图时，即使已有逐镜提示词，也要在首次审稿、改稿或准备上传和报价之前完成以下步骤。直接用即梦 CLI 和走 backgrounds 同样适用。

1. 先走 video-director-prompt 导演与语料流程。在仓库根目录执行 `python -m motionforge dreamina-guides ad` 通读总则与广告实景分册。人物戏用 `drama`，补拍加 `pickup`，混合任务可一次传入多个分册。若输出截断，分段补读对应文件。旧版 CLI 没有此命令时，直接读下文「生成式 AI 提示词」指定的仓库原文。
2. 对照原图和动作逐镜复核，已有稿件也要检查。用户指定原文直用时保留原稿。在任务 brief 记录实际读完的分册和审过的镜号，未审的镜头不报已通过。
3. 用 `dreamina-prompt` 离线预览拟提交的单镜成稿，核对最终正文与声音选项。模板仅供阅读，禁止作为生成输入。格式检查通过不能代替导演审稿。

适用于 Codex、Antigravity、Claude Code、DeepSeek Harness 等任意 Agent。**核心原则：Agent 通过本地文件、MCP 与 Skia CLI 主导创作与验帧；Studio Lite Web 端是交付给人类用户的交互画布，普通制片任务严禁为此启动浏览器。**

接手已有项目时，先运行 `python -m motionforge handoff "项目名称"` 读取本机上下文。名称有歧义时请用户从候选中选定。按修改范围追到工程图层和关联素材，收工时更新 brief 开头的「当前接手状态」。

## 参考视频与 PDF 画板复刻

从 Ws-Motion 仓库根目录读取 `knowledge/guides/复刻指导-全模态输入规范.md`，配合参考视频和 PDF 使用。逐画板核对静态版式，按时间码记录运动、遮挡与转场，再对齐两类证据。区分实测值和推断值，按指南第 7 章输出复刻指导中的 JSON，转成工程后再校验。

仅分析资料时保留原工程。进入新片制作时，按仓库 `AGENTS.md` 完成制作前问答，收到用户确认后再创建任务或生成素材。

## 剪辑开工

按本次成片对原声的依赖选择 `intake --mode`，用户明确要求优先。建筑展示、航拍、配乐混剪默认 `visual`，只验画面。访谈、口播或对白主导用 `dialogue`，核实有声原片，准备新段加 `--audio`。混合片用 `mixed`，选镜后用可重复的 `--sound-key` 指定保留同期声的段。模式写在任务 brief，不修改共享素材库的事实记录。

从素材目录选镜头前，按仓库根目录《VIDEO-INDEX.md》的「剪辑开工」运行 `python scripts/video_index.py intake "<素材根目录>"`。完整索引直接用。缺少索引时，把实际返回的 handoff 文字交给用户，默认建议转给其他 Agent（如 DSH），也可在同一工作区新窗口选 Luna 级轻量模型。主剪不自动代读整库。收到回执后复查覆盖情况，检索并回看候选。已定位的局部修改跳过此步。

收到素材索引任务时按《VIDEO-INDEX.md》的「索引执行规范」操作。DSH 主 Agent 首次 scan、dedupe 后执行 prepare <库名> --agents 12，按 dispatch.json 并行派发，一组一名子 Agent，名额不足就分轮。子 Agent 只看本组全部拼图并写本组答案，不再转派，不调用库命令。主 Agent 用 check 验收，仅返工失败组，独自 accept 后继续。声音无法核实留待办，遇 no_fresh_windows 运行 status 并停止。不另写脚本、下载模型或发起新片问答。仅记录视听事实，禁止评价、创意推断及剪辑建议。主剪遇 review 直接检索已有记录。

## Agent 原生剪辑

剪辑优先用 `wsmotion_cut` 或 `python -m motionforge cut "<明确版本 ID>" --at <秒>`。先 inspect 读取 revision 和 layer:、audio:、fx: 目标，再 edit 试算与提交，复读同一版本。MCP 的 request 与 CLI 的 `--file` 共用 UTF-8 JSON，传 `{"action":"describe"}` 查看命令。剪辑、变速、音频、调色与神经增强直接走原生接口，预览用 preview、listen。视图参数用 view 交付给用户。详见仓库 `knowledge/guides/agent-cut-workspace.md`。

## 实拍访谈剪辑与剪映交接

实拍访谈、对话合集、核对脚本漏剪或转交剪映时，读仓库根目录的 `knowledge/guides/interview-edit.md`。按原声核实人物和句尾，盘点每个源文件，按参考片的剪口、人物反应与色彩取样，建立版本化核对表。锁剪后运行 `python -m motionforge interview <spec>` 并复查取舍、口型和剪口。用户要求时才用 `--jianying` 生成链接式草稿。默认由 Agent 调色后按需做神经增强，单主轨逐镜引用成片，图文、原生字幕、分组对白和配乐独立。回读 verified.json 的 finished 模式及轨道清单，不另加灰片、LUT 或增强轨。仅用户明确要求双轨实验时加 `--neural-layer <0到100>`。只在用户已授权对应本机草稿库时新增草稿，禁止更新旧草稿和全局索引。

## 参考调色与回归检查

已有剪辑按参考片调色时，参阅 仓库根目录的 `knowledge/guides/agent-grading.md`。优先核对素材 ID、拍摄元数据和取样时间。若有锁剪映射且原片是 50p 全范围 10 位 Sony S-Log3 / S-Gamut3.Cine，先读 `knowledge/guides/camera-grading.md`，按 `grade --finish` 做人物、服装和环境分区，检查遮罩、预览代理与原片回读。只有 SDR 输入时核对技术转换。同机位同光线用 `grade --reference … --scenes …` 联合分析，访谈带上本地 YuNet 模型。先看预测图，应用到命名版本后用同一计划对前后版本运行 `grade --audit`。对照实际合成帧和剪口，记录未改善项、脸框覆盖和实测范围。亮度通过不能代表审美验收。

## 生成式 AI 提示词

编写、改写或审查即梦视频和动态底图提示词时，Agent 先走视频导演提示词流程并读取仓库 `knowledge/guides/dreamina-prompts.md`。人物戏把贯穿表演的情绪、关系与潜台词直接写入提示词正文，保留关键动作，给自然反应留出空间。无人物时从观看感受与展示目标出发。Agent 根据视频继承要求、是否切镜及明确同步点自行选用 T1–T5，只有总时长时不强拆秒数。局部改稿优先沿用原结构，正文按内容用【画面】【表演与对白】等抬头分段，末尾用【声音】统领声音要求与备注。按任务读取同目录 `dreamina-drama.md`、`dreamina-ad.md` 或 `dreamina-pickup.md`，核对动作因果、空间连续性与镜尾状态。交付前按总则的「成稿复核」检查实际发送的正文，尤其是精简、静音和补拍后的版本。模板仅供 Agent，直接交付适合本镜的中文成稿，不让用户填表，不把模板发给模型。模板只保留通用写作规则，学习材料的名称、出处和时间码不写入模板。

使用即梦 AI 等生成式 AI 编写或提交视频、动态底图及音效提示词时，默认在每条提示词末尾单独加一行「备注：仅生成音效，不生成音乐」。已有同义备注时不重复添加。用户明确要求静音或不生成音效时，改为「备注：不生成音效，不生成音乐」。配乐按用户确认的方案单独处理，独立配乐任务不加这条备注。

## 首尾帧串联与接点修复

接手多段连续运镜时，按[首尾帧串联指南](../../../knowledge/guides/首尾帧串联.md)定位重叠动作，先对齐画面，再复查前后速度。用户反馈“还是顿”时，比较渲染帧与素材帧的位移、时间戳和图层切换，保留分层版本及修改前后数据。

## 1. Agent 校验与视觉验帧（零浏览器）

- 已挂载 `wsmotion` MCP 时：
  - 调用 `mcp__wsmotion__wsmotion_project_validate` 核验 `spec.json` / 素材 / 字库覆盖；
  - 调用 `mcp__wsmotion__wsmotion_project_contact_sheet` 生成多时间点标注拼图，默认落在
    `project/.cache/agent-contact-sheet.jpg`，随后**直接用看图工具打开它**，不要打开 Studio Lite 拖时间轴。
- 未加载 MCP 时，运行本地 CLI：

  ```powershell
  # Windows
  .venv\Scripts\python.exe -m motionforge validate <任务目录>/project
  .venv\Scripts\python.exe -m motionforge contact-sheet <任务目录>/project
  ```

  ```bash
  # macOS
  .venv/bin/python -m motionforge validate <任务目录>/project
  .venv/bin/python -m motionforge contact-sheet <任务目录>/project
  ```

拼图约 1.5 秒出一版，可反复迭代；`validate` 的 `fontWarnings` 为空才代表字库覆盖完整。

## 2. 启动 / 复用 Studio Lite 并交付链接

- 优先调用 `mcp__wsmotion__wsmotion_studio_start`（可选传 `project` 任务目录名）。
- 未加载 MCP 时：

  ```powershell
  .venv\Scripts\python.exe -m motionforge studio <任务目录>/project --detach
  ```

- 确认 `apiReady` 为真（或 `/api/project` 返回 200 且含 `spec`）后，把工具返回的**实际 URL** 交给用户。

### 端口注意

默认端口 `8765` 可能落在 Windows 的 TCP 排除区间内，此时绑定失败并报超时。先检查：

```powershell
netsh interface ipv4 show excludedportrange protocol=tcp
```

若 `8765` 在排除区间或已被占用，显式传备用端口（例如 `port: 18765`），并把该端口写进交付链接。

## 3. 工作区 API 池（视频 / 图片 / 音频）

- 确认生成背景音乐时，默认执行 `python -m motionforge music <任务目录> --prompt "配乐风格、乐器、节奏与段落"`，通过 Studio 音频 API 池调用 Atlas Cloud 最新已核实的 Suno Chirp 纯器乐模型。提交前核对 [音频模型目录](https://www.atlascloud.ai/docs/models/audio)，若有更新的兼容正式版，用 `--model` 指定其准确 ID。试听 `02-work/music/` 下的候选，将选中曲复制到 `project/assets/` 并编入时间轴。用户另有指定时按其要求执行，沿用音乐或无配乐时不调用。

- `mcp__wsmotion__wsmotion_api_settings_read` 读取 API 池和三类选择；检测到即梦 CLI 时池里会出现 `dreamina-cli`。**读取只返回凭证是否已配置，永远不返回密钥内容。**
- `mcp__wsmotion__wsmotion_api_settings_update` 用一个 `action` 完成管理：
  - `save`：不带 `id` 新建配置，带 `id` 更新既有配置；省略 `apiKey` 表示保留原密钥，空字符串表示清除。
  - `select`：为 `video` / `image` / `audio` 选定池中支持该分类的配置 `id`，传 `null` 清除选择。
  - `test`：按 `id` 做只读连通性检查，不写入、不生成。
  - `delete`：按 `id` 删除配置。
- 用户需要亲自填密钥时，给出 Studio Lite 的实际服务地址加 `/settings`，引导打开「API 池 → 添加 API」或编辑已有配置。配音和配乐推荐 Atlas Cloud：在平台创建模型 API Key 后直接填入设置表单，已设置 `ATLASCLOUD_API_KEY` 环境变量的用户也可沿用。 [Atlas Cloud 中文官网](https://www.atlascloud.ai/zh) · [API Keys 控制台](https://www.atlascloud.ai/console/api-keys)
- 测试只是只读连接检查。已有音频可直接用于工程；需要生成时按用户选定服务的对应工作流执行。 [Atlas Cloud 音频 API 文档](https://www.atlascloud.ai/docs/models/audio)

## 4. 热重启与运维

- 改了引擎或服务端源码后，调用 `mcp__wsmotion__wsmotion_studio_restart` 原地更新实例。
- 查询状态用 `wsmotion_studio_status`，关闭服务用 `wsmotion_studio_stop`。
- 这三个工具都接受 `port`，需与启动时使用的端口一致。

## 5. 新机部署与神经渲染

新机部署、升级或检查 DLSS 5 时先读仓库根目录的 `WINDOWS-DEPLOYMENT.md`。先检查 Studio 的 `/api/three/dlss5`，再用虚拟环境运行 `scripts/dlss5/verify.py` 验证实际 GPU 推理、透明度、Cinema、Three.js 与视频图层增强。三维烘焙的 Style 0 与手动视频增强独立验收，避免对增强过的底片重复处理。安装社区组件需明确来源，按部署文档操作。

## 6. 不要做的事

- 不要在普通制片、改 `spec.json` 或检索参考时派浏览器子代理去点开 Studio Lite 或 `/references` 页面。
- 仅当本次任务直接修改了 `motionforge/studio/web/` 前端代码或排查 UI 交互 Bug 时，才用浏览器验证 Web 端。
- 不要把 API Key 写进对话、提示词、工程文件或日志；只通过 Studio Lite 的 Settings 表单或已有的环境变量提供。
