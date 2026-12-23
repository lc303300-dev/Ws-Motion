# WsMJ 工作流

在 WsMJ 根目录执行。只写提示词时直接交付，按需预检。批量或执行时先把需求和下列 UTF-8 JSON 放入 briefs/项目-v01.json。项目名与镜头 ID 用文字、数字、短横线或下划线。version 是本地修订号，模型版本在 prompt 末尾或项目默认值中。

```json
{
  "project": "湖岸",
  "version": "v01",
  "shared": {"style": "淡金侧光，浅石材，深色窗框"},
  "references": [],
  "shots": [
    {"id":"01","composition":"建筑右置，左侧留湖面","light":"清晨侧光","change":"建立环境","prompt":"One pale stone lakeside house with dark window frames on the right, open water on the left, soft golden dawn sidelight --ar 16:9"}
  ]
}
```

在 references 记录来源、用途、可否用于外部生成。只有已授权的真实直链可出现在英文提示词中。此字段和 shared 只是说明。网页提示词包含完整画面以及真正使用的图像引用。需要时在镜头的 options 增加 private 布尔值或 moodboard 名称，使用前核对账户支持与授权。

### 本地参考图

用户提供多角度角色卡时，先目视定位正面全身，在本地按实际版面无损裁出单人图，保留头顶、双手、鞋底和少量留白，排除背面、侧面、特写与文字。核对裁图后，所有 MJ 人物镜头（包括背影）只用这张裁图作为角色输入，不上传整卡或复用整卡回执。单张正面全身图直接使用。缺少可用正面全身视图时说明缺口，不默认改用整卡。完整原卡留给本地审阅和洗图。批次中保留角色原卡路径 file，多角度卡标记 multiView: true，将正面全身裁图路径写入 mjFrontFile。

标准 B 版只上传或复用本批获准的场景卡、角色卡，按此顺序放入 image_prompts。风格图只用于本地反推与审阅，禁止混入上传列表或生成引用。下文涉及其他图片槽位的用法仅在用户明确要求时适用。

1. 只用获准上传到 MJ 的非客户素材。在 references/ 下准备副本，先用 inspect_uploads 检查。用户已经明确授权的同一批素材无需重复询问。只写提示词、保留网页方案或只做离线预览时均不上传。
2. 调用 upload_images，传 files 数组和 confirm=true。工具按顺序返回已验证的 mjref 引用，不触发生图。当前会话尚未重载新工具时可用项目命令 .\bun.exe upload/cli.mjs upload --confirm 后跟文件路径。详见项目 upload/README.md。
3. complete=true 后将 image_prompts 数组填入镜头 options.image_prompts。只有确实要求风格或 V7 Omni 参考时才分别填入 options.style_refs 或 options.omni_refs。每张参考只放在对应槽位。预检及存档只使用本地引用。mjref 不能粘贴到 MJ 网页，也不能交给旧版 MCP。建筑批次根据 structure.mode 使用 submit_architecture 的 edit_refs 或 image_prompts。按 architecture/README.md 验收服务器回传。只交付整张 MJ 原片供选片。
4. 遇到错误先用 attachment_status 或 attachment_screenshot 自查，截图留在 .local，不推送给其他服务。已知原图的读取故障可在原因解决后用 verify_uploads 核验。状态不明时保留记录，不重传。遇到平台验证或明确拒绝立即停止。不要擅自删除账号图片或清空用户已有附件。

```powershell
.\bun.exe .agents/skills/mj-prompt-hylan/scripts/plan.mjs briefs/湖岸-v01.json
.\bun.exe .agents/skills/mj-prompt-hylan/scripts/plan.mjs briefs/湖岸-v01.json --archive
```

第一行只输出预检。第二行独占创建 prompts/湖岸/v01.json，已存在时核对旧记录，不得借改版本重投。脚本调用本地插件的序列化器和模拟传输，绝不下单。每个镜头输出 args、preview 和相对下载目录。Moodboard 需联网解析，预览会标为 pendingMoodboard。检查工具当前是否支持所有必要字段。脚本不自动添加参考图，不推测授权。不得擅自丢掉未映射参数。原始提示词中 --repeat 或排列组合须展开成获准的独立任务后再预检。

## 执行与恢复

1. 只在用户明确要求生图时执行。使用项目 midjourney MCP，安全检查按 AGENTS.md。开始前查 logs/项目-版本-镜头.jsonl、原图目录和当前连接状态。工具清单若仍为只读，重载项目配置后再执行，不能将离线预览报成已提交。
2. 每个镜头首次提交前以独占创建方式写上述日志，记录 ISO 时间、submitting、实际速度、模型。若文件已存在，核对其状态再继续。批量先核计任务数。将镜头 args 直接传给 submit_imagine，并仅在用户要求该任务时提供工具的 confirm。避免同时调用 imagine。回传后追加 accepted、所有任务 ID 和实际 prompt_sent。采用 JSON Lines，不记录凭据、原始响应或私有下载链接。
3. 已受理按任务 ID 调用 wait_for_job 或 get_job，记录 status 和候选数。超时、无 ID、部分接受或状态不明时先查原任务及 list_jobs，未确认则标记 needs_review，不重提。只在隐式速度、明确 Fast 额度耗尽且确认未创建任务时，记录拒绝原因，再将 speed 改成 relax 一次。不要把 HTTP 402、429 或等待过久当成用尽。已有明确速度要求时遵守原指示。遇到验证、风控或明确的权限拒绝立即停止。图片 CDN 的普通 403 按项目 AGENTS.md 限次重读，插件内已执行的次数一并计入，禁止外层重复重试。
4. 完成后 download_job 传 job_id 与镜头 output 的绝对 out_dir。首次写入新目录。断点恢复仅下载缺失 indexes 到新子目录，避免覆盖。核对 saved、skipped 和实际可读的图数，在日志追加 download 与路径。多个任务 ID 分目录跟踪。下载失败只处理下载。
5. 需要选片时看实际图片，按系列文档复盘，保存版本化选片意见。保持下载原图不变。
