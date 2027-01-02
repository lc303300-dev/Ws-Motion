"""On-demand checks for local production tools."""
from concurrent.futures import Future
import json
import os
from pathlib import Path
import shutil
import subprocess
import threading
import sys
import time

from motionforge.io import file_version, regular_file


APP_DIR = Path(__file__).resolve().parents[2] / ".motionforge/apps"
FINISHING = {"ae": "After Effects", "pr": "Premiere Pro", "jianying": "剪映专业版"}
FINISHING_FORMATS = {"ae": "分层 AEP 与资源", "pr": "Premiere XML 与资源", "jianying": "剪映草稿 ZIP"}
NATIVE = {"blender": "Blender", "ableton": "Ableton Live 12 Suite", "codex": "Codex CLI", **FINISHING}
NATIVE["antigravity"] = "Antigravity CLI"
SWITCH = ("enable", "disable")
APP_ACTIONS = {"blender": SWITCH, "codex": SWITCH, "ableton": (*SWITCH, "start"),
               "antigravity": SWITCH, "wsmj": (*SWITCH, "start"), "wsmj-fast": SWITCH, **dict.fromkeys(FINISHING, SWITCH)}


def require_enabled(name):
    if not permission(name):
        group = "AI 服务 → CLI" if name in ("codex", "antigravity") else "本机应用"
        raise ValueError(f"请先在设置 → {group}中开启 {NATIVE[name]}，允许 Agent 调用。")


def blender_status():
    from motionforge.blender.bridge import doctor

    try:
        info = doctor()
    except ValueError as exc:
        if str(exc).startswith("Blender 自检失败"):
            return "自检失败", "请运行 motionforge blender doctor 查看错误。"
        return "未能验证", str(exc)
    return "可调用", f"{info['version']} · bpy 自检通过 · {info['executable']}"


def music_cli():
    repo = Path(__file__).resolve().parents[2]
    entry = "Scripts/wsmusic.exe" if os.name == "nt" else "bin/wsmusic"
    for base in (repo, repo.parent):
        local = base / "WsMusic" / ".venv" / entry
        if local.is_file():
            return local
    return shutil.which("wsmusic")


def live_status():
    require_enabled("ableton")
    cli = music_cli()
    if not cli:
        return "无法检测", "请按 WINDOWS-DEPLOYMENT.md 安装仓库内的 WsMusic。"
    result = subprocess.run(
        [cli, "live", "status"], capture_output=True, encoding="utf-8", errors="replace",
        env={**os.environ, "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"},
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=15,
    )
    if result.returncode:
        if "no verified response" in result.stderr:
            if os.name == "nt":
                from . import live_tray
                if live_tray.running() or live_tray.managed():
                    return "等待连接", "Live 正在启动或未响应，请检查 MIDI 控制界面的 WsMusicOSC。"
                if live_tray.EXE.is_file():
                    return "已就绪", "已安装 · 未运行，使用 Live 功能时自动在后台启动。"
                return "未找到", "默认安装位置没有 Live 12 Suite。"
            return "未连接", "请启动 Live 12，并确认 MIDI 控制界面已启用 WsMusicOSC。"
        if "Unexpected host version" in result.stderr or "Unsupported WsMusicOSC" in result.stderr:
            return "版本不兼容", "需要 Live 12 和 WsMusicOSC 协议 2。"
        return "检测失败", "请检查 UDP 11001 是否被占用，或运行 wsmusic live status 排查。"
    # Never forward the current Set, track names or raw subprocess output.
    info = json.loads(result.stdout)
    version = info.get("version")
    if not isinstance(version, list) or len(version) < 2 or not all(type(v) is int for v in version):
        return "检测失败", "未收到有效的 Live 版本。"
    if version[0] != 12 or info.get("protocol") != 2:
        return "版本不兼容", "需要 Live 12 和 WsMusicOSC 协议 2。"
    detail = ".".join(map(str, version)) + " · WsMusicOSC 协议 2 已响应"
    if os.name == "nt":
        from . import live_tray
        if live_tray.managed():
            detail += " · 双击托盘图标显示或收起"
    return "已连接", detail


