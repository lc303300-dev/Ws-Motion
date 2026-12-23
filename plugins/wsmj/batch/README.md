# WsMJ 批量选片与洗图

流程与验收标准见 [广告静帧标准流程](WORKFLOW.md)。新建批次从 [双卡＋风格文字模板](brief.example.json) 复制到 briefs 并按镜头填写，模板中的示例素材路径需换成本批实际文件。

在 WsMJ 根目录操作。每个场景对应 1 组 MJ、通常 4 张候选。10 个场景通常是 10 个任务、40 张候选。用户明确只要 N 张候选总数时按该口径计算，并在提交前说明整组数量和余量。仅做审阅或优化时禁止重投 MJ。

## 多角度角色卡

用户提供多角度角色卡时，先目视定位正面全身，在本地按实际版面无损裁出单人图，保留头顶、双手、鞋底和少量留白，排除背面、侧面、特写与文字。核对裁图后，所有 MJ 人物镜头（包括背影）只用这张裁图作为角色输入，不上传整卡或复用整卡回执。单张正面全身图直接使用。缺少可用正面全身视图时说明缺口，不默认改用整卡。完整原卡留给本地审阅和洗图。批次中保留角色原卡路径 file，多角度卡标记 multiView: true，将正面全身裁图路径写入 mjFrontFile。 复用旧批次时也要先核对并补齐字段。预检按裁图内容查回执，审阅与洗图仍从 file 读取原卡。示例

    {"id":"hero","role":"character","file":"references/YHZClub/v01/角色设定卡.png","multiView":true,"mjFrontFile":"references/YHZClub/v01/角色正面全身_v01.png","upload":true}

## 批次准备

按项目技能查看每一张参考，在本地核对英文网页稿、画幅与任务数。生图时在本地核对并存档提示词，不在聊天中预先展示网页稿、参数或中间图。图片和审阅页就绪后一起交付。用 `briefs/项目-v01.json` 记录 project、version、shared、references、shots。shared.title 是审阅页标题，shared.person 是英文角色描述。每个参考含唯一 id、role（scene 或 character）、file（references 下的文件）、source 和授权用途。每个镜头含 id、title、scene、character、composition、light、change（英文场景描述）与 prompt（自足英文网页稿，参数在末尾）。scene 与 character 引用对应的参考 id，镜头可复用同一张角色卡。

默认沿用 B 版，场景卡和角色卡作为两张 Image Prompt，风格图仅反推为文字。模板沿用天珺 B 组的 --iw 0.85。以下为模板中单组计划的命令示例，十组改用 --submit=10。已有任务先查日志，只在用户授权本批生成时执行上传和提交命令。

```powershell
$brief = 'briefs/NewCampaign-v01.json'
$plan = 'prompts/NewCampaign/v01.json'
.\bun.exe batch/prepare.mjs $brief
.\bun.exe batch/prepare.mjs $brief --upload
.\bun.exe batch/prepare.mjs $brief --archive
.\bun.exe batch/run.mjs $plan --submit=1 --slots=5
```

第一步离线预览。核对每镜按顺序引用场景卡、角色卡且无风格图。--upload 仅上传缺少回执的场景卡和角色卡，已有回执可跳过，归档前核验回执。脚本通过项目 plan.mjs 编译，默认 V9 Fast。--submit 必须精确匹配计划总组数，首次提交独占写入日志，重启时只提交没有记录的镜头。仅收集和补下载使用 `.\bun.exe batch/run.mjs $plan --collect`，不触发生图。

同一隔离桌面的 Chrome 可承载多项服务器任务，无须打开前台窗口。最多 5 个任务在途，可用 --slots=1 到 --slots=5 调整。每组确认完成后立即进入下载队列，同时继续提交和跟踪其他镜头。默认两路下载，各自只能调用 whoami 和 download_job，共用原有 Chrome 标签页。仅批处理关闭自动刷新，防止页面重载中断下载。需要单路下载时可在 --slots=5 后追加 --downloads=1。queue.jsonl 记录账户运行数、等待数、本批在途数与采样耗时，含其他任务时不能直接当成批内并发。

状态不明、失败或拦截按项目约定处理。遇到不明确的 Fast 拒绝，先查历史和额度，不凭错误码或空 ID 重试。已完成任务不重复提交。下载异常修复后收集到独立子目录。

