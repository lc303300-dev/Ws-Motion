# MotionForge

- **只打开 Studio**：一次 `wsmotion_studio_start`（可传 project），apiReady 为真即回复 url。无 MCP 用 `.venv\Scripts\python.exe -m motionforge studio --detach`。不预查状态、不读文档或工程、不打开浏览器。只查运行状态用 `wsmotion_studio_status`。重启会清空撤销历史。
- 跨模块查询用 `wsmotion_workspace` 或 `python -m motionforge workspace areas`。用 path、fields、since、resultId。[指南](knowledge/guides/workspace-agent.md)。
- 优先 MCP/CLI，按需查字段，禁止整读大型 spec.json。现有页面用 sessions/state/control。明确要求延长选区可用 extend（内置试算）。重复查询用 inspect 的 ifFingerprint 或 context 的 since。仅用户要求或接口无法核验的界面行为才做最小 UI 检查。
- **开发**先读 architecture_blueprint.md 第 0 节，遵守 [专项规范](AGENT-WORKFLOWS.md) 技术基线、编码红线与 Agent 优先章节。Python 3.11、原生网页、无 Node/npm。旧工作区只读，产物仅写本仓库。显式 UTF-8，多行 Python 落盘，禁用 PowerShell 管道改写中文。
- **制片、改剪或生成前**必读 [专项规范](AGENT-WORKFLOWS.md) 核心硬约束和相关章节。新片问答获答前不得开工，续作先 handoff，选镜先 intake。剪辑先 inspect summary:true，按稳定 ID 试算再提交。仅明确要求时导出。
- 池服务调用前读 API 池，仅用已开启且可用项。Blender、Ableton Live、WsMJ 必须已在设置开启，禁自行授权或绕行。即梦整批超过 100 积分或报价不明暂停。安装、更新、迁移后按 WINDOWS-DEPLOYMENT.md 检查神经增强。
