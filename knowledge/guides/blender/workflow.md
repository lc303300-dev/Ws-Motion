# 原生 Blender 长任务与参考测量

在项目根目录使用宿主 Python 3.11。以下功能按需使用。保持工程、脚本、输入和缓存都在任务范围内。所有 bpy 工具在 Blender 进程内导入，普通 Studio 不需要 Blender。

## 按时间码对照两条视频

从仓库根目录用 `scripts/shot_compare.py` 对照标杆和当前版本，或同一镜头修改前后的版本。脚本只读本地视频，在任务内指定新图名，保留原比例，不覆盖已有图。

```powershell
$py = ".venv/Scripts/python.exe"
$task = "tasks/<任务名>"
& $py scripts/shot_compare.py "$task/01-ref/参考片.mp4" "$task/02-work/试剪.mp4" --pair 12 3.5 --pair 24 9 --offsets 0 0.5 1 -o "$task/02-work/blender/对照-v1.jpg"
```

每组 `--pair` 依次给出左、右视频的起点秒数。`--offsets` 给两边加相同的秒数，省略时每组只取起点。标签显示视频各自从首帧起算的实际帧时间。挑同类镜头，留意切点和画幅差异。拼图只支持抽帧观察，动态、节奏和声音回原片连看。判断依据见[成片验收](reconstruction.md)。

## 持续执行和质量检查

```powershell
$py = ".venv/Scripts/python.exe"
$work = "tasks/<任务名>/02-work/blender"
& $py -m motionforge blender workflow "$work/plan.json" --work "$work/jobs"
& $py -m motionforge blender workflow "$work/plan.json" --work "$work/jobs" --status
```

仅执行已经核对过的本地计划和脚本。工作进程能读取本机文件，也能执行脚本内的任意操作。计划格式如下，示例中的路径和帧号需对应实际工程。

```json
{
  "revision": "v1",
  "steps": [
    {"id":"prepare", "script":"prepare.py", "inputs":["reference.json"], "output":"layout.blend",
     "review":{"frames":[1,24,48], "subject":"Subject", "groundZ":0, "tolerance":0.002, "block":["empty","below"]}},
    {"id":"finish", "script":"finish.py", "output":"result.json",
     "timeout":7200, "reserveMiB":4096, "retries":1, "params":{"quality":"final"}}
  ]
}
```

每个阶段运行一个独立的原生 Blender 进程。脚本和 inputs 相对计划所在目录。脚本可用以下约定取得参数。仅在本次运行目录写入新产物。output 为一个文件名，序列可写入子目录并以验收清单作为主产物。

```python
import json, os, sys
from pathlib import Path

job = json.loads(sys.argv[sys.argv.index("--")+1])
output = Path(os.environ["MOTIONFORGE_RUN"]) / job["output"]
# job["inputs"] 是输入文件绝对路径列表
# job["artifacts"]["prepare"] 是后续阶段可用的已完成文件
# job["params"] 对应阶段自定义参数
```

- 每阶段记录状态、运行日志路径和主产物摘要。检查脚本、显式 inputs、阶段配置、上游版本与摘要、当前主产物 SHA-256 后复用。附属帧和外链不会自动遍历，请将外部依赖列入 inputs，或更新 revision。序列内部用 native.resume_frames 单独核验帧。修改依赖、Blender 或驱动版本时主动更新 revision。
- 同一 revision 内每阶段另记最近四个已完成方案的路径和摘要。切回之前的参数时先按上述条件核对，命中即可复用。切换 revision 重置复用记录，历史文件仍保留。
- 工作目录使用进程锁。中断后先确认旧 Blender 子进程已退出，再用原命令重新运行。状态文件记录最近写入的进度，不能证明进程仍在运行。异常退出不会自行唤醒 Agent。每次重跑的失败阶段使用新运行目录。
- timeout 为单次启动允许的秒数，默认不限。reserveMiB 只在执行前检查可用磁盘。retries 默认 0，最多 3，仅适合可安全重跑的脚本。未通过质量检查会停下，避免盲目重复。review 仅对 .blend 生效，默认阻止 empty，传空 block 数组只记录。可选 empty、dark、bright、flat、edge、outside、above、below，后两项须给出 subject、groundZ。
- 接手时先读 workflow.json 和失败阶段的报告、原图与脚本。核实后修改脚本，用同一命令接续。确认有意效果时可调整该阶段的 block。任务决定、依赖版本与待查镜头写入 brief，不能只靠进程日志恢复创作判断。

## 历史资料与摄影机

