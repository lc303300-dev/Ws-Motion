# Motion 动效设计与验收

在主合成按稳定图层 ID 操作。遵循[逐镜制作决策](shot-plan.md)。用 `wsmotion_cut` 或 `python -m motionforge cut <工程> --file request.json`，先 `inspect summary:true`，定向读属性，带最新 revision 和 fingerprint 试算，再提交同批 edits。可用 `describe` 的 topic 查询单项操作。离线 `edit` 也可编译这些操作。

## 让两行文字先后落位

下面示例假定两个图层覆盖 0–2 秒，且 y 是排版终点。试算前替换工程版本信息。

```json
{
  "action": "edit", "revision": 0, "fingerprint": "替换为实际指纹", "dryRun": true,
  "edits": [
    {"op":"animate", "target":["layer:title","layer:sub"], "path":"transform.y",
     "start":0, "end":0.8, "stagger":0.12,
     "expression":"base + height*(1-smooth(u)) + wobble*sin(tau*u)*u*(1-u)",
     "params":{"height":56,"wobble":12}}
  ]
}
```

改成轻一点的起落时，只提交 `{"op":"animate","target":"layer:title","path":"transform.y","params":{"height":32}}`。保留原始参考值、其他参数和组内序号。更新 expression 时重新给出所有参数。按需调 start/end 延长或缩短动作。

- 标量公式按合成帧采样，包含精确起止点，存为普通线性关键帧，帧间线性插值。整条属性由生成结果控制，区间外保持端点。已有手工曲线需 `replace:true`，此时 base 取替换前的曲线。若要保留全程运动，覆盖完整图层并用公式控制叠加强度。对已有公式传 replace 会重新捕获当前结果，日常调参省略它。
- 时间为合成秒。time 为绝对时刻，t 为起点以来的秒数，u 为 0 到 1 的进度。i 从 0 开始，n 是图层数，显式数组按给定顺序，选择器按图层顺序。stagger 是每层延迟秒数，首尾均平移，须为最后一层预留时长。
- 支持 pi、tau、加减乘除和取余，sin、cos、exp、sqrt、abs、min、max、mix(a,b,u)、clamp(x,lo,hi)、smooth(u)、noise(x) 和 spring(u,衰减,周期数)。noise 为连续确定性噪声。spring 在终点可能仍有余振，精确落位可用 mix 将最终段收束。禁止执行任意代码。单轨最多 20000 个内部采样帧，每批采样预算 100000 点，含参考快照。
- 跟随可写 `{"op":"animate","target":"layer:sub","path":"transform.x","reference":{"target":"layer:title","path":"transform.x"},"expression":"ref(time-lag)+offset","params":{"lag":0.12,"offset":20}}`。ref 读取该操作开始时的标量曲线快照，支持循环和缓动。源层后续变化不会自动传播。重新传 reference 可刷新，切换无引用公式时传 reference 为 null。
- 若回读 modified 为 true，生成后的曲线已被编辑，调参会拒绝覆盖。先对照关键帧，再决定保留手调、显式重建或脱离公式。整层 shift 和 clone 会平移完好的公式及其原始基线。

## 跟随与物理响应

给 animate 增加 `"dynamics":{"frequency":3,"damping":0.8,"initial":0,"velocity":0}`，公式给出目标值，引擎逐段计算阻尼弹簧的实际位置和速度。频率单位 Hz，范围 0.01–120。阻尼比 0–10，低于 1 有余振，等于 1 临界阻尼，高于 1 回稳较慢。初始位置默认取第一个目标值，速度默认 0，单位为属性值每秒。只传要调整的参数，`dynamics:null` 清除物理响应。

例如给副标题加惯性跟随，同时保留原版式间距。

```json
{"op":"animate","target":"layer:sub","path":"transform.x","start":0,"end":2,
 "reference":{"target":"layer:title","path":"transform.x"},
 "expression":"base+ref(time)-ref(0)","dynamics":{"frequency":3.5,"damping":0.85}}
```

物理计算以逐帧目标之间的线性运动为输入。留出稳定时间，检查结束前的残余位移和速度。采样结束后保持实际末值。高频响应可能在低帧率画面中混叠，不能靠任意增大频率实现精准落点。

## 音频驱动

先用 `{"action":"rhythm","target":"audio:beat","start":0,"end":4}` 读取已启用的工程音轨。按时间轴裁剪、延迟、淡入淡出和增益解码，分析左右声道能量与频谱变化。返回瞬态秒数、就近帧和归一化强度，默认前 48 个，details 取完整列表。至少 4 个瞬态且间隔较稳定时给出 regularPulseBpm。它是脉冲速率估计，可能对应半拍或细分拍，不能据此断定乐曲节拍。单次最多 180 秒，长音轨用 start、end 限定区间。

