# WsMJ · Midjourney MCP CLI 部署手册

Windows 11 / PowerShell 7 / Codex 桌面端　·　核对日期 2026-12-19

| 项目 | 选定配置 |
| --- | --- |
| 上游 | [thenavidm/midjourney-mcp-cli](https://github.com/thenavidm/midjourney-mcp-cli) · MIT |
| 安装包 | [@thenavidm/midjourney-mcp-cli 2.0.1](https://www.npmjs.com/package/@thenavidm/midjourney-mcp-cli/v/2.0.1) |
| 专属目录 | 建议 `D:\AI\CK\WsMJ`，可换成其他独立目录 |
| Codex | 项目级 `.codex/config.toml`，本地 stdio，服务名 `midjourney` |
| 首次验收 | 只验证安装、CLI 帮助和 MCP 工具列表。不登录，不提交生成任务 |

> **先了解会员风险。** 这是第三方浏览器自动化工具。它使用独立的本地 Chrome 配置，不能直接继承 GPT 内置浏览器的登录状态。普通会员不等于自动化授权。[Midjourney 服务条款](https://docs.midjourney.com/hc/en-us/articles/32083055291277-Terms-of-Service)与[社区规则](https://docs.midjourney.com/hc/en-us/articles/32013696484109-Community-Guidelines)禁止未经授权的自动化访问和操作，可能导致停号。只读模式限制工具写入，仍可能联网访问账号。没有明确的官方授权时，完成第 1～3 节即可，日常采用第 4 节的官网手动工作流。

## 给新工作区的第一条消息

新建独立目录，把本文件复制进去，在 Codex 中打开这个目录。将下面这段发给新会话即可。也可以自行按后文操作。

> 请先通读根目录的 MJ-DEPLOYMENT.md，把当前工作区作为 WsMJ 根目录。只执行第 1～3 节的本地部署和验收，写入第 4 节的 AGENTS.md 工作约定。安装只访问 npm 软件源。保留已有文件，遇到同名配置先检查差异，禁止覆盖。不要修改 WsMotion 或用户级 Codex 配置。不要调用 MJ 业务工具、打开 Chrome、登录、获取账号数据或消耗会员额度。最后报告实际路径、版本、MCP 是否握手成功、只读状态和未验证项。若需要重新打开工作区才能加载配置，明确告诉我。

## 1. 确认目录和环境

在**新工作区根目录**打开 PowerShell 7。下文各命令块依次在同一终端执行。如果换了终端，重新执行本节第一段恢复路径变量。目录名不同也可以使用，脚本从当前路径生成配置。

```powershell
$ErrorActionPreference = 'Stop'
$Root = (Get-Location).ProviderPath
$Node = (Get-Command node.exe -ErrorAction Stop).Source
$Npm = (Get-Command npm.cmd -ErrorAction Stop).Source
$Cli = Join-Path $Root 'node_modules\@thenavidm\midjourney-mcp-cli\dist\index.js'
$Mcp = Join-Path $Root 'node_modules\@thenavidm\midjourney-mcp-cli\dist\npx.js'
$Config = Join-Path $Root '.codex\config.toml'
if ($Root -match '(?i)(^|[\\/])WsMotion([\\/]|$)' -or $Root -eq [IO.Path]::GetPathRoot($Root)) {
    throw '请先进入独立的 WsMJ 目录。'
}
if ($Root.Contains("'") -or $Node.Contains("'")) { throw '请使用不含英文单引号的路径。' }
Write-Host "安装位置 $Root"
& $Node --version
& $Npm --version
if ([int](& $Node -p 'process.versions.node.split(".")[0]') -lt 22) { throw '需要 Node.js 22 或更高版本。' }
Test-Path -LiteralPath 'C:\Program Files\Google\Chrome\Application\chrome.exe'
```

本机核对时已发现 Node.js 24.17.0、npm.cmd 和 Google Chrome。其他电脑可从 [Node.js](https://nodejs.org/) 和 [Chrome](https://www.google.com/chrome/) 安装。Chrome 路径检查返回 False 只表示该位置没有 Chrome，不影响本地验收。

## 2. 安装固定版本，隔离项目文件

下段用于首次安装。已有 `package.json` 或锁文件时先检查项目归属。需要重装同一个已锁定的项目时，使用第 6 节。不要把依赖安装到 WsMotion 或全局 npm 目录。

```powershell
foreach ($Name in @('package.json','package-lock.json','node_modules','.gitignore')) {
    if (Test-Path -LiteralPath (Join-Path $Root $Name)) { throw "已存在 $Name，请检查后合并，勿覆盖。" }
}
foreach ($Dir in @('.codex','briefs','prompts','references','outputs','logs','.local')) {
    [void][IO.Directory]::CreateDirectory((Join-Path $Root $Dir))
}
$Utf8 = [Text.UTF8Encoding]::new($false)
$Ignore = @('node_modules/','.local/','.codex/config.toml','.env','.env.*','logs/','references/','outputs/','briefs/','prompts/')
[IO.File]::WriteAllLines((Join-Path $Root '.gitignore'), [string[]]$Ignore, $Utf8)
$Manifest = '{"name":"wsmj-workspace","version":"1.0.0","private":true}'
[IO.File]::WriteAllText((Join-Path $Root 'package.json'), $Manifest, $Utf8)
& $Npm install --save-exact --ignore-scripts --no-fund --no-audit '@thenavidm/midjourney-mcp-cli@2.0.1'
if ($LASTEXITCODE -ne 0) { throw 'npm 安装失败，先查看终端错误。' }
$Lock = Get-Content -LiteralPath '.\package-lock.json' -Raw -Encoding utf8 | ConvertFrom-Json
$Pkg = $Lock.packages.'node_modules/@thenavidm/midjourney-mcp-cli'
$Expected = 'sha512-fchkTjf61grtaoC5iW0rJ3Y2OZtYlPnLBFlhwg64aGAD3xZYRQ4n0TCtixdEejB+g8NZrzjhHkKhbdBQ0tugSw=='
if ($Pkg.version -ne '2.0.1' -or $Pkg.integrity -cne $Expected) { throw '主包版本或完整性与核对记录不符，请停止并检查软件源。' }
if (!(Test-Path -LiteralPath $Cli) -or !(Test-Path -LiteralPath $Mcp)) { throw '缺少 CLI 或 MCP 入口。' }
& $Node $Cli --version
if ($LASTEXITCODE -ne 0) { throw 'CLI 版本检查失败。' }
& $Node $Cli imagine --help
if ($LASTEXITCODE -ne 0) { throw 'CLI 帮助检查失败。' }
```

期望看到 `2.0.1` 和命令帮助。最后一行查询帮助时必须保留 `--help`。保留 `package-lock.json`，它记录了本次解析出的依赖版本。上面的完整性值只核对 npm 主包，不能替代依赖审计。

## 3. 接入当前 Codex 工作区

本段生成本机绝对路径。若已有配置，脚本只显示待合并的内容。保留原文件，手动合并并确保同名表只出现一次。不要再运行全局安装命令。

```powershell
$Toml = @"
[mcp_servers.midjourney]
command = '$Node'
args = ['$Mcp']
cwd = '$Root'
enabled = true
startup_timeout_sec = 30
tool_timeout_sec = 660

[mcp_servers.midjourney.env]
MIDJOURNEY_READ_ONLY = "1"
MIDJOURNEY_ALLOW_DESTRUCTIVE = "0"
MIDJOURNEY_CHROME_LAUNCH = "0"
MIDJOURNEY_CHROME_PROFILE = '$Root\.local\chrome-profile'
MIDJOURNEY_DOWNLOAD_DIR = '$Root\outputs'
MIDJOURNEY_AUDIT_LOG = '$Root\logs\changes.jsonl'
"@
if (Test-Path -LiteralPath $Config) {
    Write-Output $Toml
    throw '已有项目配置，未写入。请检查并合并以上内容。'
}
[IO.File]::WriteAllText($Config, $Toml, [Text.UTF8Encoding]::new($false))
Write-Host "已创建 $Config"
```

这里由 Node 直接运行包内 [dist/npx.js 对应的服务入口](https://github.com/thenavidm/midjourney-mcp-cli/blob/main/src/npx.ts)。它通过标准输入输出和 Codex 通信，不需要启动 HTTP 服务。CLI 使用另一个入口 `dist/index.js`，不要把手动运行服务时的空白终端当作报错。

### 本地验收清单

1. 在 Codex 中确认打开的是 WsMJ 根目录。检查并信任自己创建的项目后，重新打开工作区并新建会话。Codex 会跳过未受信任项目的 [项目级配置](https://developers.openai.com/codex/config-basic/)。
2. 在新会话输入「只检查 midjourney 服务是否完成 MCP 初始化，并列出工具名。不要调用任何业务工具，不要打开浏览器。」若客户端不支持查看工具清单，记录为待验证。
3. 正常情况下服务应能列出读取工具，例如 `list_jobs`。不应出现 `imagine`、`submit_imagine`、`vary_image`、`upscale_image` 等写入工具。如果出现，先禁用服务，检查同名全局配置或环境变量。
4. 不运行 `login`、`doctor`、`whoami` 或 `list-jobs` 作为本地验收。它们可能连接 Chrome 或访问账号。关闭自动启动 Chrome 也不能阻止程序连接已在运行的调试浏览器。

**验收记录格式**　CLI 版本 / MCP 握手 / 只读工具清单 / 未登录 / 未提交 / 尚未验证的功能。仅有配置文件或 CLI 帮助时，MCP 应记为待验证。

## 4. 日常协作与项目约定

把以下内容放在新工作区的 `AGENTS.md`。已有文件时合并适用内容。可将同一任务的文件按相同短名放入各目录，例如 `prompts/湖畔住宅/镜头01.md` 与 `outputs/湖畔住宅/镜头01/`。

```markdown
# WsMJ 工作约定

- 用户用中文描述创意时，先给一条可直接粘贴到 MJ 网页的英文提示词，参数放末尾。保留用户明确指定的画幅、风格和参考图用途。
- 需求明确时直接给初稿。做多镜头时记录每个镜头的构图、光线、主要变化和共用风格。不要为用户虚构风格码、种子或模型支持情况。
- briefs 存需求，prompts 存提示词及修订，references 存用户提供的参考，outputs 存原图和选片，logs 存本地记录。文件名保留版本号，不覆盖原图。
- 默认只做本地工作。用户要求“写提示词”或“改构图”时，不代为提交。用户自行在 MJ 官网生成并下载后，可按授权分析本地结果、对比选片、整理下一轮提示词。
- 未确认 Midjourney 明确允许相应自动化之前，不连接会员账号。即使已有许可，每次付费操作也须由用户明确批准提示词、模型、数量和计费模式。超时后先核对原任务，禁止自动重提。
- 登录和验证码由用户本人处理。不得索取或导出凭据，不提交浏览器配置、日志或客户素材。不要修改 WsMotion 的依赖或配置。
```

**第一条创作指令**　「MJ，给我一条清晨薄雾中的湖畔住宅航拍提示词，16:9，建筑轮廓清楚，左侧预留标题空间。只写提示词。」复制到 [Midjourney Create](https://www.midjourney.com/imagine) 后，由你检查并提交。下载原图后可说「对比 outputs 中这四张图，挑出最适合做片头的一张，并调整下一版提示词。」

## 5. 已获 Midjourney 明确授权时的账号接入

这一节会访问官方服务，不属于本地安装验收。先核实授权范围覆盖该工具及预期操作。普通订阅、工具的确认按钮和用户同意消费均无法替代平台授权。

1. 让 CLI 与 MCP 使用同一独立配置。在第 3 节的项目文件里将 `MIDJOURNEY_CHROME_LAUNCH` 改为 `"1"`，保持只读，重开会话。CLI 不继承项目 TOML，另在执行过第 1 节的 PowerShell 窗口中运行下段。

```powershell
$env:MIDJOURNEY_READ_ONLY = '1'
$env:MIDJOURNEY_ALLOW_DESTRUCTIVE = '0'
$env:MIDJOURNEY_CHROME_LAUNCH = '1'
$env:MIDJOURNEY_CHROME_PROFILE = Join-Path $Root '.local\chrome-profile'
$env:MIDJOURNEY_DOWNLOAD_DIR = Join-Path $Root 'outputs'
$env:MIDJOURNEY_AUDIT_LOG = Join-Path $Root 'logs\changes.jsonl'
if (Get-NetTCPConnection -LocalPort 9222 -State Listen -ErrorAction SilentlyContinue) {
    throw '默认调试端口已被占用。请确认归属，不要连接其他浏览器。'
}
& $Node $Cli login
if ($LASTEXITCODE -ne 0) { throw '登录未完成，停止检查。' }
& $Node $Cli doctor
```

2. 在独立 Chrome 窗口里本人登录。遇到验证、风控或权限拒绝，先停止并查看官方提示。不要把 Chrome 调试端口开放给局域网或公网。
3. 如果授权仅覆盖查询，到这里结束。只读模式会隐藏下载功能。需要下载且授权覆盖时，按[上游权限说明](https://github.com/thenavidm/midjourney-mcp-cli#7-spending-safely)将对应进程的 `MIDJOURNEY_READ_ONLY` 设为 `"0"`，保留 `MIDJOURNEY_ALLOW_DESTRUCTIVE="0"` 阻止消耗。这时也可能开放其他非付费写操作。
4. 只有明确获准自动生成、且用户已批准本次消耗，才考虑开启付费写入。上游两项设置分别为 `MIDJOURNEY_READ_ONLY="0"`、`MIDJOURNEY_ALLOW_DESTRUCTIVE="1"`。先用 `imagine --help` 检查参数。默认模型为 8.2，默认速度为 Fast，不保证兼容 V9。MCP 客户端不支持批准表单时，模型传入的确认值可能直接生效，不能依赖必有弹窗。完成后恢复第 3 节配置，关闭临时终端并重启会话。

## 6. 故障处理与回退

| 现象 | 处理 |
| --- | --- |
| 找不到 npm 或脚本执行受限 | 检查 `Get-Command npm.cmd`，使用 npm.cmd。无需放宽系统执行策略。 |
| 无法看到 MCP | 检查项目是否受信任、配置是否位于当前根目录、Node 绝对路径与 `dist/npx.js` 是否存在。检查是否有同名全局服务。 |
| 移动过工作区 | 更新项目 TOML 中的绝对路径，保留其他服务配置。不要复制已登录的 Chrome 配置给其他人。 |
| 安装中断 | 如果项目清单和锁文件完整，检查版本后在专属目录执行 `npm.cmd ci --ignore-scripts --no-audit --no-fund`。该命令会重建当前目录的 node_modules。没有锁文件时重新执行第 2 节的安装与校验部分。 |
| 任务超时、网络错误 | 保留任务 ID，先在官网核实有无已提交任务，避免重复计费。 |
| 暂停或撤销 | 将项目表中的 `enabled` 设为 `false`，重新打开工作区。若曾登录，在专用 Chrome 中退出账号并关闭窗口。禁用 MCP 不会自动注销，也不约束直接运行 CLI。 |

升级时先备份 `package.json`、`package-lock.json` 和项目配置，核对新版本的入口、权限与完整性值，重复本地验收。回退时恢复原清单和锁文件，再执行上表的 `npm.cmd ci`。浏览器配置含登录状态，始终保留在本机私有目录。

**复核依据**　[上游安装指南](https://github.com/thenavidm/midjourney-mcp-cli/blob/main/INSTALL.md) · [2.0.1 发布记录与完整性](https://registry.npmjs.org/@thenavidm%2fmidjourney-mcp-cli/2.0.1) · [环境变量源码](https://github.com/thenavidm/midjourney-mcp-cli/blob/main/src/config.ts) · [Codex MCP 配置](https://developers.openai.com/codex/mcp/)
