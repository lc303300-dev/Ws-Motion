# Ableton Live 12 Suite 可选精修

常规制作直接使用 wsmusic produce，工作环境不需要运行 Live。此目录用于已经启动的桌面 Live，OSC 通过进程内的 MIDI 远程脚本控制它。OSC 无法替代宿主的保存与导出授权。

## 无桌面操作的保存和实时导出

在 WsMotion 根目录运行下列命令。Studio 的 Ableton 开关需开启，Live 12 Suite 已连接 WsMusicOSC 协议 2，当前工程停止播放。两条命令都不会启动宿主、发送按键或调用窗口。生成文件放在 WsMusic/runs 的新子目录中。请替换轨名前缀和输出目录。已保存的工程用当前 WSM-*.als 的绝对路径替换 scratch。

~~~powershell
& .venv/Scripts/python.exe -m motionforge live save --target scratch --prefix WSM:Plume- --out WsMusic/runs/PlumeSet02
& .venv/Scripts/python.exe -m motionforge live export --target scratch --prefix WSM:Plume- --rate 44100 --out WsMusic/runs/PlumePrint02
~~~

- save 从宿主回读指定轨道，用已安装的 Live 12 默认工程和 Core Library 片段结构生成 WSM-Arrangement.als 和 Samples。支持等长、从零开始的 4/4 固定速度编曲，原速立体声 WAV、零增益变化、无设备、静音 MIDI 谱轨。生成后校验音符与音源。仅保存这些编曲内容，不含宿主全局设置、自动化、返回效果和未选轨道。当前会话仍保留未保存状态。
- export 会通过 OSC 正常播放并停止，播放声可听见，播放头停在曲末附近。Windows 版本至少为 build 20348，使用默认位置的 Live 12 Suite 和 Windows 共享音频驱动。按音频设置选择 44100 或 48000。仅采集 OSC 监听进程树，禁止自动改录系统总声或麦克风。使用三个时间段的分轨波形匹配定位，裁去传输延迟，写出 24 位立体声 Live.wav。需确认外部输入监听、节拍器、独奏、提示音、循环均不会干扰输出。ASIO、过长静音、低相关度或掉音可能导致校验失败。检查原因后再执行，不自动切换为离线混音。
- 两个命令分别生成 session.json 和 report.json。实测 12.4.17 的 Song 没有暴露原生保存和文件渲染方法。上述功能由 OSC 客户端提供，不会改变 Live 的文件路径或调用“导出音频/视频”对话框。

## 原开发机记录

本机已在 Live 12 Suite 12.4.17 的第 6 个控制界面槽读到 WsMusicOSC。宿主入口只在主版本为 12 时加载 OSC 模块并申请端口。客户端会先要求主版本 12 和协议 2，其他版本直接报错。脚本为 [AbletonOSC](https://github.com/ideoforms/AbletonOSC/tree/0ca68214bd62c9b5cb641ca34006cfd70ba94430) 的本地适配版，保留上游 MIT 许可。仅监听 127.0.0.1 UDP 11000，响应 11001。只保留上游版本、轨数、速度、连接测试和本地操作入口。使用时保持端口独占。回环地址不防范本机其他进程，停用时可在 Live 的 Link / Tempo / MIDI 将对应槽改回“无”。

已从 12.4.17 回读 23 项乐器及《天井》的 4 项预设路径。这次只读检查了当前 Set，未在宿主中写轨、播放、保存或导出。接口列出创建音频与 MIDI 片段、复制到编曲区等方法。本机扫描没有读到保存或导出方法，不能据此推断授权状态。原始控制器存在 MIDI 文件中，OSC 写入仅覆盖音符。自动写入要求固定速度和拍号。

## 仅在明确要使用宿主时

以下步骤从 WsMusic 目录执行。先在 Studio 设置中开启 Ableton Live。已按 WsMotion 部署指南安装的用户可跳过客户端安装。桥接安装需要 Python 3.11、Git 和可联网的安装环境。执行 `.\.venv\Scripts\python.exe -m pip install -e ".[live]"` 安装 OSC 客户端。核对 User Library 的实际路径后用项目 Python 执行 `live/install.py` 安装到默认用户库下独立的 WsMusicOSC 目录。安装器拒绝覆盖已存在的脚本。从同级目录迁入时，检查已安装的 location.py 中 RUNS 是否指向仓库内的 WsMusic/runs，refresh.py 不更新此路径。更新本仓库桥接代码用 live/refresh.py，完全退出并重启 Live 后生效。使用空的控制面槽，不替换硬件设置。

~~~powershell
$w = (Resolve-Path .\.venv\Scripts\wsmusic.exe).Path
& $w doctor
& $w live verify --mapping live/atrium.json
& $w live status
& $w live browse sounds "Piano & Keys"
& $w live inspect 0
& $w live plan runs/offline/live12/Atrium-30 --mapping live/atrium.json --out runs/live/check-plan.json
~~~

live plan 仅生成本机计划。只含分轨的项目可用 wsmusic live plan runs/jm-xr/NOIR-Edition --mode audio --stems-bpm 94 --out runs/live/noir-plan.json。此模式检查 stems 下的所有 WAV 为同长、48 kHz、24 位立体声，使用 4/4 固定拍号，按帧数计算总拍数，适用于没有 score.json 和 manifest.json 的单独项目。live build 支持相同模式，实际写入时仍须指定目标。

手动新建并另存空白工程至 runs 下，名字以 WSM- 开头。目标路径必须与 Live 当前 Set 完全一致。下面命令会实际写入，先核对选中的设备和预设。默认 hybrid 同时带 MIDI 与 WAV，每对只启用一个。若有不确定结果，请先用 status、inspect 和输出报告检查当前状态，不要重复写入。已在 Live 创建的轨道不会因后续失败而自动删除。

~~~powershell
& $w live build runs/offline/live12/Atrium-30 --target "runs/live/native/WSM-Atrium.als" --mode hybrid --mapping live/atrium.json --out runs/live/build-report.json
~~~

临时测试只允许 `--target scratch` 配合 WSM-LAB 首轨标记，或显式 `--blank` 配合未保存的四条原厂空轨。在 Live 12 中使用另存的 Set，选择 Main 输出，导出的 PCM 使用主 README 的 return 命令接回。
