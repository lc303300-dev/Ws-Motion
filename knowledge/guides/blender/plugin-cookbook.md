# Blender 5.3.1 本机插件实操

本机 Windows 用户在 2026-12-16 测过下列十项。先选镜头里要改善的地方，按需启用。换机或升级后重查插件和节点接口。横沔只是可复查的样本，尺寸、灯强和插口编号不可直接套到新工程。

[插件安装、适配包、三档雾量与瓦石试渲](../../../tasks/20261216-0044-hengmian/04-deliver/Blender工具实测/安装与实测.md) · [实作脚本根目录](../../../tasks/20261216-0044-hengmian/02-work/blender/rebuild01) · [两种天气对照](../../../tasks/20261216-0044-hengmian/04-deliver/H01-青藤/index.html)

## 启动和修改

- 使用当前用户配置的 `C:/Program Files/Steam/steamapps/common/Blender/blender.exe`。需要已装插件的后台任务保留用户配置，可用 `-b --offline-mode --disable-autoexec`。仅检查陌生库的名称用 `-b --factory-startup --disable-autoexec`。后者不会加载用户配置中的插件，依赖驱动的模型须另验。检查偏好设置中的启用项、外部资产路径和控制台报错。
- 下文路径从样本脚本根目录算起。脚本之间共享上下文，建场脚本有固定输出名。新任务提取所需函数到自己任务的 `02-work/blender`，检查输入、输出与保存逻辑。保留上一版。复用前查配套资源授权。
- `afterglow/make.py` 的 loc、data、gn 分别定位模块、追加数据、设置修改器。原生资产可在文件菜单「追加」选取 Material、NodeTree、Object 或 Collection。脚本用 `bpy.data.libraries.load(..., link=False, recursive=True)` 精选。物体还要链接到目标集合。Blender 5.3 的几何节点先列出接口再写值。

```python
# mod 为几何节点修改器。参数名和类型以这一份节点树为准。
def set_input(mod, name, value):
    sockets = [s for s in mod.node_group.interface.items_tree
               if s.item_type == 'SOCKET' and s.in_out == 'INPUT' and s.name == name]
    if len(sockets) != 1:
        raise KeyError([(s.name, s.identifier) for s in sockets])
    getattr(mod.properties.inputs, sockets[0].identifier).value = value
    mod.id_data.update_tag()
    bpy.context.view_layer.update()
```

## 建筑、植被和人物

### 1　engon 1.0.0 与 Botaniq 7.0.0

- 界面从 engon 已注册的 botaniq_full 挑树、藤和散布预设。目录名标注 7.2，包内实际为 7.0.0。后台从 engon 的 `general_preferences.pack_info_search_paths` 定位 `tasks/_cache/blender-library/botaniq_full`。后台不会像界面那样自动扫库。单株看 `afterglow/dressing.py` 和 `scatter/lush.py` 的 add。追加指定模型，重复实例共享网格，改尺度和朝向。资料标注学习使用，商用另核授权。
- **散布**见 `scatter/grow.py` 的 scatter。先建独立地表片，沿墙脚、岸石、潮线、草坡分区，留出路面、门槛和码头踏面。关掉发射面自身的渲染与视口显示。用 `bq_pps_Weeds_Riverbank_A`、`Vines_Basic_A`、`Grass_With-flowers_B` 等预设。模板可含多个系统，逐个读回数量、种子、大小、随机度。下面的 emitter 为目标网格，preset 为实际预设 .blend 路径。

```python
from engon.scatter import hatchery
from hatchery import spawn
options = spawn.ParticleSystemSpawnOptions(
    display_percentage=100, include_base_material=False,
    preserve_density=False, count=120, target_objects={emitter})
loaded = spawn.spawn_particles(str(preset), bpy.context, options)
for settings in loaded.particles:
    settings.size_random = 0.5
    settings.use_collection_pick_random = True
```

- 调整已保存的粒子系统比重跑建场安全。核对 `depsgraph.object_instances` 与设置量，视口计数和最终可见量有差别。藤蔓使用单独对象，先划禁区再铺。查看 `scatter/tone.py` 的叶色、`zero.py` 的发光和阴影、`isolate.py` 的分组排错、`black.py` 的黑场。旧 lush 的 window 放置逻辑仍会挡窗，不能照搬。

### 2　BagaPie 11.0.11

`afterglow/dressing.py` 从 `BagaPie_Nodes.blend` 取 `BagaPie_Tiles`，将节点组挂到定位网格的 NODES 修改器。横沔三片瓦披用 Input_8 分别设 25、21、26，Input_9 为 4，Input_22 接瓦材质，Input_21 分别取不同种子。转到檐下看瓦口厚度、收边、朝向和穿墙。台阶另有独立小样。

### 3　Mix Damage 1.1.0

