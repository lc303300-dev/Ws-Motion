# Blender 原生制作

普通三维优先[内置三维工作室和 Three.js](THREE-STUDIO.md)或 [Cinema](CINEMA.md)。仅在任务需要 Blender 时先查 `python -m motionforge workspace settings --path apps/blender`。关闭时禁止搜索安装路径、自检或调用。

Blender 独立负责场景、动画、模拟、渲染与合成。WsMotion 按原顺序转发命令行参数，记录进程结果，按需验收视频和入轨。制作阶段无需 Studio、浏览器、MCP、Three.js 场景或 `spec.json`。**所有场景先保留材质本身的属性**（反射、粗糙度、法线、凹凸、透光等），按干湿和磨损补缺项，避免整场纯漫射质感；详见[材质保留与核验](../../knowledge/guides/blender/lookdev.md#场景材质的保留与核验)。

## 如何选用当前能力

写实环境先查[场景方法与古代渔村取件](../../knowledge/guides/blender/realistic-scenes.md)、[本机素材索引](../../knowledge/guides/blender/local-assets.md)和[十项插件实操](../../knowledge/guides/blender/plugin-cookbook.md)。可用 `python -m motionforge blender --help` 查看当前封装。

| 当前疑问 / 场景 | 文档入口 |
| --- | --- |
| 近景像临时模型、造型材质灯光 | [modeling.md](../../knowledge/guides/blender/modeling.md) · [lookdev.md](../../knowledge/guides/blender/lookdev.md) |
| 空间动作、模拟、参考测量、长任务 | [camera.md](../../knowledge/guides/blender/camera.md) · [procedural.md](../../knowledge/guides/blender/procedural.md) · [workflow.md](../../knowledge/guides/blender/workflow.md) |
| 复原考证、参考片对比、经验迁移 | [reconstruction.md](../../knowledge/guides/blender/reconstruction.md) · [lessons.md](../../knowledge/guides/blender/lessons.md) |
| Fab / Quixel Megascans 检索、下载、入任务与导入 | [fab.md](../../knowledge/guides/blender/fab.md) |
| Cycles 通道+DLSS 5、`geo` / `geo-raw`、`native.py` 脚本助手 | [offline-tools.md](../../knowledge/guides/blender/offline-tools.md) |
| `D:\C4D_Ku\Blender` Tiny Texture / Classic Mountain | [native-packs.md](../../knowledge/guides/blender/native-packs.md) |

## 可选依赖与自检

普通 CLI、Studio、Skia、Three.js 和 AE 无需安装 Blender。`doctor`/`run`/`api`/`inspect`/`review` 按需查找 `MOTIONFORGE_BLENDER`、PATH 或常见默认安装位置。`motion` 和 `receive` 只需本地媒体工具。

```powershell
$py = ".venv/Scripts/python.exe"
& $py -m motionforge blender doctor
```

自检在 Blender 自带 Python 中查询版本、Cycles 设备与编码能力，并报告宿主机 FFmpeg/ffprobe。无需在 MotionForge 环境安装 `bpy`。

## 制作

保留原始素材在 `01-ref`，制作副本、脚本和缓存放进 `02-work/blender`，交付放入 `04-deliver`。

```powershell
$work = "tasks/<任务目录>/02-work/blender"
& $py -m motionforge blender run --work $work --expect shot.blend -- -b -P build.py
& $py -m motionforge blender run --work $work --video shot.mov -- -b shot.blend -a
```

- 第一个 `--` 后都是原生参数，启动器仅前置 `--python-exit-code 1` 并保留用户偏好与自动运行策略。仅执行可信脚本、工程和插件。
- `--expect` 可重复（相对于 `--work`），检查新生成的非空文件。`--video` 另做整片解码、时间戳、音轨和 MOV Alpha 检查，不转码原片。
- 环境变量 `MOTIONFORGE_WORK` 与 `MOTIONFORGE_RUN` 分别指向工作目录和本次日志目录（`run-*/blender.log`、`status.json`、可选 `verification.json`）。

## Agent 检查与复验

技能 [wsmotion-blender](../../.agents/skills/wsmotion-blender/SKILL.md) 提供方法论。所有检查均可独立运行（`sheet.png` 与 `comparison.png` 默认长边上限 `1536` px 以控制看图 Token）：

```powershell
& $py -m motionforge blender api --work $work Camera.lens Object.to_mesh bpy.ops.render.render ShaderNodeBsdfPrincipled
& $py -m motionforge blender inspect "$work/shot.blend" --work $work
$a = & $py -m motionforge blender review "$work/shot.blend" --work $work --frames 1 12 24 --views front side top iso --subject Product | ConvertFrom-Json
& $py -m motionforge blender review "$work/shot-v2.blend" --work $work --frames 1 12 24 --subject Product --previous $a.report
& $py -m motionforge blender motion "$work/shot.mov" --work $work
```

- `api`：查询已安装版本的 RNA 属性、方法、操作符、节点插口。
- `inspect`：列对象、层级、灯光、相机、动作、实例数、渲染设置与缺失外链（禁自动执行，不改源文件）。
- `review`：默认均匀采样最多 6 帧（`--size` 长边，`--samples` 采样上限），输出 `sheet.png`；支持 `--ground-z` / `--tolerance` 接地检查及 `--previous` 前后 A/B 对比（`comparison.png` 与 `issueChanges`）。按 Alpha≥16 计算 5/95 百分位亮度提示过暗/过亮/低反差。
- `motion`：代理长边 384 px 测帧间变化、亮度差与稀疏光流；`--cuts` 跳过切点，`--loop` 检首尾接缝，`--alpha` 测原始分辨率轮廓边距，输出 `motion.json` 与 `motion.png`。抽帧和统计均不能代替连看。

## 可选的成品入轨

```powershell
& $py -m motionforge blender receive "$work/shot.mov" --project "tasks/<任务目录>/project" --shot opening --at 0
```

`receive` 按 SHA-256 存视频到 `project/assets/blender/`（默认另解独立 WAV，`--mute` 可跳过），写入普通视频层；重复 `--shot` 只替换素材和入出点并保留变换/蒙版/效果。超出主时间轴部分裁短并返回 `clipped`。交付前照常运行 `validate` 和 `contact-sheet`。

## 隔离验收

```powershell
& $py -m motionforge blender run --work tasks/_cache/blender-native/02-work --expect helix.blend --video helix.mov -- -b -P "$PWD/scripts/blender_probe.py"
& $py -m motionforge blender motion tasks/_cache/blender-native/02-work/helix.mov --alpha --work tasks/_cache/blender-agent
& $py -m unittest tests.test_blender tests.test_blender_review
$env:WSMOTION_TEST_BLEND = "tasks/_cache/blender-native/02-work/helix.blend"
& $py -m unittest tests.test_blender_review.ReviewTests.test_real_blender
Remove-Item Env:WSMOTION_TEST_BLEND
```

## 社区调研依据

参考 [BlenderProc](https://github.com/DLR-RM/BlenderProc)、[MCP for Blender](https://github.com/ahujasid/mcp-for-blender) 与 [Khronos glTF-Blender-IO](https://github.com/KhronosGroup/glTF-Blender-IO)。参数顺序见 [Blender CLI 文档](https://docs.blender.org/manual/en/5.1/advanced/command_line/arguments.html)。
