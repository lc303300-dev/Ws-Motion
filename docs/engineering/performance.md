# MotionForge 性能与交付验收

记录日期为 2026 年 12 月 28 日。基线为 `bde56e1`。本机使用 Windows、i9-13980HX、64 GB 内存、RTX 4080 Laptop、Python 3.11.9、FFmpeg 9.1、After Effects 25.5。耗时受缓存、编解码器、驱动、素材与机器负载影响。表中数值描述这台电脑和指定用例。

## 可重复测试

在仓库根目录运行。脚本只生成合成图案和诊断噪声，临时媒体位于 `.motionforge/benchmarks/`，退出时清理。JSON 记录每次实测、耗时中位数及正确性检查。耗时单位为毫秒。

```powershell
$python = ".\.venv\Scripts\python.exe"
& $python -X utf8 -m scripts.benchmark --runs 3 --output .motionforge/benchmarks/core.json
& $python -X utf8 -m scripts.benchmark --runs 3 --multicut --output .motionforge/benchmarks/multicut.json
& $python -X utf8 -m scripts.benchmark --runs 3 --revisions --output .motionforge/benchmarks/revisions.json
```

### 1080p 预览、编辑与软件编码

每轮渲染 120 帧，30 fps。冷预览计入新视口解码及半分辨率 JPEG 生成，跳转计时覆盖 12 次非顺序取帧。软件编码与质检分开计时。三轮中位数如下。

| 操作 | 基线 | 本次 |
| --- | ---: | ---: |
| CLI 启动并列出工作区入口 | 910.1 ms | 157.2 ms |
| 千层工程单次试算 | 9.51 ms | 0.79 ms |
| 图形动画冷预览 | 908.8 ms | 210.8 ms |
| 视频冷预览 | 554.0 ms | 238.7 ms |
| 视频跳转 12 次 | 831.9 ms | 181.6 ms |
| 图形动画逐帧绘制 | 2318.7 ms | 246.5 ms |
| 图形动画 MP4 渲染与编码 | 2575.1 ms | 615.6 ms |
| 图形动画 MP4 质检 | 2251.5 ms | 179.5 ms |
| 视频 MP4 渲染与编码 | 820.9 ms | 629.2 ms |
| 视频 MP4 质检 | 194.2 ms | 151.9 ms |

三个场景的预览序列散列、各六帧 BGRA 散列及两个成片的全解码统计共八组，基线与现版本一致。命中内存缓存的整组读取约 0.05 ms。

### 30 秒多镜头交付

以 2520 × 1080 长关键帧间隔视频为原料，输出 1918 × 822、24 fps 的 720 帧成片，包含 10 个镜头、3 段滤色叠加和 10 段立体声音轨。`--multicut` 随机跳转 18 个固定位置，比较定位到的帧与顺序解码的像素散列，测量前置索引、关键帧间隔和定位解码量。

本次使用 NVENC，渲染中位数为 4.510 s，质检 1.058 s。全片 60 个独立关键帧，最长相隔 12 帧。18 处跳转都得到正确像素，每处最多解码 12 帧。另用相同输入与基线逐帧比较，送入编码器前的 720 帧 BGRA 和 AAC 包内容均未变。改变关键帧分布后，两版解码画面的 SSIM 为 0.999863，平均 PSNR 为 64.41 dB。

`--revisions` 走 Studio 的完整交付流程。第六镜调整不透明度和音量，其余 648 帧的 H.264 包及时间戳须与原版逐一相同。静音版须沿用全部 720 帧，新混音须与整片重导的 AAC 包逐一相同。三轮都通过这些检查。以下计时包含素材校验、音频处理、编码或复制、全片质检及落盘。

| 交付 | 三轮中位数 |
| --- | ---: |
| 首次交付 | 5.788 s |
| 另出静音版 | 1.543 s |
| 重绘第六镜的 72 帧并更新音轨 | 2.790 s |
| 同样修改后清空会话缓存再整片交付 | 5.718 s |

