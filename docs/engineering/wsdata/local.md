# WsData归档

归档一个明确指定的 Studio 版本，生成扩展名为 `.wsdata` 的 ZIP 包。**create 默认把校验通过的包在后台上传到 macmini-ts 的 ~/WsData/inbox。** 完整包包含未脱敏的生成提示词、逐帧专业意见、结构化参数、原片采样和完整时间线无声代理。仅对已纳入共享范围的版本使用默认命令。需要先做脱敏、留在本机或准备连通测试时使用 `--local-only`。

## 操作

在仓库根目录执行。示例中的尖括号内容替换为实际 ID 或文件名。工程 ID 也可用命名版完整 ID。没有隐式的最近项目或全库选项。

~~~powershell
$py = ".venv\Scripts\python.exe"
& $py -m motionforge workspace projects --fields id,versions --limit 20
& $py -m motionforge wsdata plan "<版本ID>"
& $py -m motionforge wsdata create "<版本ID>"
& $py -m motionforge wsdata status
& $py -m motionforge wsdata create "<仅本地版本ID>" --local-only
& $py -m motionforge wsdata verify "<create 返回的 package 路径>"
& $py -m motionforge wsdata video "<create 返回的 package 路径>"
& $py -m motionforge wsdata compare "<同作品旧包>" "<同作品新包>"
& $py -m motionforge wsdata create "<版本ID>" --structure-only
~~~

create 一次完成提取、渲染、打包、逐帧回读与发布。video 可选，校验后将代理原样复制到包旁边，不覆盖已有不同内容的 MP4。若需外部精修版本，用 --movie 指定本版本交付目录下的单个 MP4 文件名，代替时间线渲染。禁止路径、跨版本引用和符号链接。仅结构归档用 --structure-only。

~~~powershell
& $py -m motionforge wsdata plan "<版本ID>" --movie "成片.mp4"
& $py -m motionforge wsdata create "<版本ID>" --movie "成片.mp4" --edge 960
~~~

- plan 只计算目标和结构摘要，读取输入摘要，返回预计附件数、路径与是否已存在。它不解码影片，也不证明媒体或已有包有效。
- create 在 outputs/wsdata 下写入私有临时目录，校验后原子发布。目录内的最终包不可覆盖。工程或选定 MP4 的文件版本在处理期间变化时拒绝发布。相同输入再次归档会完整复核并返回 reused。已损坏的同名包会报错，需先隔离留证。不要把同一个媒体的 640 档与 960 档计成两个创意版本。
- verify 不需要打开原工程，在当前工作区内检查包成员、字节数、SHA-256、结构关系和代理的实际帧数、像素格式、画布与相对呈现时间序列。验证失败退出码为 1。摘要用于发现损坏，不提供来源鉴别。
- 命令只回显计数和状态，不展示原文。unredacted 为真表示完整本地包。videoSource 区分 timeline 与 delivery。包标识区分工程、原文、归档模式、渲染依赖的文件版本或指定视频内容、代理档位。审阅更新可触发新包，内层 snapshot 仍代表工程状态。

## 外网工作站

**从 Git 更新即可使用。** 更新 `main` 后重新启动 Studio。在「项目库」或「设置」点击「WsData 归档并自动上传」即可开启，无需再次确认。无需安装包、SSH、私钥或团队登记文件。首次开启会立即登记并扫描，此后每次启动自动执行。点击「暂停上传」会停止新扫描和后台投递，当前已开始的传输可能完成。暂停不删除已收件，仍可手动执行单包上传。普通公开克隆在首次启用前不会自动打包项目或向公网登记。

公开登记设备使用随机生成的本机密钥。接收端将包放入 `~/WsData/inbox/public/<设备编号>/`，与内部发放的设备、管理端及其他公开设备分开。公开登记不能证明上传者的身份，请按外部文件处理。接收端须显式创建 `devices/public-enrollment` 才会开放登记，移走该标记可同时停止公开登记和公开设备上传。若要单独停用某个身份，使用下文的 block 操作。

### 可选的内部发放方式

**团队首次更新**。所有工作站可共用一份内部更新脚本。先退出 Studio，将 `WsData-Team-WsMotion.cmd` 放在含 `.venv` 的 WsMotion 根目录并运行。脚本检查仓库及分支，执行 `git pull --ff-only origin main`，成功后启用自动登记。脚本包含团队登记凭证，请勿公开、提交或留在共享目录。后续正常更新即可，无需再次运行。普通公开克隆不会因更新自动向团队提交工程。

