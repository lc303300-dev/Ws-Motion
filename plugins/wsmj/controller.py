import os
import subprocess
import tarfile

from .install import HOME, FLAGS, configure, current

PAUSED = "WsMJ 联网已暂停。保留本地计划和选片，不会自动恢复。"


def network_paused():
    return (HOME / ".local/network-paused").exists()


def authorized():
    from motionforge.io import regular_file
    try:
        return regular_file((HOME / "enabled").lstat())
    except OSError:
        return False


def manage(action):
    if os.name != "nt":
        return {"status": "不支持", "detail": "WsMJ 插件需要 Windows x64 和 Chrome。"}
    enabled = authorized()

    def result(status, detail, **extra):
        return dict(status=status, detail=detail, enabled=authorized(), **extra)

    if action in ("enable", "disable"):
        try:
            configure(action == "enable")
            enabled = action == "enable"
        except subprocess.CalledProcessError as exc:
            step = str(exc.cmd[0]).lower()
            if step.endswith("curl.exe"):
                reason = "依赖下载失败，请检查网络和 registry.npmjs.org。"
            elif step.endswith("powershell.exe"):
                reason = "托盘编译失败，请检查 Windows PowerShell 和 .NET Framework 4。"
            else:
                reason = "本地 MCP 握手失败。"
            return result("启用失败", reason, update=True)
        except (OSError, ValueError, tarfile.TarError, subprocess.TimeoutExpired):
            return result("操作失败", "请退出 WsMJ 托盘并检查网络、磁盘空间和目录权限后重试。", update=True)
    if not enabled:
        return result("未启用", "首次启用将下载独立组件，需安装 Chrome。停用保留本机数据和已打开的托盘。")
    if network_paused():
        return result("已暂停", PAUSED, update=not current())
    if not current():
        return result("待更新", "请退出 WsMJ 托盘后更新插件，本机作品和登录资料将保留。", update=True)
    try:
        status, detail = mj_status(start=action == "start")
    except (OSError, subprocess.TimeoutExpired):
        return result("检测失败", "请检查 WsMJ 托盘，或退出托盘后重新安装。", update=True)
    return result(status, detail)


def execute(operation, options):
    if network_paused() and (operation in ("call", "run", "mcp") or
                             (operation == "prepare" and "--upload" in options)):
        raise ValueError(PAUSED)
    if operation == "update" and os.name == "nt" and authorized() and not options:
        configure(True, update_only=True)
        return 0
    if os.name != "nt" or not authorized() or not current():
        raise ValueError("请先在设置 → 本机应用中启用或更新 WsMJ。")
    scripts = {"mcp": "upload/server.mjs", "call": "upload/call.mjs", "doctor": "upload/smoke.mjs",
               "plan": ".agents/skills/mj-prompt-hylan/scripts/plan.mjs"}
    if operation in ("prepare", "run", "offline", "review", "picks", "timing"):
        scripts[operation] = f"batch/{operation}.mjs"
    if operation in ("mcp", "doctor") and options:
        raise ValueError("此操作不接受额外参数。")
    command = [HOME / "bun.exe", scripts[operation], *options]
    if operation in ("plan", "offline", "review", "picks", "timing"):
        from motionforge.agent_output import external_json
        return external_json(command, cwd=HOME)
    return subprocess.run(command, cwd=HOME, encoding="utf-8").returncode


def mj_status(*, start=False):
    if not authorized():
        return "未启用", "已禁止调用 WsMJ。"
    tray = HOME / "releases" / "WsMJ.Tray.exe"
    if not tray.is_file():
        return "未找到", "请在设置中重新启用插件。"
    if not (HOME / "tray/start-browser.mjs").is_file():
        return "安装不完整", "缺少 WsMJ 的 tray/start-browser.mjs。"

    def run(action, timeout):
        if not authorized():
            raise ValueError("WsMJ 已停用。")
        return subprocess.run(
            [tray, action], cwd=HOME, stdin=subprocess.DEVNULL,
            capture_output=True, encoding="utf-8", errors="replace", timeout=timeout,
            creationflags=FLAGS,
        )

    if start:
        # The tray owns process discovery and reuses any existing dedicated session.
        code = run("--ensure", 45).returncode
        if code == 4:
            return "端口占用", "请检查本机 9222 端口是否被其他程序占用。"
        if code == 5:
            return "连接超时", "请检查 WsMJ 托盘提示和专用 Chrome。"
        if code:
            return "启动失败", "请检查 WsMJ 托盘和安装目录。"

    result = run("--status", 15)
    fields = dict(part.split("=", 1) for part in result.stdout.split() if "=" in part)
    state = (result.returncode, fields.get("running"), fields.get("ready"))
    if state == (0, "True", "True"):
        return "已连接", "专用 Chrome 端口已就绪 · 未检查登录状态，双击 WsMJ 托盘图标可登录。"
    if state == (1, "False", "False"):
        if start:
            return "启动失败", "专用 Chrome 已退出，请检查 WsMJ 托盘提示。"
        return "已就绪", "托盘已安装 · 专用 Chrome 未运行，联网时按需启动。"
    if result.returncode in (0, 1) and fields.get("running") == "True" and fields.get("ready") == "False":
        return "等待连接", "专用 Chrome 尚未就绪，请检查 WsMJ 托盘后重新检测。"
    return "检测失败", "未收到有效的 WsMJ 托盘状态。"
