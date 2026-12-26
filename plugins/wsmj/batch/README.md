# WsMJ 批次

复制[最小模板](brief.example.json)到 briefs。每镜只需 id 和完整 prompt，其他备注不自动拼入正文。默认 V9 Fast，参数按需写在正文末尾。

一条提示词对应一个 MJ 任务，默认返回 4 张候选。两套设定用同一批的 2 个任务，预计 8 张。单批最多 10 个任务，预计 40 张。不要为了填满批次增加变体。超过 10 个任务时，按授权总数预先拆分为独立版本，末批按余数提交。预检和提交均在联网前拒绝超限，新限制不影响旧计划收图和审阅。

## 按镜头选择参考

不用图就省略 references。需要图时在 references 数组登记 id、role、file 和 upload。只有本次获准外发的非客户图才写 upload: true。file 位于 references/ 下。每镜独立选用以下字段，值为对应 id。

| 镜头字段 | 素材 role | 用途 |
|---|---|---|
| scene | scene | 内容或构图灵感 |
| character | character | 人物灵感，可单独使用 |
| styleRef | style | 发送风格参考，可与灵感图组合 |
| styleCard | style | 仅本地对照，不能与 styleRef 同镜或将同一素材混作上传图 |

例如镜头 `{"id":"S02","styleRef":"ink","prompt":"A swallow skimming a still lake --v 9"}` 可引用已授权的 `{"id":"ink","role":"style","file":"references/ink.png","upload":true}`。只对灵感图使用 --iw，只对风格参考使用 --sw。双卡仍按场景、人物排序。[旧 B 版](legacy-b.example.json)仅用于历史复现。结构还原见[建筑流程](../architecture/README.md)。

多角度人物卡按目标动作和取景选择单人裁图，背影、侧身或局部无需套正面全身。原卡留在 file，标记 multiView: true，用 mjCropFile 指向裁图，兼容旧 mjFrontFile。没有合适视角时可省略非必要人物参考，不上传整卡。

## 运行

仓库根目录使用 `python -m motionforge mj prepare` 或 `python -m motionforge mj run` 加下列对应参数。路径相对已启用的插件工作目录。以下为插件内部命令示例，纯文字跳过上传。

```powershell
$brief = 'briefs/NewCampaign-v01.json'
$plan = 'prompts/NewCampaign/v01.json'
.\bun.exe batch/prepare.mjs $brief
.\bun.exe batch/prepare.mjs $brief --upload
.\bun.exe batch/prepare.mjs $brief --archive
.\bun.exe batch/run.mjs $plan --submit=1
```

先离线预检，--upload 只上传缺少回执且获准使用的素材，归档前复核回执。--submit=N 必须匹配组数，--collect 只收图。

仅用于审阅的清单可设 `reviewOnly: true`，用 `shared.initialFilter: "pending"` 默认只看未选。每个任务的 `reviewIndices` 可指定要展示的原始序号，从 0 开始。同一镜头的多个纯文字任务可填写相同的 `reviewGroup`、标题及构图说明，组名应独立于任务编号。勾选任一张即视为这个镜头已选，文件、选片键和回执仍按原任务编号保存。

同一隔离桌面的 Chrome 可承载多项服务器任务，无须打开前台窗口。默认最多 10 个任务在途，可用 --slots=1 到 --slots=10 调低，实际运行和等待由 MJ 决定。每组确认完成后立即进入下载队列，同时继续提交和跟踪其他镜头。默认两路下载，各自只能调用 whoami 和 download_job，共用原有 Chrome 标签页。仅批处理关闭自动刷新，防止页面重载中断下载。需要单路下载时可在 --slots=10 后追加 --downloads=1。queue.jsonl 记录账户运行数、等待数、本批在途数与采样耗时，含其他任务时不能直接当成批内并发。

状态不明、失败或拦截按项目约定处理。遇到不明确的 Fast 拒绝，先查历史和额度，不凭错误码或空 ID 重试。已完成任务不重复提交。下载异常修复后收集到独立子目录。

