# MotionForge

- 微信改稿含截图及混合审阅，只读核对，按 1、2、3… 简列镜头和改法，询问并等用户明确确认再改，聊天回复无效。
- 主 Agent，轻用户。执行、回读、验证各插件，按任务、频率和负担取舍 UI，交付简述理由。
- 工作规范见 AGENT-WORKFLOWS.md。
- MJ 默认用户选片，试跑追加改稿均只交审阅链接，缺项简报。仅核任务、文件、链接。禁看候选及缩略图、拼图、截图，禁贴图点评推荐，除非用户明确要求。优先于技能和批次文档。
- MJ 必读工作规范速度规则。默认 Fast，余额耗尽未创建或两次复核无任务自动转 Relax 一次。用户优先。
- 增改动作按 knowledge/guides/shot-plan.md 跑 shot-plan。效果优先，禁为省积分硬凑，超额先问。
- 视频默认同步音效免问、无音乐。独立音频默认 Sound。即梦图片在正文用 @素材全名，提交按素材 ID 绑定节点。多图只作参考，不锁首尾帧或逐图复刻。用户优先。
- 即梦新画布按 `YYYYMMDD · 项目名` 命名，创建当天的本地日期放最前，只写八位年月日，不带时分秒。
- 即梦原片预排按 24 fps，入库核对实际时间戳与帧率，工程和分镜对齐主素材。正常速度用原片，只有确定后期慢放的镜头才去即梦生成补帧版。
- 即梦视频每个独立生成任务最短 4 秒，只支持整数秒。先合并同任务的分镜净长，再向上取整并保底 4 秒。剪辑按帧保留原时长。
- 仅打开 Studio 调一次 wsmotion_studio_start，apiReady 真即回 URL。无 MCP 用 `.venv\Scripts\python.exe -m motionforge studio --detach`。禁预查、读文档工程、开浏览器。查状态用 wsmotion_studio_status。重启清空撤销历史。
- 跨模块用 wsmotion_workspace，首选 MCP/CLI，禁整读大 spec.json。仅用户要求或接口无法核验时最小 UI 检查。
- 开发必读 architecture_blueprint.md 第0节及工作规范的技术基线、编码红线、Agent 优先。仅写本仓库，禁 Node/npm 和 PowerShell 管道改中文。
- 制片改剪生成前读工作规范核心硬约束及相关章节。新片问答获答才开工，续作先 handoff，选镜先 intake。剪辑先 inspect summary:true，按稳定 ID 试算再提交。仅明确要求时导出。
- 先查API池，限启用可用项。Blender、Ableton Live、WsMJ须设置开启，禁自授绕行。即梦限motionforge dreamina，整批超100积分或价不明停。安装更新迁移按WINDOWS-DEPLOYMENT.md查神经增强。
