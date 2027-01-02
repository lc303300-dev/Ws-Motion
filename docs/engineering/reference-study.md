# 视频参考研究与跨项目复用

开发机用本流程整理获准研究的素材。制作端只按需要读取 [视听经验](../../knowledge/guides/av.guide.json)。不要求制作端持有参考原片、研究脚本或本机配置。一次研究可以只解决一个问题。

## 从下一批开始

在仓库根运行 [批次工具](../../scripts/reference_study.py)。将示例来源改成实际的本地目录或单个文件。

```powershell
.venv\Scripts\python.exe -X utf8 scripts/reference_study.py scan B02 "E:\References\Batch02"
```

工作目录是 Git 忽略的 `outputs/reference-studies/B02/`。工具只对文件做本地清点和内容校验，不解码、不上传、不做模型调用。每次扫描指定完整来源。相同内容合并路径，改名保留编号，同名换内容另编，缺失项保留空路径。不同批次独立编号。跨批重复片在开发端按内容摘要对照，重新编码或同源改版还要看画面。不要把上一批按序号命名的缓存复用给下一批。

编辑 `plan.json` 中的研究问题、口径和分工，保留工具生成的其他条目。以下为一项示例。

```json
{
  "version": 1,
  "batch": "B02",
  "questions": ["首次听到器物声时，观众已经能看到声源吗"],
  "measurements": {"time": "source PTS", "unknown": "outside reviewed windows"},
  "items": {"B02-0001": {"reviewed": false, "group": "explore", "similarityGroup": ""}}
}
```

探索性观察可直接进行。要检验假设时，先记录是否已细看、哪些片可能共用素材、开发组、留出组和关联隔离组。避免同源片同时进入开发和留出。小样本没必要硬分。冻结前可以重新扫描。确定清单后冻结，交接或核验时检查。

```powershell
.venv\Scripts\python.exe -X utf8 scripts/reference_study.py freeze B02
.venv\Scripts\python.exe -X utf8 scripts/reference_study.py check B02
```

`manifest.json` 含私有路径。`freeze.json` 固定清单与计划，不能代替人工审定。冻结后源文件、路径或计划改变会报错。先查明原因，新增资料另开一批。三个命令都会读取原始字节，大批量只在建档和必要的交接点运行。分析结果另存，避免修改已冻结计划。

## 分工、复核与交接

运镜问题可在冻结后用 [选窗批量复核](reference-camera.md)。先选小样验证方向、时间和例外。每片保留能辨认的环境参照，另选主体或多层反例。特意抽查起动前、变速中和落幅后的画面，避免只选运动量最大的片段。对候选尝试不同代理尺寸和原片入口，分别记录测不出、相位不稳定和方向冲突。归一化曲线可供跨机试作。缺少标定时保留画面变化，禁止把缩放直接写成真实机位前移。

1. 主 Agent 记录此批要帮助什么判断、推翻它的反例、允许访问的范围和成本。新建批次内的 `STATUS.md`，只记完成项、失败编号、证据位置与下一步。使用授权的本地工具，按任务启用独立上下文。避免整批原始数据进入主上下文。
2. 本地 CLI 先核方向、帧率变化、音视频起点和声轨。按片缓存，用内容摘要、选轨、参数及工具版本区分缓存。先小样校准再扩批。按问题选开头、转折、结尾和疑点窗口，精度不够再看相邻帧或复听。分清闪白、遮挡、叠化、长镜与真实切换。没有声轨或分母为零时说明缺失。
3. 每个执行者只读分配的案例，只写独立记录。可分画面与空间、声音、段落关系，交叉复核人物、动作、声源与时间。主 Agent 做取舍与抽检，复算交给本地脚本。按需记录命令、模型用量、耗时和重试，账单未知就留空。
4. 用原始显示时间戳核对声画顺序。混音突发与切点邻近、声源可辨、音乐节拍是不同问题。比较邻近率时明确分母、窗口、平移对照和同源组权重。四舍五入的展示序列不能替代原始时间。看过的留出样本不要再次称为盲测。

每片可在批次内写 `reviews/<id>.json`。用可重叠的观察线索帮助检索，拿不准可留空。题材不决定路由。下面是假设记录，所有时间都属于示例。

```json
{
  "id": "B02-0001",
  "heard_s": [[1.0, 4.0]],
  "observations": [
    {"at_s": [1.1, 2.2], "tags": ["prelap", "reveal"], "seen": "画外有规则轻响，随后才看见打字机", "limit": "仅凭混音不能确定是否同期录音"}
  ],
  "transfer": {"question": "是否提前暴露声源", "try": "先让人听见材质，看到动作时再给识别线索", "counter": "首屏已要求看清设备", "check": "揭示前暂停，询问已能辨认什么"},
  "review": "pending"
}
```

## 从案例到可分发经验