def ensure_live():
    require_enabled("ableton")
    status, detail = live_status()
    if status == "已就绪":
        log = Path(__file__).resolve().parents[2] / "tasks/_cache/live-tray.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a", encoding="utf-8") as stream:
            tray = subprocess.Popen(
                [sys.executable, "-m", "motionforge.studio.live_tray"],
                cwd=log.parents[2], stdin=subprocess.DEVNULL, stdout=stream, stderr=stream,
                creationflags=subprocess.CREATE_NO_WINDOW, env={**os.environ, "PYTHONUTF8": "1"})
        time.sleep(0.6)
        if tray.poll() not in (None, 0):
            return "启动失败", "请查看 tasks/_cache/live-tray.log。"
    elif status != "等待连接":
        return status, detail
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        time.sleep(1)
        status, detail = live_status()
        if status == "已就绪":
            return "启动失败", "Live 已退出，请查看托盘日志。"
        if status != "等待连接":
            return status, detail
    return "连接超时", "请打开 Live 检查启动提示和 WsMusicOSC。"


def live_command(args):
    require_enabled("ableton")
    cli = music_cli()
    if not cli:
        raise ValueError("找不到 WsMusic")
    if args.operation not in ("status", "plan", "stop", "save", "export") and not {"-h", "--help"}.intersection(args.options):
        status, detail = ensure_live()
        if status != "已连接":
            raise RuntimeError(detail)
        if args.operation == "ensure":
            print(detail)
            return 0
    require_enabled("ableton")
    command = [cli, "live", args.operation, *args.options]
    if args.operation in ("status", "plan", "browse", "inspect", "verify"):
        from motionforge.agent_output import external_json
        return external_json(command)
    return subprocess.run(command, encoding="utf-8").returncode


def mj_command(args):
    if args.operation == "enable":
        raise ValueError("请在设置 → 本机应用中开启 WsMJ，允许 Agent 调用。")
    if args.operation not in ("status", "ensure", "enable", "disable"):
        try:
            from plugins.wsmj.controller import execute
        except ImportError as exc:
            raise ValueError("缺少 WsMJ 插件，请更新 WsMotion。") from exc
        return execute(args.operation, args.options)
    result = check_app("wsmj", action="start" if args.operation == "ensure" else args.operation)
    from motionforge.agent_output import compact
    print(compact(result))
    if args.operation == "ensure":
        return int(result["status"] != "已连接")
    return 0 if result["status"] in ("已连接", "已就绪", "未启用") else 1


_locks = {name: threading.Lock() for name in APP_ACTIONS}
_probes = {}


def codex_status():
    from . import codex_images
    try:
        exe, rows, _ = codex_images.model_catalog()
        codex_images.select_worker(exe, rows, modalities=("text",), preferred=cli_model("codex"))
    except codex_images.ImageError as exc:
        return exc.status, str(exc)
    return "已就绪", "已检测到 Codex 模型，使用 ChatGPT 账号额度。"


def cli_model(name):
    if name not in ("codex", "antigravity"):
        raise ValueError("不支持的 CLI。")
    try:
        return json.loads((APP_DIR / (name + "-model.json")).read_text(encoding="utf-8"))["model"]
    except FileNotFoundError:
        return ""


def cli_models(name, selected=None):
    from motionforge.io import atomic_json
    from . import codex_images
    current = cli_model(name)
    require_enabled(name)
    token = permission(name)
    options = {}
    if selected != "":
        if name == "codex":
            try:
                exe, rows, _ = codex_images.model_catalog()
            except codex_images.ImageError as exc:
                raise ValueError(str(exc)) from None
            for row in rows:
                try:
                    worker = codex_images.select_worker(exe, [row], modalities=("text",))
                except codex_images.ImageError:
                    continue
                suffix = "" if "image" in row["inputModalities"] else "（仅文本）"
                options[worker.model] = worker.model + suffix
        else:
            from motionforge.antigravity import gemini_models, invoke
            options = gemini_models(invoke())
        if not options:
            raise ValueError("没有可用模型，请测试连接。")
    with _locks[name]:
        if not token or permission(name) != token:
            raise ValueError("授权已变化，请刷新。")
        if selected is not None:
            if selected and selected not in options:
                raise ValueError("模型不可用，请刷新列表。")
            atomic_json(APP_DIR / (name + "-model.json"), {"model": selected})
            current = selected
    return {"model": current, "options": options}