无法拉取 Git 的工作区可使用团队 ZIP。将 ZIP 直接解压到 WsMotion 根目录，运行 `WsData-WsMotion.cmd`。脚本检查客户端版本，将旧文件备份到 `.motionforge/wsdata-backup-*`，启用自动登记和启动扫描。此方式会修改工作区源文件，优先采用 Git 更新。

首次启动 Studio 自动用团队登记凭证注册本机随机生成的设备密钥摘要。成功后移除本机登记文件，只留下 `.motionforge/wsdata/device.key`。登记中断会保留同一设备身份继续重试。无需安装 SSH 或组网软件。客户端只向 `https://data.wsstudio.cc/wsdata/v1/` 上传，HTTPS 故障时不会降级为 SSH。未启用 HTTPS 的旧工作区继续使用原有的 SFTP 补传行为。不要把已注册工作区的 `.motionforge` 复制给另一台电脑。

### 启动扫描与管理

**配对即开启自动归档。** 每次 Studio 服务进程启动会在后台处理每个工程组最近保存的一个版本，包含草稿。按主版本和各命名版工程文件的修改时间比较，完全同时时优先主版本。排除已删除版本、模板、验收样例。默认完整包包含未脱敏文字、画面和专业参数。若缺少媒体或没有可渲染画面，会尝试仅结构归档并登记原因。遇到同一快照的仅本地包时跳过自动打包。已发布的旧包仍按原队列规则补传。重复打开同一服务的浏览器页面不触发扫描。