从适配版 `19.blend` 追加 `DamagePro2`。先在真实尺度的小石块试缺口，保护题字、雕纹和承重轮廓。沿岸压顶石保留修改器。建筑批量见 `scatter/chips.py`，复制四份节点组，Scale Unit 取 0.68–0.92，Quality 64，Sphere 关闭。用 `evaluated_get` 和 `meshes.new_from_object` 取求值网格，复用到门槛和台基。改形状须回样本重建。墙面水线、雨蚀、露砖与木瓦褪色另见 `scatter/age.py`，按高度和流向调遮罩、粗糙度与凹凸。仅调插件不会改变墙面雨痕。

### 4　Crowd Mixer CE 2.0.1

确认 `tasks/_cache/blender-library/CrowdMixer-CE` 与配套 JSON。横沔仅用其模型和动作库。见 `afterglow/dressing.py`，追加 CasualWinter 对象和 walk_std_02 动作，取一帧求值网格、应用世界变换，放回街道检查脚底。仅供中远景静帧试验，现代冬装仍需年代审查。正式动作保留骨架另验。**古代渔村的人物一概不用。**

## 天光、体积与天气

### 5　TrueSKY 3.0.3

见 `scatter/rain.py`。用 `bpy.ops.true_sky.add_world(world_name='TrueSKY - HDRI')` 建 World，检查当前世界，给 STAR_MAP 指定 HDRI，在 MAPPING 绕 Z 调朝向。横沔用 rain_4k.hdr 与 0.67 弧度。分别看背景亮区、水面和湿石倒影。环境换掉后重新确认体积、太阳、曝光及相机可见背景。缺可选 orjson 时使用标准 json。

### 6　Physical Atmosphere² 3.0.11-beta

单独试天见 `afterglow/weather.py` 的 sunset。运行 `bpy.ops.world.pa2_enable_atmosphere()`，调 `scene.pa2_properties` 的 artistic 模式、高度角和方位角，角度先转弧度。确认 PA2_SUN_LAMP 与世界一起生效。组合试验见 `scatter/together.py`，保留 TrueSKY 世界，从 sunset.blend 单独追加太阳灯，清复制件动画，按 get_sun_vector 算方向，关原太阳，水体也指向该灯。样本方位 −85°、高度 15.5°。此时灯为静态副本，改 PA2 时间不会自动跟随。

### 7　Physical Fog 1.0.0

界面可建 Photoreal_Domain。已有天空时参考 `afterglow/air.py`，从 photoreal.blend 追加 Photoreal Volume Pro 材质，赋给河道局部体积盒，调整组的 Density。横沔对比无雾、0.09 和 0.45 后，雨霁低空盒取 0.079。换尺度须重试。让遮挡物切出光束，检查桥洞暗部、前景黑位和雾盒边缘。不要用雾掩盖穿插。

### 8　Baga Rain Generator 1.0.10

见 `scatter/rain.py`。先取消无关选择，建贴合水位的隐藏接触面，选中桥、船、石阶等需要雨滴互动的物件，执行 `bpy.ops.bagarain.add_rain()`。在 BRG_Rain_Simulation 的节点修改器检查范围、雨量、风向和滴长。太阳雨覆写 Input_2 为 1.62、Input_17 为 (0.12, 0.12, 0.041)。更新帧与依赖图，看雨丝是否穿檐、落点漂浮。动画需另测连续帧和缓存。

### 9　Particles Box 1.0.0

见 `afterglow/dressing.py`，从适配插件的 Particlesgn 5 系列文件追加 Particlesgn1，挂到局部物体。横沔打开 Socket_4，关 Socket_10 与 Socket_16，仅留少量浮尘。看逆光和暗背景，若与雨丝或高光抢眼则调低。与 Mix Damage 共存时用本机改名版本。

### 10　Physical Open Waters 2.0.0

见 `scatter/waves.py`。执行 `bpy.ops.pow.add_ocean()`，将 POW_Ocean 放到水位，替换原水面时避免叠面。调 `pow_ocean` 的 base_size、wind_speed、height_max、wave_choppiness 和 foam_amount。样本宽 96、波高参数 0.178、Z 缩放 0.33、泡沫为零。Socket_11 接河水材质，`world.pow_settings.camera` 和 sun 指向当前相机及主光。切机位重验水面范围、反光、船底与岸线。

若重开后水消失，先查插件、驱动与活动相机。横沔 `scatter/render.py` 在插件未加载时启用 physical-open-waters 并刷新驱动、帧和依赖图，复查修改器 Input_21 为 96。缺失旧版贴合输入的功能未验。

## 验收和维护

用保存的副本重开，检查已用文件贴图、外链、丢失节点、求值几何和驱动。对同机位做开关对照。横沔静帧可查 `scatter/verify.py` 与 `scatter/inspect`。西街另有补光场景。多场景要检查集合链接和相机。安装试验、静帧出现、连续帧稳定与商业授权分别记录。

本机 Mix Damage、Particles Box、Physical Open Waters 使用 `addon_lab` 的 5.3 适配副本。原包会涉及旧插口、属性冲突和注册问题。更新时查 adapt.py、compat.py、gui_verified.out 与 background_verified.log，先在临时工程验证。无需为复用素材重装插件。
