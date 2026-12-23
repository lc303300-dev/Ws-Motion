# MJ 参数与兼容性

核验日期：**2026-10-18**。以下为 V6 至 V8 的旧版快照。WsMJ 默认 V9，优先查 [V9 说明](v9.md)。

## 决策顺序

1. 使用用户明确选择的版本；未指定时按 WsMJ 的 V9 设置。
2. 用户要求最新版，或采用版本专属功能时，查询 [Version](https://docs.midjourney.com/hc/en-us/articles/32199405667853-Version) 与对应功能页。V8.2 是历史默认值。
3. 若联网不可用，标明按本地日期快照处理。新版本或未知功能不猜；完成通用正文，明确待核验部分。
4. 未指定模型却要求身份/物体参考时，选官方核验过的当前方案，并说明目标版本。不要悄悄把用户的 V8 改成 V7。
5. 先保留合法的原参数，再作最少必要修正。重复参数合并；冲突的画幅/版本需要依据用户上下文消解或询问。

## 核验快照：影响输出的版本差异

| 功能 | V6 / V6.1 | V7 | V8.1 / V8.2 |
| --- | --- | --- | --- |
| 文本 multi-prompt `::` | 支持 | 不支持 | 不支持 |
| `--q` | 0.5 / 1 / 2 | 1 / 2 / 4 | 不支持 |
| 人物/物体参考 | Character Reference（具体用法查旧版页） | `--oref`、`--ow` | Edit Model：`--edit` 或网页 Attach to prompt |
| `--sref` | 支持 | 支持 | 支持 |
| `--raw` | 支持 | 支持 | 支持 |
| 新版 `--hd` | 不适用 | 不适用 | 支持；有额外 GPU 成本 |

来源：[Version 兼容表](https://docs.midjourney.com/hc/en-us/articles/32199405667853-Version)。Niji 独立核验，不因名字中的数字相同就套用主模型规则；不要同时强制 `--v` 和 `--niji`。

注意官方旧页可能滞后：Legacy Features 中仍有“当前默认 V7”的旧句，应以当前 Version 页为准。参数冲突优先看目标版本的兼容表与该功能专页，不按搜索摘要或社区旧教程硬套。

## 常用控制

| 参数 | 作用与合法值 | 使用策略 |
| --- | --- | --- |
| `--ar W:H` | 宽高比，使用正整数，例如 3:2、9:16 | 明确画幅时添加；它不是分辨率。1.5:1 改成 3:2 |
| `--s N` | Stylize，当前范围 0–1000，默认 100 | 调整模型自带审美强度；高值不等于更符合需求 |
| `--c N` | Chaos，0–100，默认 0 | 多样性；追求参考忠实度时不主动用高值 |
| `--raw` | 降低自动风格干预 | 精确控制时可选，不等于必然写实或必然更好 |
| `--no ...` | 排除具体元素 | 只写必要排除项；多个元素可逗号分隔 |
| `--tile` | 无缝重复图案 | 仅适用于纹样需求；不能与 Edit Model 同用 |

依据：[Aspect Ratio](https://docs.midjourney.com/hc/en-us/articles/31894244298125-Aspect-Ratio)、[Stylize](https://docs.midjourney.com/hc/en-us/articles/32196176868109-Stylize)、[Chaos](https://docs.midjourney.com/hc/en-us/articles/32099348346765-Chaos-Variety)、[Raw](https://docs.midjourney.com/hc/en-us/articles/32634113811853-Raw)、[No](https://docs.midjourney.com/hc/en-us/articles/32173351982093-No)。

取值习惯属于建议：忠实、极简或文字需求可以先省略 stylize/chaos，必要时试较低 stylize 与 Raw；探索风格时再逐步增加。用户提供的合法值不因本 Skill 的习惯而被覆盖。

极端画幅、`--seed`、`--weird`、`--exp`、`--sv`、`--p`、`--draft` 等非常用功能，在实际需要时读 [Parameter List](https://docs.midjourney.com/hc/en-us/articles/32859204029709-Parameter-List) 及对应页面。不要自动加 `--q 2`、`--hd` 或付费加速/重复参数来装饰提示词。`8K`、高 quality、画幅和真实像素尺寸不是一回事。

## 参考图参数

| 功能 | 正确依赖与已核验规则 |
| --- | --- |
| Image Prompt / `--iw` | 必须实际附加 Image Prompt。专页列 V7/V8.1：默认 1、0–3；Niji 7：默认 1、0–2。专页未单列 V8.2 数值范围时不自动外推，省略自定义权重或重新核验 |
| `--sref` / `--sw` | 实际风格图片或用户提供的代码；`--sw` 0–1000、默认 100。不能用它锁定人物身份；`--sw` 不适用于 Moodboards |
| V7 `--oref` / `--ow` | 一张参考图片；`--ow` 1–1000、默认 100；`--q 4` 与 Omni 不兼容 |
| V8.1/V8.2 `--edit` | 一到四张实际图片；网页 Attach to prompt 等价提供参考；不与 `--tile` 组合 |

来源：[Image Prompts](https://docs.midjourney.com/hc/en-us/articles/32040250122381-Image-Prompts)、[Style Reference](https://docs.midjourney.com/hc/en-us/articles/32180011136653-Style-Reference)、[Omni Reference](https://docs.midjourney.com/hc/en-us/articles/36285124473997-Omni-Reference)、[Edit Model](https://docs.midjourney.com/hc/en-us/articles/48495453462797-Edit-Model)。

正文的 `subject::2` 和参考列表的 `--sref URL1::2 URL2::1` 不是同一用法：V7/V8 不支持正文 multi-prompt，不代表应删除官方允许的参考图权重。只有在实际使用时按 Style Reference 专页核验。不要用“一律禁止双冒号”的检查代替理解。

没有参考图/代码就不生成对应参考参数；网页已附图时，正文不写占位 URL，确有必要时可保留与该槽对应的权重。一个 `--sref random` 会随机探索，不能称为已经反推得到的风格代码。

## 迁移与冲突处理

- **旧权重 → V7/V8**：将正文权重转成主体优先、位置、比例和关系描述；删掉不支持的 `::`。若用户指定 V6.1 且权重有效则保留，负权重总和必须为正。[Multi-Prompts & Weights](https://docs.midjourney.com/hc/en-us/articles/32658968492557-Multi-Prompts-Weights)
- **V7 的 `--cref` → `--oref`**：说明切换参考机制；不能机械把 `--cw` 数值复制成 `--ow`，两者不是等价量表。
- **V8 的 `--oref`/`--ow` → Edit Model**：用 `--edit` 或网页附件槽，移除不适用权重；V8 同时移除 `--q`，不要将它机械换成 `--hd`。
- **V7 的 `--oref` 与 `--q 4`**：保留参考目的，改为兼容质量设置或省略 quality，并说明变化。
- **V8 Edit + tile**：两者不能直接同用。若优先图案，可给普通 Image Prompt + `--tile`，说明外观保留会变弱；若优先造型，给 Edit 方案并说明还需平铺制作。不能偷偷丢掉其中一个用户目标。
- **保留字样与 `--no text` 冲突**：保留用户必须出现的字样，删除冲突负面项；必要时指出变更。

## 最终语法检查

普通 Image Prompt URL 在前，正文随后，参数在尾部；参数之后不再追加场景句。参数前留空格，使用两个 ASCII 连字符。数值尾部不附逗号/句号，比例使用 `:`；`--no` 列表内部逗号、URL 的合法符号不属于错误标点。[官方参数格式](https://docs.midjourney.com/hc/en-us/articles/32859204029709-Parameter-List)

若用户要求检查而非重写，直接指出可验证的问题并给修正版。不要把“没有加我推荐的参数”列为错误，也不要承诺仅靠语法检查就能证明 MJ 出图质量。
