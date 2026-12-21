# Blender 原生制作

Blender 独立负责场景、动画、模拟、渲染与合成。WsMotion 按原顺序转发命令行参数，记录进程结果，按需验收视频和入轨。制作阶段无需 Studio、浏览器、MCP、Three.js 场景或 `spec.json`。同一台机器可继续使用已配置的 Blender 扩展、外部渲染器和自定义脚本。实际可用能力由该版本、设备、扩展及它们对后台运行的支持决定。

## 镜头做到什么程度

按用户指定的用途看原片。成片级参考用于判断交付品质，节奏或局部参考只约束相应部分。复原镜头同时用照片、图纸与文字考证内容。具体见[制作决策、试验与验收](knowledge/guides/blender/reconstruction.md)。同类镜头并排看画面，再用连续片段判断运动。把新镜头接在参考片的同类镜头旁，最明显的品质落差在哪里？由这个答案决定下一次试验。下方命令提供工具，执行成功只说明对应技术检查通过。

**所有场景先保留材质本身的属性。** 导入、简化和换灯时优先保留原有反射、粗糙度、法线、凹凸和透光等信息。按材质和实际干湿、磨损情况补缺项，避免整场呈现相同的纯漫射质感。定图时从主机位和侧面核对高光、倒影、表面起伏与暗部层次。见[场景材质的保留与核验](knowledge/guides/blender/lookdev.md#场景材质的保留与核验)。

## 如何选用当前能力

写实环境先查[场景方法与古代渔村取件](knowledge/guides/blender/realistic-scenes.md)、[本机素材索引](knowledge/guides/blender/local-assets.md)和[十项插件实操](knowledge/guides/blender/plugin-cookbook.md)。其中记录了门窗避让、散布、叶色与白斑排查，另有旧建筑做旧、体积光及水面驱动的实测脚本。

从镜头中最影响成败的问题查起。下面列的是本版工具实例，新工具和项目已有方法同样可以采用。在仓库根目录用 `python -m motionforge blender --help` 了解当前封装，结合本机 Blender 的实际功能、扩展和任务资产判断可行性。命令列表只覆盖封装过的能力。旧任务里某项工具不可用的记录可能已经过时。

| 当前疑问 | 可从哪里开始 |
| --- | --- |
| 近景为什么像临时模型？ | 结合[造型](knowledge/guides/blender/modeling.md)和[材质灯光](knowledge/guides/blender/lookdev.md)找出轮廓、表面或光照的主要差距。需要现成资产时核对项目与本机素材，见下文 Fab 示例 |
| 空间与动作是否可信？ | [摄影与动作](knowledge/guides/blender/camera.md)、[程序化与模拟](knowledge/guides/blender/procedural.md)、[参考测量与长任务](knowledge/guides/blender/workflow.md)。有可靠空间数据时再考虑地理工具 |
| 试做是否值得扩展到全片？ | 直接对照参考与实际输出，结合下文的检查与复验定位原因。[经验记录](knowledge/guides/blender/lessons.md)说明哪些判断可以迁移、哪些只适用于当时的镜头 |

更新工具时把用法、版本差异和适用条件留在对应章节。维护技能时优先保留可跨项目复用的判断方法。接手者应能从项目记录中分清曾经试过的、实际采用的和仍待验证的做法。

## 可选依赖

[长任务与参考测量指南](knowledge/guides/blender/workflow.md) 提供 `workflow` 中断接续、质量检查、`match` 摄影机反推与多视角测量示例，以及摄影灯光、人物标点跟踪、骨骼关键帧和人群工具用法。测量、读取任务状态与视频标点跟踪均可在未安装 Blender 的机器上执行。

普通 CLI、Studio、Skia、Three.js 和 AE 无需安装 Blender。`doctor`、`run`、`api`、`inspect`、`review` 按需查找可执行文件。`motion` 和 `receive` 只需本地媒体工具。先看环境变量 `MOTIONFORGE_BLENDER`，再查 PATH、macOS 默认安装位置以及 Windows 的 Blender Foundation 和 Steam 常见目录。自定义安装目录可将该变量设为可执行文件的绝对路径。显式路径无效时只会中止这次 Blender 调用。

```powershell
$py = ".venv/Scripts/python.exe"
& $py -m motionforge blender doctor
```

自检在 Blender 自带的 Python 中查询版本、Cycles 设备及内置编码能力，同时报告宿主机的 FFmpeg 和 ffprobe。无需在 MotionForge 的 Python 环境安装 bpy，也无需启用常驻服务。

## 本机 Blender 资产的按需导入

对 `D:\C4D_Ku\Blender` 中的 Tiny Texture 和 Classic Mountain，见[原生导入、修复和实渲核对](knowledge/guides/blender/native-packs.md)。优先从工作区的打包副本追加指定材质或山体。三维场景选光参阅[写实场景的选光与复现](knowledge/guides/blender/lookdev.md)。这些素材与工具均为可选项。

## Fab 与 Quixel Megascans

云端按需获取，磁盘端只读检索。参考 [Epic Launcher 官方下载说明](https://dev.epicgames.com/documentation/fab/exporting-assets-from-fab-in-launcher)、[Fab Bridge 的本地检索与变体管理](https://b3dhub.github.io/addons/fab-bridge/docs) 和 [ScatterFlow 的 LOD 选择](https://apexassets.github.io/ScatterFlow-Pro--Documentation/megascans.html)。本项目无需安装这些插件。普通安装不依赖 Fab、Epic 登录或 Blender。

```powershell
$py = ".venv/Scripts/python.exe"
& $py -m motionforge blender fab index
& $py -m motionforge blender fab search "白色大理石"
& $py -m motionforge blender fab search "sunflower" --limit 5
```

默认合并工作区 tasks/_cache/fab/downloads、.motionforge/fab-libraries.json 中的绝对目录数组和 Windows 默认库，按商品编号、格式与质量去重。显式 --library 或环境变量 MOTIONFORGE_FAB 会限定本地检索目录。索引 tasks/_cache/fab/index.json 只统计已下载的 Quixel 文件。外部库发生变化后重新执行 index。search 支持英文名称、标签、ID、格式、质量档和少量中英关键词。

### 云端检索和单项下载

Windows x64 需要 Edge WebView2 Runtime 和宿主 Python 可选依赖 `.[fab]`。首次在 `blender fab login` 打开的专用窗口登录 Epic，确认 Fab 我的库可以访问后关闭。会话由 WebView2 管理，存储在 Git 忽略的 .motionforge/fab-webview 中，不能随任务分享。需要退出时再次打开 login，在 Fab 页面退出账户。常规命令通过独立 WebView2 后台发起同源 GET，不操作桌面或启动器，不读取已有浏览器的 Cookie。无需开着登录窗口。

```powershell
& $py -m motionforge blender fab cloud "砂岩" --limit 10
$uid = "bbd30b1d-cf64-4712-8647-0bbb369a6db6"
& $py -m motionforge blender fab files $uid
& $py -m motionforge blender fab fetch $uid --format fbx --quality low --max-mib 4
```

1. cloud 搜索 Quixel Megascans 发布者的商品并批量核对账户持有状态。每页最多 50 条，可传 --cursor 接续 nextCursor。结果包含商品 UID、标题、公开缩略图和 owned。未确认持有时不要推断为可下载。只在需要时查看候选缩略图。无需全库同步。
2. files 查询单个商品当前可用的 FBX、glTF、texture-set ZIP、字节数和文件 ID。质量档由文件名归类。优先核对文件名，存在歧义时明确传 `fetch <uid> --file-id <文件UUID>`。不会自动切换质量或购买、领取资产。
3. fetch 重新验证发布者、持有状态和文件身份。单包默认限额 512 MiB，使用 --max-mib 设置 1–4096 MiB。传输只走 Epic 或 Fab 的 HTTPS 下载域名，临时链接不写入索引和任务报告。核对声明体积、ZIP、解压路径和关键通道后发布到工作区。相同文件 ID 命中本地包时省去文件传输，仍需联网检查持有状态。离线时直接 search、stage。中断后重跑，未完成的下载整包重取。
4. 当前使用 Fab 网站接口，参考 [Epic Asset Manager 社区接口说明](https://github.com/AchetaGames/Epic-Asset-Manager/blob/main/docs/api-map.md) 和 [Fab to Blender](https://github.com/cgmaterial/fab-to-blender)。接口可能变化。授权失效或服务要求验证时用 login 重新确认，由用户在官方页面完成验证。云端不可用时，本地素材库可继续使用。

### 任务内使用
- 将选中的完整 key 用于 stage。先确定任务目录，按需复制一个变体和 LOD，保留来源与逐文件 SHA-256。原库和已有目标不改写。示例用本机已有下载，其他机器以 search 结果为准。

```powershell
$work = "tasks/<任务名>/02-work/blender/fab"
& $py -m motionforge blender fab stage 3a50ef74-5bf8-442a-ad74-37e31c53683c/texture-set/mid -o "$work/marble"
& $py -m motionforge blender fab stage c6ba9469-a345-4965-82b5-a2d780448bfd/fbx/mid --variant A --lod 2 -o "$work/plant"
```

Blender 原生脚本将仓库根目录加入 sys.path 后，按需使用以下接口。

```python
from motionforge.blender import fab_native
stone = fab_native.material(work / "marble/asset.json")
objects = fab_native.import_model(work / "plant/asset.json", replace_material=True)
```

material 返回未分配材质。底色为 sRGB，粗糙度、金属度、透明蒙版和法线按 Non-Color 处理。默认保留法线方向，按源文件约定与斜光检查结果决定是否传 flip_y=True。height_scale 为可选的凹凸距离，默认关闭。独立 AO、透光、光泽和镜面贴图随包保留供定制。按 scanArea 校准平铺尺寸，贴图解析不自动改变 UV。Billboard 和实体贴图分开，遇到多套同名通道时拒绝猜测。

import_model 在 Blender 5.3 使用原生 FBX 或 glTF 导入，默认保留材质。需要接入独立贴图时可为单材质 FBX 指定 replace_material=True。若出现多个材质槽，已导入的模型会保留原材质并报错，逐槽检查后处理。glTF 优先使用 nonUE 版本，保留原目录内的相对依赖和通道打包。只在可信本地资产副本上操作。检查脚本 [blender_fab_check.py](scripts/blender_fab_check.py) 可在后台核对材质和依赖，不放置模型。

## 离线数据工具

两个命令只读本地输入，在宿主 Python 中运行。普通安装不依赖这些扩展包。按需安装 `.[passes]`、`.[geo]` 或两者。

```powershell
$env:TEMP = $env:TMP = (New-Item -Force -ItemType Directory tasks/_cache/setup).FullName
& $py -m pip install --cache-dir tasks/_cache/pip -e '.[passes,geo]'
$work = "tasks/<任务目录>/02-work/blender"
```

### Cycles 通道与 DLSS 5

```powershell
$inputs = @("--color", "$work/color", "--exr", "$work/exr", "--layer", "ViewLayer",
            "--near", "0.1", "--far", "1000", "--projection", "PERSP", "--cuts", "25", "51")
& $py -m motionforge blender passes @inputs
& $py -m motionforge blender passes @inputs -o "$work/enhanced-v1"
```

第一条只做 CPU 检查。第二条调用工作区现有的社区版 Style 0，逐帧输出等尺寸 PNG 并记录 `passes.json`。每个切点新建独立 GPU 进程，首帧向量清零。保留 Alpha 和全透明像素，不补帧。输出目录必须是新路径，完整成功后才发布。缺少通道或组件会报错，不会自动估算光流。普通 Three.js 与 Cinema 保留原有处理方式。

- 两个目录中的 PNG 和 EXR 按文件名末尾整数配对。帧号连续且唯一，`--cuts` 写新镜头首帧的实际文件编号，无切点时省略。每批使用同一投影和近远裁剪距离，请按相机实际值替换示例参数。支持透视 PERSP 和正交 ORTHO。
- PNG 为显示变换后的 8 位 RGB/RGBA，单边 64–4096 像素。单部件多层 EXR 提供同一视图层的 `Depth.Z` 和 `Vector.X/Y`。请保持相同帧、分辨率和像素位置，避免只对颜色图做畸变或裁切。建议以全浮点保存数据通道。文件检查无法鉴别同尺寸的错误机位。
- 依据 [Cycles 的相机实现](https://github.com/blender/blender/blob/main/intern/cycles/kernel/camera/camera.h) 和 [通道定义](https://github.com/blender/blender/blob/main/intern/cycles/blender/addon/engine.py)，将相机 Z 转为反向设备深度，取前两分量作当前到上一帧的像素位移，并翻转 Y。整段深度无效会报错，连续帧全零运动会提示检查运动模糊及向量输出。用已知运动确认方向和遮挡边缘后再批量处理。

GPU 环境和第三方来源见 [Windows 部署](WINDOWS-DEPLOYMENT.md)。已有兼容 DLL 和头文件时，可在 x64 VS 开发者 PowerShell 单独编译新组件，保留原 `style0.exe` 和 DLL。以下测试使用临时数值数组，实际验证多通道和旧版 RGB 两种 GPU 输入，无需启动 Blender。

```powershell
& $py scripts/dlss5/build.py --passes-only --dll .motionforge/dlss5/nvngx_dlssnr.dll
$env:WSMOTION_TEST_PASSES = "1"
& $py -m unittest tests.test_blender_inputs tests.test_dlss5
Remove-Item Env:WSMOTION_TEST_PASSES
```

### 轮廓与高程质检

```powershell
& $py -m motionforge blender geo "$work/footprints.geojson" --dtm "$work/terrain.tif" --dsm "$work/surface.tif" -o "$work/elevation-v1.json"
```

提供 WGS84 经纬度顺序的 RFC 7946 FeatureCollection，支持 Polygon 和 MultiPolygon。OSM 原始文件需先整理为 GeoJSON。DTM 地形和 DSM 表面须为同一米制投影、同一像素网格和范围的单波段 GeoTIFF。缺失高程单位标签时按米解读。请另行确认垂直基准、采集时间和授权，报告将 `verticalDatumVerified` 标为 false。

按轮廓内的像素中心采样。报告列出区域覆盖率、地形中位数、拟合坡度、表面高程 P95、逐像素 DSM 减 DTM 的中位数和 P95、负差数量。坡度样本不够时返回 null。遮挡、树木、数据空洞和错配会影响结果，P95 不能直接当成屋脊高度。单个轮廓的外接窗口最多 400 万像素。命令只写新 JSON 报告，不下载地图或创建几何体。

### 从本地 OSM 与点云开始

```powershell
& $py -m pip install --cache-dir tasks/_cache/pip -e '.[geo,lidar]'
& $py -m motionforge blender geo-raw "$work/map.osm" --points "$work/cloud.laz" --cell 1 -o "$work/data-v1"
```

使用小区域 OSM XML 和一个有米制投影的分类 LAS 或 LAZ，Z 值须以米表示。只提取有 building 标签的闭合 way，保留编号和标签。缺节点、未闭合、建筑 relation 记录在 import.json 的 skipped 中。暂不读取 PBF 或拼接复杂关系。地图节点保存在内存，先在本地分区。按点云坐标系重投影轮廓，无法消除原始数据之间的实测偏移。

每批读取 50 万点，排除 withheld 及分类 7、18。每个格子取分类 2 最低点作为地面、有效点最高值作为表面。网格上限 1600 万格。默认保留空洞，明确传入 `--fill 5` 才在 5 像素半径内插值地形。输出的 interpolated.tif 用 1 标出插值区域，需在解释覆盖率和高度时核对。report.json 沿用 geo 的统计。缺地面点时优先使用可核验的 DTM。保留 OSM 及点云来源、许可与署名。

## Agent 复验

`review --subject 对象名 --ground-z 0 --tolerance 0.001` 按世界空间包围盒最低点检查水平支撑面，单位为场景单位。仅适用于明确应接触水平面的对象。斜坡、遮挡和任意网格间相交需要另外核实。省略地面参数即可关闭接地检查。

检查 checks 列出的帧和原图。以 Alpha ≥ 16 的像素计算显示亮度的第 5、95 百分位。高分位 ≤ 10 提示过暗，低分位 ≥ 245 提示过亮，两者相差小于 5 提示低反差。设计性的暗调、剪影或纯色可能触发提示。确认问题后由 Agent 修改原生脚本或另存工程，保持取样条件，用 `--previous` 指向上一份 review.json。issueChanges 列出共同相机帧里新增、消失和持续的提示。检查参数不一致或旧报告缺数据时只对照拼图。空列表不代表画质达标。

## 原生脚本工具

在 Blender 自带 Python 的脚本中将仓库根目录加入 sys.path 后使用 `from motionforge.blender import native`。工具不注册插件，也不限制其他 bpy 代码。接口见 [native.py](motionforge/blender/native.py)。

- `masonry(width, height, (w, d, h), joint, seed=0, stagger=.5)` 在局部 XZ 平面按行生成中心、尺寸和色差系数，块尺寸包括缝宽。按需迭代 `linked_blocks(collection, prototype, layout, color=(.5,.45,.4))` 才会创建对象。原型需为居中的单位网格。共享网格数据，各对象仍占内存。给原型网格指定 `weathered_material(name, scale=4, bump=.003, wetness=.25)` 返回的可编辑材质，使用对象色与随机噪声控制表面。湿度调整粗糙度范围。仅检查材质插口可运行 `blender run` 配合 [材质检查脚本](scripts/blender_material_check.py)。
- `tile_levels(bounds, positions, thresholds)` 接受分块编号到世界包围盒 (minXYZ, maxXYZ) 的映射、一个镜头的相机位置列表和递增距离上限。以最近距离为整个镜头选择同一精度，0 最精细，超出最后阈值的分块省略。调用 `sync_tiles(active, desired, load, unload)`，首次传入空字典 active，以后复用。由项目提供 load(key, level) 返回句柄、unload(handle) 释放对应资源。务必保留影响反射、阴影的远处物体。工具不测量显存。
- `resume_frames(numbers, directory, revision, render, suffix=".png", validate=None)` 使用独占目录，回调 render(frame, path) 向给定临时路径写单帧，建议提供 validate(path) 解码检查并返回布尔值。每帧登记 SHA-256，重跑复用匹配文件，补齐缺失和损坏帧。仅适合独立帧或已烘焙模拟。revision 由调用方根据工程、素材、脚本、渲染设置和版本确定，输入变化时换版本和新目录。不要让多个进程同时写同一目录。

## 制作

下例从仓库根目录运行。将任务路径换成实际目录。保留原始素材在 `01-ref`，把制作副本、脚本和模拟缓存放进 `02-work/blender`。在 Blender 内将贴图、链接库和外部缓存打包或保存到任务中。确认合成器文件输出节点、渲染路径和脚本写入点均在任务内。最终交付放入 `04-deliver`。

```powershell
$work = "tasks/<任务目录>/02-work/blender"
& $py -m motionforge blender run --work $work --expect shot.blend -- -b -P build.py
& $py -m motionforge blender run --work $work --video shot.mov -- -b shot.blend -a
```

示例假定 `build.py` 创建并保存 `shot.blend`，场景已设置输出文件为 `shot.mov`。Blender 依文件格式和扩展名设置可能自动附加帧范围，请把实际文件名传给 `--video`。脚本也可以一次完成建场、烘焙和渲染。需要 Blender 窗口时省略 `-b`，命令等待进程退出。

- 第一个 `--` 后都是原生参数，包括传给脚本的第二个 `--`。启动器只在前面加 `--python-exit-code 1`，让命令行 Python 异常返回失败。保留用户偏好和 Blender 自身的自动运行策略。只执行可信脚本、工程和插件。
- `--work` 是 Blender 子进程的工作目录。`--expect` 可重复，检查指定文件存在、非空且由本次更新。多层 EXR、模拟缓存、任意渲染通道等可直接保留。无需视频时省略 `--video`。不指定这些参数时只检查进程退出码。
- `--video` 另做整片解码、时间戳、音轨和 MOV 透明通道检查，沿用 MotionForge 的恒定帧率验收规则。该检查不转码原片。原生输出本身没有画幅、帧率、摄影机类型或编码格式限制。特殊格式可只用 `--expect` 并自行安排对应验收。
- `--expect` 和 `run --video` 的相对路径以 `--work` 为准。传给脚本的 `MOTIONFORGE_WORK` 和 `MOTIONFORGE_RUN` 分别指向工作目录和本次日志目录。每次调用有独立的 `run-*/blender.log`、进程记录 `status.json`，视频检查成功返回时另存 `verification.json`。状态中的 finished 仅表示原生进程和产物存在性检查已通过，验收结果看 verification 和命令退出码。

## Agent 检查与复验

项目技能 [wsmotion-blender](.agents/skills/wsmotion-blender/SKILL.md) 按任务选择[制作经验](knowledge/guides/blender/)。这些检查都可独立使用。沿用前文的 `$py` 与 `$work`。检查命令的输入路径相对当前终端，`--work` 指定报告目录。

```powershell
& $py -m motionforge blender api --work $work Camera.lens Object.to_mesh bpy.ops.render.render ShaderNodeBsdfPrincipled
& $py -m motionforge blender inspect "$work/shot.blend" --work $work
$a = & $py -m motionforge blender review "$work/shot.blend" --work $work --frames 1 12 24 --views front side top iso --subject Product | ConvertFrom-Json
# 改动源场景后另存 shot-v2.blend，再对比同一视角和帧号
& $py -m motionforge blender review "$work/shot-v2.blend" --work $work --frames 1 12 24 --subject Product --previous $a.report
& $py -m motionforge blender motion "$work/shot.mov" --work $work
```

- `api` 查询已安装版本的 RNA 属性、方法、操作符、节点默认插口。动态枚举和按模式切换的插口应在实际对象上复核。单项失败在该项下返回 error。
- `inspect` 按活动场景列出对象、层级、基础网格、灯光、相机、动作及渲染设置，并列出文件中的节点组、材质和可能缺失的外链。可用 `--scene` 指定其他场景。instanceCount 与 instances 统计当前帧视口依赖图中的实例，渲染可见性或已实体化的网格需另查。UDIM、完整序列、模拟缓存和第三方插件资产需要按任务另查。
- `review` 默认均匀选最多 6 个 Blender 帧号。用 `--size` 指定预览长边，`--samples` 限制 Cycles 预览采样。预览关闭降噪、立体多视图和视频序列编辑器，保留主相机合成，禁用合成器文件输出。正交诊断视图取中间样本，绕主体或场景自动构图，关闭合成与边界裁切。主体用于定位和测量，不隐藏周围几何。已烘焙的模拟才适合跳帧预览。
- 打开返回的 sheet 与 comparison 路径直接看图，A 为前版，B 为本版。报告中的 center 为求值包围盒中心相对于画面左上角的归一化投影，仅计算透视和正交相机。它不能判断遮挡。marginsLTRB 是整张透明图按 Alpha ≥ 16/255 量出的左上右下边距比例。原始 PNG 和每帧 JSON 数据与拼图同目录。两次对照尽量保持镜头、时间基准、采样与尺寸一致。
- `inspect` 和 `review` 在独立进程中禁用脚本自动执行，不保存源文件。这会影响需要 Python 驱动的工程。对可信的定制工程可用 `run` 在原生环境检查。所有预览仅作诊断，正式交付仍看实际渲染。
- `motion` 解码全片，用长边最多 384 像素的代理测量相邻帧 RGB 平均变化、亮度差、明显变化的像素比例和可跟踪特征的稀疏光流。drift 与 speed 以代理长边的百分比每帧计量。用 `--cuts 24 48` 跳过已知切点，帧号从 0 起算，`--loop` 额外比较末帧与首帧。motion.json 和 motion.png 标记可能的停帧、跳变、闪帧或方向反转。阈值只用于定位，低纹理镜头可能缺少光流结果，不能据此推断真实物理或宣布画质达标。
- 不超过 12 帧的成片逐帧拼图。长片展示代表帧和前几个疑点附近的帧，完整数据见报告。透明视频可加 `motion --alpha` 逐帧测量原始分辨率的轮廓边距，报告 minPixelsLTRB 与 closestFramesLTRB。全透明帧单独计数，背景不透明时边距无法代表主体。场景还没建摄影机时，可用 `review --views front side top iso` 单看模型。

## 可选的成品入轨

在已渲染好的机器上，或将视频复制至另一台没有 Blender 的机器后运行下例。用 `run --video` 时也可直接加上相同的入轨选项。

```powershell
& $py -m motionforge blender receive "$work/shot.mov" --project "tasks/<任务目录>/project" --shot opening --at 0
```

`receive` 的路径相对于当前终端。省略 `--project` 仅做验收。指定工程时，视频原字节按 SHA-256 存到 `project/assets/blender/`，写入普通视频层。默认把第一条音轨解码为独立 WAV，`--mute` 可跳过。重复使用同一个 `--shot` 更新图层的素材、入点和出点，保留现有变换、蒙版和效果。旧文件留在磁盘。不传编号时新建图层。入点 `--at` 默认 0 秒，超出主时间轴的部分会裁短并返回 `clipped`。工程有并发修改时拒绝覆盖，确认最新工程后可直接重新接收。

Studio 只引用本地视频和音频。改三维内容时在原生工程中修改并重渲染。源工程及制作脚本应随任务保留，预览和后续导出无需它们。交付前照常运行 `validate` 和 `contact-sheet`。

## 隔离验收

原生探针 [blender_probe.py](scripts/blender_probe.py) 针对 Blender 5.3 编写，使用 Cycles、几何节点、正交相机和合成器，生成可编辑工程与 8 帧透明 ProRes 4444。脚本会重建探针目录内的同名产物。生产脚本完全由创作者决定。

```powershell
& $py -m motionforge blender run --work tasks/_cache/blender-native/02-work --expect helix.blend --video helix.mov -- -b -P "$PWD/scripts/blender_probe.py"
& $py -m motionforge blender motion tasks/_cache/blender-native/02-work/helix.mov --alpha --work tasks/_cache/blender-agent
& $py -m unittest tests.test_blender tests.test_blender_review
$env:WSMOTION_TEST_BLEND = "tasks/_cache/blender-native/02-work/helix.blend"
& $py -m unittest tests.test_blender_review.ReviewTests.test_real_blender
Remove-Item Env:WSMOTION_TEST_BLEND
```

本机 Blender 5.3.1 实测 2560×1440、8 fps，8 帧均含透明像素，时间戳错误 0。另从保存的工程直接渲染第 4 帧通过。单元测试可在未装 Blender 的机器上运行，覆盖模块缺失、可执行文件失效、原生参数顺序、旧产物误报、带音轨视频接收和版本冲突。

## 社区调研依据

[BlenderProc](https://github.com/DLR-RM/BlenderProc) 展示了在 Blender 独立 Python 环境内运行脚本的实践。[MCP for Blender](https://github.com/ahujasid/mcp-for-blender) 展示了通过插件和常驻连接进行交互的代价。[Khronos glTF-Blender-IO](https://github.com/KhronosGroup/glTF-Blender-IO) 可用于资产交换。本工作区只保留原生进程调度，避免强制场景转换和常驻插件依赖。参数顺序与 Python 退出码见 [Blender 命令行文档](https://docs.blender.org/manual/en/5.1/advanced/command_line/arguments.html)，具体版本以本机 `blender --help` 为准。
