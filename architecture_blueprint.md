# 本地视频与动效新底座《系统架构与施工蓝图》（定稿 · 跨 Agent 施工版）

> **定位**：面向多 Coding Agent（Antigravity / Codex / DSH）无缝接力、纯本地文本驱动的确定性 2D 动效与混合媒体合成工作区（暂定代号 **`MotionForge`**）。  
> **核心理念**：用 **`spec.json` 单一事实源（Single Source of Truth）** 同时驱动 **Skia 确定性渲染器**、**零构建网页微调壳** 与 **After Effects 原生编译器**，彻底告别浏览器逐帧截图与专有 MCP 托管状态机。

---

## 0. 已拍板核心决策与跨 Agent 施工交接表（必读）

本蓝图已获用户确认定稿，下游施工 Agent **不得推翻以下架构决策**，直接按 Phase 0 → Phase 5 顺序分阶段实施与验收：

| 决策项 | 定稿结论 | 强约束 |
| --- | --- | --- |
| **长期研发方向** | **增强能力，保留自主判断** | 平台提供可复核的事实、按需调用的专业经验和可自由组合的执行工具。Agent 在用户目标与授权范围内自主选择创作方法。为当前模型提供的辅助应允许未来更强的 Agent 跳过、替换或重新组合。见 [研发与验收](AGENT-WORKFLOWS.md#token-极简与-agent-优先)。 |
| **交互分工** | **主 Agent，轻用户** | Studio 和所有插件共用。Agent 负责执行与验证，依据用户实际任务自主决定哪些操作值得常驻、按需出现或由 Agent 完成。开发与验收见 [Agent 优先](AGENT-WORKFLOWS.md#token-极简与-agent-优先)。 |
| **技术栈与去 Node.js** | **100% 纯 Python 3.11 底座 + 零构建原生前端** | **彻底去除 Node.js / npm 依赖**（无 `package.json`、无 `node_modules`、无 Vite/Webpack）；除 AE 内部脚本引擎必需的 ExtendScript (`build.jsx`) 外，`AfterFX.exe -r`、`aerender.exe` 调度与 8 点 SSIM 对帧全部用纯 Python 实现。 |
| **中文字体排版策略** | **双轨确定性排版** | 设计稿 1:1 复刻直用逐行/逐字坐标；自由排版/网页改字使用自研轻量 `TextShaper`（`uharfbuzz` + `fontTools` + 字体回退链 + `cmap` 缺字检测），不强依赖不稳定的 `SkParagraph`。 |
| **网页预览与交互模式** | **AE 式 RAM Preview + 原生 SVG Gizmo** | 拖拽单帧走 WS 二进制帧（`0.5x` 拖拽 / `1.0x` 停手补帧）+ 客户端 60fps SVG Gizmo；动态播放采用 `0.5x` 帧缓冲 + 浏览器 WebAudio 同步播 BGM/SFX，不做实时音视频流媒体编码。 |
| **原生导 AE 路线** | **`spec.json → spec2ae.py → 复用 build.jsx`** | 彻底砍掉旧 `hf2ae` 的 Chrome 采样与 RDP 曲线逆向拟合模块，直接由 Python 编译出 `manifest.json` 复用已打磨的 AE 25 中文版 `build.jsx`。 |
| **新工作区边界** | **新建独立工作区目录** | 建议建在 `F:\LiuCan\AI\DSH\openmotion-suite\MotionForgeWork\`（或用户指定的空目录）；**旧工作区与上游源码目录一律只读**，仅拷贝迁移需要的脚本与提纯数据，严禁修改旧目录文件。 |

### 本机实测基线与只读源路径（省去重复探测）

- **OS / Shell**：Windows 10/11 + PowerShell（**铁律**：多行 Python 必须落盘 `.py` 执行；严禁 pwsh 管道改写 UTF-8 中文文件；所有文件读写与子进程显式 `encoding="utf-8"`）。
- **Python**：`Python 3.11.9`（`C:\Users\A\AppData\Local\Programs\Python\Python311\python.exe`）。
  - **已安装**：`PIL 12.3.0`、`numpy 2.4.6`、`cv2 5.0.0`、`fontTools 4.68.0`、`fitz (PyMuPDF) 1.28.0`。
  - **待安装（Phase 0）**：`skia-python`、`av`（PyAV）、`fastapi`、`uvicorn[standard]`、`uharfbuzz`、`pydantic`、`websockets`（建议使用独立 `.venv` 管理）。
- **FFmpeg**：已安装 `FFmpeg 9.0-full`（PATH 可直接调用 `ffmpeg` / `ffprobe`）。
- **旧资产只读源路径**：
  - `.ai` 提取核心：`F:\LiuCan\AI\DSH\openmotion-suite\OpenMotionWork\tasks\_reference\tools\ai-extract\`（重点迁移 `lib/{aicache,bgrender,bgclean,fonts,geometry,pagespec,pixels,vfont,native_export,compare_page,verify_mp4}.py`）
  - PDF 提取与校验：`F:\LiuCan\AI\DSH\openmotion-suite\OpenMotionWork\tasks\_reference\pdf-poster\`（`pdf2assets.py`、`verify_frames.py`、`PITFALLS.md`）
  - PSD / 分层 / 拼贴工具：`F:\LiuCan\AI\DSH\openmotion-suite\OpenMotionWork\tasks\_reference\tools\`（`psd_layers.py`、`layer_decomp.py`、`collage_border.py`）
  - AE 原生构建脚本与映射规范：`F:\LiuCan\AI\DSH\openmotion-suite\OpenMotionWork\tasks\_reference\hf2ae\`（重点迁移 `scripts/ae/build.jsx`，参考 `references/ae-native-mapping.md` 与 `scripts/lib/{ae.mjs,verify.mjs}` 的 AE 25 中文版渲染模板和路径规避逻辑重写为纯 Python）
  - 即梦视频底图管线：`F:\LiuCan\AI\DSH\openmotion-suite\OpenMotionWork\tasks\_reference\dsh-worker\video_backgrounds.py`
  - 上游 OpenMotion 配方与分镜库（只读抽取）：`F:\LiuCan\AI\DSH\openmotion-suite\OpenMotion\library\`（104 份 `skills/*/SKILL.md` + 287 份 `templates/catalog/motion-*/`）

---

## 一、架构审视与风险预警（先泼冷水，再定取舍）

总体判断：**`Python (skia-python + FFmpeg) + 极简本地网页壳 + 原生导 AE` 是完全正确且契合你业务形态的路线**。你本机已就位 `Python 3.11.9`、`PIL 12.3`、`numpy 2.4.6`、`cv2 5.0`、`fontTools 4.68`、`PyMuPDF 1.28` 和 `FFmpeg 9.0-full`，且旧工作区沉淀的 `ai-extract`、`pdf2assets.py`、`verify_mp4.py` 与 `hf2ae/scripts/ae/build.jsx` 具备极高复用价值。

但在写第一行代码前，必须正视并兜底以下 **6 个硬技术暗坑**：

### 风险 1：`skia-python` 的文本排版能力边界（最高风险）
- **现实痛点**：`skia-python` 的基础 `Canvas.drawString()` / `TextBlob` 仅负责“把给定字形画在给定坐标”，**不包含**自动换行、中英混排自动字体回退（Font Fallback）、字间距（tracking）精算与标点避头尾；而且 Windows 上的 `skia-python` 预编译 wheel 历史上常**未编入 `skia.textlayout`（SkParagraph）** 或缺乏完整可变字体轴接口。
- **务实取舍（双轨排版引擎）**：
  1. **设计稿 1:1 复刻模式（`.ai` / PDF）**：直接消费 `pages.spec.json` 和 `pdf2assets.py` 产出的逐行/逐字精确 `baseline + x + glyph` 坐标，Skia 只负责按矩阵直绘，**精度 `< 0.5px`**，天然支持 `hscale/vscale` 非等比缩放与斜切。
  2. **通用动态文本 / 网页改字模式**：在渲染内核中自研一个约 250 行的确定性 `TextShaper`（基于 `uharfbuzz` 或已装的 `fontTools` 读真实 `hmtx` advance + `cmap` 覆盖检测 + 多字体回退链），支持显式换行/定宽折行、字距、行高、对齐以及**逐字/逐词拆块（用于 stagger 动效与网页点击命中框）**。不依赖 `SkParagraph` 黑盒，反而更容易与 AE 保持一致。
  3. **可变字体（VF）**：Phase 0 先实测 `skia.Typeface.makeClone(FontArguments)` 能否在当前 wheel 中生效；若不支持，则在全局字体缓存目录里按 `(font_sha256, wght)` **离线单次静态实例化并缓存**，永不在单次渲染循环中重复实例（规避之前 15 分钟耗时惨案）。

### 风险 2：PyAV 解码动态视频底图的“随机拖拽卡顿”
- **现实痛点**：即梦 Seedance 2.0 产出的 1080p/2K 视频常为长 GOP H.264/H.265（含 B 帧）。**顺序导出时** PyAV 解码极快（100–250 fps），但**网页端拖播放头（Scrubbing）时**频繁 `seek()` 会触发回溯重解整个 GOP，单帧延迟飙到 200–800ms。
- **务实取舍（双路径解码 + 代理帧策略）**：
  - **高清导出通道**：每个视频图层维护独立的顺序 `PyAV` 解码流，线性推进零回溯；若涉及变速/循环/倒放，只在必要时触发轻量分段缓冲。
  - **交互预览通道**：导入视频底图时按需后台生成一份轻量化预览代理（如长边 `960px`、全关键帧 `-g 1` 或短 GOP `-g 5` 的 MJPEG/H.264 Proxy，存入任务 `.cache/proxy/`，不污染交付目录），配合后端 LRU 内存帧缓存（最近 120 帧），保证任意拖拽 `< 25ms` 出帧。

### 风险 3：透明通道（Alpha）预乘色差与黑边问题
- **现实痛点**：Skia 内部默认 `kPremul_AlphaType`（预乘 Alpha）。如果直接把预乘 RGBA 字节流通过管道塞给 FFmpeg 编 `ProRes 4444 (yuva444p10le)` 或 `WebM VP9 (yuva420p)`，半透明发光或羽化边缘会出现明显黑边。
- **务实取舍**：普通 MP4 导出保持 `kPremul` 在不透明画布上合成；**凡勾选透明通道导出（`alpha: true`）**，出帧读取像素时强制 `image.tobytes(colorType=kRGBA_8888, alphaType=kUnpremul_AlphaType)` 转直通 Alpha（Straight Alpha）再进 FFmpeg 管道，并在 Phase 1 用半透明渐层做自动验收测试。

### 风险 4：Skia 与 After Effects 的“视觉一致性”边界
- **现实痛点**：试图在 Skia 里实现 100% 全部 AE 特效，或在 AE 里脚本还原 100% 任意 Skia Shader，都会掉入无底洞（例如 AE 脚本根本**无法设置**原生矢量渐变色标 `ADBE Vector Grad Colors`，且不同引擎的模糊半径、文字自动折行算法存在天然差异）。
- **务实取舍（公共原语白名单 + 显式降级契约）**：
  - 定义一套 **Skia ↔ AE 1:1 数学等价的核心原语白名单**：2D 变换（含非等比 Scale / Skew / 2D 静态基矩阵）、Opacity、父子级（Parenting）、预合成 + 连续栅格化、稀疏 Cubic-Bezier / Elastic / Bounce 缓动、SVG 路径 + `Trim Paths` + 虚线、原生可编辑文字 + 逐字交错 + 倾斜扫光遮罩（`Shimmer`）、2 色渐变（AE `ADBE Ramp`）、基础模糊/阴影/色相饱和度、分轨音频。
  - **超出白名单的效果**：多色复杂渐变或自定义滤镜允许标记 `aeFallback: "bake_png"`（由 Skia 离屏烘焙高分透明贴图进 AE）；而真 3D 摄像机、商业级发光插件等则写在 `aeOnlyHints` 备注里，由设计师在导出的 `.aep` 中直接精修。
  - **多行文字对齐**：需要 1:1 复刻设计稿时，在 `spec.json` 中显式包含 `\n` 换行符或拆行建模，避免 Skia 与 AE 折行点不一致。

### 风险 5：网页壳实时播放 vs. 交互延迟的工程取舍
- **现实痛点**：如果试图用 Python 后端实时渲染 1920×1080@30fps 并同步推流多轨音视频给浏览器，会陷入音画同步、编码延迟与 WebRTC/HLS 复杂泥潭。
- **务实取舍（AE 式 RAM Preview + 服务端渲染/前端 Gizmo 叠加）**：
  - **单帧拖拽与编辑**：底层 `<canvas>` 展示 Skia 渲染的压缩预览帧（拖动时降到 `0.5x` 分辨率 JPEG，约 10–20ms；松手后 150ms 自动补 `1.0x` 无损帧）；顶层 `<svg>` 根据后端下发的精准 OBB 命中框（4 顶点 + 锚点）在浏览器本地 **60fps 零延迟** 完成选框、拖拽、缩放、旋转、双击改字。
  - **动态预览播放**：采用 **AE 同款 RAM Preview**——点播放时，后端以 `0.5x` 分辨率极速连渲当前片段推入浏览器帧池（6 秒 30fps 共 180 帧 JPEG ≈ 6–10MB，1–2 秒即可缓冲完毕），浏览器侧用 `requestAnimationFrame` + **WebAudio API**（直接加载 BGM 与各段 SFX 干声精准调度播放）实现 **绝对丝滑的 30fps 音画同步回放**！

### 风险 6：Windows 平台多进程、文件锁与中文字库暗坑
- **文件锁与并发**：单条 6 秒片 Skia CPU 直出仅需 **2–5 秒**，无需片内多进程拆段；几十条片子的批量导出采用 **片级进程池（2–4 Worker）**，且输出先写 `.tmp.mp4` 完成后原子重命名，彻底消灭 `ERR_NO_BUFFER_SPACE` 与 `EPERM`。
- **子集字体改新字变豆腐块**：建立 `FontRegistry` 双层映射机制（详见第 2.4 节），明确区分“原样复刻子集字体”与“完整可编辑字体”，网页改字或 Agent 改文案触及子集缺字时自动告警并切换完整字库。
- **PowerShell 编码红线**：延续“所有多行 Python 逻辑落盘 `.py` 文件、严禁 pwsh 管道重写 UTF-8 文件、进程调用显式指定 `encoding='utf-8'`”的铁律，全部 CLI 工具内置 `PYTHONUTF8=1` 防护。

---

## 二、完整系统架构与施工蓝图

### 2.1 整体架构图

```mermaid
flowchart TB
    subgraph Agents["多 Agent 接力层 (Antigravity / Codex / DSH)"]
        A1["读 AGENTS.md + TASKS.md + task/00-brief.md"]
        A2["查本地灵感库 (104 配方 / 287 分镜)"]
        A3["调用纯本地 CLI (python -m motionforge ...)"]
    end

    subgraph Extractors["上游资产提取层 (复用旧工作区成熟脚本)"]
        E1["ai-extract (.ai → pages.spec.json + bg.png)"]
        E2["pdf2assets.py (PDF → matrix + trace + 修复字库)"]
        E3["psd_layers.py / layer_decomp.py"]
        E4["即梦 Seedance / 外部音频 SFX"]
    end

    subgraph SOT["任务自包含目录 tasks/<taskId>/project/"]
        SPEC["spec.json (唯一文本真源)"]
        ASSETS["assets/ (图/视频/音频/完整字体)"]
    end

    subgraph Core["MotionForge Python 核心引擎"]
        VAL["Schema 校验 + 字体覆盖体检"]
        EVAL["Timeline 求值器 (稀疏曲线/父子变换/Trim/TextShaper)"]
        SKIA["Skia 确定性帧渲染器 (Canvas + PyAV)"]
        PIPE["FFmpeg 管道编码器 (MP4 / Alpha ProRes / WebM + 多轨滤镜混音)"]
        VER["verify_mp4.py (全帧解码 + 静止窗防抖 + 参考图比对)"]
    end

    subgraph Web["极简零构建网页壳 (Studio Lite)"]
        API["FastAPI + WebSocket (本地端口 8765)"]
        UI["原生 ES Modules + Gizmo SVG + 时间轴 + RAM Preview"]
    end

    subgraph AE["After Effects 原生导出通道"]
        COMP["spec2ae.py (spec.json → manifest.json + 永久 assets)"]
        JSX["复用 build.jsx (AE 25 中文版原生对象/稀疏关键帧/分轨音频)"]
        AETEST["aerender 实拍 + 8点 SSIM 对帧校验"]
    end

    Agents --> Extractors
    Extractors --> SPEC
    Agents <--> SPEC
    SPEC --> VAL --> EVAL --> SKIA
    SKIA --> PIPE --> VER
    SKIA <--> API <--> UI
    UI -- "鼠标拖拽/双击改字原子写回" --> SPEC
    SPEC --> COMP --> JSX --> AETEST
```

---

### 2.2 推荐新工作区目录树（纯本地文件驱动，零黑盒数据库）

建议与 `OpenMotionWork` 同级新建独立根目录（如 `MotionForgeWork\`），彻底脱离 `.openmotion-home\` 与 `data\`：

```text
MotionForgeWork\
├── AGENTS.md                       # 跨 Agent 唯一总宪法（Antigravity/Codex/DSH 通用）
├── CLAUDE.md / CODEX.md            # 薄入口文件（仅指向 AGENTS.md，防不同宿主漏读）
├── TASKS.md                        # 全局活跃/归档任务总账
├── docs/operations/TASKS.template.md               # 空白台账模板
├── pyproject.toml                  # Python 依赖声明（uv/pip 一键复现）
├── fonts\                          # 工作区级完整中英文字库池 + registry.json（避开子集缺字）
│
├── motionforge\                    # 核心引擎 Python 包（python -m motionforge ...）
│   ├── __main__.py                 # 统一 CLI 入口：render / studio / export-ae / verify / extract / inspire / batch
│   ├── schema\                     # spec.json 强校验（dataclass / pydantic）与版本迁移
│   ├── core\
│   │   ├── easing.py               # cubic-bezier / hold / elastic / bounce / loop（与 AE 数学同源）
│   │   ├── timeline.py             # 帧级求值：父子级联变换、baseMatrix、Trim、动画器展开
│   │   ├── text_shaper.py          # 确定性排版 + cmap 缺字检查 + 字体回退 + 逐字 OBB 计算
│   │   ├── font_registry.py        # 完整字体 / 子集字体 / AE PostScript 名称三方映射
│   │   └── media_video.py          # PyAV 顺序解码器 + 预览代理生成 + LRU 帧缓存
│   ├── renderer\
│   │   ├── skia_engine.py          # Skia 主渲染管线（画布、图层合成、遮罩、Unpremul Alpha）
│   │   ├── layer_drawers.py        # solid / image / video / shape(SVG+Trim) / text(Shimmer) / precomp
│   │   ├── fx.py                   # 公共效果白名单（blur / shadow / glow / tint / shimmer）
│   │   └── hit_test.py             # 为网页壳输出当前帧所有图层的 4 顶点 OBB 与锚点
│   ├── export\
│   │   ├── ffmpeg_pipe.py          # RGBA 管道编码（高码率 H.264 / ProRes4444 / WebM Alpha）
│   │   ├── audio_mix.py            # 多轨 BGM+SFX 编译为 FFmpeg filter_complex
│   │   ├── batch_runner.py         # 片级多进程批导 + 原子落盘 + 汇总质检报告
│   │   └── verify.py               # 迁移整合原 verify_mp4.py + verify_frames.py
│   ├── studio\                     # 极简零构建网页交互壳
│   │   ├── server.py               # FastAPI + WebSocket 服务（静态托管 + 渲染接口 + 原子保存）
│   │   └── web\                    # 零构建纯原生前端（无 npm / 无 Vite）
│   │       ├── index.html
│   │       ├── style.css
│   │       └── js\                 # app.js / ws.js / gizmo.js / timeline.js / inspector.js / ram_player.js
│   ├── ae\                         # 原生导 AE 模块
│   │   ├── spec2ae.py              # 核心编译器：spec.json → manifest.json + 永久 assets
│   │   ├── runner.py               # Python 直调 AfterFX.exe -r 与 aerender.exe（含进程锁检测）
│   │   ├── verify_ae.py            # Skia 渲染帧 vs aerender 实拍帧 8 点 SSIM/PSNR + compare.png
│   │   └── jsx\
│   │       └── build.jsx           # 直接承接已打磨的 hf2ae/scripts/ae/build.jsx（微调去 HF 耦合）
│   └── importers\                  # 设计稿与外部工具适配层（承接旧工作区脚本）
│       ├── ai_extract\             # 迁移原 ai-extract/lib 核心（aicache/bgrender/bgclean/vfont 等）
│       ├── ai2spec.py              # pages.spec.json → spec.json
│       ├── pdf2assets.py           # 迁移原 pdf-poster/pdf2assets.py
│       ├── pdf2spec.py             # matrix.json + trace.json → spec.json
│       ├── psd_layers.py           # 迁移原 tools/psd_layers.py
│       ├── layer_decomp.py         # 迁移原 tools/layer_decomp.py
│       └── video_backgrounds.py    # 迁移原 dsh-worker/video_backgrounds.py（即梦对接）
│
├── knowledge\                      # 从 ../OpenMotion/library/ 提纯的轻量灵感库（纯文本/JSONL）
│   ├── NOTICE.md                   # 上游 Apache-2.0 版权声明
│   ├── recipes\                    # 104 份去 DOM 化的动效风格配方（recipes_index.jsonl + cards/）
│   ├── storyboards\                # 287 份商业参考片分镜节奏索引（storyboards_index.jsonl）
│   └── pitfalls\                   # 迁移原 PITFALLS.md + LESSONS-COLLAGE-MOTION.md
│
└── tasks\                          # 单任务完全自包含目录（一个窗口/项目 = 一个独立文件夹）
    ├── _cache\                     # 全局共享解析缓存（如 .ai SHA256 缓存、VF 实例化缓存）
    ├── _template\                  # 新任务空白模板
    ├── _archive\<YYYY-MM>\         # 归档任务
    └── <YYYYMMDD-HHMM-slug>\       # 示例：20261205-1000-xian-metro-corridor
        ├── 00-brief.md             # 需求原话 + 创作决策 + 跨 Agent 接力日志 + 交付结论
        ├── task.json               # 机器可读状态（status / history / exports / ae_exports）
        ├── 01-ref\                 # 设计稿源文件(.ai/.pdf/.ppt)、参考片、抽帧
        ├── 02-work\                # 任务专属辅助脚本、中间分析产物
        ├── project\                # ★ 工程本体（不再放外部 data/！）
        │   ├── spec.json           # 唯一视频工程协议文件
        │   ├── assets\             # 本工程引用的图/视频/干声音频/字体（相对路径）
        │   └── .cache\             # 临时代理视频与预览缓存（可随时清空）
        └── 04-deliver\             # 最终高码率 MP4、透明通道 MOV、校验报告、after-effects\永久 .aep 包
```

---

### 2.3 核心工程协议 `spec.json` 设计（Version 1.0）

设计目标：**① 人类与 Agent 10 秒读懂；② 零冗余表达设计稿精确矩阵与非等比文字；③ 与 Skia 渲染器和 AE `build.jsx` 共享同一套数学语义。**

```json
{
  "schemaVersion": "1.0",
  "meta": {
    "title": "西安地铁走廊高光演示",
    "designCanvas": { "width": 1080, "height": 1920 },
    "renderCanvas": { "width": 1080, "height": 1920 },
    "fps": 30,
    "duration": 8.0,
    "backgroundColor": "#0F172A",
    "transparent": false,
    "colorSpace": "sRGB"
  },
  "fonts": {
    "title-serif": {
      "family": "SourceHanSerifCN-Bold",
      "file": "assets/fonts/SourceHanSerifCN-Bold.otf",
      "subsetFile": null,
      "aePostScriptName": "SourceHanSerifCN-Bold",
      "fallbacks": ["NotoSansSC-Regular", "Microsoft YaHei"]
    }
  },
  "assets": {
    "bg-vid": { "type": "video", "src": "assets/seedance_bg.mp4", "fps": 24, "duration": 10.0 },
    "polaroid": { "type": "image", "src": "assets/photo_01.png" },
    "bgm-main": { "type": "audio", "src": "assets/bgm.wav" },
    "sfx-whoosh": { "type": "audio", "src": "assets/whoosh.wav" }
  },
  "compositions": {
    "main": {
      "width": 1080,
      "height": 1920,
      "duration": 8.0,
      "layers": [
        {
          "id": "bg-layer",
          "name": "动态底图",
          "type": "video",
          "assetId": "bg-vid",
          "in": 0.0,
          "out": 8.0,
          "mediaStart": 0.5,
          "loop": false,
          "fit": "cover",
          "transform": { "x": 540, "y": 960, "anchor": [540, 960], "scale": [100, 100], "opacity": 100 }
        },
        {
          "id": "photo-card",
          "name": "相纸斜切贴图",
          "type": "image",
          "assetId": "polaroid",
          "parent": null,
          "in": 0.2,
          "out": 8.0,
          "baseMatrix": [0.984, 0.173, -0.120, 0.992, 0, 0],
          "transform": {
            "anchor": [320, 240],
            "x": 540,
            "y": {
              "k": [
                { "t": 0.2, "v": 2200, "ease": "cubic(0.22, 1, 0.36, 1)" },
                { "t": 1.1, "v": 780 }
              ]
            },
            "scale": [100, 100],
            "rotation": {
              "k": [
                { "t": 0.2, "v": -12, "ease": "elastic(1.0, 0.5)" },
                { "t": 1.0, "v": 0 }
              ]
            },
            "opacity": 100
          },
          "effects": [
            { "type": "drop_shadow", "color": "#000000", "opacity": 0.35, "angle": 135, "distance": 16, "blur": 24 }
          ]
        },
        {
          "id": "metro-line-2",
          "name": "地铁2号线路径生长",
          "type": "shape",
          "in": 0.8,
          "out": 8.0,
          "path": "M 180 1500 C 260 1200, 520 980, 860 420",
          "stroke": {
            "color": "#EF4444",
            "width": 10,
            "cap": "round",
            "join": "round",
            "dash": [18, 10]
          },
          "trim": {
            "start": 0,
            "end": {
              "k": [
                { "t": 0.8, "v": 0, "ease": "cubic(0.4, 0, 0.2, 1)" },
                { "t": 2.4, "v": 100 }
              ]
            },
            "offset": 0
          },
          "transform": { "x": 0, "y": 0, "anchor": [0, 0], "opacity": 100 }
        },
        {
          "id": "hero-title",
          "name": "主标题-含非等比缩放与扫光",
          "type": "text",
          "in": 1.2,
          "out": 8.0,
          "text": "长安中轴\n时代走廊",
          "fontId": "title-serif",
          "fontSize": 92,
          "fontWeight": 700,
          "letterSpacing": 4,
          "lineHeight": 1.22,
          "align": "center",
          "fill": "#F8FAFC",
          "glyphScale": [0.92, 1.0],
          "textAnimator": {
            "by": "char",
            "stagger": 0.045,
            "duration": 0.32,
            "ease": "cubic(0.22, 1, 0.36, 1)",
            "from": { "y": 28, "opacity": 0 }
          },
          "shimmer": {
            "enabled": true,
            "angle": 25,
            "width": 180,
            "color": "#FFF6D1",
            "opacity": 0.85,
            "progress": {
              "k": [
                { "t": 2.2, "v": -0.3, "ease": "cubic(0.45, 0, 0.55, 1)" },
                { "t": 3.4, "v": 1.3 }
              ]
            }
          },
          "transform": { "x": 540, "y": 320, "anchor": [0, 0], "opacity": 100 }
        }
      ]
    }
  },
  "audio": {
    "tracks": [
      {
        "id": "bgm-1",
        "group": "BGM",
        "assetId": "bgm-main",
        "start": 0.0,
        "dur": 8.0,
        "mediaStart": 0.0,
        "gainDb": -4.0,
        "fadeIn": 0.3,
        "fadeOut": 1.0,
        "enabled": true,
        "comment": "主配乐"
      },
      {
        "id": "sfx-1",
        "group": "SFX",
        "assetId": "sfx-whoosh",
        "start": 0.2,
        "dur": 0.5,
        "mediaStart": 0.0,
        "gainDb": -2.0,
        "enabled": true,
        "comment": "相纸入场风声"
      }
    ]
  }
}
```

#### 协议里的 5 处关键工程设计
1. **`designCanvas` vs `renderCanvas` 分离**：设计稿提取时全用原始坐标（如 PDF pt 或 `.ai` 1920 基准），导出时改 `renderCanvas` 即可全矢量等比缩放渲染（支持一键切 1080p / 2K / 4K）。
2. **`baseMatrix` 与 `transform` 分离**：外层 `transform` 给关键帧动效和网页拖拽手柄使用，内层 `baseMatrix` 永久忠实承载 PDF/`.ai` 的斜切与镜像矩阵，互相永不打架。
3. **`fontSize` 与 `glyphScale: [hscale, vscale]` 分离**：精准复刻平面设计常见的横向压扁/纵向拉长字形，同时在网页改字和 AE 导出（映射到 AE Text 的横向/纵向缩放或图层 Scale）中完全保留。
4. **支持 `precomp` 图层类型 + `collapse: true`**：多页 PPT、长卷站点、三分屏模块直接建独立合成，天然兼容 AE 预合成拆分与连续栅格化。
5. **所有时间单位统一为秒（`float`），坐标系统一为左上角原点（px）**：与人类直觉、AE 坐标系、Skia 坐标系完全一致，彻底告别 DOM `margin/flex/baseline` 换算误差。

---

### 2.4 中文字体治理与防豆腐块机制

在 `fonts/registry.json` 中建立全局字体台账，解决“PDF 子集字体缺字”与“Skia ↔ AE 字体名称不一致”两大历史痛点：

| 场景 | 处理策略 |
| --- | --- |
| **1:1 复刻未改字（如 PDF 抽取）** | 允许使用修复后的子集字体（`pdf2assets.py` 已修 `cmap` + `post` + 纯 ASCII 族名）保真还原，但在 `fonts[id]` 中同时标注其对应的完整字体名（若系统或 `fonts/` 池内已存在）。 |
| **用户/Agent 修改了文案** | 引擎 `FontRegistry.check_coverage(fontId, text)` 逐字符检查 `cmap`：只要发现任意缺字，**立即自动升级切换**至该字体的完整本地 `.ttf/.otf`；若未配置完整版，则按 `fallbacks`（如思源黑体/思源宋体/微软雅黑）逐字回退，并在网页端和 CLI 输出显眼黄色警告（绝不静默渲染豆腐块）。 |
| **导出 AE 工程** | `spec2ae.py` 校验 `aePostScriptName` 是否存在于 Windows 系统字体注册表（`HKLM\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts`，即“为所有用户安装”）；若缺失则给出精确安装清单与衬线/无衬线安全回退名，复用原 `hf2ae/scripts/lib/fonts.mjs` 的检测逻辑。 |

---

### 2.5 极简网页交互壳（Studio Lite）前后端极简接口

前端坚持 **Zero-Build（零打包、零 `node_modules`、直接浏览器加载原生 ESM）**，整个 UI 代码控制在 ~1,500 行以内，分为 4 个区域：**顶部工具栏（分辨率/导出/撤销重做/保存状态）+ 中央画布与 SVG Gizmo 覆盖层 + 右侧属性检查器（含双击原地文字编辑）+ 底部极简时间轴（播放头、图层条、关键帧菱形拖拽）**。

#### 极简 API 契约（仅 6 个接口 + 1 条 WebSocket）

| 通道 | 路径 / 事件 | 职责 |
| --- | --- | --- |
| `GET` | `/api/project` | 获取当前 `spec.json`、工程路径、字体覆盖检查结果与资产元信息 |
| `POST` | `/api/spec/patch` | 应用结构化 JSON Patch（拖位置、调时间、改字），写入内存状态 + Undo 栈，按需防抖落盘（原子写 `.tmp` → `os.replace`） |
| `POST` | `/api/undo` / `/api/redo` | 触发后端撤销/重做并返回最新 `spec.json` 与重绘帧 |
| `POST` | `/api/export` | 触发后台高清出片（可选 MP4 / Alpha ProRes / WebM / 导 AE），返回 `jobId` |
| `GET` | `/api/export/{jobId}` | 查询导出进度、日志与完成后自动跑完的 `verify_mp4` 质检结果 |
| `WS` | `/ws/viewport` | 双向二进制/JSON 通道：<br>• **上行**：`{ cmd: "seek", t: 1.25, scale: 0.5 }` 或 `{ cmd: "ram_preview", tStart: 0, tEnd: 6.0, scale: 0.5 }` 或拖拽中实时临时预览 `preview_patch`<br>• **下行**：① JSON 帧元数据（`t`, `hitBoxes[]` 含每层 4 顶点坐标、锚点、文字内容）② 紧随其后的二进制 JPEG/PNG 图像字节流 |

> **关键细节**：所有对 `spec.json` 的外部修改（例如你在 Antigravity/Codex 里改完 `spec.json`），后端通过轻量文件 mtime 监控（每 500ms）自动热重载并通过 WebSocket 通知浏览器刷新当前帧——**Agent 改完，浏览器自动变画面，彻底告别 `pack_zip → import → 换链接` 的折磨！**

---

### 2.6 原生无损导出 After Effects 方案（承接并升维 `hf2ae`）

这是新底座相对 OpenMotion 最大的代差优势。过去 `hf2ae` 的笨重之处在于 **前半段（Chrome 采样 30fps → RDP 降采样 → 猜贝塞尔曲线 → 猜父子关系 → 猜遮罩）**；而它的 **后半段（`build.jsx` 842 行 ExtendScript + AE 25 中文版实拍验帧）** 已经非常成熟且经过实战洗礼！

#### 新链路对比
- **旧链路**：`HTML/GSAP → Chrome 逐帧截图采样 → 逆向拟合曲线 → manifest.json → build.jsx → .aep`（慢、易丢语义、常把矢量/文字误烘焙为 PNG 序列）
- **新链路**：`spec.json → spec2ae.py (毫秒级确定性编译) → manifest.json + 永久 assets/ → 复用 build.jsx → .aep → aerender 实拍对帧`

#### 对象映射表（100% 确定性直译）

| `spec.json` 对象 | 编译为 `manifest.json` / `build.jsx` 原生结构 | 备注 |
| --- | --- | --- |
| `compositions[cid]` | 原生 Comp + 预合成嵌套（`collapse: true` 连续栅格化） | 彻底解决长卷/多站点裁切 |
| `layer.parent` | `layer.parent = parentLayer`（无视觉内容的组合节点自动建 Null） | 关键帧只留在驱动层，不污染子层 |
| `k: [{t, v, ease}]` | 稀疏关键帧 + 精确 `KeyframeEase`（Position 分离 X/Y 1D 精确公式） | `elastic/bounce/loop` 直接复用 `build.jsx` 内建 `FX_LIB` + Slider Control 滑块！ |
| `type: "shape"` + `trim` | `ADBE Vector Shape`（Path/Rect/Ellipse）+ `ADBE Vector Filter - Trim` + Dashes | 地铁线路高亮、路径生长 100% 原生可改点 |
| `type: "text"` | 原生 Text Layer + 完整字体回退 + `glyphScale` 映射 | 绝不写 Source Text 关键帧（规避 AE 性能陷阱） |
| `text.textAnimator` | 原生 Text Animator（`Range Selector` 按 char/word + Offset 关键帧） | 1 层文本代替几十层拆字层 |
| `text.shimmer` | 复用 `build.jsx` 已固化的 `ShimmerText + Sweep`（可编辑文字 + 倾斜羽化渐变条 `ALPHA` 遮罩，2 关键帧） | 扫光可随时改字、改角度、改速度 |
| `baseMatrix`（含斜切） | 纯旋转/缩放拆入 Transform；含真实斜切（Shear）时自动补挂 `ADBE Transform` 效果的 Skew/Skew Axis，或精确合成 | 完整承接 PDF 相纸斜切 |
| `effects[]` | 映射 `ADBE Gaussian Blur 2` / Layer Style Drop Shadow（含 AE 25 中文版 `useGlobalAngle` 异常隔离回退 `ADBE Drop Shadow`）/ `ADBE Ramp` | 超出白名单的复杂滤镜按需走 `bake_png` 并写入 `export_report.txt` |
| `audio.tracks[]` | `group: "BGM"` 直挂主合成；`group: "SFX"` 统一收拢进 `SFX` 预合成，保留精确 `startTime`、dB 电平、静音备选轨与中文备注 | 与设计师习惯完全一致 |
| 永久路径纪律 | 强制输出至 `tasks/<taskId>/04-deliver/after-effects/`，将所有引用素材复制进同级 `assets/` 并使用相对收集逻辑 | 彻底避免临时目录被删导致 AE 黑帧 |

---

### 2.7 旧资产迁移与上游 OpenMotion 知识库提纯方案

#### A. 旧工作区（`OpenMotionWork`）资产分类处置

| 原资产路径 | 处置方式 | 具体改动 |
| --- | --- | --- |
| `tasks/_reference/tools/ai-extract/lib/{aicache,bgrender,bgclean,fonts,geometry,pagespec,pixels,vfont,native_export,compare_page}.py` | **直接迁移复用** | 保持缓存路径外置到 `tasks/_cache/ai/`；新增 `ai2spec.py` 将 `pages.spec.json` 编译为 `spec.json` |
| `tasks/_reference/tools/ai-extract/lib/verify_mp4.py` | **直接迁移复用** | 作为新底座 `motionforge verify` 的标准门禁，支持全帧解码、静止窗防抖（`maxDiff ≤ 30, px>8 ≤ 5`）与活性检测 |
| `tasks/_reference/pdf-poster/{pdf2assets.py,verify_frames.py,PITFALLS.md}` | **直接迁移复用** | 新增 `pdf2spec.py` 消费其 `matrix.json` + `trace.json` 直出 `spec.json` |
| `tasks/_reference/tools/{psd_layers.py,layer_decomp.py,collage_border.py}` | **直接迁移复用** | 归入 `motionforge/importers/`，产出标准化素材与图层坐标 |
| `tasks/_reference/hf2ae/scripts/ae/build.jsx` | **直接迁移微调** | 保留 AE 25 中文版全部加固补丁，仅清理标题中的 `(HyperFrames)` 标识并补齐少量新字段（如 `skew` / `textAnimator`） |
| `tasks/_reference/dsh-worker/video_backgrounds.py` | **迁移适配** | 保留即梦 Seedance 2.0 支线生成与失败回退本地运镜逻辑，输出直接写入 `project/assets/` |
| `pack_zip.py`、`html.py`、`assemble.py`、`hfcheck.py`、`hf2ae` 的 Chrome 采样半截（`page.mjs`/`sampler.js`/`keys.mjs`）、`.openmotion-home/`、`data/` | **彻底废弃** | 不再带入新工作区 |

#### B. 上游 `../OpenMotion/library/` 精华提纯方案

写一个一次性离线脚本 `scripts/ingest_openmotion_knowledge.py`（只读 `../OpenMotion/library/`），剥离所有 HTML/DOM/GSAP/MCP 耦合：

1. **104 份动效风格配方（`library/skills/*/SKILL.md`）**：
   - 自动清洗掉每篇开头固定的 OpenMotion MCP/HTML 生产套话段落；
   - 提取结构化字段：`id`、`title`、`use_for`、`look`（配色/字号/质感）、`motion`（节奏/时长/缓动规则）、`inputs`、`avoid`、`review`；
   - 生成单文件总索引 `knowledge/recipes/recipes_index.jsonl`（全量约 60KB，任何 Agent 瞬间检索）+ 干净的单篇 Markdown 卡片。
2. **287 份商业参考片拆解（`library/templates/catalog/motion-*/`）**：
   - 扫描 `template.json`、`source/motion.md`、`source/manifest.json`；
   - 抽取出 `id`、`title_zh`、`tags`、`aspect`、`duration`、`fps`、`visual_system`、`timing_table`（分镜时间表）、`adaptation_rules`；
   - 生成 `knowledge/storyboards/storyboards_index.jsonl`，不拷贝庞大的 `preview.html`、`gsap.min.js` 及失效外链资源。
3. **统一检索 CLI**：提供 `python -m motionforge inspire --query "地图 科技" --top 5`，无论哪个 Agent 接手原创需求，1 条命令即可拿到最贴合的 3–5 份节奏配方与分镜表，将其直接转译为 `spec.json`。

---

## 三、分阶段实施与验收计划（6 个小步闭环）

遵循 **“先核心内核闭环、再 AE 映射、再网页交互、最后接提取器与知识库”** 的顺序，每一阶段独立可测、不留烂尾。

### Phase 0：环境建仓与四大技术探针（预计 0.5 天）
- **施工内容**：
  1. 建立 `MotionForgeWork\` 骨架目录、初始化 Python 依赖（安装 `skia-python`、`av`、`fastapi`、`uvicorn`、`uharfbuzz`、`pydantic`）。
  2. 编写 4 个极简独立探针脚本（放临时验证区）实测本机硬件与 wheel 边界：
     - **探针 A（Skia 文字与矩阵）**：实测中文字体加载、`uharfbuzz` 测宽、非等比缩放 + 2D 仿射斜切渲染、可变字体 `wght` 轴支持情况；
     - **探针 B（PyAV 速度与 Proxy）**：实测 1080p Seedance MP4 的顺序解码 fps 与随机 `seek` 耗时对比；
     - **探针 C（FFmpeg 管道与 Alpha）**：实测 `skia` → `pipe:0` 编 25Mbps H.264 MP4 及 `kUnpremul` 透明通道 `ProRes 4444 / WebM VP9`（确认半透明边无黑边）；
     - **探针 D（AE 环境探针）**：确认本机 `AfterFX.exe` 与 `aerender.exe` 路径及中文渲染模板可用。
- **验收标准**：4 个探针全部绿灯，记录本机实测单帧渲染毫秒数与 VF 策略结论，锁定引擎底层实现细节。

### Phase 1：协议与确定性渲染引擎闭环（Core CLI）（预计 2–3 天）
- **施工内容**：
  1. 实现 `spec.json` Schema 强校验（含错误定位到具体图层与字段）与 `FontRegistry` 缺字检测。
  2. 实现 `timeline.py`（稀疏关键帧求值、立方贝塞尔/弹性/弹跳/循环、父子级联变换、`baseMatrix`、预合成递归）。
  3. 实现 `skia_engine.py` 与 `layer_drawers.py`（覆盖 `solid` / `image` / `video` / `shape+Trim+Dash` / `text+textAnimator+shimmer` / `precomp` + 白名单滤镜 + 遮罩）。
  4. 实现 `ffmpeg_pipe.py` + `audio_mix.py`（多轨 BGM/SFX 混音）+ 迁移 `verify_mp4.py`。
  5. 构造一个**黄金综合测试工程**（涵盖：动态视频底图 + 斜切相纸 + 地铁虚线路径生长 + 中文逐字入场与倾斜扫光 + BGM 与 3 段精准 SFX）。
- **验收标准**：
  - `python -m motionforge render` 一键产出 1920×1080@30fps 25Mbps MP4 及透明通道 WebM/MOV；
  - `python -m motionforge verify` 全绿：0 丢帧、静止窗防抖 **`maxDiff ≤ 30, px>8 ≤ 5`**、音画时长误差 `< 1 帧`；
  - 6 秒综合片全流程渲染耗时 `< 10 秒`。

### Phase 2：原生无损导 AE 闭环（`spec2ae` + 复用 `build.jsx`）（预计 1.5–2 天）
- **施工内容**：
  1. 迁移并微调 `hf2ae/scripts/ae/build.jsx`。
  2. 编写 `motionforge/ae/spec2ae.py`（将 `spec.json` 直接编译为 `manifest.json` + 永久 `assets/`）及纯 Python 的 `runner.py` / `verify_ae.py`。
  3. 用 Phase 1 的**黄金综合测试工程**跑通 `python -m motionforge export-ae` → 自动构建 `.aep` → `aerender` 实拍 8 帧 → 与 Skia 渲染帧对比。
- **验收标准**：
  - `ae_build_log.txt` 报告 **0 FAILED**；
  - 打开 `.aep` 检查：地铁路径为原生 `Trim Paths`、主标题为原生可编辑文字+倾斜扫光遮罩、关键帧为稀疏贝塞尔（中位数 ≤ 4 个）、音频分为主轨 BGM + `SFX` 预合成；
  - `verify_ae` 输出 8 点平均 **`SSIM ≥ 0.96`**（同字体条件下）。

### Phase 3：极简零构建网页交互壳（Studio Lite）（预计 2–3 天）
- **施工内容**：
  1. 实现 `server.py`（FastAPI + WS 二进制出帧 + 命中框下发 + 原子 Patch 写盘 + Undo/Redo + 外部改文件热重载）。
  2. 实现零构建原生前端（`index.html` + 6 个轻量 JS 模块）：
     - 画布显示 + SVG Gizmo（点选/拖移/缩放/旋转手柄/Shift 等比/双击原地改字）；
     - 缺字实时提示条（检测到子集缺字一键切换完整字体）；
     - 底部时间轴（播放头拖拽、图层入出点条拖拽、关键帧菱形拖拽）；
     - RAM Preview（`0.5x` 帧缓冲 + WebAudio BGM/SFX 同步回放）；
     - 一键触发高清 MP4 导出与导 AE，并实时展示进度与校验结果。
- **验收标准**：
  - 鼠标拖拽图层/时间轴响应延迟 `< 30ms`，松手后 `spec.json` 原子落盘且重新渲染成片与网页最后一帧像素完全一致；
  - 在编辑器外部由 Agent 直接修改 `spec.json` 后，网页 1 秒内自动同步最新画面；
  - 双击修改中文标题为生僻新字时，无豆腐块且完整字体自动接管。

### Phase 4：旧资产迁移、设计稿 1:1 提取器与批量渲染引擎（预计 2 天）
- **施工内容**：
  1. 迁移 `ai-extract` 核心、`pdf2assets.py`、`psd_layers.py`、`layer_decomp.py`、`video_backgrounds.py`。
  2. 编写 `ai2spec.py`（`.ai` `pages.spec.json` → `spec.json`）与 `pdf2spec.py`（PDF `matrix.json` + `trace.json` → `spec.json`）。
  3. 实现 `batch_runner.py`（多页/多任务片级并发进程池 + 原子落盘 + 全批质检汇总表）。
- **验收标准**：
  - 用旧工作区一张真实 PDF 海报和一套真实多页 `.ai` 设计稿做回归复刻：
    - 静止末帧与参考渲染图比对 **`meanDiff ≤ 8`、墨迹行漂移 `≤ 2px`**；
    - 单批连续导出 10+ 条高清 MP4 无任何文件锁/Socket 异常，且总耗时较旧 HyperFrames 方案缩短 **5× 以上**。

### Phase 5：知识库提纯与多 Agent 接力体系固化（预计 1 天）
- **施工内容**：
  1. 运行提纯脚本抽取 `../OpenMotion/library/` 中的 104 份风格配方与 287 份分镜拆解至 `knowledge/`，打通 `python -m motionforge inspire` 检索命令。
  2. 编写精炼、无歧义的根目录 `AGENTS.md`（附 `CLAUDE.md`/`CODEX.md` 入口）、`TASKS.md` 与 `tasks/_template/`，明确开工确认、目录红线、PowerShell UTF-8 禁令、字体规则与交接格式。
  3. 实战演练一次**跨 Agent 接力**：Agent A 新建任务并生成初版 `spec.json` → 仅靠磁盘文件交由 Agent B 接手修改镜头与文案 → 人工用网页壳微调 20px 位置与 0.2s 时机 → 一键出片并导出 `.aep`。
- **验收标准**：Agent B 无需任何历史聊天上下文，读完 `AGENTS.md` + `TASKS.md` + `00-brief.md` + `spec.json` 后，3 步内精准接手完成修改，全流程零依赖 MCP 与浏览器截图。
