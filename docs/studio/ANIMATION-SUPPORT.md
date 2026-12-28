# 动画字段与渲染一致性

版本 1.0 的工程继续使用原有静态值。要添加动画，将表中的字段替换为关键帧对象。时间以所在合成的秒数计，缓动属于当前键到下一键的区间。可用 `loop: "repeat"` 或 `loop: "pingpong"`。

```json
{
  "id": "route",
  "type": "shape",
  "path": {"k": [{"t": 0, "v": "M10 20L200 20"}, {"t": 1, "v": "M10 20L200 80"}]},
  "stroke": {
    "color": {"k": [{"t": 0, "v": "#00BBAA"}, {"t": 1, "v": "#FF9944"}]},
    "width": {"k": [{"t": 0, "v": 2}, {"t": 1, "v": 8}]},
    "dash": [10, 6],
    "dashOffset": {"k": [{"t": 0, "v": 0}, {"t": 1, "v": 16}], "loop": "repeat"}
  }
}
```

## 支持范围

表中字段均支持 Skia 逐帧求值。Studio 按整个工程选择可用的预览模式。传统 AE 列指 ExtendScript 编译路径，直写 AEP 另有降级策略。

| 关键帧字段 | Studio 预览 | 传统 AE |
| --- | --- | --- |
| transform.x、y、scale、rotation、skew、opacity | 可实时 | 原生变换，倾斜使用辅助对象 |
| trim.start、end、offset | 可实时 | 原生 Trim Paths |
| 视频与预合成的 timeRemap | 可实时 | 时间重映射 |
| effects 的 opacity、angle、distance、blur、radius、hue、saturation | Skia 精校 | 依效果类型映射适用参数 |
| shimmer.progress | 可实时 | 扫光组件 |
| transform.anchor、图层 fill、形状 path、masks 的 path | Skia 精校 | PNG 序列 |
| stroke.color、width、dash、dashOffset | Skia 精校 | PNG 序列 |
| effects 的 color、color2、start、end | Skia 精校 | PNG 序列 |
| shimmer.angle、width、color、opacity | Skia 精校 | PNG 序列 |
| fontSize、letterSpacing、lineHeight | Skia 精校 | PNG 序列 |

- Studio 时间轴可移动已有关键帧。属性面板可调锚点、自由排版字号、字距、行高、描边宽度和虚线偏移。有轨道时修改当前帧，没有轨道时修改静态值。首次创建这些轨道以及调整路径、颜色和数组可编辑 `spec.json`。
- 颜色按 RGB 或 RGBA 的 8 位通道插值，省略透明度时按 255 处理。路径转换为三次曲线后，轮廓数、每段轮廓的曲线数和闭合状态必须匹配。不同拓扑之间用 `hold` 切换。虚线数组需要等长且各项为正。
- 原稿逐字坐标与自由排版互斥。保留原坐标时不要写动态字号、字距或行高。确需重新排版时显式设置 `preferFullFont: true` 并验证字体和构图。
- 纯色层、预合成、视频、带 Trim 的形状和带文字动画或扫光的文字叠加效果时，Studio 切换到 Skia。特殊混合模式也会触发精校。

## 默认的可编辑 AEP

导出保留原始合成层级。文字可编辑，带像素效果的文字可能在独立子合成内。形状、遮罩、描边、变换和时间重映射写为 AE 对象或关键帧。变更输出尺寸会增加控制缩放的辅助对象。零速、倒放和重映射继续引用源视频。原件、字体与特效引擎差异可能影响字距、颜色和扫光等细节，见工程旁的 `export-report.json`。调色处理见下文。

仅对明确指定 `aeFallback: "bake_png"` 的单层使用 PNG。兼容模式和传统引擎保留旧的转换策略，可能将复杂图层及依赖其变换的子层转为序列。序列内的参数无法在 AE 中逐项修改。

主合成里可用静态 RGB 曲线表示的调色写为图层上的「MotionForge · 调色曲线」效果。可以在 AE 里直接拖动控制点。系统用原始 3D LUT 逐通道检查 256 个输入级别，并限制其他通道引入的误差。每条曲线最多 16 个点。只接受估算最大误差不超过 1.5 个 8 位色阶的结果。该值衡量曲线拟合，不包括媒体解码、字体、渲染器或显示器产生的色差。

需要混合不同颜色通道，或同一图层中途切换 LUT 时，系统会尝试用原生「通道混合器」表示。每段都检查 33³ 个颜色采样点及采样点间的插值误差。仅接受输出舍入前误差上限为 3.5 个 8 位色阶的结果。变更在对应合成帧写入保持关键帧，无调色区间恢复原色。任一可见区间无法通过时，整个图层保持原片，所有区间的调色随包交接。

`export-report.json` 的 `nativeCurves` 和 `nativeMixers` 列出已写入效果的图层 ID。`assets/color/handoff.json` 记录源调色参数、使用区间和 Studio 使用的 3D LUT。标有 `nativeCurves: true` 或 `nativeMixer: true` 的镜头已应用调色，改用随附 LUT 前先关闭对应原生效果，避免重复调色。其他调色与 AI 增强仅随包交接。

## 时间与缓存

- `timeRemap` 的值是绝对源时间，左裁剪仅修改入点。倒放的左裁剪量记在 `reverseTrim`，单位为合成秒。正数表示裁去开头，源时间为起始源秒数加上 `(t - in + reverseTrim) * playbackRate`。倒放且 mediaStart 为零时从末帧开始。切换到非负速率时移除 reverseTrim。
- `stillWindows` 仅用于验收。导出尾帧复用依据实际动画终点和图层出点。持续运动的素材和循环曲线保守处理。
- 对能逐帧确认 3:2 或 2:3 显示间隔的 24 fps 原片，AE 工程引用重新定时的素材副本。原片与副本都保存在 `assets` 内，`alignedSources` 记录对应关系。仅校正视频时间戳，逐包核对压缩数据与音频采样时钟。
- 新增字段时检查 `motionforge/core/animation.py` 的字段发现、子模型遍历、原生支持表及取值范围，同步检查时间轴、精校预览、AE 编译和缓存判定。

## 回归

```powershell
.venv/Scripts/python.exe -m unittest discover -s tests
.venv/Scripts/python.exe -m unittest scripts.test_ae_interop scripts.test_studio_animation
```

前端模块测试使用本机 Chrome 或 Edge 和临时配置目录。没有兼容浏览器时跳过。像素测试比较 Skia 与编译生成的 PNG，AE 应用内渲染仍需单独验帧。ImageMagick 可作为外部比对工具，运行工程无需安装它。
