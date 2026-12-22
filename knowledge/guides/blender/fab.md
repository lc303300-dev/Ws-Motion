# Fab 与 Quixel Megascans（按需获取）

云端按需获取，磁盘端只读检索。参考 [Epic Launcher 官方下载说明](https://dev.epicgames.com/documentation/fab/exporting-assets-from-fab-in-launcher)、[Fab Bridge 的本地检索与变体管理](https://b3dhub.github.io/addons/fab-bridge/docs) 和 [ScatterFlow 的 LOD 选择](https://apexassets.github.io/ScatterFlow-Pro--Documentation/megascans.html)。本项目无需安装这些插件。普通安装不依赖 Fab、Epic 登录或 Blender。

```powershell
$py = ".venv/Scripts/python.exe"
& $py -m motionforge blender fab index
& $py -m motionforge blender fab search "白色大理石"
& $py -m motionforge blender fab search "sunflower" --limit 5
```

默认合并工作区 `tasks/_cache/fab/downloads`、`.motionforge/fab-libraries.json` 中的绝对目录数组和 Windows 默认库，按商品编号、格式与质量去重。显式 `--library` 或环境变量 `MOTIONFORGE_FAB` 会限定本地检索目录。索引 `tasks/_cache/fab/index.json` 只统计已下载的 Quixel 文件。外部库发生变化后重新执行 `index`。`search` 支持英文名称、标签、ID、格式、质量档和少量中英关键词。

## 云端检索和单项下载

Windows x64 需要 Edge WebView2 Runtime 和宿主 Python 可选依赖 `.[fab]`。首次在 `blender fab login` 打开的专用窗口登录 Epic，确认 Fab 我的库可以访问后关闭。会话由 WebView2 管理，存储在 Git 忽略的 `.motionforge/fab-webview` 中，不能随任务分享。需要退出时再次打开 `login`，在 Fab 页面退出账户。常规命令通过独立 WebView2 后台发起同源 GET，不操作桌面或启动器，不读取已有浏览器的 Cookie。无需开着登录窗口。

```powershell
& $py -m motionforge blender fab cloud "砂岩" --limit 10
$uid = "bbd30b1d-cf64-4712-8647-0bbb369a6db6"
& $py -m motionforge blender fab files $uid
& $py -m motionforge blender fab fetch $uid --format fbx --quality low --max-mib 4
```

1. `cloud` 搜索 Quixel Megascans 发布者的商品并批量核对账户持有状态。每页最多 50 条，可传 `--cursor` 接续 `nextCursor`。结果包含商品 UID、标题、公开缩略图和 `owned`。未确认持有时不要推断为可下载。只在需要时查看候选缩略图。无需全库同步。
2. `files` 查询单个商品当前可用的 FBX、glTF、texture-set ZIP、字节数和文件 ID。质量档由文件名归类。优先核对文件名，存在歧义时明确传 `fetch <uid> --file-id <文件UUID>`。不会自动切换质量或购买、领取资产。
3. `fetch` 重新验证发布者、持有状态和文件身份。单包默认限额 512 MiB，使用 `--max-mib` 设置 1–4096 MiB。传输只走 Epic 或 Fab 的 HTTPS 下载域名，临时链接不写入索引和任务报告。核对声明体积、ZIP、解压路径和关键通道后发布到工作区。相同文件 ID 命中本地包时省去文件传输，仍需联网检查持有状态。离线时直接 `search`、`stage`。中断后重跑，未完成的下载整包重取。
4. 当前使用 Fab 网站接口，参考 [Epic Asset Manager 社区接口说明](https://github.com/AchetaGames/Epic-Asset-Manager/blob/main/docs/api-map.md) 和 [Fab to Blender](https://github.com/cgmaterial/fab-to-blender)。接口可能变化。授权失效或服务要求验证时用 `login` 重新确认，由用户在官方页面完成验证。云端不可用时，本地素材库可继续使用。

## 任务内使用

将选中的完整 key 用于 `stage`（优先复用已缓存的 `tasks/_cache/fab/index.json`，未命中时才重扫索引）。先确定任务目录，按需复制一个变体和 LOD，保留来源与逐文件 SHA-256。原库和已有目标不改写。示例用本机已有下载，其他机器以 `search` 结果为准。

```powershell
$work = "tasks/<任务名>/02-work/blender/fab"
& $py -m motionforge blender fab stage 3a50ef74-5bf8-442a-ad74-37e31c53683c/texture-set/mid -o "$work/marble"
& $py -m motionforge blender fab stage c6ba9469-a345-4965-82b5-a2d780448bfd/fbx/mid --variant A --lod 2 -o "$work/plant"
```

Blender 原生脚本将仓库根目录加入 `sys.path` 后，按需使用以下接口。

```python
from motionforge.blender import fab_native
stone = fab_native.material(work / "marble/asset.json")
objects = fab_native.import_model(work / "plant/asset.json", replace_material=True)
```

`material` 返回未分配材质。底色为 sRGB，粗糙度、金属度、透明蒙版和法线按 Non-Color 处理。默认保留法线方向，按源文件约定与斜光检查结果决定是否传 `flip_y=True`。`height_scale` 为可选的凹凸距离，默认关闭。独立 AO、透光、光泽和镜面贴图随包保留供定制。按 `scanArea` 校准平铺尺寸，贴图解析不自动改变 UV。Billboard 和实体贴图分开，遇到多套同名通道时拒绝猜测。

`import_model` 在 Blender 5.3 使用原生 FBX 或 glTF 导入，默认保留材质。需要接入独立贴图时可为单材质 FBX 指定 `replace_material=True`。若出现多个材质槽，已导入的模型会保留原材质并报错，逐槽检查后处理。glTF 优先使用 nonUE 版本，保留原目录内的相对依赖和通道打包。只在可信本地资产副本上操作。检查脚本 [blender_fab_check.py](../../../scripts/blender_fab_check.py) 可在后台核对材质和依赖，不放置模型。