先确认资料对应的建筑年代、版本、改建范围和可核查尺寸，分别记录实测、推断和未知信息。把平面图、立面图和剖面图统一为同一世界坐标。按真实构造选柱脚、屋脊、窗角等稳定控制点，另留不参与拟合的点作复核。复印件变形、透视绘画、未知裁剪和镜头畸变需单独处理。

```powershell
& $py -m motionforge blender match "$work/points.json" -o "$work/fit.json"
```

单机位输入示例使用数值测试点，像素原点在左上，正 x 向右、正 y 向下。先去畸变，假设方形像素、中心主点、已知像素焦距。world 与 pixels 严格按顺序对应，至少六组，建议覆盖画面不同区域和深度。平面控制点可能产生歧义。

```json
{
  "reference":"synthetic",
  "size":[1280,720], "focalPx":900, "maxErrorPx":3,
  "world":[[-2,-1,0],[2,-1,0],[2,1,0],[-2,1,0],[-1,-1,2],[1,1,2],[-1,1,2],[1,-1,2]],
  "pixels":[[460,270],[820,270],[820,450],[460,450],[565,285],[715,435],[565,435],[715,285]],
  "plane":[0,0,1,0], "measure":[[640,360],[820,360]]
}
```

plane 表示 ax+by+cz+d=0。measure 可省略。输出 matrixWorld 为 Blender 摄影机世界矩阵，segments 为相邻待测点的距离，单位沿用 world。检查 excluded、errorsPx、rmsPx 与独立控制点，误差小也不能证明输入尺寸真实。

多视角时使用顶层 views 数组，至少两个上述机位对象。各机位另给 landmarks 作为同一批待测点的有序像素对列表，无需指定平面。相机须有足够的位置差。输出 measured 为射线最小二乘交会结果，逐视角检查 landmarkErrorsPx。顶层 maxErrorPx 控制交会重投影容差。不可将两个时期改变位置的构件当成同一点。

## 摄影、灯光与材质

把仓库根目录加入 Blender 的 sys.path 后使用 `from motionforge.blender import optics, performance`。仅对可编辑副本调用修改函数。

- optics.set_camera(camera, match, focus=6, aperture=4) 接收单机位结果，配置透视、水平传感器、对焦距离和光圈。保持渲染画幅与 match.size 一致。相机需无约束和对焦对象。
- optics.set_sun(light, azimuth=90, elevation=25, energy=2) 调整已有独立 SUN。以 +Y 为北，向 +X 顺时针计方位，角度单位为度。方位和高度需由参考或外部数据确定。保持镜头间主光方向连贯。
- optics.surface(name, kind="glass", color=(1,1,1), roughness=.03, ior=1.5) 返回独立材质。支持 glass、metal、paint。颜色为线性 RGB。玻璃要复核厚度、法线、重叠面和透射路径。先检查单独反射与透射，再看室内外曝光。
- optics.exposure_offset(.09, target=.18) 以线性灰卡亮度估计曝光增量，例中为 +1 EV。不要直接使用显示变换后的 PNG 数值。调整后重新核对主体、高光与暗部。

## 参考动作与环境

- 宿主 Python 中 `from motionforge.blender.landmarks import track`。track(path, {"elbow":[x,y],"wrist":[u,v]}, 0, 23) 逐帧返回编号与点位，首尾均包含。使用单个连续镜头，手工标记易辨的纹理点。光流双向检查失败会报告帧号，重新标记后分段继续。重复纹理、遮挡或切镜会造成漂移，检查动作极值和接触帧。用 JSON 保存结果，按目标帧率重新定时。
- Blender 中 performance.key_pose(rig, samples, {"forearm":("elbow","wrist")}) 给现有无约束骨架插入旋转关键帧。samples 为严格递增的整数帧号与点位字典对。二维坐标投影到正面 XZ 平面，三维坐标须预先转成 Blender 世界 XYZ。只推断骨段朝向，无法从单目数据恢复真实深度、根运动、手指和轴向扭转。优先使用无缩放、继承旋转的简单骨架。先在副本检查绑定方向、落脚固定与肩肘腕连续性。
- performance.walk(points, goals, speed=1.2, dt=1/24, radius=.3, steps=240) 按步返回二维 positions 和停止者索引 stopped。使用空间网格和连续步内距离检测，冲突时停止，可能堵塞。出现持续停止时重排路径或加入中间目标。没有导航网格或绕障求解。按实际位移同步步幅与步态，远景可使用共享实例。
- performance.wind(x, y, seconds, wavelength=5, speed=1, heading=0, amplitude=.1) 返回连续波动值，方向用弧度。可用作植被或旗帜的位移驱动，根部权重设为零。需要真实布料时使用原生模拟与烘焙。