def permission(name):
    try:
        marker = APP_DIR.parent / "wsmj/enabled" if name == "wsmj" else APP_DIR / name
        info = marker.lstat()
    except OSError:
        return ""
    return file_version(info) if regular_file(info) else ""


def app_permissions():
    """Read user switches only, never locate or launch an application."""
    return {name: bool(permission(name)) for name in APP_ACTIONS}


def finishing_apps(permissions=None):
    """Advertise file handoff independently from connection and host availability."""
    rows = []
    for app, name in FINISHING.items():
        enabled = permissions[app] if permissions is not None else bool(permission(app))
        rows.append(dict(app=app, name=name, enabled=enabled, direct=False,
                         status="未直连" if enabled else "未启用", format=FINISHING_FORMATS[app],
                         detail="由 Agent 通过已授权插件核对。" if enabled else "可查本地记录并使用文件交付。"))
    return rows


def _off(name):
    if name in FINISHING:
        return dict(enabled=False, status="未启用", detail="仍可关联工程、查历史及使用文件交付。")
    detail = {"codex": "允许 Agent 分派任务和生成图像，使用 ChatGPT 额度。",
              "antigravity": "允许 Agent 通过 agy 调用 Gemini，使用 Google 账号额度。"
              }.get(name, "开启后允许 Agent 调用。")
    return {"enabled": False, "status": "未启用", "detail": detail}


def _native(name, action, start):
    """Join a simultaneous check, but never hold a switch hostage to an external program."""
    lock, marker = _locks[name], APP_DIR / name
    with lock:
        if action == "enable" and not marker.is_file():
            APP_DIR.mkdir(parents=True, exist_ok=True)
            marker.touch(exist_ok=False)
        elif action == "disable":
            marker.unlink(missing_ok=True)
        token = permission(name)
        if name == "wsmj-fast":
            return dict(enabled=bool(token), status="允许 Fast" if token else "仅 Relax",
                        detail="开启后默认使用 Fast，会消耗 Fast 时长。" if token else "所有新提交的任务仅使用 Relax。")
        if not token:
            return _off(name)
        if name in FINISHING:
            # This switch permits Agent readback. It does not install, discover or
            # authorize a host plug-in, or grant export and edit permissions.
            return dict(enabled=True, status="未直连",
                        detail="可由 Agent 通过已授权插件回传核对结果。修改与交付须另有明确指令。")
        login_on_enable = name == "antigravity" and action == "enable"
        key = (name, token, start, login_on_enable)
        pending = _probes.get(key)
        if pending is None:
            _probes[key] = future = Future()
    if pending is not None:
        return pending.result()
    try:
        if name == "blender":
            status, detail = blender_status()
        elif name == "codex":
            status, detail = codex_status()
        elif name == "antigravity":
            from motionforge.antigravity import status as agy_status
            status, detail = agy_status()
        else:
            status, detail = ensure_live() if start else live_status()
        with lock:
            current = permission(name)
            if current != token:
                status, detail = "授权已变化", "请重新检测当前状态。"
            elif login_on_enable and status == "未登录":
                from motionforge.antigravity import open_login
                status, detail = open_login()
            result = dict(enabled=True, status=status, detail=detail) if current else _off(name)
            future.set_result(result)
            return result
    except BaseException as exc:
        future.set_exception(exc)
        raise
    finally:
        with lock:
            _probes.pop(key, None)


def check_app(name, *, start=False, action="status"):
    try:
        if name in NATIVE or name == "wsmj-fast":
            return _native(name, action, start)
        lock = _locks[name]
        if not lock.acquire(blocking=False):
            return {"status": "正在检测", "detail": "另一项检测尚未结束，请稍后重试。"}
        try:
            try:
                from plugins.wsmj.controller import manage
            except ImportError:
                return {"status": "未安装", "detail": "缺少 WsMJ 插件，请更新 WsMotion。"}
            return manage("start" if start else action)
        finally:
            lock.release()
    except subprocess.TimeoutExpired:
        status, detail = "检测超时", "请稍后重新检测。"
    except (OSError, ValueError, KeyError, AttributeError):
        status, detail = "检测失败", "请检查本机程序和接入工具是否正常。"
    return {"status": status, "detail": detail, "enabled": bool(permission(name))}
