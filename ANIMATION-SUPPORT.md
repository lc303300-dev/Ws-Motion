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
- PNG 烘焙以整层为单位，包含世界坐标变换。依赖该层变换的子层也会烘焙，避免重复应用父变换。每个合成和导出批次使用独立素材目录。此路径增加磁盘占用，AE 内不能逐项修改已烘焙参数。保留原工程作为编辑源。
- 直写 AEP 对文字、矢量、遮罩、效果和复杂时间曲线可能使用静帧或序列。遇到不支持的父子组合会提示改用传统导出。

## 时间与缓存

- `timeRemap` 的值是绝对源时间，左裁剪仅修改入点。倒放的左裁剪量记在 `reverseTrim`，单位为合成秒。正数表示裁去开头，源时间为起始源秒数加上 `(t - in + reverseTrim) * playbackRate`。倒放且 mediaStart 为零时从末帧开始。切换到非负速率时移除 reverseTrim。
- `stillWindows` 仅用于验收。导出尾帧复用依据实际动画终点和图层出点。持续运动的素材和循环曲线保守处理。
- 新增字段时检查 `motionforge/core/animation.py` 的字段发现、子模型遍历、原生支持表及取值范围，同步检查时间轴、精校预览、AE 编译和缓存判定。

## 回归

```powershell
.venv/Scripts/python.exe -m unittest discover -s tests
.venv/Scripts/python.exe -m unittest scripts.test_ae_interop scripts.test_studio_animation
```

前端模块测试使用本机 Chrome 或 Edge 和临时配置目录。没有兼容浏览器时跳过。像素测试比较 Skia 与编译生成的 PNG，AE 应用内渲染仍需单独验帧。ImageMagick 可作为外部比对工具，运行工程无需安装它。
