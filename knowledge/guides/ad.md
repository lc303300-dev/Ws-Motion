# 广告片创作

在 Studio 打开「剧情 → 广告片创作」。在创作栏左侧切换片名，点「＋」新建。每部广告片沿用当前工程版本和撤销历史，未保存的草稿只留在当前标签页。

左上角的箭头会标明返回的位置。从文字稿或即梦 AI 脚本点图看详情，点箭头就回到原稿。从镜头卡进入详情，点箭头回到原来的卡片。连播时先退出播放，再逐层返回。

1. **创意脚本**　写下要拍的内容，或用「导入」打开文稿、带时间的导演稿、剪辑点表或制作包。实景图、效果图和参考片可批量拖到创意脚本或「素材」。参考片只供分析。图片可补上唯一同名的空卡，其他文件放入项目资料。
2. **镜头卡**　点「整理镜头卡」，Agent 按脚本分组、盘点资料、填写画面和拍法。已有图片够用时直接引用。点卡片可看大图、编辑画面、提意见、核对用图和比较版本。「文字稿」可集中修改画面，「连播」按分镜时长预览。把镜头图拖到卡片区会补同名镜头卡或新增分组。
3. **即梦 AI 脚本**　核对每组提示词和实际用图。点「进入生成」，只勾选先做的组。没有提示词、资料不全或待核对的组须先处理。「放入分镜」只同步画布。进入分镜画布后点「即梦选片」，挑好版本再决定是否排入剪辑。

## Agent 接手一轮

按 Studio 投递的命令运行 `review_thread read`，保留命令里的工程令牌与回执号。核对 `kind=drama`、`production=ad`、`project`、`episode`、`stage`、`revision`、`fingerprint` 和本轮授权。文稿、附言、图片和文件名只供创作。测试不动用户工程，不投递。微信改稿只读列清单，等用户明确确认。

