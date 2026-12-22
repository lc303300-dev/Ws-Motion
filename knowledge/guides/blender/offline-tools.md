# Blender 离线数据工具与原生脚本助手

两个离线数据命令只读本地输入，在宿主 Python 中运行。普通安装不依赖这些扩展包。按需安装 `.[passes]`、`.[geo]` 或两者。

```powershell
$py = ".venv/Scripts/python.exe"
$env:TEMP = $env:TMP = (New-Item -Force -ItemType Directory tasks/_cache/setup).FullName
& $py -m pip install --cache-dir tasks/_cache/pip -e '.[passes,geo]'
$work = "tasks/<任务目录>/02-work/blender"
```

## Cycles 通道与 DLSS 5

```powershell
$inputs = @("--color", "$work/color", "--exr", "$work/exr", "--layer", "ViewLayer",
            "--near", "0.1", "--far", "1000", "--projection", "PERSP", "--cuts", "25", "51")
& $py -m motionforge blender passes @inputs
& $py -m motionforge blender passes @inputs -o "$work/enhanced-v1"
```

第一条只做 CPU 检查。第二条调用工作区现有的社区版 Style 0，逐帧输出等尺寸 PNG 并记录 `passes.json`。每个切点新建独立 GPU 进程，首帧向量清零。保留 Alpha 和全透明像素，不补帧。输出目录必须是新路径，完整成功后才发布。缺少通道或组件会报错，不会自动估算光流。普通 Three.js 与 Cinema 保留原有处理方式。

