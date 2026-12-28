# MotionForge 可动画字段实测清单

> 本文保留 2026-12-13 改造前的审计快照。当前支持范围和复查命令见 [动画字段与渲染一致性](../studio/ANIMATION-SUPPORT.md)。
> 勘误：原表漏列 Layer 的 group、enabled 和 collapse。效果在 Skia 主循环统一采样。AE [不支持图层混合模式直接打关键帧](https://helpx.adobe.com/after-effects/using/blending-modes-layer-styles.html)。本机 skia-python 144.1 的 ImageFilters 有 24 个公开方法，布尔运算使用 skia.Op 与 skia.PathOp。

实测方式：`motionforge.schema.project` 各模型字段类型审计（`Keys` 包裹即声明可动画）+ 渲染器求值链路核对。
不含建议，只记事实。

采样时间：2026-12-13。快照对应仓库当前状态，字段列表随代码变动。

---

## 一、结论摘要

| 模型 | 可动画 | 静态 | 比例 |
|---|---:|---:|---:|
| `Transform` | 6 | 1 | 86% |
| `Trim` | 3 | 0 | 100% |
| `Effect` | 7 | 5 | 58% |
| `Shimmer` | 1 | 5 | 17% |
| `Layer` | 1 | 44 | 2% |
| `Stroke` | 0 | 6 | 0% |
| `Mask` | 0 | 2 | 0% |
| `TextFrom` | 0 | 5 | 0% |
| `TextAnimator` | 0 | 6 | 0% |

判定口径：
- **可动画** = 字段类型为 `float | Keys[float]`（`Scalar`）或 `tuple | Keys[tuple]`（`Vector`）
- **静态** = 普通标量、字符串、枚举、布尔、嵌套模型、列表
- 「声明可动画」不等于「渲染器已求值」，需另行核对，见第四节

---

## 二、可动画字段明细

### Transform（6/7）

| 字段 | 类型 |
|---|---|
| `x` | `Scalar` |
| `y` | `Scalar` |
| `scale` | `Vector` |
| `rotation` | `Scalar` |
| `skew` | `Scalar` |
| `opacity` | `Scalar` |
| ~~`anchor`~~ | 静态 `tuple[float, float]` |

### Effect（7/12）

| 字段 | 类型 | 备注 |
|---|---|---|
| `opacity` | `Scalar`（0–1） | |
| `angle` | `Scalar` | |
| `distance` | `Scalar` | |
| `blur` | `Scalar` | |
| `radius` | `Scalar` | |
| `hue` | `Scalar` | |
| `saturation` | `Scalar`（≥ -1） | |

### Trim（3/3）

`start`、`end`、`offset` 全部 `Scalar`。

---

## 三、静态字段明细

### Effect 静态（5）

| 字段 | 类型 |
|---|---|
| `type` | `Literal[blur, drop_shadow, shadow, glow, tint, ramp, hue_saturation]` |
| `color` | 颜色字符串 |
| `color2` | 颜色字符串 |
| `start` | `tuple[float, float]`（渐变起点） |
| `end` | `tuple[float, float]`（渐变终点） |

### Stroke 静态（6/6）

`color`、`width`、`cap`、`join`、`dash`、`dashOffset` —— 全部静态。

### Mask 静态（2/2）

`path`（字符串）、`inverted`（布尔）—— 全部静态。

### TextFrom 静态（5/5）

`x`、`y`、`scale`、`rotation`、`opacity` —— 全部静态。

### TextAnimator 静态（6/6）

`by`、`stagger`、`duration`、`ease`、`start`、`initial` —— 全部静态（`initial` 为 `TextFrom` 模型）。

### Shimmer 静态（5/6）

`enabled`、`angle`、`width`、`color`、`opacity` 静态；`progress` 可动画。

### Layer 静态（44/45）

仅 `timeRemap` 为 `Keys[float]` 可动画。

其中按性质分类：

| 性质 | 字段 |
|---|---|
| 结构标识（合理静态） | `id`、`name`、`type`、`parent`、`compId`、`fillRule` |
| 时间控制 | `start`、`out`、`mediaStart`、`playbackRate`、`loop` |
| 媒体 | `assetId`、`fit`、`width`、`height` |
| 几何 | `path`、`masks`、`baseMatrix` |
| 外观 | `fill`、`stroke`、`blend`、`excludeFromAlpha` |
| 文字 | `text`、`fontId`、`fontSize`、`fontWeight`、`letterSpacing`、`lineHeight`、`align`、`maxWidth`、`glyphScale`、`positionedText`、`sourceInk`、`preferFullFont` |
| 子模型 | `transform`、`textAnimator`、`shimmer`、`effects`、`trim` |
| AE 导出 | `aeFallback`、`aeOnlyHints` |

---

## 四、声明可动画 ≠ 渲染器已求值

### Effect 的求值链路（已验证生效）

`motionforge/renderer/fx.py:10-18`：

```python
def sample_effect(effect, t):
    fields = {name: value_at(track, t) for name, track in effect.tracks.items()}
    for name, minimum in (("blur", 0), ("radius", 0), ("saturation", -1)):
        if name in fields:
            fields[name] = max(minimum, fields[name])
    if "opacity" in fields:
        fields["opacity"] = min(1, max(0, fields["opacity"]))
    return effect.model_copy(update=fields)
```

调用点：`motionforge/renderer/skia_engine.py` 中 `sample_effect` 出现 2 次。

`layer_drawers.py` 中 `sample_effect` 出现 0 次，即该文件内的效果绘制不经过逐帧求值。

- 越界钳制：`blur`、`radius` ≥ 0，`saturation` ≥ -1，`opacity` 夹在 [0,1]
- 钳制原因见源码注释：elastic/cubic 缓动的过冲会把有效值带出滤镜定义域

### Transform / Trim 的求值

`motionforge/core/timeline.py:27-31`、`motionforge/renderer/layer_drawers.py:41-42` 通过 `value_at` 求值。

---

## 五、已实现、此前被误记为缺失的能力

以下三项在早期审计中被列为缺口，当前快照中已存在：

| 能力 | 当前状态 | 位置 |
|---|---|---|
| `Layer.blend` 字段 | 已存在，36 个取值 | `schema/project.py` |
| 效果参数关键帧 | 已存在，7 个字段 | `Effect` + `fx.sample_effect` |
| `Layer.timeRemap` | 已存在，`Keys[float]` | `schema/project.py` |

`Layer.blend` 的 36 个取值：

```
normal, multiply, screen, overlay, darken, lighten,
color-dodge, color-burn, hard-light, soft-light,
difference, exclusion, hue, saturation, color, luminosity,
add, linear-burn, linear-dodge, linear-light, vivid-light,
pin-light, hard-mix, subtract, divide, darker-color,
lighter-color, dissolve, dancing-dissolve,
classic-color-dodge, classic-color-burn, classic-difference,
stencil-alpha, stencil-luma, silhouette-alpha, silhouette-luma
```

`Layer` 另有 `excludeFromAlpha`（布尔，静态）。

---

## 六、静态字段与 AE 对应能力比对

判定标准：AE 的 ExtendScript 或界面是否支持该属性动画。

| 字段 | AE 是否支持动画 | 性质 |
|---|---|---|
| `Mask.path` | ✅ 蒙版路径可打关键帧 | 有损项 |
| `Layer.path`（形状路径） | ✅ 形状路径可打关键帧 | 有损项 |
| `Stroke.width` | ✅ | 有损项 |
| `Stroke.color` | ✅ | 有损项 |
| `Stroke.dashOffset` | ✅ 虚线偏移可动 | 有损项 |
| `Stroke.dash` | ✅ | 有损项 |
| `Effect.color` / `color2` | ✅ | 有损项 |
| `Effect.start` / `end` | ✅ | 有损项 |
| `Shimmer.width` / `angle` / `color` / `opacity` | Shimmer 为 MotionForge 自有模型，AE 无直接对等物 | 自有扩展 |
| `TextFrom.*` | ✅ AE Text Animator 支持缩放、旋转、3D | 有损项 |
| `Transform.anchor` | ✅ 锚点可打关键帧 | 有损项 |
| `Layer.fontSize` / `letterSpacing` / `lineHeight` | ✅ | 有损项 |
| `Layer.blend` | ✅ 混合模式可打关键帧 | 有损项 |

来源：
- [keyframes-animation.md](https://raw.githubusercontent.com/aedev-tools/adobe-agent-skills/main/skills/after-effects/rules/keyframes-animation.md)
- [effects.md](https://raw.githubusercontent.com/aedev-tools/adobe-agent-skills/main/skills/after-effects/rules/effects.md)
- [轨道遮罩](https://help.adobe.com/archive/cn/after-effects/cc/2014/after_effects_reference.pdf)

---

## 七、Skia 侧可用但未暴露的能力

`skia.ImageFilters` 共 25 个方法（skia-python 144.1）：

```
Arithmetic, Blur, ColorFilter, Compose, Dilate, DisplacementMap,
DistantLitDiffuse, DistantLitSpecular, DropShadow, DropShadowOnly,
Erode, Image, Magnifier, MatrixConvolution, MatrixTransform,
Merge, Offset, Picture, PointLitDiffuse, PointLitSpecular,
SpotLitDiffuse, SpotLitSpecular, Tile, Xfermode
```

`motionforge/renderer/fx.py` 当前使用其中 3 个：`Blur`、`DropShadow`、`ColorFilter`。

`skia.Shaders` 可用构造器：`Blend`、`Color`、`Empty`、`Lerp`。

`RuntimeEffect.MakeForShader` 在本机 skia-python 144.1 上可成功编译 SkSL（返回非 None）。

`skia.Path` 无布尔运算方法（`Path.op` 不存在，`skia.Op` 枚举不存在）。

---

## 八、相关源码位置

| 文件 | 内容 |
|---|---|
| `motionforge/schema/project.py` | 全部模型定义 |
| `motionforge/core/timeline.py` | 变换求值 |
| `motionforge/core/easing.py` | 缓动函数与 `value_at` |
| `motionforge/renderer/fx.py` | 效果求值与滤镜构建 |
| `motionforge/renderer/skia_engine.py` | 逐帧渲染主循环 |
| `motionforge/renderer/layer_drawers.py` | 图层内容绘制 |