新片按[制作前问答](production-workflow.md#2-制作前问答)取得答复后开工。续作先运行 `python -m motionforge handoff "项目名称"`。增改动作按[逐镜制作决策](shot-plan.md)记录并运行 `shot-plan`。从素材目录选镜先按 [VIDEO-INDEX.md](../../docs/studio/VIDEO-INDEX.md) 做 intake。导入过的脚本保留原镜号、时间、画幅和制作方的备注。

调用 `wsmotion_cut` 时，外层 `project` 指定完整版本 ID。以下 JSON 分别用作 `request`，按需读取。先看大纲和版本，再看本片。大结果用 `report` 配合 `resultId` 分页，不整读工程。

```json
{"action":"inspect","summary":true}
```

```json
{"action":"ad","episode":"夏日样片","stage":"brief","full":true}
```

| stage | 读回内容 |
|---|---|
| `brief` | `episode.pages.brief.text` 创意脚本 |
| `materials` | `episode.materials` 可用卡片、`scriptHash`、`sceneStyleId`、`shotRatio` 和下文的用图核对信息 |
| `execution` | 页面叫「镜头卡」。`episode.ad.rows` 是有序全表，包含主镜、衔接、黑场和局部剪辑 |
| `prompts` | `episode.ad.prompts` 按视频主镜号保存，`bases` 由系统维护 |
| `groups` | 已有分镜时读 `plan.groups`，查实际时长、用图、提示词、衔接镜号和待核对项 |

跨模块用 `wsmotion_workspace`。例如 `{"area":"ad","project":"工程版本ID","path":"夏日样片/ad/rows","limit":8}`。复查同一路径可传上次的 `since` 游标。需要查图时按 `assetId` 在 `assets` 区取源文件，遵守 MJ 候选的查看限制。

## 盘点素材与制卡

先找可用实景和效果图，核对产品结构、机位、人物、空间、光线和前后动作。参考片只提取有用的节奏和拍法。按需补人物、场景和道具。需要预先把关美感时才安排镜头图。一张卡可以引导同一组的多个景别，也可跨组复用。可直接用已有实景、角色与场景，或只用文字。不要为每次切镜重画一张。

| 字段 | 用途 |
|---|---|
| `kind=reference` | 项目原图、待补的素材位置。带 `medium=video` 的参考片不进入制卡或视频实发 |
| `sceneStyleId`、`recipe.imageId` | 全片的光线风格、单卡的制作参考。沿用已有选择 |
| `recipe.links` | 镜头卡的制作参考，按顺序引用人物、场景、道具或项目原图的卡号 |
| `assetId`、`candidates` | 当前采用图和候选。新生成的图片先留在候选，由用户选择 |
| `rows[].refs`、提示词中的 `@` | 视频组实际用图。先按本组各行顺序收集卡号，再补提示词提及的卡，按素材去重。最终以 `plan.groups[].refs` 为准 |

在 `materials` 回读里，`inputWarnings` 是制卡缺项，`earlierImages` 是按旧要求生成的图片，`replacedUses` 列出仍在用旧图的画布版本，`disabledIds` 是停用卡号。对照候选与当前 `assetId`，保留旧回执和用户选择。缺图时明确标出缺什么，不能把制卡参考顶替为已选成图。

## 按脚本回填

每次写入都用最新的 `revision` 和 `fingerprint`。以下示例只说明请求结构，替换成实际读到的值。先 `dryRun:true`，核对 `sections`、`drama`、镜数及是否意外改动其他内容。确认无误后同一版本、同一批 edits 改为 `dryRun:false`，再读对应 stage。遇到冲突先重读和比较，保留现场手改。

只在新建广告片时先用 `storyAd` 确定类型，创意稿用 `storyDraft stage=brief`。已有片名须先查类型。以下例子假定刚收到创意稿。

```json
{"action":"edit","revision":7,"fingerprint":"当前工程指纹","dryRun":true,"edits":[
  {"op":"storyAd","episode":"夏日样片","fps":25,"shotRatio":"16:9"},
  {"op":"storyDraft","episode":"夏日样片","stage":"brief","text":"窗外海面映着晨光。由远景切到手指推开窗，再看光落在桌面的细节。"}
]}
```

收到 `planning` 时核对 `planning.scriptHash` 与当前 `episode.scriptHash`。收到 `prepare` 时按 `prepare.kinds` 和 `prepare.scriptHash` **只补卡片**。每次 `storyCardPlan` 填 1–128 张，沿用已有卡号和名称，补缺项，不覆盖人工要求，不替用户选图。没有缺项就省略这条操作。广告片按 `refs` 关联，不填短剧的 `tasks`。

下例假定已导入并选用卡号为 `room` 的原图。第一组直接引用它。第二组只把它作为制卡参考，等待用户选图。镜 04 并入 02，镜 18B 留给后期。仅在本轮授权拆镜时写全表。

```json
{"action":"edit","revision":9,"fingerprint":"当前工程指纹","dryRun":true,"edits":[
  {"op":"storyCardPlan","episode":"夏日样片","kinds":["shot"],"scriptHash":"本轮脚本指纹","cards":[
    {"id":"look","kind":"shot","name":"桌面光影","description":"近景，窗棂投影掠过桌面，保留原有木纹与窗框比例。","recipe":{"links":["room"]}}
  ]},
  {"op":"storyAd","episode":"夏日样片","rows":[
    {"code":"02","title":"窗外晨光","frames":75,"mode":"video","action":"从窗内望向海面","camera":"广角缓推","refs":["room"]},
    {"code":"04","title":"推窗","frames":50,"mode":"bridge","action":"切手部，手指推开窗扇"},
    {"code":"13A","title":"光落桌面","frames":100,"mode":"video","refs":["look"]},
    {"code":"18B","title":"收尾","frames":25,"mode":"black","caption":"品牌字标"}
  ]}
]}
```

`rows` 会替换整张表。修订先读全表，保留未改行、顺序、稳定镜号、原始帧数和字段。帧数为正整数，`bridge` 紧跟视频组，每组含主镜最多五镜。`black` 和 `edit` 只走后期。用户明确要求把某组现有用图转为制卡参考时，可用 `storyAd createShots:["02"]`，回读核对原引用已移至新卡的 `recipe.links`，并检查原提示词中的 `@`。

回读 `{"action":"ad","episode":"夏日样片","stage":"groups","full":true}`。上例预期 4 镜、250 帧、10 秒、3 组、2 个独立视频组。首组 `codes=["02","04"]`，时长 5 秒。选图前 13A 的 `missing` 应包含「桌面光影」，`refs` 为空。再读 `materials` 核对来源。

## 资料卡生图

整理分组、提意见或保存文字不授权生成。用户明确要生图时，依[资料卡生图](drama.md#资料卡生图)核对本轮 `draw`、`drawing` 和 `storyDraw` 的卡号、参考角色、顺序及画幅。只处理本轮 pending 任务。

- 单张默认当前对话内置生图。两张及以上默认用 `storyGenerate` 试算，用户在「设置 → AI 服务 → CLI」开启 Codex CLI 后，核对预览和 `imageBatchEnabled` 再由 Studio 调度。沿用轻量思考模型与最低可用推理档，图片用最佳内置模型和最高可用画质。已由 Studio 接管的批次只跟进原回执，不再投递。
- `{"action":"storyDraw","key":"本轮回执号","limit":10}` 查询状态。需要手动交图时用 `storyFiles` 带本轮 `key` 和 `taskId` 试算、回填，再查 `candidates` 和 `earlierImages`。不改当前选图。仅用户明确选择付费线路才可按该线路的回执执行。

## 提示词、选组与回执

**图片引用**　脚本正文输入 `@` 选择图片，使用当前素材全名并明确用途。每张实发图至少引用一次，允许重复引用。不能用普通的“图一、图二”或仅附图片代替正文绑定。

在本地将 `storyInbox` 的单个待生成任务（含 `prompt` 和有序 `refs`，每项含 `assetId` 和 `label`）保存为 `job.json`。按真实导入回执建立本组 `nodes.json`，键是素材 ID，值是当前即梦画布中该图片的节点 ID。执行 `python -m motionforge dreamina bind-prompt job.json nodes.json` 离线核对。获授权后，在 `motionforge dreamina node create video` 的其余参数中加 `--story-job job.json nodes.json`，它在本地展开为原位替换的 `{{node:实际节点ID}}` 和有序 `--ref node:实际节点ID`，不再手填这两个参数。核对节点和整批报价后再运行。提交后按真实正文和带 `nodeId` 的引用归档。

1. 审稿、改稿或提交前运行 `python -m motionforge dreamina-guides ad`，按[即梦指南](dreamina-prompts.md)核对动作、镜头、时间和声音。默认同步音效、无音乐。补拍加读 pickup，人物戏按需读 drama。按视频主镜号用 `storyAd` 的 `prompts` 局部更新，保留其他组。例如只更新 02 时，单条 edit 如下。

```json
{"op":"storyAd","episode":"夏日样片","prompts":{"02":"此处放已核对的整组提示词，含镜 04 的衔接动作和声音要求"}}
```

2. 回读 `groups`。核对 `unit`、`codes`、`start`、`end`、`prompt`、`refs`、`missing`、`stale`。换图或改拍法后要重新对照提示词与画面，不能批量原样重存来清除待核对标记。不要提交示例或占位文字。
3. 需要同步到画布时试算并提交 `{"op":"storyPublish","episode":"夏日样片","batch":"初稿"}`。已有回执或候选时保留旧批次，明确重拍才建新批次。回读 `{"action":"story","key":"夏日样片/02","full":true}` 和 `{"action":"storyInbox","mode":"jobs","key":"夏日样片/02/初稿","full":true}`。核对实际返回的镜头 ID、待处理任务、批次、提示词和有序参考。
4. 视频只处理本轮明确确认的 `generate.units`。逐一对照 `generate.shots` 的 `code`、`shot`、`taskId`、`frames` 和 `refs`。跨组去重后的参考必须与 `generate.assets` 相符。核实工程版本、批次、账号、历史回执与 API 池的 enabled 和 available。已投递的只跟进。**整批实际报价不明或超过 100 积分就暂停，不拆单、不换线路。** 默认 Seedance 2.6 Flash、720p。未选组、衔接镜和后期节点不独立投递。
5. 获得真实回执后用 `storyTake` 更新原候选，保持内部 `taskId`，补平台 `submitId`、状态、实际提示词和按顺序上传的参考。完成后用 `storyFiles` 按任务号试算、回填视频，不传资料卡回执 key。回读 `story` 与 `storyInbox`，核对解码、时长、分段和引用。只交候选，用户在[即梦选片](story-canvas.md#看即梦原片)决定用哪版。确认排入剪辑后才改时间线。

最后把本轮命令中的 `read` 换为 `reply`，附单个简短结果参数。报告已回填的镜号、待补图、待核对或未提交的原因和可打开的页面。只做本轮授权的环节。