- 两个目录中的 PNG 和 EXR 按文件名末尾整数配对。帧号连续且唯一，`--cuts` 写新镜头首帧的实际文件编号，无切点时省略。每批使用同一投影和近远裁剪距离，请按相机实际值替换示例参数。支持透视 `PERSP` 和正交 `ORTHO`。
- PNG 为显示变换后的 8 位 RGB/RGBA，单边 64–4096 像素。单部件多层 EXR 提供同一视图层的 `Depth.Z` 和 `Vector.X/Y`。请保持相同帧、分辨率和像素位置，避免只对颜色图做畸变或裁切。建议以全浮点保存数据通道。文件检查无法鉴别同尺寸的错误机位。
- 依据 [Cycles 的相机实现](https://github.com/blender/blender/blob/main/intern/cycles/kernel/camera/camera.h) 和 [通道定义](https://github.com/blender/blender/blob/main/intern/cycles/blender/addon/engine.py)，将相机 Z 转为反向设备深度，取前两分量作当前到上一帧的像素位移，并翻转 Y。整段深度无效会报错，连续帧全零运动会提示检查运动模糊及向量输出。用已知运动确认方向和遮挡边缘后再批量处理。

GPU 环境和第三方来源见 [Windows 部署](../../../WINDOWS-DEPLOYMENT.md)。已有兼容 DLL 和头文件时，可在 x64 VS 开发者 PowerShell 单独编译新组件，保留原 `style0.exe` 和 DLL。以下测试使用临时数值数组，实际验证多通道和旧版 RGB 两种 GPU 输入，无需启动 Blender。

```powershell
& $py scripts/dlss5/build.py --passes-only --dll .motionforge/dlss5/nvngx_dlssnr.dll
$env:WSMOTION_TEST_PASSES = "1"
& $py -m unittest tests.test_blender_inputs tests.test_dlss5
Remove-Item Env:WSMOTION_TEST_PASSES
```

## 轮廓与高程质检

```powershell
& $py -m motionforge blender geo "$work/footprints.geojson" --dtm "$work/terrain.tif" --dsm "$work/surface.tif" -o "$work/elevation-v1.json"
```

提供 WGS84 经纬度顺序的 RFC 7946 FeatureCollection，支持 Polygon 和 MultiPolygon。OSM 原始文件需先整理为 GeoJSON。DTM 地形和 DSM 表面须为同一米制投影、同一像素网格和范围的单波段 GeoTIFF。缺失高程单位标签时按米解读。请另行确认垂直基准、采集时间和授权，报告将 `verticalDatumVerified` 标为 false。

按轮廓内的像素中心采样。报告列出区域覆盖率、地形中位数、拟合坡度、表面高程 P95、逐像素 DSM 减 DTM 的中位数和 P95、负差数量。坡度样本不够时返回 null。遮挡、树木、数据空洞和错配会影响结果，P95 不能直接当成屋脊高度。单个轮廓的外接窗口最多 400 万像素。命令只写新 JSON 报告，不下载地图或创建几何体。

## 从本地 OSM 与点云开始

```powershell
& $py -m pip install --cache-dir tasks/_cache/pip -e '.[geo,lidar]'
& $py -m motionforge blender geo-raw "$work/map.osm" --points "$work/cloud.laz" --cell 1 -o "$work/data-v1"
```

使用小区域 OSM XML 和一个有米制投影的分类 LAS 或 LAZ，Z 值须以米表示。只提取有 `building` 标签的闭合 way，保留编号和标签。缺节点、未闭合、建筑 relation 记录在 `import.json` 的 `skipped` 中。暂不读取 PBF 或拼接复杂关系。地图节点保存在内存，先在本地分区。按点云坐标系重投影轮廓，无法消除原始数据之间的实测偏移。

每批读取 50 万点，排除 withheld 及分类 7、18。每个格子取分类 2 最低点作为地面、有效点最高值作为表面。网格上限 1600 万格。默认保留空洞，明确传入 `--fill 5` 才在 5 像素半径内插值地形。输出的 `interpolated.tif` 用 1 标出插值区域，需在解释覆盖率和高度时核对。`report.json` 沿用 `geo` 的统计。缺地面点时优先使用可核验的 DTM。保留 OSM 及点云来源、许可与署名。

## 原生脚本工具

在 Blender 自带 Python 的脚本中将仓库根目录加入 `sys.path` 后使用 `from motionforge.blender import native`。工具不注册插件，也不限制其他 `bpy` 代码。接口见 [native.py](../../../motionforge/blender/native.py)。

- `masonry(width, height, (w, d, h), joint, seed=0, stagger=.5)` 在局部 XZ 平面按行生成中心、尺寸和色差系数，块尺寸包括缝宽。按需迭代 `linked_blocks(collection, prototype, layout, color=(.5,.45,.4))` 才会创建对象。原型需为居中的单位网格。共享网格数据，各对象仍占内存。给原型网格指定 `weathered_material(name, scale=4, bump=.003, wetness=.25)` 返回的可编辑材质，使用对象色与随机噪声控制表面。湿度调整粗糙度范围。仅检查材质插口可运行 `blender run` 配合 [材质检查脚本](../../../scripts/blender_material_check.py)。
- `tile_levels(bounds, positions, thresholds)` 接受分块编号到世界包围盒 `(minXYZ, maxXYZ)` 的映射、一个镜头的相机位置列表和递增距离上限。以最近距离为整个镜头选择同一精度，0 最精细，超出最后阈值的分块省略。调用 `sync_tiles(active, desired, load, unload)`，首次传入空字典 `active`，以后复用。由项目提供 `load(key, level)` 返回句柄、`unload(handle)` 释放对应资源。务必保留影响反射、阴影的远处物体。工具不测量显存。
- `resume_frames(numbers, directory, revision, render, suffix=".png", validate=None)` 使用独占目录，回调 `render(frame, path)` 向给定临时路径写单帧，建议提供 `validate(path)` 解码检查并返回布尔值。每帧登记 SHA-256，重跑复用匹配文件，补齐缺失和损坏帧。仅适合独立帧或已烘焙模拟。`revision` 由调用方根据工程、素材、脚本、渲染设置和版本确定，输入变化时换版本和新目录。不要让多个进程同时写同一目录。