- 先写要解决的创作问题，再挑证据。区分所见所闻、可试方案、失效条件与核验。原片的精确时长、色值、配乐和文案不可直接当成新项目参数。对新题材给一例假设，不能冒充已验证的案例。若只在一条片里成立，保留个例即可。
- 一个片段可同时支持脚本、分镜、生成、三维、动效、调色、声音和审阅。跨模块交接只带已确认意图、必要事实、实际素材编号和待验证的问题。已有有效路径优先更新该条，不因新增案例复制一套工作流。
- 研究编号与公开号分离。首批公开号为 `R001` 至 `R081`。分配新号前查当前主分支及待合并记录，在私有对照表登记，不复用旧号。保留旧批统计适用范围。扩充样本时单列新批的分组、口径与统计，或重新计算并校正说明与测试。不要直接追加后沿用首批的比例。
- 只向制作端发布已审定的 `knowledge/guides/av*.guide.json` 与必要示意图。私有视频、音频、截图、路径、摘要指纹及中间记录留在本地。可先用关系图和分轨事件表验证表达。只有文字与关系表确实不足，且授权、客户端能力和实测收益都合适时，才另附按需媒体。

## 形成候选分册

冻结清单后，把已核对条目写在 `reviews/<id>.json`。下面只是格式示例，`sha256` 取自批次私有清单，公开号按实际空位分配。只将已复核且能独立理解的英文摘要放在 `public` 下。检索词可同时包括中英文，英文短语用短横线连接。讨论收益与反例都要保留，允许一个案例服务多条决策。

```json
{
  "id": "B02-0001",
  "sha256": "<private manifest digest>",
  "review": "approved",
  "public": {
    "id": "R082",
    "decisions": [{
      "key": "source-reveal",
      "terms": "sound-source offscreen-click 画外轻响",
      "when": "A delayed identification supports the story.",
      "observed": "A regular click precedes the view of the device. The mix cannot prove its origin.",
      "try": ["Introduce the material sound before identifying the object."],
      "avoid": "The brief requires the device to be identifiable on the first frame.",
      "check": "Pause before the reveal. Can a listener already name the device?"
    }]
  }
}
```

```powershell
.venv\Scripts\python.exe -X utf8 scripts/reference_study.py stage B02 listening
.venv\Scripts\python.exe -X utf8 -m motionforge workspace experience --path verify
.venv\Scripts\python.exe -X utf8 scripts/experience_release.py
.venv\Scripts\python.exe -X utf8 scripts/experience_release.py --text-only
```

`stage` 重查源内容和冻结记录，仅读取通过审定的公开字段。相同决策键可汇合多个案例的不同观察，公共说明需一致。未审案例计入 `pending`，不写入分册。检查 `outputs/reference-studies/B02/staging/av-pack-listening.guide.json`，核对同源片、专名、金额、地址、品牌、版权以及内部编号等残留。自动过滤只能识别一部分。需要复核时撤回相应审定，再重新生成。旧候选不表示当前仍通过检查。

大批次可以用 `stage B02 listening-part1 --only B02-0001 B02-0002` 分批组合。仍核对完整冻结清单，返回的 `excluded` 是本次未选择的在册案例数。每条决策和分册索引分别限制在 1600 个 UTF-8 字节以内，过长时精简摘要或另拆一册，不能静默截掉反例。

完成复核后单独把候选纳入 `knowledge/guides/` 并运行后三条命令。分册按内容自动发现，不改首批统计。分发以正式库为准。`queries.json` 索引基础决策，新分册自带 `index.topics`。文字和示意图分别可用。离线包固定收录规定的代码、索引、分册和 `SKILL.md`，在独立目录用 `-I -S` 自测。支持技能的宿主可把整个解压目录作为 `wsmotion-experience` 技能加载。单独使用时运行 `python -I -S -B read.py --path auto --query "跟拍"` 或 `python -I -S -B read.py --path map`。这个包仅提供经验检索，完整制作功能按仓库部署。

## 发布前验收

```powershell
.venv\Scripts\python.exe -X utf8 -m unittest tests.test_reference_study tests.test_av_guides tests.test_experience tests.test_experience_start tests.test_workspace_agent tests.test_documentation tests.test_token_efficiency
.venv\Scripts\python.exe -X utf8 -m motionforge workspace guides --path core --query "跟拍"
.venv\Scripts\python.exe -X utf8 -m motionforge workspace guides --path av/quick --fields frame,audio,grade
.venv\Scripts\python.exe -X utf8 -m motionforge workspace guides --path av/use/board --fields try,avoid,check
```

1. 以待发布的 Git 文件集在异路径验证，排除开发机可编辑安装、研究目录、项目缓存和旧 MCP 会话。检查 `guides/core` 首屏导航、CLI 与 MCP 的返回一致性、字段选择、单条完整、`since`、跳过知识库和缺少示意图的路径。用户机按 [Windows 部署](../../WINDOWS-DEPLOYMENT.md) 使用完整仓库。未入库的文件不会随更新到达。
2. 核对公开号、交叉引用、字段长度、时间窗、统计与反例。检查私有信息泄漏。使用真实查询的序列化响应测上下文成本，另记工具调用次数和延迟。默认不自动分析新工程。简单问题可以直接跳过或小范围查一次，重大歧义再看相关证据和当前素材。
3. 预先写好未见的简报与评分点。同一素材和预算比较有无经验的决策，核验能否保住事实、说清原因、发现反例。真实质量另做新项目的成片盲评，统一规格、隐藏方案来源、交换顺序，分别记录信息理解、听辨、偏好及耗时。文字走查和自动化测试不能证明成片更好。
