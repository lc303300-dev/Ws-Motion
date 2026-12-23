# 本机三维素材库入口（D:\C4D_Ku）

根目录 `D:\C4D_Ku` 是只读来源：不改名、不移动、不删除、不写回、不生成旁车文件，不运行库内程序或快捷方式，不跟随目录联接/符号链接。本机使用授权不等于允许对外再分发。

## 按需求找路径

| 需求 | 子路径 |
| --- | --- |
| 天空 HDRI | `HDIR/360Skies Insydium 3K/HDRI`、`HDIR/Greyscalegorilla HDRI Pack Ultimate Skies 4k EXR/Ultimate_Skies_4k/HDRIs`、`HDIR/PG Skies v5 - 20 HDRI/<编号>_v5`、`HDIR/HDRI Skies Pack 25`、`HDIR/CY`、`HDIR/Space and Planet HDRI` |
| 水波纹/水位移 | `Tex/水波纹/动态序列帧/WATER VOLUME 2`（FIGMENT WATER：Lake/Ocean/Caribbean/Shore/Pool，A=PNG 位移、B=EXR VDisplacement，各 240 帧）、`Tex/水波纹/单张纹理` |
| 纹理/PBR 材质集 | `Tex/<子类>`；3d66Mat 材质集：`Tex/木纹/PBR_MuWen_01`、`Tex/石材/SC_01`、`Tex/砖墙/ZQ_01`、`Tex/布料/PBR_BuLiao_001`、`PBR/纸张001`；Blemish Pro：`Tex/粗糙划痕/The Pixel Lab - Blemish Pro` |
| Fab 资产 | 直接导入用 `Fab/<资产>`（如 `Rock_Wall-4150924d`、`Ribbon_Grass-6b7af6c8`、`Broken_Concrete_Floor-1c75c249`）；`Fab/VaultCache/FabLibrary` 是缓存，优先直接资产 |
| Blender 资产/预设 | `Blender/<包名>`（古代渔村、Botaniq、Classic Mountain Pack、Tiny Texture Pack、插件与预设） |
| 太空视觉素材 | `PNG/ASTRA-Space Pack/ASTRA-Space Pack` |
| 音频 | `Music/`（曲库、短片/长篇、Sound、Music.7z） |
| 分镜脚本 | `分镜头脚本/脚本.ai`、`脚本.png` |

## 数据与预览位置

- 索引：`tasks/_cache/C4D_Ku/index.sqlite`、`tasks/_cache/C4D_Ku/assets.jsonl`
- 旁车：`groups.json`、`materials.json`、`report.md`（同目录）
- 天空预览：`tasks/_cache/C4D_Ku/sky/sky_previews.html`；编号映射 `sky_previews.json`（`SK-001` 起）；缓存缩图 `sky/thumbs/SK-xxx.jpg`
- 以上只在本机缓存目录，不入 Git。

## 命令（仓库根目录）

```powershell
./.venv/Scripts/python.exe scripts/index_local_assets.py scan
./.venv/Scripts/python.exe scripts/index_local_assets.py preview --category sky
./.venv/Scripts/python.exe scripts/index_local_assets.py search "清晨 逆光" --limit 6
./.venv/Scripts/python.exe scripts/index_local_assets.py search "Morning_05" --json
./.venv/Scripts/python.exe scripts/index_local_assets.py search "湖面 位移" --limit 3
./.venv/Scripts/python.exe scripts/index_local_assets.py search "木纹" --limit 5
```

- `--root` 指定素材根目录，`--data` 指定索引/缓存目录（默认 `tasks/_cache/C4D_Ku`）。
- 检索只读缓存不扫原库，默认 6 条，`--json` 输出完整字段；预览编号可直接检索（`SK-061`/`sk061`）。
- 重扫按大小+修改时间复用未变化文件的元数据和预览，处理新增、修改、删除；解析器版本变化时自动重解析全部元数据；原盘离线或扫描失败保留上次成功索引，检索标注离线。
- `preview --force` 强制重解码源文件；源无法解码时保留现成预览并记录错误。

## 字段约定

检索 JSON 可加 `--fields bytes,resolution --offset 0 --limit 3`，自动保留名称、类别和定位路径。下一页用 `--offset 3`。

- 每条记录含 `rel_path`、`abs_path`、`category`、`ext`、`bytes`、`mtime`、`name`、`search_text`，以及分组、通道、预览字段。
- 文件头读取的 `resolution`、`channels`、`format` 用 `*_source` 标注来源；未读到的值留空。
- 动画序列只认水波纹动态序列帧；天空编号、背板连拍、LOD、贴图编号记为编号文件组，不是动画序列。材质集保留 3d66Mat 原始通道后缀，法线方向标 `unknown`。
- 仅登记不解析：C4D 二进制数据库/预设（只提取名称线索）、DNG（只读 TIFF 尺寸）、压缩包、`.blend`/`.obj`/`.fbx` 几何内容。
- 天空预览：现成 Thumbnails 直接引用，其余为缓存色调映射 JPEG（非原色）。最亮方向来自亮度前 0.1% 像素加权中心，只是筛选线索不是太阳认定；方位 `az=-180..180°`（0 为图像中央），高度 `el=+90°` 为天顶，非 2:1 全景不估算方向。
