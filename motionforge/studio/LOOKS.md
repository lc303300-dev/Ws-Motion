# Studio LUT 预设库

在剪辑区的 LUT 标签中打开「LUT 预设库」。选择预设、调整强度后，从播放头添加或替换当前效果条。调色面板的「预设库 · 片段输入」只设置当前镜头的输入 LUT。两个位置同时使用会叠加。

使用已经正常显示的 SDR 图像。相机 Log 素材应先做相应的输入转换。缩略图使用 17 阶预览表，取自打开弹窗时的合成画面。替换已有 LUT 时预览可能叠加已有颜色。正式应用使用原始表，按片段输入、基础调色、效果条 LUT、神经增强的顺序处理。

在个人分组中可新建组、批量导入标准 RGB 3D .cube，支持 2 至 65 阶、0–1 输入范围、单文件不超过 32 MB。在社区分类中导入时会存入「我的导入」。个人库位于工作区 .motionforge/luts，收藏保存在当前浏览器。应用时文件复制到工程 assets/luts。

## 预设来源

- [t3mujinpack](https://github.com/t3mujinpack/t3mujinpack/tree/0b421f3e25209ed78253d1724a29cc6255c5e7fe) 的 41 款适配版。原配方版权归 João Almeida，MIT 许可。以 33 阶 sRGB 网格采样，使用 Lab 分通道曲线、单调三次插值和黑白通道混合近似原风格。色彩管理和模块处理顺序与 Darktable 有差异。每个适配文件均含 MIT 声明。
- [slay](https://github.com/slaycamera/luts/tree/a1709044efe115640dde1dee17d4185fc059af0d) 的 5 款原版 33 阶 LUT，依照 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) 提供。使用请署名 slay — https://www.slaycamera.com/ 并保留许可链接。预览表由原版降采样。

原始许可文本和索引在 looks.zip 内。项目星标不代表单个预设评分。
