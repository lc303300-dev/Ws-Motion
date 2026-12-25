# 项目效果图 · MJ 整图生成

目标是让甲方认得项目，构图、人物和光影仍由 MJ 一次生成。选片通过后再按 V03 洗图。不要抠图、拼接、覆盖原建筑或用像素一致率代替审美判断。不要把试验中的三组自动扩展成每个镜头的三倍任务。

多角度人物卡按目标动作和取景选择单人裁图，背影、侧身或局部无需套正面全身。原卡留在 file，标记 multiView: true，用 mjCropFile 指向裁图，兼容旧 mjFrontFile。没有合适视角时可省略非必要人物参考，不上传整卡。

## 选路

| 用途 | 选用 | 实测及注意事项 |
|---|---|---|
| 需要自然换机位、横图转竖构图或人物和环境一起创作 | 默认 V9 inspiration | 先写主建筑和空间关系，再写人物、光线和共同色调。单张场景图测试起点 --iw 2 --raw --s 50。两图时 --iw 同时影响人物，避免盲目加到上限。 |
| 同一画面约束多，普通组位置反复出错 | thinking | 在普通组上只加 --thinking，消耗较高。当前测试没有显示结构一定更准。 |
| 要保留原视角、给既有空间增加人物或调整氛围 | edit | 在 MJ 网页用 Edit with prompt 生成四张完整原片。先描述要改变什么，再用一句话写要保留的地标。平台实际使用 V8.2 Edit Model。用户指定严格只用 V9 时跳过此路线。 |

建筑结构模式要求场景图，可选角色图，按此顺序提交。未指定编辑时默认 V9。此专用接口不接收风格图，普通风格参考走标准批次。客户内部效果图不外发，不把纯文字说成图生图。编辑使用附件，不在正文追加 --edit。

## 准备、提交与回收

以 [示例](brief.example.json) 为起点，把实际需求写入 briefs。示例预置三路对照，默认 upload 为 false。只有获准外发的非客户图可设 true，替换为 references 中的真实文件。每个镜头提供 structure.mode、structure.anchors、promptZh、英文 prompt、scene，按需提供 character。摄影风格和参数要逐镜写入 prompt，shared 仅作说明。不要从脚本自动推定原图上不存在的结构。

1. 用 `.\bun.exe batch/prepare.mjs briefs/CourtStudy-v01.json` 离线核对。普通和 Thinking 共用场景、人物、画幅及风格。生图时在本地核对并存档提示词，不在聊天中预先展示网页稿、参数或中间图。图片和审阅页就绪后一起交付。
2. 缺少回执时，仅对已授权图片执行 `.\bun.exe batch/prepare.mjs briefs/CourtStudy-v01.json --upload`。完整核验后执行 `.\bun.exe batch/prepare.mjs briefs/CourtStudy-v01.json --archive`。拦截、登录、验证或权限拒绝时停下。解决后只复核原回执，不重传。
3. 用户已授权示例的全部 3 组时才执行 `.\bun.exe batch/run.mjs prompts/CourtStudy/v01.json --submit=3 --slots=1 --downloads=1`。其他任务改成实际总组数。已受理的任务用 `--collect` 代替 `--submit=3`。无 ID 先核对任务库，禁止自动重提。
4. 用 `.\bun.exe batch/offline.mjs prompts/CourtStudy/v01.json` 和 `.\bun.exe batch/review.mjs prompts/CourtStudy/v01.json` 输出双语审阅页。核对原始镜头、服务端模式、首要识别点、人物与系列色彩。保留未经修改的 MJ PNG。检查用户选片后再进入 [洗图](../batch/WORKFLOW.md)。

## MCP 与结果核对

项目启动项仍为 upload/server.mjs。项目配置 enabled_tools 加入 submit_architecture。已启动的会话若没刷新工具，可通过以上批处理直接启动同一个 stdio MCP。普通 imagine / submit_imagine 没有改动。submit_architecture 需要 confirm=true、version="9"、aspect、speed、纯文本 prompt，必须且只能有一种引用。image_prompts 接受一到两张已核验 mjref，允许 image_weight 以及 thinking。edit_refs 接受一至四张已核验 mjref，批次只使用场景和可选角色，不接受 image_weight、thinking 或 private 覆盖。Edit 沿用当前网页可见性，不修改账号设置。

Edit 只在 WsMJ 既有浏览器中用已验证的附件，逐张核对顺序和 Edit 勾选。遇到非空文字、其他附件、目标未加载、状态异常就停止。不要清除用户草稿。只点击一次，按提交前后新增任务及正文匹配 ID。不要在它工作时手动提交相同文字。若历史中找不到唯一任务，先核对原任务。处理多个场景前建议单组测试。托盘浏览器已关闭时，先恢复项目托盘原会话。

ArchLab 使用独立生成的 3:4 测试图，一张场景图、人物用文字描述。A 回传 V9、引用和 --iw 2。B 多了 --thinking 1。C 的文本 --edit 试验无引用，已淘汰。D 由网页附件提交，回传 --edit、--v 8.2 和 v8-2_edit_diffusion。已验证单张同画幅，双卡和横图转竖图需按实际结果验收。审阅页优先展示已脱敏的回传命令。modeEvidence 为 unconfirmed 或 unknown 时不能声称对应模式生效。

核对底图时抓 3–5 个有辨识度的要素，例如同一片圆顶、两根主柱、左侧旋梯、下层水池和右侧步道。相机可轻微变化，路面纹理、衣服褶皱、细部接缝或远景五官可以在洗图时修复。楼层错位、左右对调、主结构被拆分、人物悬空或动线中断，优先改用更合适的候选。别指望后期重建整个空间。

官方依据见 [V9 版本](https://docs.midjourney.com/hc/en-us/articles/32199405667853-Version)、[灵感图](https://docs.midjourney.com/hc/en-us/articles/32040250122381-Inspiration-Images) 与 [Edit Model](https://docs.midjourney.com/hc/en-us/articles/48495453462797-Edit-Model)。具体选片和参数起点是本项目经验。
