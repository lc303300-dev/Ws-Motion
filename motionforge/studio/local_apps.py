"""On-demand checks for local production tools."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import threading
import sys
import time


APP_DIR = Path(__file__).resolve().parents[2] / ".motionforge/apps"
NATIVE = {"blender": "Blender", "ableton": "Ableton Live 12 Suite"}


def require_enabled(name):
    if not (APP_DIR / name).is_file():
        raise ValueError(f"请先在设置 → 本机应用中开启 {NATIVE[name]}，允许 Agent 调用。")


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


_locks = {name: threading.Lock() for name in ("blender", "ableton", "wsmj")}


def check_app(name, *, start=False, action="status"):
    lock = _locks[name]
    if not lock.acquire(blocking=False):
        return {"status": "正在检测", "detail": "另一项检测尚未结束，请稍后重试。"}
    try:
        if name in NATIVE:
            marker = APP_DIR / name
            if action == "enable":
                APP_DIR.mkdir(parents=True, exist_ok=True)
                marker.touch()
            elif action == "disable":
                marker.unlink(missing_ok=True)
            if not marker.is_file():
                return {"enabled": False, "status": "未启用", "detail": "开启后允许 Agent 调用。"}
        if name == "blender":
            status, detail = blender_status()
        elif name == "wsmj":
            try:
                from plugins.wsmj.controller import manage
            except ImportError:
                return {"status": "未安装", "detail": "缺少 WsMJ 插件，请更新 WsMotion。"}
            return manage("start" if start else action)
        else:
            status, detail = ensure_live() if start else live_status()
    except subprocess.TimeoutExpired:
        status, detail = "检测超时", "请稍后重新检测。"
    except (OSError, ValueError, KeyError, AttributeError):
        status, detail = "检测失败", "请检查本机程序和接入工具是否正常。"
    finally:
        lock.release()
    return {"status": status, "detail": detail, "enabled": (APP_DIR / name).is_file()}
