# 原生 Blender 素材复用

本机只读源为 `D:\C4D_Ku\Blender`。本页说明如何把选好的资产带入工作文件。源库、Blender 扩展和用户偏好保持原状。以下操作使用 Blender 5.3.1 测试，均不依赖 Studio。

## Tiny 材质

现成库在 [Tiny.blend](../../../tasks/_cache/blender-library/Tiny/Tiny.blend)，与同目录的 `blender_assets.cats.txt` 配套。可在资产浏览器查看这个文件的「当前文件」分类，或从脚本直接追加所需材质。525 个材质分布在 23 个分类中，名字用 T01、T02、T03 区分重名。源文件 Wood 01、Terrain 03 共 49 个材质原来缺少资产标记。Grating 004、018 已用相应编号的 PNG 替换重复引用。保留材质的 `source_blend` 和 `original_material` 便于追溯。

以下代码在 Blender 内运行，`repo` 是仓库根目录的 pathlib.Path，`obj` 是有 UV 的目标网格对象。只把所需材质带入工程，避免加载整个包。

```python
import bpy

path = repo / "tasks/_cache/blender-library/Tiny/Tiny.blend"
name = "T02 Stone_003"
with bpy.data.libraries.load(str(path), link=False, assets_only=True) as (src, dst):
    if name not in src.materials:
        raise KeyError(name)
    dst.materials = [name]
mat = dst.materials[0]
if not mat:
    raise RuntimeError(name)
obj.data.materials.append(mat)
```

多数材质是 512 像素单张颜色图。适合小道具、远景、预演和次要重复表面。先验 UV 密度与纹理方向。写实近景单独检查能否看见重复，按需要换扫描件或制作独立粗糙度、法线和高度。Tiny 02 与 03 的 License.txt 标明 CC0。01 目录内未见同样的独立文件，按使用场景核实。

## 生成新副本

从仓库根目录调用[准备脚本](../../../scripts/blender_stage_local.py)。仅在缓存缺失或源库更新时才需重建 Tiny。脚本要求后台启动、关闭自动执行、输出在本仓库 tasks 下的新目录或空目录。已存在非空目录会报错以保护手改内容。不同机器可传 `--root` 指向同样结构的源库。

```powershell
$blender = 'C:/Program Files/Steam/steamapps/common/Blender/blender.exe'
& $blender -b --factory-startup --disable-autoexec --python-exit-code 1 -P scripts/blender_stage_local.py -- --tiny --out tasks/_cache/blender-library/Tiny
& $blender -b --factory-startup --disable-autoexec --python-exit-code 1 -P scripts/blender_stage_local.py -- --mountain 'CM004 - 4K' --out 'tasks/<任务目录>/02-work/blender/CM004'
```

## Classic Mountain

按 .blend 文件名去掉扩展名指定单座山，先试 4K。生成的副本内对象名与山名一致。可用上方追加方式，改用 `src.objects`、`dst.objects`，并将返回对象链接到目标集合。山体源对象是带细分和置换修改器的平面，横向约 1000 个 Blender 单位。按目标景深和画面比例整体调整，先检查求值后的高度。需要无修改器的几何时可另看同目录的 OBJ 和 LOD1。

- 源包的 CM001 与 CM004 两个 4K 文件有失效盘符。导入工具按各自目录中的同名文件重定向，避免跨山误用同名高度图。
- 原图像节点可能已连线但没有指定图像。这种情况即使文件检查通过也可能渲染成紫色。工具在副本中保留旧节点，改接自带的 Final Color Map 和 DetailsNormals，保留原有几何置换。此处理只重建基础表面，不复现缺图的高级混合层。详情见输出目录的 stage.json。
- 保存后自动重开确认贴图打包和外部库依赖。选用新山型时还要实渲确认，特别是阴影轮廓、地形边缘和法线方向。

## Botaniq 静态树

本机目录名含 7.2.0，已检查的外层 ZIP 内为 `botaniq_full-7.0.0.paq`。按包内实际版本判断依赖。该下载目录随附说明限个人学习研究，正式使用需另核授权。初次静态测试时未装插件，后续已安装 engon。以下记录为独立技术试验，未改横沔正式工程。

三款夏季垂柳的对象名为 `bq_Tree_Salix-babylonica_{A,B,C}_summer`，高约 13.13、17.23、19.16 米。B、C 共享 A 的数据，抽取时保留 `botaniq_full/blends/models/deciduous` 下的原始层级，同时保留上一级 bq_Library_Materials.blend、textures 中四张树皮与叶片贴图，以及 bq_Moss_Diffuse.jpg。经授权的包可在禁用自动执行的后台进程以 `bpy.data.libraries.load(..., link=False, recursive=True)` 追加指定对象。先检查缺图和叶片透明度，再选有遮挡关系的机位验轮廓。重复树木优先共享网格。此次仅验证静态渲染，不代表散布、风场、动画或插件兼容性已通过。

## Blender 5.3.1 本机插件

后续已完成原生散布与组合实渲。见[十项插件实操](plugin-cookbook.md)和[场景与渔村资产](realistic-scenes.md)。上文静态树结论只代表首次测试。

2026-12-16 已在当前用户配置启用 10 个插件。[实测、适配包和日志](../../../tasks/20261216-0044-hengmian/04-deliver/Blender工具实测/安装与实测.md) 保留了重启检查和西望同机位三档雾量实渲。需要插件时使用正常用户配置，启动参数 --factory-startup 不加载用户启用状态。

- 选光优先分场景试 TrueSKY 或 Physical Atmosphere²。已有 HDRI 的镜头先试 Physical Fog 局部体积，检查逆光下主体轮廓和暗部层次。BagaPie 用于重复构件，Mix Damage 用于少量近景磕碰。Baga Rain、Particles Box、Physical Open Waters 按天气和水域选用。
- engon 植物库与 Crowd Mixer CE 人物库分别依赖 tasks/_cache/blender-library/botaniq_full 和 CrowdMixer-CE，清理时保留。后台 engon 默认不会像界面启动时那样扫描植物库。脚本可直接用原生库追加。
- Mix Damage、Particles Box 和 Physical Open Waters 使用本机适配版，升级后先在临时工程复测。5.3 修改几何节点参数可用 `getattr(mod.properties.inputs, socket.identifier).value`。旧粒子包和做旧包会抢占同名属性与操作符，避免直接用原包覆盖。