- `wsdata latest` 只预览各工程的选择，不生成、不上传。用 `wsdata status` 核对主机、启动策略、上次扫描的逐工程记录及各包回执。只有 `verified` 代表远端回读摘要已通过。
- HTTPS 每块最多 4 MiB，单包最多 2 GiB。中断后按设备和文件摘要继续传输。接收服务只允许上传，不能列出、下载或覆盖已有包。服务器校验标识与基本清单并对正式文件重新计算 SHA-256，完整内容检查由客户端完成。
- 管理机从根目录运行 `.venv\Scripts\python.exe scripts/wsdata_device.py team WsMotion` 可生成一份团队包。发放文件位于 Git 忽略的 `.motionforge/wsdata-devices/`。每次新发一批使用新名称。用同一脚本的 `close WsMotion` 关闭这批新登记，已登记设备仍可上传。用 `block <wsdata status 中的 16 位 device>` 停用某个身份。持有有效团队包的人仍可重新登记，发现泄露时应关闭该批登记。收件端最多登记 1000 个身份，包含停用的身份。
- 管理端通过 `updater WsMotion` 为已有团队生成首次更新脚本，保存到 Git 忽略的 `outputs/`。接收端 Docker Compose 通过本机 `.env` 设置 `WS_UID`、`WS_GID`、`WS_TUNNEL_NETWORK`，挂载 devices 只读目录、registered 登记目录以及 inbox 和 checks 两个收件目录。可在外网检查 [健康状态](https://data.wsstudio.cc/wsdata/v1/health)。

## 后台上传到 Mac mini

create 新建或复用本地包后即返回，无需等网络传输。结构包和指定交付视频的包同样默认上传。每次 Studio 服务启动时，后台检查 `outputs/wsdata/` 直属的正式归档包，即使旧包从未入队，也会核对并补传。只处理文件名符合 `pkg_<32位小写十六进制编号>.wsdata` 的普通文件，上传前校验包内容、编号及摘要。已有远端同名包会先回读比对。打开、保存、导出工程不会自动打包。

`--local-only` 将包单独保存在 `outputs/wsdata/local/`，启动检查跳过所有子目录。此选项不会撤销此前已发布到上级目录的归档。旧版放在上级目录的包也在检查范围内。plan、verify、video、compare 和 status 均不联网。

- `upload.state` 为 `queued` 表示已在本机排队。通过 `wsdata status` 读取本机记录，只有 `verified` 表示远端曾回读通过。同一编号及摘要已核验时复用回执。如需重新检查远端文件，使用下方单包命令。
- 队列与回执在 `.motionforge/wsdata/`。断网时标为 `retry`，间隔 15 秒、60 秒各重试一次。后台进程启动失败或重试耗尽时保留记录。下次启动 Studio 或提交新的上传任务时继续处理。启动时也会复查失败包，只有与原摘要相符的文件才会重新入队。
- `failed` 表示需要处理，例如包缺失、内容变化、同编号冲突或队列不可写。核对后可再次执行 create。离线和上传失败不影响已发布的本地包。归档返回的 `ok` 表示本地归档成功，上传结果另看回执。

未配对的管理机使用本机 OpenSSH 的 macmini-ts 连接和既有主机密钥。Mac 端使用已有的 SFTP 服务，无需 Codex、额外端口、收件进程或任务台账户。不要将管理端的 SSH 私钥分发给员工端。

## 手动复核与连通测试

~~~powershell
$py = ".venv\Scripts\python.exe"
& $py -m motionforge wsdata upload "<合成测试包路径>" --to macmini-ts --check
& $py -m motionforge wsdata upload "<指定的正式归档包路径>" --to macmini-ts
~~~

两条命令分别指向远端 SSH 账户的 ~/WsData/checks 和 ~/WsData/inbox。--check 仍会真实传输，未提供自动脱敏。只用合成资料做连通测试。完整包有原始文字和画面，传输使用 SFTP，落盘仍是未加密 ZIP。远端目录已设为 0700，上传文件为 0600。

命令先在本地校验独立副本，目标名来自严格检查后的包 ID，忽略本地文件名。管理机使用 SFTP 时，在远端目录内以随机临时名上传，下载回读并核对长度与 SHA-256。通过后用不覆盖的硬链接发布、再次读取正式文件，移除本次临时文件。首次成功返回 uploaded；相同包再次执行会回读后返回 reused。已有同编号不同内容时停止，原文件不变。连接中断时重试相同命令。SFTP 没有断点续传，首次传输需要一次上传和两次下载。远端断连可能留下 .part，不能将其算作已收件。

验收中仅使用合成 v3 测试包，含 72 帧测试画面、合成提示词和来源拼图。14,801,900 字节，Mac 端独立摘要和 ZIP 校验均通过。重复提交复用同一文件。冲突与中断通过本地模拟测试。

## 内容和限制

| 成员 | 当前实现 |
|---|---|
| manifest.json | 包标识、快照、各成员长度与摘要、可选代理的帧数与相对时间戳摘要 |
| evidence.json | v3 的编码数据摘要、逐片段来源链与歧义、声画时间差、分轨音量变化、验收依据和缺失记录 |
| sources/*.webp | v3 中已用视频对应的原素材采样。按源资产去重。多候选歧义时只用已知的时间线来源 |
| snapshot.json | [1.0 核心契约](snapshot.schema.json)，素材派生、分镜、候选、实际选中、主合成使用实例、专业事实和缺失项 |
| parameters.json | parameters_v1。图层顺序、层级与子合成、变换和缓动曲线、时间重映射、部分调色及效果数字参数、遮罩数量、音轨位置和增益、三维相机灯光及对象参数。时间以原工程秒计，角度和数值沿用原工程 |
| professional.json | 完整包独有。按镜头和候选保留画面、声音、参考素材的 prompt、model、provider。逐帧意见按 ID、修订、帧号、文本、状态合并完全相同的记录，保留 current 和 rounds。未绑定时间的聊天导入、对话回复、附件不入包 |
| media/*.mp4 | 默认用 Skia 渲染整个时间线。长边 960 或 640，保持比例、取偶数、不放大，H.264 CRF 23。挂靠快照，不虚构交付记录。指定 MP4 时只算同目录交付物，不推断已验收 |

核心 JSON 与参数扩展在 ZIP 内使用 DEFLATE，各 JSON 最多 64 MiB。结构包保持 wsdata_local_1，完整包现为 wsdata_local_3，可回读 v1、v2，核心契约仍为 1.0。专业原文逐字保存，原文中出现的姓名、客户信息、路径等也会保留。文件未加密。工程改名或跨工作区迁移后需另行核对。

主时间轴以工程帧记录，源映射用工程秒换算的微秒。复杂映射保留可提取的曲线并标注未知。未自动判断叠层可见性或客户验收。原片、外部 AE 工程、原音轨与工程全文均不在包内。时间线依赖以文件标识、修改时间和大小判变，保留全部属性的原地替换可能漏检。缺失源或空画面报错，不静默退回结构包。启用了神经增强调整时使用已渲染 MP4。

只支持单视频流、方形像素、固定分辨率的普通 SDR MP4。发现旋转、PQ/HLG、透明像素或帧时点异常则停止。未对全部特殊色彩元数据、尾帧显示持续时间或主观视觉质量做保证。选择该版本交付物之前，应独立核对其可归档范围。

## v3 研究证据

1. 取样分母为主合成中启用且在工程范围内的视频使用实例，嵌套合成内部、遮挡、实际交付可见性另计。对指定版本内的普通本地 MP4、M4V、MOV 建立视频流索引。使用解码顺序下的编码参数、宽高、编码包长度与内容计算 SHA-256，忽略时间戳、封装元数据和音轨。可识别仅变更封装或时间戳的副本。不能证明同一时间位置、同一音频、实际创作意图或客户采用。重新编码后无工程派生记录时保留未知。
2. 按 evidence.links 的 placement 对应 snapshot.placements；chain 按使用资产至声明源的顺序排列；aliases 表示相同编码数据。takes 引用 professional.prompts 的 take。唯一命中为 direct、declared_source 或 video_packets。多个不同候选一律标为 ambiguous，零命中为 unresolved。计数同时列出 traced 和 uniqueTakes，重复入片只增加前者。verify 会用包内摘要、引用和工程关系重算，不能替代对已丢失外部文件的核查。
3. source_sample 对应 grids 的 asset，按 sources/<asset>.webp 取样。按解码帧序均分最多 9 个位置，ticks_us 为距源首帧的微秒，包含未采用头尾。未知帧数、缺源、旋转或不支持的流记录在 missing_grids。首次生成需要读取工程内视频编码数据和解码源片，复用依赖本地文件版本。原片段可能包含交付物之外的内容，应按原始素材范围管理。
4. audio.events 按 parameters.audio 下标引用已启用轨道。解码为单声道 8 kHz，按源起点划分 50 ms 窗口，截取与取用范围相交的窗口，仅保存整数 RMS dBFS，底限 −90。测量在增益、淡化和混音前，非成片响度。不可读取的音频保留 null。offsets 是各视频起点与最近启用 SFX 起点的帧差，负值表示声音先行。音轨起点与节拍或真实动作落点不能混用。
5. 默认 outcome 始终为 unknown。已有正式依据时可在 plan/create 传 --outcome internal_pass、approved、rejected 或 published，配套 --evidence-id 指向已有凭据。证据编号须为小写字母开头的 2–48 位小写字母、数字或下划线。仅记录声明，未连接任务台，不自动验证编号或将导出等同于验收。
6. compare 校验两个同作品包，按稳定使用实例 ID 报告范围、源映射变化和新增删除。若两边都是时间线代理，在各自区间的 10%、50%、90% 读取合成画面，比较 96×54 RGB 平均绝对差及对应帧号。仅用于定位变化，不能证明改动原因、内容对齐或画面变好。外部交付或无视频时仅比较结构。输出不含提示词原文。

## 验证记录

v3 实片回归使用同一份 80 秒、24 fps 工程。53 条原文，11 个主合成视频使用实例中 10 个匹配 9 个不同候选。余下 1 个可追溯至导入媒体，但没有关联提示词。10 张拼图共 90 个源时间点，18 条音量曲线。旧完整包 14,619,485 字节，新包 15,153,216 字节。同一时间线的新旧包 12 个使用实例（含图片）共 36 对采样帧，最大 RGB 平均绝对差为 0。以上是一个案例的实测，不能外推为团队采用率。

初期 [容量试验](pilot.md) 是 12 组 34 版。组件验收时目录已有 13 组 38 版，两次计数不能混用。38 份在临时目录逐包生成并回读，合计 386,336 字节，含 2,425 个资产条目、495 行分镜和 856 个主合成使用实例。另用 6 秒、60 fps 实片验证 960×540 无声代理，360 帧全部通过。该临时试验不代表已对所有工程长期归档。命令链单独验证过结构包创建、验包和重用。

~~~powershell
.venv\Scripts\python.exe -B docs/engineering/wsdata/test_contract.py
.venv\Scripts\python.exe -B -m unittest discover -s tests -p 'test_wsdata*.py'
.venv\Scripts\python.exe -B -m unittest discover -s tests -p test_workspace_agent.py
~~~

单元测试使用本仓库临时夹具，覆盖命名版本、回收目录、关键帧、三维、变速、变帧率、无效媒体、冲突、损坏、重复执行和路径限制。后台传输测试模拟 SFTP，覆盖入队、仅本地、断网恢复、回执复用和排队后文件被替换等情况。
