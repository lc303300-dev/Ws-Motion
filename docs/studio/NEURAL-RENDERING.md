# Studio Lite 剪辑面板 AI 增强

在工具栏进入「Agent 剪辑」，点击「AI 增强」或时间轴上的紫色效果条。Motion 属性区已移除单层神经渲染，切换面板保留当前版本的增强参数。旧工程已应用的派生视频保持原样。三维工作室烘焙和三维命令行出片的 [Style 0 单遍增强](THREE-STUDIO.md#三维烘焙默认增强) 独立运行，注意避免重复增强。

使用原片版本，在播放头位置添加「AI 神经增强」，调整覆盖范围与混合比例。拖动时先显示主画面，松手后按顶部预览画质自动缓存。紫色缓存条显示当前档位已准备好的帧。精看时可用「精校当前帧」，或进入调色台拖动画面内的分隔线。效果条可关闭、分割或删除，源视频保持不变。完整流程见[剪辑工作区](../../knowledge/guides/agent-cut-workspace.md)。

## 调参

- 建议从 B · 均衡、单遍开始。强度 100%，局部光调 15%，表面结构 100%，原片混合 0%。将局部光调降到 0 可单独观察结构的影响。
- 局部光调主要影响较大范围的明暗。表面结构影响小尺度纹理和局部反差。风格 0、1、2 和配置 A、B 需要看同一画面的结果选择。检查真实感时先固定强度与光调，每次只换一个选项。
- 单遍自动预览使用本地 D3D12 组件。多遍与本镜精修使用停帧预览。单帧没有此前的运动历史，整段渲染以连续时序为准。导出重新读取原片处理，紫色缓存仅供预览。

## 环境与限制

Windows 本机验证使用 [Visual Enhancer v28.0](https://github.com/Merserk/dlss5-visual-enhancer/releases/tag/v28.0) 的 VE_CLI.exe。外部运行库单独部署，不随仓库分发。可设置 MOTIONFORGE_VE_CLI 为可信安装的可执行文件绝对路径，再重启 Studio。也支持本机缓存 tasks/_cache/visual-enhancer/v28/VE_CLI.exe 或 PATH。社区版对显卡的支持与 NVIDIA 官方游戏支持范围不同。

执行前检查 dry-run 仅有 neural_model 和 export。关闭超分与补帧。输入为偶数尺寸、恒定帧率的 SDR 视频。预处理采用 8 位 4:2:0 工作格式，VE 输出为 FFV1 中间片，最后合成至 H.264 或保留 Alpha 的 ProRes MOV。HDR、旋转元数据、变帧率和无法读取透明度的源需要先转换。源视频的内嵌音频不写进派生底片，声音使用 Studio 独立音轨。整段处理需要预留无损中间文件空间。

旧版图层渲染的预览位于项目 .cache/neural，已应用的派生视频位于 assets/neural。继续保留旧工程引用的影片与原始素材。外部运行库变化后需重新验证。

[Visual Enhancer 参数](https://visualenhancer.merserk.com/docs/pipeline/neural-rendering/) · [NVIDIA 技术报告第 3、5 节](https://research.nvidia.com/labs/adlr/files/DLSS5_Report.pdf)