```json
{"op":"animate","target":"layer:halo","path":"transform.opacity",
 "reference":{"target":"audio:beat","path":"pulse","start":0,"end":4},
 "expression":"clamp(base+gain*ref(time),0,100)","params":{"gain":35}}
```

示例假定 halo 初始不透明度低于 100。pulse 在瞬态处快速抬升并按 90 毫秒时间常数衰减，level 跟随区间内归一化的短时音量。引用的是处理时的采样快照。剪辑音轨后再传 reference 刷新，单独调参不会重读音频。检查静音轨时不要凭空补拍点。由本地解码完成，不调用音频生成服务。

## 局部修改

- `{"op":"keyframe","target":"layer:title","path":"transform.scale","keys":[{"t":0,"v":[90,90],"ease":"ease-out"},{"t":0.6,"v":[100,100]}]}`。同一时刻合并，省略 v 或 ease 时保留旧值。可同时传 remove 秒数数组。不能清空整条轨道，转静态值用 set。静态转动画时记得写起点。
- `{"op":"retimeKeys","target":["layer:title","layer:sub"],"path":"transform.scale","start":0,"end":0.6,"factor":0.8,"delta":0.1,"stagger":0.08}`。只改闭区间内的键。时间以 origin 为中心乘 factor，再加 delta 和 i 倍 stagger。origin 默认 start。拒绝交叉、重叠和负时间。两种手工操作遇到公式时仅在明确传 detach 为 true 后移除公式。
- path 用工程字段，如 fill、transform.opacity、stroke.width、effects.0.blur、masks.0.path。组件需已存在，受[字段类型和拓扑规则](../../docs/studio/ANIMATION-SUPPORT.md)约束。调整运动轨迹用 retimeKeys，改变视频源播放速度用 speed。

## 回读与验收

```json
{"action":"motion","target":"layer:title","paths":["transform.position","transform.y"],"start":0,"end":1,"times":[0,0.4,0.8,1]}
```

按 paths 顺序查看 values。transform.position 合并本地 x/y。速度按相邻采样点差分，加速度用相邻速度向量差分，单位为属性单位每秒、每秒平方。speedAt 标记峰值区间末端，accelerationAt 标记相邻区间交界。reversalTimes 列出前 8 个相邻运动向量夹角超过 90° 的时刻，holdAt 和 longestHold 标记最长静止段。默认统计整层含出点的曲线，出点可能已不在画面内。长片显式缩短时间窗。每次最多 8 个属性和 64 个查询时刻，图层用 offset、limit 分页。

这些数据用来定位检查窗口。父级变换、遮挡、屏幕构图、声音同步和主观节奏仍需回看局部连续帧并试听。

## 提交前检查实际画面

```json
{"action":"motionCheck","target":"layer:sub","start":0,"end":2,
 "audio":"audio:beat","details":true,
 "edits":[{"op":"animate","target":"layer:sub","path":"transform.y",
           "expression":"base+40*(1-smooth(u))","start":0,"end":0.8}]}
```

可省略 edits 检查当前工程。传 edits 时只在内存试算，不写工程、不产生撤销记录。一次检查单个主合成图层，连续 1–120 帧，区间含起点不含终点，默认从图层入点开始。长边最多 640 像素。用返回的 revision、fingerprint 和同批 edits 继续标准 edit 试算与提交，再回读核验。

- spans 用 [起帧, 结束帧) 标出 outside（变换后边界在画布外）、clippedBounds（边界部分越界）、noPixels（画布内无可见像素）、hidden（剩余透明度加权面积不超过 1%）、occluded（剩余超过 1% 且低于 95%）、unchanged（与上一帧贡献相同）。边界是设计坐标下的包围框，可能含透明留白。主动淡入、停留和出画也会被标记。
- 遮挡以单独渲染目标层及上方普通混合层的透明度推算。特殊混合模式会明确跳过遮挡测量。无法判断同色背景上的可读性。details 显示每帧边界、采样面积、剩余比例及像素变化量。
- audio 可省略。指定后，sync 对每个音频瞬态给出前后 120 毫秒内最近的目标层画面变化峰值。offsetMs 为正表示画面变化较晚，找不到峰值时为 null。峰值可能来自遮挡或淡出，仍需结合动作意图核对，不能机械地全片平移。
