# Codex 全局接入 DeepSeek Harness

用 OAR 的本地 stdio MCP 把任务从 Codex 交给 DeepSeek Harness（DSH）。每台电脑安装一次，注册在当前用户的 Codex 全局配置里，各工作区均可调用。Windows 本机已验证 `@botiverse/oar-cli@0.144.0` 与 `@deepseek-ai/dsh@0.2.2-rc.5` 的 MCP 委派链路。

## Windows 快速部署

准备 Node.js 24 或更新版本、已登录的 Codex CLI，以及该电脑上可用的 DSH 模型配置。先关闭其他正在编辑 Codex 配置的会话。在 PowerShell 执行：

```powershell
npm.cmd install -g @botiverse/oar-cli@0.144.0 @deepseek-ai/dsh@0.2.2-rc.5
if ($LASTEXITCODE -ne 0) { throw 'npm 安装失败' }

$oarEntry = Join-Path (npm.cmd prefix -g) 'node_modules/@botiverse/oar-cli/dist/index.js'
$dshEntry = (Get-Command dsh.cmd -ErrorAction Stop).Source
$nodeEntry = (Get-Command node.exe -ErrorAction Stop).Source
codex mcp add oar --env "OAR_DSH_BIN=$dshEntry" -- $nodeEntry $oarEntry mcp --runtimes dsh --max-running 2 --max-depth 1
codex mcp get oar
```

如已有名为 `oar` 的 MCP，先用 `codex mcp get oar` 核对用途。需要替换时再运行 `codex mcp remove oar`，然后重新注册。已有 DSH CLI 可先用 `oar installation dsh` 验证，预期能识别版本后可继续沿用。DSH NEXT 用户可保留桌面版，并用上面独立安装的 CLI 给 OAR 启动会话。

## macOS 或 Linux

以下是等价命令，本站仅在 Windows 实测。先准备 Node.js 24 或更新版本、Codex CLI 和本机 DSH 模型配置。

```sh
npm install -g @botiverse/oar-cli@0.144.0 @deepseek-ai/dsh@0.2.2-rc.5 &&
  codex mcp add oar --env "OAR_DSH_BIN=$(command -v dsh)" -- \
    "$(command -v node)" "$(npm prefix -g)/lib/node_modules/@botiverse/oar-cli/dist/index.js" \
    mcp --runtimes dsh --max-running 2 --max-depth 1
codex mcp get oar
```

## 全局配置与验收

1. 在 `~/.codex/config.toml` 的 `[mcp_servers.oar]` 表内添加 `env_vars = ["OAR_SUBAGENT_DEPTH"]`。如果已经有 `env_vars`，把该项加入现有数组。设置了 `CODEX_HOME` 时使用该目录的 `config.toml`。
2. 执行 `oar installation dsh` 和 `oar models dsh`。如模型不可用，在本机 DSH 配置登录或模型凭据。DSH 默认读取当前用户的 `~/.dsh`。各电脑独立登录。如使用非默认 `DSH_HOME`，注册 MCP 时增加 `--env "DSH_HOME=<本机绝对路径>"`，并在独立 CLI 验收时使用同一路径。
3. 执行 `oar run dsh "Reply exactly OAR_DSH_READY. Do not call tools or change files."`，确认模型实际返回 `OAR_DSH_READY`。
4. 重启 Codex 桌面应用或新开 CLI 进程，在目标工作区发出测试请求：

   > 请调用全局 OAR MCP 的 run 工具，runtime 选择 dsh，cwd 使用当前工作区的绝对路径。让 DSH 只回复 OAR_MCP_DSH_READY，并要求它不调用工具、不修改文件。请报告实际返回值。

   看工具调用确认运行时为 `dsh`、结果为 `completed`，并且回传了指定文本。若 Codex 在工具调用前报告 `model_not_found`，先改用该账号可用的 Codex 模型，再跑这一步。

## 日常使用与卸载

- 派单时显式传入工作区绝对路径、任务范围和验收标准。指定模型时，从 `oar models dsh` 复制 `provider/model`，例如本机可用的 `deepseek-official/deepseek-flash`。让 DSH 回传产物路径、异常和验证摘要。
- 上述配置只开放 DSH，最多同时运行两个任务。OAR MCP 启动的子任务拥有完整权限。只读任务要在任务说明里明确限制，这项约定由模型执行。运行付费、上传或改动文件的任务时，以用户给出的授权为准。
- 用 `codex mcp remove oar` 撤销全局注册。需要同时卸载 OAR 时，再执行 `npm uninstall -g @botiverse/oar-cli`。

上游资料见 [OAR CLI](https://github.com/botiverse/oar#cli) 和 [DSH 运行时说明](https://github.com/botiverse/oar/blob/main/docs/runtimes/dsh.md)。
