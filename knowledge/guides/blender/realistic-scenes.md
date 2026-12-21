# 写实场景制作与中国旧街资产

## 按镜头需要选办法

复原按[照片校核与成片对照](reconstruction.md)区分史实、品质与美术探索。下面的办法可按差距选用。侧逆光、雨后反射和晨雾都有适合的场景，沿用用户指定方向，避免为美化改变地标、年代或环境证据。

- **空间与运动。** 先看最容易暴露问题的视角或动作。主体辨识度弱时查原照的尺度、遮挡与视线。路径不确定时先做运镜预演，检查近处穿帮和动作接触，再决定哪些地方值得精修。
- **色彩与用光。** 参考片提供摄影依据。大面积材质常影响整体，固定机位、光照、曝光和显示变换，分别查看受光面、背光面与倒影，留同条件对照。需要时换中性材质单独试光。换角度复查世界光向。可选的生图探索见[选光与材质](lookdev.md)。

- **比较资产与自建。** 树木、草藤、岩石等自然元素和楼梯、船、灯、器皿等常见构件，可查插件预设、本机索引、项目资产或许可明确的模型、扫描件和材质。按还原精度、动态表现和修改成本选现成、改造或自建。记录选用来源。同类资产可合并记录。所有石材按[石材的形体和磨耗](modeling.md#石材的形体和磨耗)检查。核单位、轴向、材质、贴地或吃水、时代与授权。近景看实际轮廓和连接。远景通过成组变化、遮挡和空气透视拉开层次。
- **材质和场景分工。** 如获准生图，场景构图与氛围参考使用内置模型。获准的外部 GPT 线路只做材质，常用 1∶1 平铺、正视、均匀漫射、无透视和固定投影。先列缺口，需求足够时每批可到 20 张，依实际并发上限分发。记录任务状态，保留成功项，集中补失败项。授权范围和费用按当前任务核对。新工程不复制密钥。颜色和数值贴图分色彩空间，按实物尺寸验平铺、凹凸与反光。
- **回到三维。** HDRI 定环境和倒影，一盏有方向的主光定轮廓，真实遮挡和局部低密度体积定光束。湿石、木瓦、叶缘用不同粗糙度。辉光只处理合理高亮，保留可读暗部。正反打检查影向，近景检查窗格、台阶、船帮等刚性边界。详见 [选光与材质](lookdev.md)、[插件实操](plugin-cookbook.md)。

## 确认过的古代渔村库

本机 [C4D_Ku 索引说明](local-assets.md)。从仓库根目录运行下列只读检索，查不到时先核对缓存和原盘。已有索引由专门任务维护。

```powershell
./.venv/Scripts/python.exe scripts/index_local_assets.py search "Steet_Props" --limit 3
./.venv/Scripts/python.exe scripts/index_local_assets.py search "Morning_05" --limit 3
```

- 源库只读。缩略图在 `D:/C4D_Ku/Blender/古代渔村/_Previews`，先看 Props_Common_View_01、All_Boats、All_Buildings 等 JPG。**禁止使用这套库的人物**，跳过 MAN、WOMAN 的 POSED、RIG 文件和人群预览。此限制专指渔村包。
- 精确路径为 `D:/C4D_Ku/Blender/古代渔村/WaterVillage_ASSET_LIBRARY/WaterVillage_ASSET_LIBRARY/BMS_WaterVillagre_Steet_Props_2K .blend.blend`。保留拼写、空格和双扩展名。2026-12-16 用 Blender 仅读库名表，167 个集合、726 个对象、717 个网格、127 个材质。详见 [本机名称清单](../../../tasks/20261216-0044-hengmian/02-work/blender/rebuild01/scatter/inspect/古代渔村.json)。下方竹篮集合已独立追加过，返回 9 个竹篮对象。未逐一试渲。追加后临时文件有一个库记录，正式使用前检查仍在使用的链接，局部化后保存并重开验证。
- 古代或老旧中国场景可以复用小摆件。按生活动作摆放，例如系船处有绳、桨、网和晾晒点，摊主伸手能拿到秤盘与碗，担货能穿过巷道。房屋可拆改，先按地区改檐口、墙体、门窗比例与基础，再统一色彩。检查现代字样、服饰、招牌和时代错置。文保复原时避开已有考据的结构。

| 目标 | 可按原名追加的集合 |
| --- | --- |
| 小摆件和摊点 | Dishes_2K、Foods_2K、FoodCart_2K、Furniture_2K、RiceSacks、House_C_Base_Floor_Jar_2K、House_A_Base_Floor_BambooBasket_2K |
| 码头和船 | FishNets_2K、Ropes_2K、House_C_Base_Floor_Oar_2K、Sampan_A_2K、Sampan_B_2K、Raft_01_2K |
| 可改建筑 | House_A_2K 至 House_D_2K、House_B_Windows_2K、House_B_Doors_2K、House_C_Roof_2K、Stairs_2K |

在空白测试副本按白名单追加。先检查该集合下所有对象和嵌套实例，再放进正式镜头。检查材质、贴图和外链，重开副本试渲。以下仅演示一个竹篮集合。

```python
from pathlib import Path
import bpy
root = Path('D:/C4D_Ku/Blender/古代渔村/WaterVillage_ASSET_LIBRARY/WaterVillage_ASSET_LIBRARY')
src, = root.glob('*Steet_Props*.blend')
name = 'House_A_Base_Floor_BambooBasket_2K'
with bpy.data.libraries.load(str(src), link=False, recursive=True) as (library, selected):
    if name not in library.collections:
        raise KeyError(name)
    selected.collections = [name]
bpy.context.scene.collection.children.link(selected.collections[0])
```

## 植被要符合房屋仍在使用的事实

- **先留空，后散布。** 在每栋房子的局部坐标里标窗洞、窗扇开合区、门、通行带、招牌、台阶和系船点。将窗框外扩到足够容纳最长叶片和风摆，用这些范围切掉发射面或把权重设零。合并墙网格无独立窗对象时，从建模脚本读开口坐标。若用整株藤，检查变换后的枝叶范围，根点在外也可能横穿窗洞。移到窗间实墙或墙角，短截越界枝，保留连续生长路径。废墟等明确弃用建筑另判断。
- 石缝、湿岸、背阴墙脚成丛。把大藤留给山墙和转角，窗台下控制高度，窗扇可开启。留白让人看出建筑有人维护。叶片单独调色，先比同光下的木、石、水和远树，控制饱和度、明度、透光与高光，保留个体变化。横沔的灰橄榄叶色只适用该光照。植物补光要受遮挡。按近景、反打、侧掠和屋内向外复查。
- **白斑排查。** 固定相机与曝光，依次关合成、专用灯和可疑物种。递归查材质组的发光颜色、强度与连线。另建无灯、世界强度为零的黑场，用线性 EXR 测材质球，并对原模型实渲做开关对照。黑场全黑时，继续查透明贴片、透射、法线、间接光、降噪和辉光。记录能复现的触发条件，避免把所有亮边都归为自发光。横沔仅隐藏蕨类便消除了白斑，具体着色原因未单独确定。
- **交付判断。** 同构图比较修改前、选定参考、当前实渲。先看注意力落点，再查是否挡窗、挡路、穿模、悬空、叶色割裂和无来源光斑。工程能打开、贴图已打包、插件已加载与画面通过分别记录。静帧通过不能代替动作验收。
