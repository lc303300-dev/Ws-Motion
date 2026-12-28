# MotionForge ↔ AE 互通能力缺口清单

## 2026-12-13 实施与复核

下面的原始清单保留为审计记录。当前状态以本节及 [回归测试](../../scripts/test_ae_interop.py) 为准。

| 原条目 | 当前行为 |
|---|---|
| A1、A3、A4 | `blend` 支持 36 个取值，含 `normal`。Studio Lite 属性面板可选，Skia 合成整个图层，AE 写入原生混合模式。模板和轮廓影响同一合成内下方的图层。完整取值见 [Blend](../../motionforge/schema/project.py)。 |
| A2 | 模糊、投影、光晕、着色、渐变和色相饱和度的适用数值参数支持关键帧。可用字段为 `radius`、`blur`、`distance`、`angle`、`opacity`、`hue`、`saturation`。颜色与渐变端点仍为静态值。重复效果逐个保留，沿用 Skia 先叠色再滤镜的顺序。投影和光晕使用可叠加的 Drop Shadow 效果，光晕距离为零。 |
| A5、A6 | 视频与预合成可用 `timeRemap`，横轴 `t` 是所在合成时间，纵轴 `v` 是源时间，单位均为秒。与非默认 `mediaStart`、`playbackRate` 互斥。负速率且 `mediaStart` 为零或省略时，从末帧开始。正数起点仍按指定秒数倒放。`layer.loop` 在源时间上循环，`timeRemap.loop` 则重复或往返播放关键帧曲线。 |
| B1、B2 | 保留弹性、弹跳和循环表达式。已有 cubic 曲线支持非零速度，极端控制点仍受 AE influence 下限约束。 |
| B3 | 普通蒙版使用原生 Mask。单一路径含多个轮廓时，先对蒙版集合做布尔运算，再用差值模式保留孔洞和独立区域。原始路径分组可能改变。轨道遮罩另用于扫光等场景。 |
| B4 | 按字或词生成选择器及独立的 Amount 缓动关键帧。`textAnimator.from` 新增 `scale`（二维百分比）与 `rotation`（度）。 |
| B5、B6、C1 | 保留模糊校准、显式 PNG 降级。普通模糊添加旧版 Gaussian Blur 回退。无法加载的效果记录失败。 |

视频层示例，先倒放一秒再定格半秒，同时增加模糊。

```json
{
  "id": "clip", "type": "video", "assetId": "footage", "blend": "screen",
  "timeRemap": {"k": [{"t": 0, "v": 1, "ease": "ease-in-out"}, {"t": 1, "v": 0}, {"t": 1.5, "v": 0}]},
  "effects": [{"type": "blur", "radius": {"k": [{"t": 0, "v": 0}, {"t": 1, "v": 12}]}}]
}
```

在仓库根目录执行 `python -m unittest scripts.test_ae_interop -v`。测试覆盖 Schema、Skia 实帧、AE 清单及 Windows JScript 模拟对象。尚需用 AE 实机核验版本兼容、文字锚点和滤镜对帧。Skia 的经典混合、溶解噪声和亮度权重可能与 AE 有差异。

