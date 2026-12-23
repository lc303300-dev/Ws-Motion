# 研究依据与维护记录

研究与核验日期：**2026-10-18（北京时间）**。技能内容为独立编写；外部项目用于研究方法，没有打包其代码、图片、提示词库或模型权重。

## 官方文档优先

| 来源 | 在本 Skill 中的用途 |
| --- | --- |
| [Prompt Basics](https://docs.midjourney.com/hc/en-us/articles/32023408776205-Prompt-Basics) | 清楚、具体的描述，以及画面信息的基本维度 |
| [Art of Prompting](https://docs.midjourney.com/hc/en-us/articles/32835253061645-Art-of-Prompting) | 媒介、年代、情绪、配色、环境的创作方向 |
| [Parameter List](https://docs.midjourney.com/hc/en-us/articles/32859204029709-Parameter-List) | 参数入口和尾部语法 |
| [Version](https://docs.midjourney.com/hc/en-us/articles/32199405667853-Version) | 历史 V8.2 与版本兼容性，现行设置见 [V9 说明](v9.md) |
| [Image Prompts](https://docs.midjourney.com/hc/en-us/articles/32040250122381-Image-Prompts) | 内容/构图参考、网页与 Discord 图片使用 |
| [Style Reference](https://docs.midjourney.com/hc/en-us/articles/32180011136653-Style-Reference) | 风格参考与权重，区别于身份参考 |
| [Omni Reference](https://docs.midjourney.com/hc/en-us/articles/36285124473997-Omni-Reference) | V7 主体外观参考与组合限制 |
| [Edit Model](https://docs.midjourney.com/hc/en-us/articles/48495453462797-Edit-Model) | V8 参考/编辑、指令式提示词例外与 tile 冲突 |
| [Multi-Prompts & Weights](https://docs.midjourney.com/hc/en-us/articles/32658968492557-Multi-Prompts-Weights) | 旧版正文权重，避免照搬到 V7/V8 |
| [Quality](https://docs.midjourney.com/hc/en-us/articles/32176522101773-Quality) | GPU 时间、版本数值与 Omni 限制 |
| [Text Generation](https://docs.midjourney.com/hc/en-us/articles/32502277092109-Text-Generation) | 双引号、短字样与文字准确性限制 |
| [No](https://docs.midjourney.com/hc/en-us/articles/32173351982093-No) | 简洁排除项，避免多词误伤 |

画幅、Stylize、Chaos、Raw 的具体链接放在 [参数规则](parameters.md)，避免维护重复的完整参数表。

## GitHub 筛选结果

星数通过公开 GitHub REST API `GET /repos/{owner}/{repo}` 获取，是查询时快照，不是固定排名。最近推送时间也来自该 API，不等于每份文档都已更新。没有将泛用高星 AI 项目算作 MJ 专项证据。

| 项目 | Stars | 最近推送（UTC） | 借鉴与取舍 |
| --- | ---: | --- | --- |
| [willwulfken/MidJourney-Styles-and-Keywords-Reference](https://github.com/willwulfken/MidJourney-Styles-and-Keywords-Reference) | 12,313 | 2025-04-11 | 风格/媒介分类与对照实验思路；大量内容对应旧版，不用其参数替代现行官方文档 |
| [pharmapsychotic/clip-interrogator](https://github.com/pharmapsychotic/clip-interrogator) | 2,986 | 2024-05-15 | 图片描述与视觉风格检索分开；CLIP/BLIP 的候选描述不等于原始提示词，也不是 MJ 专用语法 |
| [yawiii/ComfyUI-Prompt-Assistant](https://github.com/yawiii/ComfyUI-Prompt-Assistant) | 2,437 | 2026-04-25 | 文本扩写、视觉反推分流，以及按题材选词；不移植 ComfyUI 参数或固定 8K 词尾 |
| [TanShilongMario/PromptFill](https://github.com/TanShilongMario/PromptFill) | 1,948 | 2026-09-12 | 将主体、环境、构图等拆为独立变量，便于迭代；不把复杂 Markdown 模板直接塞入 MJ 输入框 |
| [soulteary/docker-prompt-generator](https://github.com/soulteary/docker-prompt-generator) | 1,156 | 2023-04-05 | 作为模型扩写工具的背景参考；年代较早，未采用其模型作为本 Skill 依赖 |

进一步阅读过的实现位置：

- [CLIP Interrogator 核心代码](https://github.com/pharmapsychotic/clip-interrogator/blob/main/clip_interrogator/clip_interrogator.py)：观察描述与候选词排名如何组合。
- [Prompt Assistant 系统提示词配置](https://github.com/yawiii/ComfyUI-Prompt-Assistant/blob/main/config/system_prompts_template.json)：观察不同题材的扩写分流，同时识别固定超长输出与万能质量词尾的局限。
- [PromptFill 模板规范](https://github.com/TanShilongMario/PromptFill/blob/main/Prompt%20Template%20Skills.md)：观察变量与词库组织。

许可证元数据：CLIP Interrogator、PromptFill、docker-prompt-generator 为 MIT；Prompt Assistant 为 GPL-3.0；风格参考库的 API 未返回许可证标识。这里仅独立总结方法与链接归因，不复制资源库。

## 最终采用的设计

采用“官方规则 + 题材驱动的精炼扩写 + 可观察的图像拆解 + 按版本选参考机制”。相较固定长模板，这一方案能保留极简需求；相较纯词库拼接，它能处理动作关系和冲突参数；相较另装反推模型，它可直接使用宿主的现有视觉能力，不要求 GPU、API Key 或大型依赖。

用户指定两项默认格式：按 **主题 → 媒介 → 环境 → 灯光 → 颜色 → 情绪 → 构图** 的顺序组织正文；英文提示词与中文提示词分别交付。七个维度取自官方 Prompt Basics，固定顺序与双语交付是用户偏好，并非官方强制语法。适度扩写的细节数量、一条推荐方案等是本 Skill 的工作习惯。用户后续明确的语言与格式要求优先。

## 更新时检查什么

用户指定新版本或遇到参数报错时，依次查 Version 兼容表、相关功能专页和 Parameter List。只更新有新证据的规则及日期；不要从某一段社区示例推导通用规则。尤其复核参考机制、quality、multi-prompt、Niji、图像权重与 Edit 兼容项。

文档已验证不等于出图已验证。实际 MJ 生成效果需要用户的 MJ 作业与结果反馈；本 Skill 不宣称有未经执行的成功率或还原率。
