# 视频素材索引与剪辑命令

在 Ws-Motion 工作区使用。**索引执行 Agent 只记录能从原片、声音或元数据中复核的事实。** 一套素材只建一个库，多条成片、多个版本和不同 Agent 共用。任何 Agent 都不得在库中写入创意构思、剪辑建议、推荐区间、审美评价、评分、情绪推断或叙事用途。剪辑决策只留在各自的成片任务中。

## 剪辑开工

**主剪窗口**在新片或续作需要从素材目录选镜头时执行以下检查。续作先用 MotionForge 的 `handoff` 核对项目和版本。只改已定位片段、调参或导出时跳过。**收到全量索引任务的窗口**直接进入[索引执行规范](#索引执行规范)，由索引主 Agent 统一调度。

**先按项目选模式。** 按本次成片对原声的依赖选择 `intake --mode`，用户明确要求优先。建筑展示、航拍、配乐混剪默认 `visual`，只验画面。访谈、口播或对白主导用 `dialogue`，核实有声原片，准备新段加 `--audio`。混合片用 `mixed`，选镜后用可重复的 `--sound-key` 指定保留同期声的段。模式写在任务 brief，不修改共享素材库的事实记录。

| 类型 | 工作流 |
| --- | --- |
| 画面主导 | `intake "<目录>" --mode visual`。默认不提取音轨、不做语音检测或转写。已有原声未核实不阻塞开剪。 |
| 原声主导 | `intake "<目录>" --mode dialogue`。有声原片纳入核对，参考片和代理不计入。已建库用 `next 库名 --role source --need sound` 查缺项，按需 `packet 库名 key --audio`。原片无音轨时另查外录。剪辑前复听所用原句、停顿与句尾。 |
| 部分保留原声 | `intake "<目录>" --mode mixed` 先查画面。用 `find` 取得工作段 key，复查时加 `--sound-key KEY1 --sound-key KEY2`。只核对指定段，例如工地实声、人物发言、现场表演。 |

同类项目也要看具体要求。例如地产片中保留采访用 mixed，另配旁白且不使用现场声用 visual。没有指定原声段的 mixed 仅报告画面状态。声音需求不改变原片文件、配乐和音效的制作问答。

1. 根据用户给出的目录、项目 brief 或 `02-work/source-library.json` 确认素材根目录。每个目录运行一次只读检查，替换下方示例路径。已知库名可加 `--name "库名"`。检查只比对文件信息和标注，不解码视频、不写库。

   ```powershell
   .\.venv\Scripts\python.exe -X utf8 scripts/video_index.py intake 'D:\素材\示例项目'
   ```

2. 根据返回值决定下一步。

   | 状态 | 主剪窗口的操作 |
   | --- | --- |
   | `ready` | 已覆盖本次模式要求。直接用 `find` 找原片时间，不要求用户重复预读。 |
   | `index` | 简报新增、变动、待核对数。若有文件消失，先排查是否离线。使用返回的 `handoff` 原文分派索引任务。 |
   | `review` | 已无新段。直接检索已有标注，按需核实待办，不重复派发全量任务。 |
   | `empty` 或目录访问失败 | 核对路径、挂载和格式。不要把读不到素材当成已完成，也不要覆盖旧库。 |

3. **由主剪窗口安排预读。** 逐项预读耗时时，可按 [CLI 自动分派](../../AGENT-WORKFLOWS.md#cli-自动分派) 把 `handoff` 原文直接交给具备相应视听能力的索引主 Agent。先核对已有批次，同一库只由一个索引主 Agent 组织写入。主剪窗口跟进回执，避免重复全量读取。用户明确要求自行转交，或当前无法执行且确需用户协助时，再提供填好路径的转发文字。
4. 等待期间可整理脚本和已知约束。新片照常完成制作前问答，续作沿用原确认。收到回执后重跑 `intake`，核对 `progress.json`、失败文件和未核实项。已知工作段数只覆盖版本匹配的文件，新增或变更文件要等 `scan` 后才有段数。仍有缺口时说明范围，避免重复派发同一批次。依据已核实记录找候选并回看片段，切勿把未命中当作素材不存在。

## 直接复制给其他 Agent 或 Luna 新窗口

### 首次执行或断点续读（示例路径，使用前替换）

```text
在 [Ws-Motion 工作区绝对路径] 打开《docs/studio/VIDEO-INDEX.md》，按“索引执行规范”实际执行。你是索引主 Agent，可组织一层并行看图子 Agent。
只记录能按原片时间和证据来源核实的事实。禁止评价、推荐、选段、打分、推测意图或提出剪辑方案。标签和报告也遵守此规则。
库名「示例项目」，素材根目录「D:\素材\示例项目」。按“索引执行规范”用现有工具 scan、dedupe，先核对在途任务，再执行 prepare <库名> --agents 24 --dispatch。只按 dispatch.json 补 fallback 组，held 先查回执。主 Agent 用 check 验收，只重做失败组，独自 accept 后继续。默认只查画面，原声主导时 prepare 加 --audio 并分开核对原声。遇 no_fresh_windows 就停止并运行 status。不要另写脚本或装模型。
只读原始素材，只写本库。不要建剪辑工程、剪片、导出或另购服务。完成后回报索引路径、覆盖情况、未解决项和 3 条可以复查的真实检索结果。
```

### 以后换一批素材

```text
按工作区《docs/studio/VIDEO-INDEX.md》的索引执行规范，为「[素材根目录]」建立或更新「[库名]」全量视频内容索引。参考片子目录为「[相对路径]」。你是索引主 Agent，先核对在途任务，再执行 prepare <库名> --agents 24 --dispatch。按 dispatch.json 分派 fallback 组，只让子 Agent 写本组答案，held 先查回执。主 Agent 统一 check、accept，直到 no_fresh_windows。按项目模式决定是否核对原声。不要另写脚本或装模型。只按原片时间记录可复核的事实和来源，禁止评价、推荐、选段和创意推断。交付覆盖报告和可复查的检索示例。
```

同一库名绑定同一根目录。使用已获授权的 DSH 时，按 [OAR 部署说明](../operations/OAR-DEPLOYMENT.md) 选择运行时 `dsh` 和工作区绝对路径。用户指定执行端时不自行切换。

## 直接复制给后续剪辑 Agent

```text
在 Ws-Motion 按《docs/studio/VIDEO-INDEX.md》使用「示例项目」库。先读索引.md 和 progress.json，再用 find 按主体、动作、画面位置和原话组合搜索。
需求是「[例如：找塔吊与河道同框的画面]」。列出原片路径、记录起止秒、匹配事实、证据来源和待核实项。区分原片、参考片和代理。若有未读段，说明检索范围，不能将未命中说成没有素材。禁止将任何选片判断或剪辑方案回写到索引。
```

需要实际剪辑时追加「按以上结果剪成[目标]，交付 Studio Lite 剪辑链接」。新片按 [AGENTS.md](../../AGENTS.md) 完成制作问答。续作先 `handoff`，试剪先在原项目另存版本。按 [Agent 剪辑工作区](../../knowledge/guides/agent-cut-workspace.md) 读取 `inspect`、`bin`、`sources`，把原片路径映射到当前版本的 asset ID。索引 ID 只用于查库。按稳定 ID、revision 和 fingerprint 试算后提交，回读并验帧、试听。

## 索引执行规范

**直接用仓库工具执行。** 主 Agent 独自写库，子 Agent 可并行写各自的答案。不要自行搭建流水线、安装模型或另建数据库。能看图就先完成画面标注，声音单独核对。禁止把测量值或转写候选当成已听原声。

### 首次准备或素材发生变化

在工作区根目录运行，按交接文字填库名、目录和参考片相对路径。多处参考目录可重复传 `--reference`。同一库续读且清单未变时直接进入下一步。

```powershell
$py = '.\.venv\Scripts\python.exe'
$tool = 'scripts/video_index.py'
$lib = '示例项目'
$root = 'D:\素材\示例项目'
& $py -X utf8 $tool scan $lib $root --reference '参考视频'
& $py -X utf8 $tool dedupe $lib
```

`dedupe` 对同角色、同名同大小的候选读取完整文件计算 SHA-256，结果按文件版本缓存。哈希相同且时间范围和音轨数一致才能复用。每条原路径仍可检索，原片、参考片、代理分开。读取失败按独立文件处理。网络盘掉线时先恢复连接。DJI 的 SRT 可能是飞行遥测，不可当对白。

### CLI 与宿主并行标注

默认由 **1 个索引主 Agent 调度最多 24 组**，每批最多 120 个工作段。新批次和断点续跑默认最多同时运行 24 个 Codex CLI 进程，待办不足 24 组时按实际组数启动。仅主 Agent 运行库命令、复核和提交。用户指定执行端时遵照指定方式。只用宿主或 DSH 时去掉 `--dispatch`，由索引主 Agent 按 `dispatch.json` 派发全部待办组。

```powershell
# 主 Agent 准备新批次。已在执行的批次先完成，避免重复处理。
& $py -X utf8 $tool prepare $lib --agents 24 --dispatch
# 核对 held，补齐 fallback 后检查
$batch = '替换为本批次ID'
& $py -X utf8 $tool check $lib $batch
# 仅在 valid 为 true 且复核通过后执行
& $py -X utf8 $tool accept $lib $batch
```

自动分派使用「AI 服务 → CLI」中已开启且已登录 ChatGPT 的原生 Codex CLI，消耗该账号额度。按目录描述选择经济型视觉模型和最低可用推理档，只附本组拼图和时间信息。执行端禁用命令、联网搜索和继续分派，调度器核对返回内容后写本组草稿。关闭或不可用时不转付费 API。普通 `prepare` 保留单人模式，`prepare --agents 24` 只分组，两者均不调用模型。

1. **分配。** 查看 `ready`、`fallback`、`held`。保留 ready，只有 fallback 组需要宿主接手。按 `dispatch.json` 把对应 `prompt` 原样交给一名能看图的子 Agent。按拼图页数均衡分组，每个 key 只分给一组。只传本组指令，不复制整库、主对话或其他组图片。复用空闲子 Agent，无法分派时主 Agent 补齐。
2. **并发。** `--agents` 控制分组上限，默认每组约 5 段。`--limit` 控制每轮总段数，尾批自动缩小。`--parallel 1–24` 控制 CLI 并发上限，按本机资源和账号限额调整。拼图预处理独立使用 `--workers 1–4`，默认按 CPU 和素材分辨率分配。
3. **子 Agent 的边界。** 每组只读自己的 `agent-NN/materials.json` 和其中列出的全部拼图，只写同目录的 `answers.json`，按下方画面记录格式填写。不执行库命令、不处理声音、不再派子任务。交回组号、完成段数和异常即可。不能看图立刻报告，主 Agent 换人接手该组。
4. **验收。** 主 Agent 运行 `check`，只把 `errors` 中的组发回修正，保留 `ready` 组。检查 `missing` 中的缺图原因，抽查各组首段和异常段。校验只检查格式、覆盖、来源文件状态与分工范围，画面真实性需对照拼图。通过后只执行一次 `accept`，工具直接读取分组答案。不要手工合并、修改批次根目录答案或并发提交。
5. **中断恢复。** `intake` 返回 `activeBatch` 时先用原批次 ID 运行 `check`，确认无宿主在途任务后用 `dispatch 库名 批次ID` 续跑。自动分派优先复用未提交且素材仍匹配的原批次。检查各组 `cli.json` 的模型、档位、状态和可用的用量记录。held 表示已启动或回执不明，核实进程已结束及本地答案后由主 Agent 接手，禁止重复投递。已手工填写的草稿和已有回执的组不会自动重投。已准备但尚未分派的单人批次可用 `split 库名 批次ID --agents 24` 分组，复制现有草稿。分组后不要换组数。遇 `no_fresh_windows` 时运行 `status`，分别报告画面与声音待办后停止。

### 批量拼图与缓存

`prepare` 直接读取原片，按批分配连续工作段。每路顺序解码相邻段，保留跨界的第一帧，在新段重新计算采样和突变。仍然逐帧检测突变、约每 0.5 秒取样并保留段末帧，无需预先转成 480p 或导出逐帧图片。

`prepare` 和 `precache` 默认使用 `--decoder auto`。横向 HEVC 素材达到 3840 × 2160 的像素量时，优先用一路 NVIDIA NVDEC 硬解，在解码器中等比缩至 480 像素高，再传回内存拼图。其余素材由 CPU 并行处理。`--workers` 限制总路数，设为 1 时串行处理。此策略只用于批量预览，原片、精查、剪辑和导出不降分辨率。

硬解逐帧核对原片显示时间戳。解码器不可用、时间戳不符、画面损坏或输出尺寸异常时，丢弃该段未完成的预览，用 CPU 从段首重做。硬解缩放与 CPU 缩放的像素可能略有差异，接近突变阈值时可能影响加采帧。需要指定软件解码时用 `--decoder cpu`，只影响新生成的拼图，已有缓存继续复用。

回执 `decoders` 按工作段汇总拼图来源，含复用的缓存。`nvdec480` 为硬解缩放，`cpu` 为软件解码，`legacy` 为未记录来源的旧缓存。`decoderFallbacks` 统计带回退记录的段数，原因可查对应 `materials.json` 的 `decoderFallback` 字段。

同一文件版本的拼图保存在 `cache/<key>/0.5/`。重复准备优先复用完整的拼图，后加 `--audio` 时只补原声。缺页时重做该工作段。中断后保持原批量和分组数重试，可调整 `--workers`。精查短动作用 `packet 库名 key --step 0.1`，原尺寸核实用 `frame`。

大批量任务中，主 Agent 可在 CLI 已返回、等待宿主补齐标注期间运行一次 `precache`，提前缓存后续画面。已完成 `scan` 和必要的 `dedupe` 后也可单独使用。

```powershell
& $py -X utf8 $tool precache $lib --limit 120
```

默认最多新做 120 个工作段，跳过已标注段、已有拼图和可复用的重复段。只写本库缓存，不建批次、不改标注、不提取音频。与本库其他写库命令串行执行。查看 `cached`、`pages`、`errors`，失败项按原片路径核查。缓存完成后仍按正常流程 `prepare`、分派、`check`、`accept`，不能把拼图数当作标注完成数。

### 单人模式与画面记录格式

1. 仅单人模式运行下方不带 `--agents` 的 `prepare`。默认每批 5 个未写入的工作段，默认只生成拼图。需要原声时加 `--audio` 才额外提取分轨 WAV、测量音量并在可用时检测语音活动。读取返回的 `materials` 文件，依次查看每个 key 的 **全部 pages**。已完成的材料会复用。不要重新扫库、查模型或重复跑 packet。`no_fresh_windows` 表示已无新段，停止循环并运行 `status`。
2. 在返回的 `answers` 文件里只填各段的 `visual` 和 `tags`。保留 key 与原片时间，单位为秒。可按实际变化拆分 segments，首尾对齐原区间，连续无重叠。只有画面确有变化才细分，无强制段数。拼图采样间隔约 0.5 秒，短动作由主 Agent 用 `packet 库名 key --step 0.1` 补查。图像缺失时整项改成 `{"key":"原key","missing":"具体原因"}`。当前窗口完全不能看图时，停止并交还未读清单，不能批量虚报已看。
3. 仅主 Agent 运行 `accept`，使用本批的 `batch` 值。工具检查整批后串行写库并更新进度。不要手改 notes 或进度文件。重复执行第 1 步。已核实相同的文件在后续 prepare 自动复用画面记录。中断后以同一批量重新 prepare，保留已有答案。

```powershell
& $py -X utf8 $tool prepare $lib
# 看完 pages，写好 answers 后再执行，替换批次 ID
& $py -X utf8 $tool accept $lib '本批次ID'
# 没有新段时执行
& $py -X utf8 $tool status $lib
```

`answers.json` 仅填写如下形式的画面事实。示例数据不可直接提交。

```json
[{"key":"保留原key","segments":[{"start":0,"end":8.25,"visual":"一人从右侧入画，右手接触窗框。","tags":["人物","窗框","室内"]}]}]
```

### 画面复核

所有标注都保留 visual 和 tags。另用 `subject` 记录可核实的主体特征，`motion` 记录主体动作，`camera` 写背景相对画框的位移、尺度变化或“无法判断”。不凭主体变大断定推轨或变焦。用 `condition` 记录可见模糊、遮挡、泛白等状态，不打分。辨认不清的细节写入 `uncertain`，不放入描述与标签。疑点和缺失原因不参与关键词检索。

主 Agent 在 `check` 时查看 `review`。另用下列命令复查已建库的记录。检查正文时间是否超出段界，跨段回指和取整需人工区分。相邻外套颜色变化只是线索，可能是人物更换。缺少独立 camera 字段的旧记录仍然有效。复核同一长镜头时对照前后段的人物位置、服装和动作，只有能确认是同一主体时才统一称谓。

```powershell
& $py -X utf8 $tool audit $lib --limit 10
# 从 find 或 audit 复制完整 key，指定该段内的原片秒数
& $py -X utf8 $tool frame $lib '工作段key' 2.0
```

每批抽查各组首段、跨工作段边界及疑点。小目标、人物计数、工具类别、画面左右和运动方向尤其容易误判。直接打开 frame 返回的原尺寸图片，核对实际时间 actual。运动至少对照前中后三帧，仍不清楚就只写形状和相对位置。历史标注修订前在库内复核目录备份原记录，按完整工作段用 submit 提交，保留已核实声音与时间范围。

### 声音与复核（按项目需要）

`packet` 和 `prepare` 默认只处理画面。`--asr` 用于 `prepare`，同时启用音轨提取。未核实的声音始终保留原状态。

| 实际条件 | 固定处理 |
| --- | --- |
| 原片无音轨 | 工具写 `sound=none`。 |
| 有音轨，当前窗口不能听 | `accept` 自动写 `sound=pending`，保留画面。继续下一批，不要反复尝试转写或安装其他工具。 |
| 只有音量、低电平区间或语音活动检测 | 材料中记录单声道 16 kHz WAV 的峰值、均方根 dBFS、低于 −50 dBFS 至少 0.3 秒的区间和可能的人声区间。不能据此判断风声、机械声、对白或原片静音。 |
| 用户明确需要转写候选 | `prepare` 可加 `--asr`。仅当本库 `cache/_models` 有 ggml-base.bin 或 ggml-small.bin，且本地 WebRTC VAD 命中时，才用 FFmpeg Whisper 生成候选。`unverified` 只供回听定位。缺组件、超时或无结果时直接跳过。 |
| 能听原声或已有可信转写 | 用 `next 库名 --need sound --limit 5` 读取待办，保留 `prior` 已核实的画面信息。按下方完整格式写库内单独的 `review.json`，用 `submit 库名 文件路径` 提交。只有实际听过才列 `audio`，单独核实对白只列 `transcript`，其他声音未确认时仍保留 pending。 |

`status`、`progress.json` 的 `pending` 和 `pendingKeys` 只统计画面，声音另列 `soundPending` 和 `soundPendingKeys`。`intake` 返回当前任务的 `pendingWindows` 和 `requiredSoundPending`。`next` 默认只列画面缺项。`fresh` 是未提交段数，`picturePending` 和 `soundPending` 分别统计待核实画面与声音。两项可能重叠。画面已完成、声音待核实时分别报告，不得声称全量音画验收完成。只有具备新证据时才用 `next --need picture` 或 `next --need sound` 复核。

### 补充复核的完整记录格式

下方为虚构格式示例，不得提交为实际标注。每段必填 `start`、`end`、`picture`、`sound`、`tags` 和 `evidence`。已核实的画面填 `visual`，已核实的声音填 `audio`。无音轨写 `none`，有音轨且确认静音应写 `reviewed` 并在 audio 中注明静音。未核实填 `pending`，另用 `missing` 写明缺失原因。完全无法读取时标签与证据均用空数组。

```json
[
  {
    "key": "从 next 原样复制",
    "segments": [
      {
        "start": 0, "end": 8.25,
        "picture": "reviewed", "sound": "reviewed",
        "visual": "一人从画面右侧进入，停在窗边，右手接触窗框。",
        "subject": "一人、窗框", "scene": "室内",
        "shot": "人物上半身入画", "motion": "人物从右向左移动",
        "light": "窗户区域比墙面亮", "audio": "脚步声、敲击声，无对白",
        "speech": [], "tags": ["人物", "窗框", "室内", "脚步声"],
        "evidence": ["frames", "audio"], "step": 0.5
      }
    ]
  }
]
```

- `evidence` 只列实际核对过的来源。抽帧用 `frames` 并填采样间隔 `step`（秒），连续回看用 `video`，原声用 `audio`，带时间的转写用 `transcript`。仅有转写不能推断其他声音或静音。
- 可选字段限于示例中的主体、场景、取景范围、相对运动、光线和逐句对白。只标实际出现的对象与动作。身份、意图、情绪、设备运动或地名缺乏证据时留空。原片、参考片与代理遵循同一标准。
- `speech` 每句只填 `start/end/speaker/text`。说话人身份未确认时用“说话人1”等代号。原话中的观点只保留在逐字引文中，不能改成标注者的结论或标签。
- 提交前逐项核对原片和时间。工具检查字段、来源、时间与常见评价措辞，不能自动证明描述真实。

## 检索与验收

`next` 和 `find` 默认每次取 6 项。用 `--offset 6 --limit 6` 继续，或用 `--fields visual,tags` 精简字段。定位信息和片段核实状态仍会返回。未查完所有页时不能据此断定没有其他候选。

```powershell
# 独立执行，不需要先开 Studio
.\.venv\Scripts\python.exe -X utf8 scripts/video_index.py find 示例项目 航拍 --limit 5
.\.venv\Scripts\python.exe -X utf8 scripts/video_index.py find 示例项目 塔吊 河道 --limit 8
.\.venv\Scripts\python.exe -X utf8 scripts/video_index.py find 示例项目 示例 --role reference
.\.venv\Scripts\python.exe -X utf8 scripts/video_index.py find ALL 窗框 --limit 10
```

多个词同时匹配，按子串检索，近义词分次查。默认只查原片。结果外层 `start/end` 为工作段，`segment.start/end` 为实际标注范围。检查 `segment.picture/sound` 和证据，目录名命中也可能返回未读段。选片前核对源文件是否更新。

每库位于 `tasks/_video-index/<库名>/`。缓存可重建，另存的本地模型需自行备份。本机索引不提交 Git。剪辑任务在 brief 中记录库名、素材 ID、相对路径和实际取用源时间。

| 文件 | 用途 |
| --- | --- |
| `索引.md` | 先看各目录数量、时长与进度 |
| `manifest.json` | 文件清单、角色、版本及技术信息 |
| `notes/<key>.json` | 每段的视听事实、标签、逐字对白和证据来源 |
| `progress.json` | 失败文件、待核对 key 和分类统计 |
| `batches/` | 分批材料清单与待填答案 |
| `cache/` | 拼图、WAV、音频测量、哈希缓存及可选本地模型 |

交接时分别列出原片、参考片、代理的文件数、时长、待核对段数和读取错误。清单无遗漏、失败为零且画面全部核实时可报告画面索引完成。涉及原声的任务按本次指定范围另报声音核实情况。抽查开头、中段、结尾及三组关键词，确认检索结果能定位到真实原片。
