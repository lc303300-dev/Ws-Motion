# WsMusic

独立的 Python 3.11 乐谱渲染与文件交接工具。示例《天井 / Atrium》由本次会话编写乐句与配器，使用本地合成音色。命令只执行已有乐谱，运行时无需联网、模型、宿主、浏览器或 WsMotion。需要 FFmpeg、ffprobe 和带 libmp3lame 的编码器。首次安装需要可用的软件包源或已下载的依赖。

## 默认无头制作

从本目录用一条命令读取乐谱、合成、混音、质检、生成分轨和 MIDI，并打包两个时长版本。运行时不需要打开 Live、连接 OSC、播放声音或操作窗口。默认不写入任何视频工程。每个版本包含 48 kHz / 24 位 WAV、MP3、分轨、谱面、MIDI、节拍表和校验数据。已有目录拒绝覆盖，两版都成功才发布。

~~~powershell
$w = (Resolve-Path .\.venv\Scripts\wsmusic.exe).Path
$dest = "runs/offline/" + (Get-Date -Format yyyyMMdd-HHmmss)
& $w produce examples/atrium/synth-only.json --out $dest --pack
~~~

默认示例使用合成音色，无需下载采样。室内乐版本需先准备采样，再将命令中的清单换成 `production.json`。

- `production.json` 为室内乐版。钢琴、竖琴、马林巴、小提琴、中提琴和大提琴取自 [Versilian Studios 的 VSCO 2 CE](https://versilian-studios.com/vsco-community/)，以 [CC0 仓库固定版本](https://github.com/sgossner/VSCO-2-CE/tree/440300901dfe9275fd84e0b7763af1f8443ae62e) 建库。按实测修正钢琴与竖琴的八度，校验采样文件再选择力度层与轮替样本。音色模板的 sample、blend、attack 和 release 分别控制采样类型、采样混合比例、起音和释放秒数。不会在渲染中自动下载音源。
- 仓库未附带采样。移动到新机器时可复制 runs/banks/vsco，或在安装好 Python 后单独执行 `.\.venv\Scripts\python.exe examples/atrium/fetch_bank.py` 联网核验并补齐。自定义路径以 WSMUSIC_BANK 指向包含 bank.json 的目录。无采样时显式改用 examples/atrium/synth-only.json，可复现首版。
- `--pack` 可省略。相邻输出目录用 .stems 共享缓存。WSMUSIC_JOBS 可设 1 到 4，默认 3。更换样本、表现控制、节奏图、种子、合成算法会使相应整轨缓存失效。重新混合保持谱面顺序。
- 复制任务清单并改 versions 数组即可批量出片。每项包含 id、brief、score，可选 template。输入路径均相对于清单且必须在其目录内。默认输出机器可读 JSON，失败返回非零退出码。验收脚本 `tests/run_offline.py` 可代替命令入口运行同一批次，禁止创建 Python 套接字、关闭标准输入，并检测宿主模块加载。Windows 版本查询与 FFmpeg 进程在允许列表中。
- [可选 Ableton Live 12 Suite 交接](live/README.md)单独启用。只有明确需要现场精修才操作宿主，日常任务直接走上述命令。

## 初版试听与修改

试听文件由本地运行生成，位于所选输出目录中。

已按 WsMotion 部署指南安装的用户可跳过此步。单独使用时在本目录执行一次。

~~~powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
~~~

以下示例从项目目录运行。所有新版本使用新目录。换目录运行时可给命令及文件传绝对路径。

~~~powershell
$w = (Resolve-Path .\.venv\Scripts\wsmusic.exe).Path
$py = (Resolve-Path .\.venv\Scripts\python.exe).Path
$e = "examples/atrium"
$run = "runs/demo/" + (Get-Date -Format yyyyMMdd-HHmmss)
& $w doctor
& $w brief "$e/picture.json" --bpm 96 --out "$run/picture-brief.json"
& $w sketch "$e/brief.json" --out "$run/v001"
& $w render "$run/v001" --take B
& $w check "$run/v001"
& $w render "$run/v001" --brief "$run/picture-brief.json" --score "$e/release-full.json" --template "$e/release.json" --out "$run/final"
& $w render "$run/v001" --brief "$e/short.json" --score "$e/release-short.json" --template "$e/release.json" --out "$run/short"
& $w check "$run/final"
& $w pack "$run/final" --out "$run/Atrium-Live.zip"
& $py -m unittest discover -s tests -v
~~~

## 写下一首

1. 复制 examples/atrium 到自己的工作目录。先写 picture.json 中的 id、[帧率分子, 分母]、总帧数、[帧号, 角色]、风格与旁白区，使用 brief 生成新的 brief.json。画面信息仅用于绝对时间点，音乐安排由作者决定。
2. 编辑副本的 compose.py 或直接写 JSON。原样运行 compose.py 会重建该目录的 A、B、C 谱，refine.py 与 pilot.py 是《天井》专用改稿脚本。保留手工修改的版本。sketch 需要模板 template.json 和三份 A-sketch.json、B-sketch.json、C-sketch.json，render --take B 默认找 B-full.json。无须比稿时可直接用 wsmusic render 自己的目录 --score 曲谱.json --template 音色.json --out 新目录，输入目录需有 brief.json。
3. score.json 以四分音符为 1，绝对拍位置可以是小数。length_beats 必须与 brief 的 duration_samples 相符。tempo 为 [起拍,BPM]，meter 为 [起拍,分子,分母]，两张表都从零递增。sections 与 chords 为 [起拍,名称]。每轨 id 唯一，preset 对应模板键，notes 使用 [起拍,时值,MIDI音高,力度]，cc 使用 [起拍,控制器,数值]。本地演奏解释 CC64 踏板和 CC11 表情，其他控制信息交给 MIDI。钢琴错峰、鼓组重音、收尾留白均写在乐谱里。
4. 模板可调 gain、pan、send、program 和 live 建议，voice 可选 felt、glass、bow、round、kit、wood、bloom。未设 sample 时走纯合成后端。两种后端均不依赖侧链或状态型插件。每轨缓存键包含音符、控制器、速度、拍号、预设、种子、时长、采样率、合成与时钟代码、数值库版本。每次改轨重算整轨及其混响，再重算总和、主版和 QC。同父目录复用 .stems，操作耗时与失败见 events.jsonl。一个目录同时使用一个写入者。要保留改稿，复制 score.json 到包外，传 --score 和 --out，勿原地编辑受哈希保护的交付文件。
5. 主版按约 −16 LUFS 制作，峰值优先，试听小样约 −19 LUFS。premaster 保留原始相加电平。check 校验清单、MIDI、解码、峰值、静音、标记和分轨求和。长静音和听感需另行检查。改版请重排句子，末尾预留释放时间。

## Ableton Live 12 Suite 与接收

精修只使用 Ableton Live 12 Suite。wsmusic doctor 只报告目标和默认安装位置，wsmusic live verify --mapping live/atrium.json 只读检查在线版本、可用设备和模板预设。其他主版本不会接收制作指令。独立渲染不加载 OSC，宿主不在线也能打包。

[Live 12 文件与导出手册](https://www.ableton.com/en/live-manual/12/managing-files-and-sets/)可用于核对导入和导出设置。解压制作包，按包内 README.md、tracks.csv 与 tempo.json 操作。MIDI 和同名 WAV 只开一份，精修后以另存的 Set 为准。保留原工程及原始导出，再把 48 kHz、立体声、24 位、同长度 WAV 接回。下面使用所选文件的实际路径替换示例。回传会核验格式与响度，保留来源哈希，生成新的标准 PCM 包。

~~~powershell
& $w return "$run/final" --wav "本地导出.wav" --source "Ableton Live 12 Suite 及本次实际使用的设备" --out "$run/live-01"
~~~

WsMotion 使用其自身 Python。替换批次和工程名后，在 WsMotion 根目录执行下面两条命令。指定 --cues 时返回经校验的节点，不改变画面。接收只需 manifest.json、master.wav 和按需携带的 cues.json。替换版本会更新专用 BGM 轨，保留旧音频文件与其他 SFX。若已有别的 BGM 正在播放，请先手动选择要保留的版本。

~~~powershell
.\.venv\Scripts\python.exe -m motionforge score receive WsMusic/runs/offline/<批次>/Atrium-30 --project tasks/<工程名>/project --cues
.\.venv\Scripts\python.exe -m unittest tests.test_score_receive tests.test_music -v
~~~

技术样例的 02-work/fixture.py 读取 receipt.json 里的实际节点构造动画，02-work/verify_sync.py 另建隔离的闪帧和瞬态片验证同步。示例没有旁白和额外音效。换成真实影片后需重新合听并检查混音峰值。
