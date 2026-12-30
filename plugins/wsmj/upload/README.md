# WsMJ 本地参考图

由 WsMotion 管理。启用后可用 `python -m motionforge mj doctor` 检查离线握手。

## 使用

在 WsMJ 根目录操作。保持托盘中的专用 Chrome 已登录，使用英文版 MJ 网页。只处理用户明确授权的非客户图片。放到 `references/` 里的源文件会原样发送到 MJ，包括可能存在的图片元数据。上传时以通用文件名发送，不使用外部图床。仅支持 PNG、JPEG 和 WebP，每次 1 至 4 张，每张最多 12 MiB。

```powershell
$images = @('references/upload-test/v01/01-blue.png','references/upload-test/v01/02-amber.jpg')
.\bun.exe upload/cli.mjs inspect @images
.\bun.exe upload/cli.mjs upload --confirm @images
.\bun.exe upload/cli.mjs verify @images
.\bun.exe upload/cli.mjs status
.\bun.exe upload/cli.mjs screenshot
```

| 命令 | 用途 |
|---|---|
| inspect | 离线检查文件、格式、既有记录 |
| upload | 从 MJ 的 Attachments 面板上传，核对原图并按输入顺序返回引用。只移除本次添加的输入框附件，不删除账号里的图片 |
| verify | 重新读取已记录的原图，检查能否解码及尺寸是否匹配，不重传文件。遇到拦截应先完成必要的人工验证 |
| status | 检查当前附件面板、预览和勾选状态 |
| screenshot | 仅截取已打开的附件面板，图片保存在 `.local/mj-diagnostics/`，可能包括素材缩略图 |

上传成功后，将返回的 `image_prompts` 数组直接填入镜头的 `options.image_prompts`，通过 `plan.mjs` 预检。需要风格参考时使用 `options.style_refs`，V7 单图 Omni 参考使用 `options.omni_refs`。不要将同张图无差别放到所有槽位。V9 的普通灵感参考不能锁定人物身份。建筑扩展另有 `submit_architecture`，支持 `edit_refs` 与 Thinking 两条独立路径。单场景图的 V9、Thinking 和网页 Edit 已完成真机验证，见 [建筑工作流](../architecture/README.md)。

新 MCP 的 `submit_imagine` 和 `imagine` 接受这些本地引用。提交前会从 `.local/mj-uploads/` 解析已验证的真实地址。网页与原版插件不认识 `mjref:`。引用仅供当前工作区和当前 MJ 账号使用，切换账号后不要跨账号复用。回执含私有地址，不要提交或分享。

## 出错时

- `prepare --upload` 遇到旧附件时自动在空白输入框移除已加载的图片，再核对并上传。单独调用可用 `clear_attachments` 传 `{"confirm":true}`，或在 `upload_images` 传 `clearExisting:true`。只解除专用窗口的附件关联，不删除素材库图片。已有文字、附件发生变化、上传中或无法核对时停止。`complete=false` 时不应提交生图。
- 同一文件按内容去重复用。上传结果不明时保留回执，下一次调用不会自动重传。进程异常退出后若存在 active.lock，先核对其中的进程号和网页上传列表，不能盲目清除记录。
- 识别原图以实际解码为准。普通 CDN 403 按 2、5、10 秒等待后重读，明确验证、权限拒绝和风控立即停止。重读不发起新的上传或生图。若页面结构或语言发生变化，先检查实际截图再修正选择器。
- `.\bun.exe upload/smoke.mjs` 检查 MCP 握手和工具清单，附加已上传文件的路径后会通过 MCP 在线复核其原图。运行 `.\bun.exe test upload/upload.test.mjs .agents/skills/mj-prompt-hylan/scripts/plan.test.mjs` 完成离线回归。