在镜头日志中，waitMs 是本地等待任务结果的调用时间，downloadMs 是该组下载调用时间，bytes 是本次核验通过的字节数。对完整批次运行 `.\bun.exe batch/timing.mjs $plan` 可计算首组到达时间、下载与前序流程重叠时间等。墙钟时间从首次提交算到最后一组下载完成，上传、撰写提示词与审阅页准备另计，不可用于推算 GPU 账单。

统一打光时，用 styleCard 关联本地风格图，供反推和审阅。即使该图有可用回执也不发送。若旧稿包含 --sref、--sw 或 style_refs，先在本地改成风格文字。仅在用户明确授权三路对照的当次，独立计划可用 --compare-abc 检查 A 组复用已核实风格引用、B 组双卡和风格文字、C 组仅文字。该参数不会改写标准批次。

## 选片和交接

```powershell
.\bun.exe batch/offline.mjs $plan
.\bun.exe batch/review.mjs $plan 41872
```

审阅服务只监听 127.0.0.1。保持服务运行，将输出的链接发给用户。若端口占用，优先检查已有审阅页，其他批次可传 0 自动选端口。审阅页按场景展示原始场景及 01–04 候选，文件索引为 0–3。选择自动写到 outputs/项目/版本/review/draft.json，确认后写独立的 selection-vNNN.json。新改动会撤销当前确认。服务重启保留选片。离线页可在服务停止后直接打开，选片独立保存在浏览器，用户可发回清单。若离线清单与服务记录不一致，按最新明确指令处理。

「洗图」默认用内置 imagegen 执行 V03，兼容「按选片优化」。用户指定编号或发回离线清单时，用 board(plan).items 核对后按明确选项写 board(plan).save({rev,keys,confirm:true})。用 `.\bun.exe batch/picks.mjs $plan` 读取任务，依次查看 MJ 原片、场景卡与角色卡。

当 needsPoseReview 为 true 时，由助手逐张对照原片补录 `prompts/项目/批次版本-候选编号-pose.json`，再运行 picks 生成坐标稿。按 inputs[0] 的原始 PNG 画面读点。以左上角为原点，向右向下递增。source 为原始文件名，width、height 为原图像素宽高，angle 描述视角与肩颈关系，scene 可选填具体修正。发顶及下巴都可见时成对填写 crownY、chinY，程序计算头高占比。nose、ear、bun、shoulder 各为 [x,y]，不可见的点省略。参考 `prompts/SYTJ-Campaign/v05-S04-C-02-pose.json`，不复制其坐标。程序校验文件名、尺寸与坐标范围。实际几何位置由助手看图核对。按 inputs 顺序提交三张原始输入，每次从 MJ 原片开始。

同一角色卡已验证的五官描述可存为 `prompts/项目/identity-角色卡文件SHA256小写十六进制-v01.txt`，用 UTF-8 英文写明肖像位置与可见特征。只存通用特征，具体镜头角度写在逐镜稿。用 `(Get-FileHash -Algorithm SHA256 -LiteralPath $card).Hash.ToLowerInvariant()` 获取文件摘要。picks 只取同项目同卡最高版本，仅供本地修复稿使用。新卡无匹配时按实际特写补写，不能套用旧卡五官。

用 `.\bun.exe batch/picks.mjs $plan S02-02 生成结果.png 实际提示词.txt` 将每张新图与提示词版本化保存到 optimized/候选编号/。仅在逐字使用 editSpec 默认稿时省略最后的提示词文件。归档后重新运行 `.\bun.exe batch/offline.mjs $plan`，刷新审阅页后点开该候选即可拖动对照。已完成的候选只有在用户要求再做一版时才重新生成。页面本身没有生图或购买能力。

在批次的 `review/face-framing.json` 中用同一个原片取景框检查各版头肩比例，再刷新本地页并重建离线页。键为 `ref-角色卡ID`、候选编号和 `候选编号/vNN.png`。值为 [中心横坐标占图宽比例, 中心纵坐标占图高比例, 方框边长占图宽比例]。角色卡可独立取景。点击「角色复核」并排看角色卡、原片、上一版和最新版。没有取景数据时先显示全图，点脸部放大。示例见 `outputs/SYTJ-Campaign/v05/review/face-framing.json`。

测试命令为 `.\bun.exe test batch/batch.test.mjs upload/upload.test.mjs .agents/skills/mj-prompt-hylan/scripts/plan.test.mjs`。