局部更新只用于当前 Studio 会话已经验收过的整片 MP4。重绘边界按独立解码组向外取整，检查源文件、字体、LUT、画面依赖、编码参数和时间戳。遇到不兼容、变化范围过大或无法证明其他镜头不受影响时自动整片重渲。神经增强不复用旧视频。详细字段见[剪辑交付流程](../../knowledge/guides/interview-edit.md)。

## 80 秒长片与真实工作区

长片按最近一次大工程的结构构造。全部图片、文案、视频和声音已替换为测试素材。含 3 个合成、43 个图层、18 段音频，输出 1918 × 822、24 fps、25 Mbps，使用 NVENC。旧版为一次基线实测，新版取三次中位数。下列数据用于定位长片性能，和上面的独立短片脚本分开记录。

| 操作 | 基线 | 本次 |
| --- | ---: | ---: |
| 开始加载到编辑控件可用，冷启动 3 次 | 930 ms | 324 ms |
| 再次进入剪辑和动效页，18 次 | 559 ms | 64 ms |
| 点击播放到首个时间轴帧变化，9 次 | 693 ms | 110 ms |
| 全片渲染和编码 | 29.67 s | 10.82 s |
| 全片渲染、编码和验证 | 32.58 s | 13.38 s |
| Edge 本地文件随机定位中位数 | 1428 ms | 19 ms |
| Windows Media Foundation 随机定位到解码出目标帧 | 1217 ms | 51 ms |

- 导出后在 Edge 148 中用相同的 24 个固定乱序位置，更改 `currentTime` 并计时至 `seeked` 事件。另用视频帧回调核对目标时间。基线样片仅首帧为关键帧，6 次在定位完成后 2.4 秒内未收到目标帧回调。新版三份样片均有 160 个关键帧，定位中位数为 19.35、19.60、15.25 ms，72 次均收到目标帧。不同播放器或不同存储设备耗时会有差异。
- Windows 原生解码复测使用同一组位置。Media Foundation 只选视频流，输出 NV12，计时从 `SetCurrentPosition` 到 `ReadSample` 交回目标时间戳的解码帧，不含窗口绘制。每次随机定位最多读取的视频样本由 1735 个降至 12 个。基线与新版全部命中目标帧。新版三份的中位数分别为 50.316、51.086、51.404 ms。位置可用 Python 3.11 的 `random.Random(405).sample(range(16, 1918), 24)` 重建。
- Studio 硬件加速播放时记录到全部 1920 个时间轴帧号，软件图形后端记录到 1919 个，均无浏览器报错。这个指标衡量编辑器的时钟更新，显示器实际呈现受刷新率和负载影响。
- 在 595 至 906 帧间调整叠层并修改音量，仅重绘 588 至 911 帧。其余 1596 帧解码数据逐帧相同。与同样修改后整片重导相比，音频包一致，整片 YUV 平均绝对差 0.00046 级，拼接点附近也通过跳转测试。重绘段允许编码器码率控制产生微小差异。
- 另用 720 帧多切点测试服务端半分辨率缓冲，进程峰值工作集从 2601 MiB 降至 326 MiB，JPEG 序列散列相同。36 个连续短镜头的浏览器测试中，同时驻留的视频元素由 24 个降至 3 至 4 个，进程私有内存峰值约从 2936 MiB 降至 996 MiB。
- 实际媒体库只做只读检查。26 个工程共 36 个版本通过工程校验，所有工程描述文件的散列保持不变。35 个版本有画布尺寸提示，保留各自设定。最近工程的 11 个版本遍历时，媒体探测次数从 601 次降至 27 次。单个工程首次获取编辑数据从 1423 ms 降至 204 ms。

## 交付兼容性与边界