在镜头日志中，waitMs 是本地等待任务结果的调用时间，downloadMs 是该组下载调用时间，bytes 是本次核验通过的字节数。对完整批次运行 `.\bun.exe batch/timing.mjs $plan` 可计算首组到达时间、下载与前序流程重叠时间等。墙钟时间从首次提交算到最后一组下载完成，上传、撰写提示词与审阅页准备另计，不可用于推算 GPU 账单。

只有明确要求三组对照时使用 --compare-abc，沿用原对照校验。

## 选片和交接

```powershell
.\bun.exe batch/offline.mjs $plan
.\bun.exe batch/review.mjs $plan 41872
```

审阅服务只监听 127.0.0.1。保持服务运行，将输出的链接发给用户。若端口占用，优先检查已有审阅页，其他批次可传 0 自动选端口。审阅页按场景展示原始场景及 01–04 候选，文件索引为 0–3。选择自动写到 outputs/项目/版本/review/draft.json，确认后写独立的 selection-vNNN.json。新改动会撤销当前确认。服务重启保留选片。离线页可在服务停止后直接打开，选片独立保存在浏览器，用户可发回清单。若离线清单与服务记录不一致，按最新明确指令处理。

「洗图」使用内置 imagegen，场景和人物卡齐全时默认执行 V03，兼容「按选片优化」。用户指定编号或发回离线清单时，用 board(plan).items 核对后按明确选项写 board(plan).save({rev,keys,confirm:true})。用 `.\bun.exe batch/picks.mjs $plan` 读取任务，仅查看指定原片和实际存在的相关参考。

当 needsPoseReview 为 true 时，由助手逐张对照原片补录 `prompts/项目/批次版本-候选编号-pose.json`，再运行 picks 生成坐标稿。按 inputs[0] 的原始 PNG 画面读点。以左上角为原点，向右向下递增。source 为原始文件名，width、height 为原图像素宽高，angle 描述视角与肩颈关系，scene 可选填具体修正。发顶及下巴都可见时成对填写 crownY、chinY，程序计算头高占比。nose、ear、bun、shoulder 各为 [x,y]，不可见的点省略。参考 `prompts/SYTJ-Campaign/v05-S04-C-02-pose.json`，不复制其坐标。程序校验文件名、尺寸与坐标范围。实际几何位置由助手看图核对。按 inputs 顺序提交三张原始输入，每次从 MJ 原片开始。

同一角色卡已验证的五官描述可存为 `prompts/项目/identity-角色卡文件SHA256小写十六进制-v01.txt`，用 UTF-8 英文写明肖像位置与可见特征。只存通用特征，具体镜头角度写在逐镜稿。用 `(Get-FileHash -Algorithm SHA256 -LiteralPath $card).Hash.ToLowerInvariant()` 获取文件摘要。picks 只取同项目同卡最高版本，仅供本地修复稿使用。新卡无匹配时按实际特写补写，不能套用旧卡五官。

用 `.\bun.exe batch/picks.mjs $plan S02-02 生成结果.png 实际提示词.txt` 将每张新图与提示词版本化保存到 optimized/候选编号/。仅在逐字使用 editSpec 默认稿时省略最后的提示词文件。归档后重新运行 `.\bun.exe batch/offline.mjs $plan`，刷新审阅页后点开该候选即可拖动对照。已完成的候选只有在用户要求再做一版时才重新生成。页面本身没有生图或购买能力。

在批次的 `review/face-framing.json` 中用同一个原片取景框检查各版头肩比例，再刷新本地页并重建离线页。键为 `ref-角色卡ID`、候选编号和 `候选编号/vNN.png`。值为 [中心横坐标占图宽比例, 中心纵坐标占图高比例, 方框边长占图宽比例]。角色卡可独立取景。点击「角色复核」并排看角色卡、原片、上一版和最新版。没有取景数据时先显示全图，点脸部放大。示例见 `outputs/SYTJ-Campaign/v05/review/face-framing.json`。

测试命令为 `.\bun.exe test batch/batch.test.mjs upload/upload.test.mjs .agents/skills/mj-prompt-hylan/scripts/plan.test.mjs`。
