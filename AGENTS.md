# MotionForge

- 新增或改动作按 knowledge/guides/shot-plan.md 跑 shot-plan。效果优先，不因省积分用后期硬凑；超额暂停问用户。
- MJ 默认 Fast。额度耗尽未受理，或提交后按 ID、提示词、最近历史和队列复核两次（间隔≥90秒）均无任务，自动原素材原参数转 Relax 一次，记录两次提交并继续查原单，同批后续默认 Relax。匹配只跟踪收图。等待、查询失败、验证或权限拦截不重投。Relax 不重投，不买时长。用户指定速度优先，此切换规则优先于 WsMJ 文档。
- 视频默认同步生成音效，无音乐，不问音效。用户要求优先，配乐另定。
- 只打开 Studio 用一次 wsmotion_studio_start（可传 project），apiReady 真即回 URL。无 MCP 用 `.venv\Scripts\python.exe -m motionforge studio --detach`。不预查、不读文档工程、不开浏览器。只查状态用 wsmotion_studio_status。重启清空撤销历史。
- 跨模块用 wsmotion_workspace。优先 MCP/CLI，禁整读大型 spec.json。页面控制和增量查询见 AGENT-WORKFLOWS.md。仅用户要求或接口无法核验时最小 UI 检查。
- 开发先读 architecture_blueprint.md 第0节和 AGENT-WORKFLOWS.md 技术基线、编码红线、Agent 优先。Python 3.11、原生网页、禁 Node/npm。旧区只读，仅写本仓库。显式 UTF-8，多行 Python 落盘，禁 PowerShell 管道改中文。
- 制片改剪生成前必读 AGENT-WORKFLOWS.md 核心硬约束和相关章节。新片问答获答才开工，续作先 handoff，选镜先 intake。剪辑先 inspect summary:true，按稳定 ID 试算再提交。仅明确要求时导出。
- 调用前查 API 池，仅用开启可用项。Blender、Ableton Live、WsMJ 须设置已开启，禁自行授权或绕行。即梦整批超100积分或报价不明暂停。安装更新迁移后按 WINDOWS-DEPLOYMENT.md 查神经增强。
