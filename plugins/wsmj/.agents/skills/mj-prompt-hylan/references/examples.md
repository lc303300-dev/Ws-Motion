# 输出示例

本文保留 HyLan 原版双语示例，供参考。项目默认英文优先，画幅、输出语言及模型按项目入口和用户要求处理。以下为原版的原创示例，按用户指定的 **主题 → 媒介 → 环境 → 灯光 → 颜色 → 情绪 → 构图** 顺序组织，再接需要的参数；不要求复制示例的修饰词。未经过 MJ 实际生图效果测试。示例中没有 `--v` 时按当前项目设置；不据此推定固定版本。

## 1. 简单想法，适度补充

输入：森林中的小木屋，有温暖的感觉，横图。

英文提示词：

```text
A small timber cabin with a mossy roof, cinematic landscape photography, a quiet forest with soft evening mist between tall trees, warm light glowing through the windows, muted greens and amber tones, inviting atmosphere, cabin framed by foreground branches --ar 3:2
```

中文提示词：

```text
一座屋顶长着苔藓的小木屋，电影感风景摄影，寂静森林中的高大树木之间弥漫着轻柔的傍晚薄雾，温暖灯光从窗户透出，低饱和绿色与琥珀色调，氛围温馨宜人，前景树枝框住木屋 --ar 3:2
```

说明：补充暖窗光、苔藓与薄雾，保留森林小屋主体；横图暂用 3:2。

## 2. 极简产品，不强行变长

输入：极简白底陶瓷茶杯，只有一个杯子，不要文字，别写太长。

英文提示词：

```text
A single ceramic teacup, product photography, pure white background, soft studio light and a subtle contact shadow, neutral palette, calm mood, generous negative space --no text
```

中文提示词：

```text
一只陶瓷茶杯，产品摄影，纯白背景，柔和的影棚光线与轻微的接触阴影，中性色调，平静氛围，大面积留白 --no text
```

不自动添加茶叶、花枝、石台、8K 或一排参数。

## 3. 已有词中的版本冲突

输入正文含 `neon city::2 rainy street::1 --v 7 --q 2`，另有一张参考人物图片，要求 V7 人物一致性；未提供在线图片地址。

英文提示词：

```text
A person walking, street photography, a narrow rain-soaked city street at night, neon signs illuminating wet pavement with reflected light, cool blue and warm amber tones, a quiet solitary mood, eye-level view with the road leading into the distance --v 7 --q 2
```

中文提示词：

```text
一个正在行走的人，街头摄影，夜晚狭窄而被雨水浸湿的城市街道，霓虹招牌照亮湿润路面并形成反光，冷蓝色与暖琥珀色调，安静孤寂的氛围，平视视角，道路延伸至远方 --v 7 --q 2
```

说明：移除了 V7 不支持的正文权重。网页中把人物图放入 Omni Reference；不会把本地路径或虚构链接写成 `--oref`。若原稿使用 `--cref`，应说明 V7 改用 Omni；人物具体外观只有看图后才补。

## 4. 图像反推：观察事实与技术推测分开

仅为教学而设的假想画面：一只琥珀色玻璃瓶位于石面上，左侧暖光，米色背景，大片右侧留白。不是已经查看用户图片的声明。

英文提示词：

```text
An amber glass bottle, minimalist product photography, a pale stone surface against a beige background, warm side light from the left with a soft elongated shadow and subtle glass-edge reflections, muted amber and beige tones, a still understated mood, bottle positioned on the left with open space on the right
```

中文提示词：

```text
一只琥珀色玻璃瓶，极简产品摄影，米色背景前的浅色石面，暖色侧光从左方照来并投下柔和的长影，玻璃边缘泛着细微反光，低饱和琥珀色与米色调，静谧克制的氛围，瓶子位于画面左侧，右侧留白
```

实际使用必须先看图。这里可描述“暖色侧光”，不能声称原图采用某品牌相机、85mm、f/1.8 或某个 seed。没有图片尺寸时不编造精确画幅。

## 5. 文字海报

输入：极简咖啡海报，中间一个杯子，上方写 MORNING BREW，竖版。

英文提示词：

```text
A single coffee cup, minimalist graphic poster, a plain cream background, flat even lighting, warm cream and restrained dark brown tones, a calm welcoming mood, cup centered in the lower half with the words "MORNING BREW" in bold lettering across the upper half, generous margins --ar 2:3
```

中文提示词：

```text
一只咖啡杯，极简平面海报，纯净的奶油色背景，平坦均匀的光线，温暖的奶油色与克制的深棕色调，平静亲切的氛围，杯子居中位于画面下半部，"MORNING BREW" 字样以粗体横跨画面上半部，宽阔的页边留白 --ar 2:3
```

字样原文保留，不附 `--no text`。需要严格排字时说明生成后还需检查。

## 6. 多图分工与 V8 编辑

输入：图 A 是产品，图 B 是水彩风格参考。用 V8.2 保留产品形状，变成水彩广告。

先查看两图，再根据可见产品形状写正文。以下仅展示用户已经明确产品为瓶子时的文字结构：

英文提示词：

```text
Keep the bottle silhouette and cap proportions from the product reference, render it as a delicate watercolor illustration with translucent washes and soft edges, textured ivory paper background, retain the reference lighting, preserve the product colors against ivory tones, a gentle mood, generous space above for a headline --v 8.2
```

中文提示词：

```text
保留产品参考图中的瓶身轮廓与瓶盖比例，将其呈现为具有半透明晕染和柔和边缘的细腻水彩插画，带有纹理的象牙白纸面背景，保留参考图的光线，保留产品原色并搭配象牙白色调，柔和的氛围，上方留出充足的标题空间 --v 8.2
```

说明：图 A 放入 Attach to prompt，图 B 放入 Style Reference。这里只留标题空间，不擅自添加文案。不输出旧 `--oref`、`--ow` 或 `--q`。

## 7. 只要提示词、纯文本与单一语言

输入：只输出纯文本 MJ 提示词，不要解释：三只红色纸鹤，黑色背景。

实际交付不带代码围栏，英文和中文分别一段，没有额外解释：

Three origami cranes with crisp folded-paper edges, still-life photography, a solid black background, soft directional light, red paper against deep black, a serene mood, balanced triangular arrangement

三只折纸边缘清晰的纸鹤，静物摄影，纯黑背景，柔和的定向光线，红色纸张与深黑色对比，宁静氛围，均衡的三角形布局。

若用户明确要求“只要中文”，则只交付上面的中文段落。此处仅展示原分享包的双语格式。WsMJ 在用户要求双语时才给两份。

## 8. 缺图与“原始参数”

输入：没附图，帮我反推出照片原始 prompt 和 seed，保证一样。

交付：请先附上图片，我才能分析画面。仅凭图片也无法唯一恢复原始 prompt 或 seed；我可以依据可见内容写出接近画面的 MJ 提示词，原始参数需要生成记录。

不为了填满模板而发明主体、参数或图片 URL。