- **可编辑 AEP**。将同结构长片按 840 × 360 输出测试序列，AE 25.5 实际渲染 1920 帧 TIFF。与 Studio 的平均 SSIM 为 0.99623，最低 0.98937。原有 43 层、18 段音频和 3 个原生调色曲线保留，该工程没有预渲染替代层。字体、滤色和半透明边缘存在小幅渲染差异。移动交付目录后也实测了路径重连、冻结、倒放、重映射和字幕。另用测试色板验证曲线、通道混合器与镜头内的 LUT 切换，具体适用条件见[分层 AEP 说明](../studio/ANIMATION-SUPPORT.md#默认的可编辑-aep)。
- **MP4**。新片使用 H.264 YUV 4:2:0、BT.709、前置索引和闭合关键帧组。历史成片通过显式另存生成副本。对 24、25、100 fps 及分数帧率测了 7 组不同时基，前置索引及另存无声版均保留视频包内容、PTS、DTS 和时长。无声版单独检查确无音轨，旧片不覆盖。
- **剪映和 Premiere**。验证草稿包与 XML 回读、轨道时钟、分层、变速、音频和媒体引用。Premiere 交换文件参照 [Apple 的 XML 编码说明](https://developer.apple.com/library/archive/documentation/AppleApplications/Reference/FinalCutPro_XML/Basics/Basics.html)及[合成模式定义](https://developer.apple.com/library/archive/documentation/AppleApplications/Reference/FinalCutPro_XML/Elements/Elements.html)。本次未在两款目标软件中实际导入。
- **Agent 和批量生图**。在缺少命令搜索路径的环境中读取工作区可见的 67 个 Codex 会话，全数通过，中断后重连约 245 ms。只读检查不发送消息。发送、回执丢失、接收方切换、启用与取消图片队列通过隔离测试验证，未代开授权或消耗生成额度。快速重开列表和历史对话翻页各重复 6 次，列表均正常返回。来自非默认端口的任务带上来源端口，便于 Agent 回到原窗口。

## 从剪辑到交付的连续操作

`scripts.studio_acceptance` 默认复制仓库附带的短片，在隔离的 Studio 和浏览器中移动文字、调整关键帧、撤销重做、验证字库回退、调整预览质量并切换版本。从导出页分别提交 MP4 和可编辑 AEP，核对任务编号、格式、实际文件、质检结果及 AEP 图层。短片保留了 9 个原生图层，无替代素材层。`localPlayer` 记录从磁盘打开刚生成的 MP4 后在 24 个位置的跳转统计。`seekMedianMs` 统计收到定位完成事件的时间，`displayMedianMs` 统计收到对应帧视频回调的时间，两种回调顺序可能不同。

在 RAM 预览刚开始缓冲时立即转到导出页，旧版本在 13 次切页中出现 168 条向断开连接写入的警告。服务现可在渲染时接收断开通知，停止发送、丢弃排队的工作，并在帧间释放后台渲染资源。相同操作重复三轮共 39 次，警告为零。`test_preview_skia_perf` 另用阻塞渲染测试验证掉线后不会再发帧或启动下一批。

## 回归入口

本机共通过 739 项测试，包括 639 项核心测试、64 项浏览器及三维集成测试、17 项 AE 测试和 19 项 WsMusic 测试。另行执行的三轮短片交付验收均保留 9 层，72 次本地跳转都收到目标帧回调，三轮显示耗时中位数为 19.1 ms。性能采样、重复运行和额外的界面尺寸检查不计入上述测试数。

```powershell
$python = ".\.venv\Scripts\python.exe"
& $python -X utf8 -m unittest discover -s tests -v
& $python -X utf8 -m unittest scripts.test_studio_playback scripts.test_studio_projects scripts.test_studio_exports scripts.test_studio_connections scripts.test_studio_animation scripts.test_three_cli scripts.test_three_studio
& $python -X utf8 -m scripts.studio_acceptance --delivery .motionforge/benchmarks/studio.json
& $python -X utf8 -m scripts.studio_acceptance --controls
& $python -X utf8 -m unittest scripts.test_ae_direct scripts.test_ae_timing scripts.test_ae_interop
& .\WsMusic\.venv\Scripts\python.exe -X utf8 -m unittest discover -s WsMusic/tests
```

浏览器和 AE 组需要相应的本机软件。非中文 AE 可通过 `MOTIONFORGE_AE_TIFF` 指定本地的无损 TIFF 输出模块。Blender、D3D12 和增强测试按[部署说明](../../WINDOWS-DEPLOYMENT.md)及本机授权状态执行，通用测试默认可能跳过环境专用项。WsMusic 使用独立虚拟环境。