脚本语义参见 [Property.setValue](https://ae-scripting.docsforadobe.dev/property/property/#propertysetvalue) 与 [Adobe 轨道遮罩说明](https://helpx.adobe.com/after-effects/using/track-mattes-and-traveling-mattes.html)。对已有关键帧的属性执行 `setValue()` 会报错。现在的 AE 可让多个图层引用同一遮罩来源。

---

## 修复前的原始清单

判定原则：AE 有对等概念的必须无损映射成该概念；AE 无对等概念的才允许降级。

坐标：`文件:行号`，均指本仓库当前状态。AE 能力指 ExtendScript API 或界面已支持。

---

## A 类 · AE 能表达，当前未接入

### A1 图层混合模式：schema 缺字段

| | |
|---|---|
| AE 能力 | `layer.blendingMode`，八大类 30+ 种 |
| 现状 | `build.jsx:185-195` 已有 `BLEND` 表（14 项）并调 `layer.blendingMode`；`spec2ae.py` 的 `layer()` 未输出 `blend`；`project.py:217-278` `Layer` 无 `blend` 字段 |
| 缺口 | jsx 侧已就绪，schema 侧无字段可写 |
| 来源 | [混合模式参考](https://help.adobe.com/archive/cn/after-effects/cc/2015/after_effects_reference.pdf) |

### A2 效果参数关键帧：现有代码用静态值格式

| | |
|---|---|
| AE 能力 | 效果参数支持 `setValueAtTime()` / `setInterpolationTypeAtKey()` / `setTemporalEaseAtKey()`，与普通属性一致 |
| 现状 | `spec2ae.py:279-292`：`blur` 输出 `{"v": [radius/2]}`，`shadow`/`glow` 输出 `{"v": shadow}`，全是静态格式 |
| 约束 | 对已有关键帧的参数调 `setValue()` 会静默清除全部关键帧并置为静态值；同一参数不能既静态赋值又打关键帧 |
| 缺口 | 需换 `track()` 的 `{"k":[...],"e":True}` 格式，jsx 侧改走 `apply()` |
| 来源 | [effects.md §Keyframing Effect Parameters](https://raw.githubusercontent.com/aedev-tools/adobe-agent-skills/main/skills/after-effects/rules/effects.md)（含 FORBIDDEN 条目）、[Property.setValue()](https://readthedocs.org/projects/after-effects-scripting-guide/downloads/pdf/latest/) |

### A3 未映射的混合模式

| | |
|---|---|
| 现状 | `build.jsx:185-187` `BLEND` 表仅 14 项 |
| 缺失 | 相加、线性加深、经典颜色加深、线性减淡、经典颜色减淡、线性光、亮光、点光、实色混合、经典差值、相减、相除、溶解、动态抖动溶解；遮罩类 4 种（模板 Alpha／模板亮度／轮廓 Alpha／轮廓亮度）全缺 |
| 来源 | 同 A1 |

### A4 遮罩类混合模式

| | |
|---|---|
| AE 能力 | 模板／轮廓模式用图层 Alpha 或亮度影响其下**所有图层**的 Alpha；文档明确区别于轨道遮罩（仅影响一层） |
| 现状 | 无实现。`project.py:130-133` `Mask` 只有 `path`、`inverted` |
| 来源 | [同 A1，遮罩类别段落](https://help.adobe.com/archive/cn/after-effects/cc/2015/after_effects_reference.pdf) |

### A5 速度曲线 / 时间重映射

| | |
|---|---|
| AE 能力 | `layer.timeRemapEnabled = true` 后对 `ADBE Time Remapping` 打关键帧，支持任意速度曲线、跳帧、倒放 |
| 现状 | `project.py:233-234` 仅 `playbackRate: float = 1`、`loop: bool`，无重映射关键帧 |
| 约束 | 必须显式 `timeRemapEnabled = true`，否则报 "Can not 'set value at time' … property or a parent property is hidden" |
| 已用点 | `build.jsx:731` 视频层用表达式；`build.jsx:742-753` 序列帧用 Time Remap |
| 来源 | [time-remap 启用要求](https://github.com/kikikk/AE-mcp/blob/main/time-remap-issues-guidance.md) |

### A6 倒放

| | |
|---|---|
| AE 能力 | 时间重映射或负 `playbackRate` |
| 现状 | `project.py:233` 无 `gt=0` 约束；`skia_engine.py:354` `local_time = max(0, ...)` 把负值夹到 0 |
| 缺口 | 不报错，但渲染路径不产生倒放 |

---

## B 类 · AE 能表达，当前映射有损

### B1 elastic / bounce / loop 缓动走表达式

| | |
|---|---|
| AE 能力 | 时间插值仅 LINEAR / BEZIER / HOLD 三种 |
| 现状 | `spec2ae.py:42-46` 输出 `{"fx":{"n":kind,"type":"out","a":amp,"p":period}}`，即 AE 表达式模拟 |
| 有损点 | 表达式化后 AE 内无法拖图表手柄；属"带表达式的关键帧"而非纯关键帧 |

### B2 缓动模型表达力差异

| | |
|---|---|
| AE 模型 | `KeyframeEase(speed, influence)`：speed 为值单位/秒且**可为非零初速度**；influence 为相邻段时长比例（0.1%–100%） |
| MF 模型 | `easing.py:8-12` `CSS` 四预设；`project.py:11-32` 的 `cubic(x1,y1,x2,y2)` 强制 x1/x2∈[0,1]，两端固定 (0,0)/(1,1) |
| 差异 | AE 可表达关键帧带非零进入/离开速度，MF 模型不覆盖 |
| 来源 | [effectcraft keyframe 语义](https://github.com/storytold/effectcraft/blob/main/crates/keyframe/src/lib.rs) |

### B3 Track Matte 一对一限制

| | |
|---|---|
| AE 能力 | 轨道遮罩仅作用于其紧下方图层，多层需先预合成 |
| 现状 | `build.jsx:467`、`build.jsx:808` 用 `setTrackMatte(mt, TrackMateType.ALPHA)`；`project.py:256` `masks` 为每层独立列表 |
| 结构性差异 | MF 每层可多 `masks`，AE 每层只被一个 matte 影响 |
| 现有补偿 | `precomp.py` `restructure_for_ae`；`build.jsx:865-934` `matteFor` 缓存与父级追踪 |
| 备注 | AE 23.0 起轨道遮罩可指定时间轴任意图层，不再要求紧邻 |
| 来源 | [轨道遮罩限制](https://help.adobe.com/archive/cn/after-effects/cc/2014/after_effects_reference.pdf)、[AE 2023 变更](https://filmora.wondershare.jp/adobe/after-effects-track-matte.html) |

### B4 文字动画器只做位移 + 透明度

| | |
|---|---|
| AE 能力 | `addProperty("ADBE Text Animator")` + Range Selector，可动画任意文字属性（缩放、旋转、3D） |
| 现状 | `project.py:171-177` `TextAnimator` 仅 `by`/`stagger`/`duration`/`ease`/`start`/`initial`（`TextFrom` 仅 x、y、opacity）；`layer_drawers.py:98-99` 只改写 x、y |
| 来源 | [Range Selector matchName](https://github.com/storytold/effectcraft/pull/895)、[Text Animator 创建示例](https://helpx.adobe.com/hk_en/after-effects/desktop/variable-font-axes/work-with-variable-font-axes/scripting-support-for-variable-font-axes.html) |

### B5 模糊半径换算系数非精确等式

| | |
|---|---|
| 现状 | `build.jsx:188` `var BLUR_K = 2.0; // … (calibrated by verify)`；`spec2ae.py:281` 输出 `{"v":[radius/2]}` |
| 性质 | 由 verify 校准的经验系数 |
| 参数 | `ADBE Gaussian Blur 2-0001` 模糊值、`-0002` 方向、`-0003` Repeat Edge Pixels |
| 来源 | [effects.md Gaussian Blur](https://raw.githubusercontent.com/aedev-tools/adobe-agent-skills/main/skills/after-effects/rules/effects.md) |

### B6 效果 matchName 跨版本差异

| | |
|---|---|
| AE 事实 | 效果参数 matchName 各效果自定义、无统一命名；部分效果跨版本改名（`ADBE Gaussian Blur` → `ADBE Gaussian Blur 2`）。官方建议 try/catch + fallback matchName |
| 现状 | `spec2ae.py` 与 `build.jsx` 直接写死 matchName |
| 来源 | [effects.md §Gotchas](https://raw.githubusercontent.com/aedev-tools/adobe-agent-skills/main/skills/after-effects/rules/effects.md) |

---

## C 类 · AE 无对等概念，只能降级

### C1 降级通道现为 PNG 序列

| | |
|---|---|
| 开关 | `project.py:258` `aeFallback: Literal["bake_png"] \| None`，层一级显式声明，编译器不自动降级 |
| 实现 | `spec2ae.py:337-365` `bake()`：隔离该层与父链 → 逐帧 `alpha=True` 渲 PNG → `assets/baked-<hash>/f_00000.png` |
| AE 侧 | `build.jsx:736-760` `seqLayer`：`ImportOptions.sequence=true`、`conformFrameRate` 对齐、Time Remap 映射帧 |

---

## 附 · 已精确映射的项

| 概念 | 位置 | AE 对应 |
|---|---|---|
| 关键帧 + cubic-bezier | `spec2ae.py:36-39` | BEZIER + 手柄 |
| linear / hold | `spec2ae.py:36-46` | LINEAR / HOLD |
| 变换全套 | `spec2ae.py:55-58` | Transform Group |
| 父级继承 | `build.jsx` null 层 | Parenting |
| 单层蒙版 | `build.jsx:467` | Track Matte ALPHA |
| 文字可编辑 | `spec2ae.py:143` | 文字层 |
| 形状 + trim | `spec2ae.py` / `build.jsx` | 形状层 + Trim Paths |
| 模糊/投影/光晕/色相 | `spec2ae.py:279-292` | 原生效果 |
| 渐变 | `build.jsx:197-202` | Gradient Fill + Tint |
| 音频轨 | `spec2ae.py:412-417` | 音频层 |

---

## 来源索引

AE 官方文档
1. https://help.adobe.com/archive/cn/after-effects/cc/2015/after_effects_reference.pdf （混合模式八大类、表达式）
2. https://help.adobe.com/archive/cn/after-effects/cc/2014/after_effects_reference.pdf （轨道遮罩）
3. https://help.adobe.com/archive/en_US/aftereffects/cs4/after_effects_cs4_help.pdf （表达式转关键帧）

脚本 API
4. https://readthedocs.org/projects/after-effects-scripting-guide/downloads/pdf/latest/ （Property.setValue）
5. https://raw.githubusercontent.com/docsforadobe/after-effects-scripting-guide/master/docs/property/propertygroup.md （addProperty）
6. https://raw.githubusercontent.com/aedev-tools/adobe-agent-skills/main/skills/after-effects/rules/effects.md （效果 + 效果参数关键帧）
7. https://raw.githubusercontent.com/aedev-tools/adobe-agent-skills/main/skills/after-effects/rules/keyframes-animation.md （关键帧 + 缓动 + KeyframeEase）
8. https://raw.githubusercontent.com/aedev-tools/adobe-agent-skills/main/skills/after-effects/rules/expressions.md （表达式 vs ExtendScript）

缓动模型
9. https://github.com/storytold/effectcraft/blob/main/crates/keyframe/src/lib.rs （speed/influence 定义）
10. https://github.com/storytold/effectcraft/pull/895 （Text Range Selector matchName）

时间重映射
11. https://github.com/kikikk/AE-mcp/blob/main/time-remap-issues-guidance.md

AE 版本变更
12. https://filmora.wondershare.jp/adobe/after-effects-track-matte.html

文字动画器
13. https://helpx.adobe.com/hk_en/after-effects/desktop/variable-font-axes/work-with-variable-font-axes/scripting-support-for-variable-font-axes.html

本仓库源码
- motionforge/schema/project.py
- motionforge/core/easing.py
- motionforge/renderer/skia_engine.py
- motionforge/renderer/layer_drawers.py
- motionforge/ae/spec2ae.py
- motionforge/ae/jsx/build.jsx
- motionforge/ae/precomp.py
