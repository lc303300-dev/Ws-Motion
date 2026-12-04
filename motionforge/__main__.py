"""MotionForge local command-line interface."""

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from motionforge.export.ffmpeg_pipe import render_project
from motionforge.export.verify import verify
from motionforge.io import project_delivery_directory
from motionforge.renderer.skia_engine import Renderer
from motionforge.schema import load_project


def spec_path(location: Path):
    return (location / "spec.json" if location.is_dir() else location).resolve()


def report(value, destination=None):
    rendered = json.dumps(value, ensure_ascii=False, indent=2)
    if destination:
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)


def render_command(args):
    path = spec_path(args.project)
    project = load_project(path)
    warnings = Renderer(project, path.parent).registry.warnings()
    if warnings:
        print(json.dumps({"fontWarnings": warnings}, ensure_ascii=False), file=sys.stderr)
    output = args.output or (project_delivery_directory(path.parent) / f"motion.{args.format or 'mp4'}")
    if args.format and output.suffix.lower() != f".{args.format}":
        raise ValueError("output extension does not match --format")
    report(render_project(project, path.parent, output, bitrate_mbps=args.bitrate))
    return 0


def snapshot_command(args):
    path = spec_path(args.project)
    project = load_project(path)
    if not 0 <= args.time < project.meta.duration or not 0 < args.scale <= 1:
        raise ValueError("snapshot time must lie in the project and scale in (0, 1]")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with Renderer(project, path.parent) as renderer:
        image, box = renderer.render(args.time, scale=args.scale, alpha=args.alpha, collect_boxes=args.boxes)
        image.makeImageSnapshot().save(str(args.output))
    if args.boxes:
        report(box)
    return 0


def render_contact_sheet(
    location: Path,
    *,
    times=None,
    count: int = 8,
    columns: int = 4,
    scale: float = 0.35,
    output: Path | None = None,
):
    from PIL import Image, ImageDraw

    path = spec_path(location)
    project = load_project(path)
    duration = project.meta.duration
    fps = project.meta.fps
    if not 0 < scale <= 1:
        raise ValueError("contact-sheet scale must lie in (0, 1]")
    total_frames = max(1, round(duration * fps))
    last = max(0.0, (total_frames - 1) / fps)
    if times:
        sampled = []
        for raw_t in times:
            t = float(raw_t)
            if not 0 <= t < duration:
                raise ValueError(f"contact-sheet time {t} must lie in [0, {duration})")
            sampled.append(min(last, round(t * fps) / fps))
    else:
        n = max(1, min(24, int(count)))
        if n == 1 or last == 0:
            sampled = [0.0]
        else:
            sampled = sorted({min(last, round((last * i / (n - 1)) * fps) / fps) for i in range(n)})

    cols = max(1, min(len(sampled), int(columns)))
    rows = (len(sampled) + cols - 1) // cols
    out_path = (output if output is not None else path.parent / ".cache" / "agent-contact-sheet.jpg").resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    with Renderer(project, path.parent) as renderer:
        tw, th = renderer.size(scale)
        pad, label_h = 8, 22
        cell_w, cell_h = tw + pad, th + pad + label_h
        sheet = Image.new("RGB", (cols * cell_w + pad, rows * cell_h + pad), "#181A1F")
        draw = ImageDraw.Draw(sheet)
        for idx, t in enumerate(sampled):
            pixels = renderer.rgba(t, scale=scale)
            tile = Image.frombytes("RGBA", (tw, th), pixels).convert("RGB")
            x = pad + (idx % cols) * cell_w
            y = pad + (idx // cols) * cell_h
            sheet.paste(tile, (x, y))
            draw.text((x + 4, y + th + 4), f"{t:.2f}s  f{round(t * fps)}", fill="#E6E8EE")
    if out_path.suffix.lower() == ".png":
        sheet.save(out_path)
    else:
        sheet.save(out_path, quality=90)
    return {
        "output": str(out_path),
        "project": str(path),
        "title": project.meta.title,
        "duration": duration,
        "fps": fps,
        "tileSize": {"width": tw, "height": th},
        "times": sampled,
    }


def contact_sheet_command(args):
    report(
        render_contact_sheet(
            args.project,
            times=args.times,
            count=args.count,
            columns=args.columns,
            scale=args.scale,
            output=args.output,
        )
    )
    return 0


def validate_project(location: Path):
    path = spec_path(location)
    project = load_project(path)
    from motionforge.core.font_registry import FontRegistry
    from motionforge.schema.project import resolve_asset

    for key, asset in project.assets.items():
        try:
            resolve_asset(path.parent, asset.src)
        except (OSError, ValueError) as error:
            raise ValueError(f"assets.{key}.src ({path.parent / asset.src}): {error}") from error
    warnings = FontRegistry(project, path.parent).warnings()
    return {
        "valid": not any(item["missing"] for item in warnings),
        "schemaVersion": project.schemaVersion,
        "project": str(path),
        "title": project.meta.title,
        "duration": project.meta.duration,
        "fps": project.meta.fps,
        "canvas": {"width": project.meta.renderCanvas.width, "height": project.meta.renderCanvas.height},
        "layerCount": len(project.compositions["main"].layers),
        "audioTrackCount": len(project.audio.tracks),
        "fontWarnings": warnings,
    }


def validate_command(args):
    summary = validate_project(args.project)
    report(summary)
    return int(not summary["valid"])


def verify_command(args):
    project = load_project(spec_path(args.project)) if args.project else None
    result = verify(args.video, project, still=args.still, motion=args.motion, reference=args.reference,
                    reference_time=args.at, out_dir=args.frames)
    report(result, args.json)
    return 0 if result["pass"] else 1


def export_ae_command(args):
    from motionforge.ae.runner import build_project

    result = build_project(spec_path(args.project), inspect=args.verify, compile_only=args.compile_only,
                           support_files=args.support_files)
    report(result)
    return int(not result.get("verification", {}).get("pass", True))


def verify_ae_command(args):
    from motionforge.ae.verify_ae import verify_ae

    result = verify_ae(spec_path(args.project), args.movie)
    report(result)
    return int(not result["pass"])


def _port_open(port):
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.3)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def _wait_port_closed(port, timeout=4.0):
    import time

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _port_open(port):
            return True
        time.sleep(0.1)
    return not _port_open(port)


def _find_studio_pid(port):
    import os
    import subprocess

    if os.name == "nt":
        script = (
            f"$pids = Get-NetTCPConnection -LocalPort {port} -State Listen -ErrorAction SilentlyContinue "
            "| Select-Object -ExpandProperty OwningProcess -Unique; "
            "foreach ($p in $pids) { "
            "$proc = Get-CimInstance Win32_Process -Filter \"ProcessId=$p\" -ErrorAction SilentlyContinue; "
            "if ($proc -and $proc.CommandLine -match 'motionforge' -and $proc.CommandLine -match 'studio') { $p } "
            "}"
        )
        res = subprocess.run(["powershell", "-NoProfile", "-Command", script],
                             capture_output=True, encoding="utf-8", timeout=5)
        for line in res.stdout.splitlines():
            if line.strip().isdigit():
                return int(line.strip())
    else:
        try:
            res = subprocess.run(["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-t"],
                                 capture_output=True, encoding="utf-8", timeout=5)
            for line in res.stdout.splitlines():
                if not line.strip().isdigit():
                    continue
                pid = int(line.strip())
                cmd = subprocess.run(["ps", "-p", str(pid), "-o", "command="],
                                     capture_output=True, encoding="utf-8", timeout=5).stdout
                if "motionforge" in cmd and "studio" in cmd:
                    return pid
        except (OSError, subprocess.SubprocessError):
            pass
    return None


def _http_json(url, *, method="GET"):
    from urllib.error import HTTPError
    from urllib.request import Request, urlopen

    req = Request(url, method=method, data=b"" if method == "POST" else None)
    try:
        with urlopen(req, timeout=2.0) as resp:
            try:
                return resp.status, json.loads(resp.read().decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                return resp.status, None
    except HTTPError as err:
        return err.code, None


def _is_legacy_studio(port):
    from urllib.error import HTTPError
    from urllib.request import urlopen

    try:
        with urlopen(f"http://127.0.0.1:{port}/", timeout=2.0) as resp:
            return "MotionForge Studio Lite" in resp.read(4096).decode("utf-8", errors="ignore")
    except (HTTPError, OSError):
        return False


RESTART_EXIT_CODE = 75


def _wait_health(port, timeout=6.0, process=None):
    import time

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process is not None and process.poll() is not None:
            break
        try:
            code, info = _http_json(f"http://127.0.0.1:{port}/api/health")
            if code == 200 and isinstance(info, dict) and info.get("service") == "motionforge-studio":
                return info
        except OSError:
            pass
        time.sleep(0.15)
    return None


def resolve_studio_target(project=None):
    from motionforge.studio.server import TASKS, task_projects

    projects_map = task_projects(TASKS)
    if project is None or str(project).strip() == "":
        if projects_map:
            default_key = sorted(
                projects_map,
                key=lambda k: (not k.startswith("_archive/"), Path(k).name[:8].isdigit(), k),
                reverse=True,
            )[0]
            target = projects_map[default_key]
        else:
            target = (TASKS / "_template/project/spec.json").resolve()
    elif isinstance(project, str) and project in projects_map:
        target = projects_map[project]
    else:
        target = spec_path(Path(project)).resolve()
    project_id = next((k for k, v in projects_map.items() if v == target), ".")
    return target, project_id, TASKS


def _ensure_stdio_log(tasks_dir: Path):
    if sys.stdout is not None and sys.stderr is not None:
        return
    log_path = tasks_dir / "_cache" / "studio.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    stream = log_path.open("a", encoding="utf-8", buffering=1)
    if sys.stdout is None:
        sys.stdout = stream
    if sys.stderr is None:
        sys.stderr = stream


def ensure_studio(project=None, *, port: int = 8765, replace: bool = False, detach: bool = False):
    import os
    import signal
    import subprocess
    import time
    from urllib.parse import quote

    from motionforge.studio.server import has_console, is_isolated_desktop, studio_signature

    target, project_id, tasks_dir = resolve_studio_target(project)
    if not 1 <= port <= 65535:
        raise RuntimeError(f"Studio Lite 端口须在 1–65535 之间：{port}")
    try:
        validation = validate_project(target)
    except (OSError, ValueError) as error:
        template = tasks_dir / "_template" / "project"
        call = "& " if os.name == "nt" else ""
        raise RuntimeError(
            f"无法加载 Studio Lite 项目 {target}\n{error}\n"
            f'可显式启动空白模板：{call}"{sys.executable}" -m motionforge studio "{template}" --port {port} --detach'
        ) from error
    query = "" if project_id == "." else f"?project={quote(project_id, safe='')}"
    base_url = f"http://127.0.0.1:{port}/{query}"
    details = {"url": base_url, "projectId": project_id, "validation": validation}

    if _port_open(port):
        try:
            code, info = _http_json(f"http://127.0.0.1:{port}/api/health")
        except OSError:
            code, info = None, None
        if code == 200 and isinstance(info, dict) and info.get("service") == "motionforge-studio":
            same_code = info.get("signature") == studio_signature()
            same_tasks = Path(info.get("tasksRoot", "")).resolve() == tasks_dir.resolve()
            same_initial = project_id != "." or info.get("initialSpec") == str(target)
            upgrade_from_sandbox = bool(info.get("isolatedDesktop")) and not is_isolated_desktop()
            upgrade_to_console = (info.get("hasConsole") is not True) and (detach or has_console())
            if same_code and same_tasks and same_initial and not replace and not upgrade_from_sandbox and not upgrade_to_console:
                return {"action": "reused", **details, "health": info}
            host_terminal_running = info.get("isolatedDesktop") is False
            if host_terminal_running and is_isolated_desktop() and same_initial and not replace and not upgrade_to_console:
                if info.get("canRestart") and same_tasks:
                    try:
                        _http_json(f"http://127.0.0.1:{port}/api/restart", method="POST")
                        time.sleep(0.25)
                        restarted = _wait_health(port, 8.0)
                        if restarted and restarted.get("signature") == studio_signature():
                            return {"action": "restarted", **details, "health": restarted}
                    except OSError:
                        pass
                return {"action": "reused_host", **details, "health": info}
            if info.get("canRestart") and same_tasks and same_initial and not upgrade_from_sandbox:
                try:
                    _http_json(f"http://127.0.0.1:{port}/api/restart", method="POST")
                    time.sleep(0.25)
                    restarted = _wait_health(port, 8.0)
                    if restarted and restarted.get("signature") == studio_signature():
                        return {"action": "restarted", **details, "health": restarted}
                except OSError:
                    pass
            try:
                _http_json(f"http://127.0.0.1:{port}/api/shutdown", method="POST")
            except OSError:
                pass
            if not _wait_port_closed(port, 4.0) and isinstance(info.get("pid"), int):
                try:
                    os.kill(info["pid"], signal.SIGTERM)
                except OSError:
                    pass
                _wait_port_closed(port, 3.0)
        elif _is_legacy_studio(port):
            pid = _find_studio_pid(port)
            if pid is not None:
                try:
                    os.kill(pid, signal.SIGTERM)
                except OSError:
                    pass
                _wait_port_closed(port, 4.0)
        if _port_open(port):
            raise RuntimeError(f"端口 {port} 仍被占用。请通过 --port 或 MCP 的 port 参数指定备用端口。")

    if not detach:
        return {"action": "serve", **details, "target": target, "tasks": tasks_dir}

    exe = Path(sys.executable)
    options = {}
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
    if os.name == "nt":
        python_exe = exe.with_name("python.exe")
        if python_exe.is_file():
            exe = python_exe
        options["creationflags"] = subprocess.CREATE_NEW_CONSOLE
        env["MOTIONFORGE_STUDIO_CONSOLE"] = "1"
    else:
        options["start_new_session"] = True

    log_dir = tasks_dir / "_cache"
    log_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(prefix=f"studio-{port}-", suffix=".log", dir=log_dir, delete=False) as log_file:
        log_path = Path(log_file.name)
        try:
            process = subprocess.Popen(
                [str(exe), "-m", "motionforge", "studio", str(target), "--port", str(port)],
                cwd=str(Path(__file__).resolve().parents[1]),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=log_file,
                stderr=subprocess.STDOUT,
                close_fds=True,
                **options,
            )
        except OSError as error:
            raise RuntimeError(f"无法启动 Studio Lite 子进程：{error}\n日志：{log_path}") from error
    health = _wait_health(port, 10.0, process=process)
    if health is None:
        exit_code = process.poll()
        reason = "启动超时" if exit_code is None else f"子进程已退出，退出码 {exit_code}"
        with log_path.open("rb") as stream:
            stream.seek(max(0, log_path.stat().st_size - 8192))
            output = stream.read().decode("utf-8", errors="replace").strip()
        raise RuntimeError(
            f"Studio Lite {reason}（端口 {port}）\n日志：{log_path}\n{output}\n"
            "如端口受限或被占用，请通过 --port 或 MCP 的 port 参数指定备用端口。"
        )
    return {"action": "started", **details, "health": health, "logPath": str(log_path)}


class StudioConsoleStream:
    def __init__(self, log, console):
        self.log = log
        self.console = console

    def write(self, text):
        written = self.log.write(text)
        self.log.flush()
        self.console.write(text)
        self.console.flush()
        return written

    def flush(self):
        self.log.flush()
        self.console.flush()

    def isatty(self):
        return self.console.isatty()


def studio_command(args):
    import os
    import subprocess
    import uvicorn

    from motionforge.studio.server import TASKS, create_app, is_isolated_desktop

    _ensure_stdio_log(TASKS)
    if os.name == "nt" and os.environ.get("MOTIONFORGE_STUDIO_CONSOLE") == "1":
        try:
            console = open("CONOUT$", "w", encoding="utf-8")
        except OSError:
            pass  # The redirected log is still available without an attached console.
        else:
            sys.stdout = StudioConsoleStream(sys.stdout, console)
            sys.stderr = StudioConsoleStream(sys.stderr, console)
    if not args.serve:
        try:
            result = ensure_studio(args.project, port=args.port, replace=args.replace, detach=args.detach)
        except RuntimeError as error:
            print(error)
            return 1
        if result["action"] != "serve":
            labels = {
                "started": "Studio Lite 已在后台启动",
                "reused": "Studio Lite 已在运行，直接复用",
                "restarted": "Studio Lite 已在宿主机进程热更新并复用",
                "reused_host": "Studio Lite 已在宿主机运行（保留桌面打开能力），当前直接复用",
            }
            print(f"{labels.get(result['action'], 'Studio Lite 已就绪')}：{result['url']}")
            if result.get("logPath"):
                print(f"日志：{result['logPath']}")
            return 0
        target = result["target"]
    else:
        target, _, _ = resolve_studio_target(args.project)

    if not args.serve and not is_isolated_desktop():
        if os.name == "nt":
            try:
                import ctypes

                ctypes.windll.kernel32.SetConsoleTitleW(f"MotionForge Studio Lite - http://127.0.0.1:{args.port}")
            except Exception:
                pass
            print(f"MotionForge Studio Lite: http://127.0.0.1:{args.port}/ (按 Ctrl+C 或关闭此窗口即可退出)")
        while True:
            cmd = [sys.executable, "-m", "motionforge", "studio", str(target), "--port", str(args.port), "--serve"]
            proc = subprocess.run(cmd)
            if proc.returncode != RESTART_EXIT_CODE:
                return proc.returncode
            _wait_port_closed(args.port, 4.0)

    holder = {"restart": False}

    def trigger_shutdown():
        if holder.get("server"):
            holder["server"].should_exit = True

    def trigger_restart():
        holder["restart"] = True
        trigger_shutdown()

    app = create_app(target, shutdown=trigger_shutdown, restart=trigger_restart if args.serve else None)
    use_colors = bool(sys.stdout and getattr(sys.stdout, "isatty", lambda: False)())
    config = uvicorn.Config(app, host="127.0.0.1", port=args.port, use_colors=use_colors,
                            ws="websockets-sansio", ws_per_message_deflate=False, log_level="info")
    server = uvicorn.Server(config)
    holder["server"] = server
    server.run()
    return RESTART_EXIT_CODE if holder["restart"] else 0


def extract_command(args):
    if args.kind == "ai":
        from motionforge.importers.ai2spec import extract_ai

        result = extract_ai(args.source.resolve(strict=True), args.output.resolve(), pages_spec=args.pages_spec,
                            pages=args.page, fps=args.fps, duration=args.duration, render_width=args.width,
                            animate=args.animate)
    elif args.kind == "pdf":
        from motionforge.importers.pdf2spec import extract_pdf

        result = extract_pdf(args.source.resolve(strict=True), args.output.resolve(), pages=args.page,
                             fps=args.fps, duration=args.duration, render_width=args.width)
    else:
        from motionforge.importers.psd_layers import main as psd_main

        args.output.mkdir(parents=True, exist_ok=True)
        return psd_main(["inspect", str(args.source.resolve(strict=True)), "--json", str(args.output / "layers.json")])
    report({"projects": [str(path) for path in result]})
    return 0


def batch_command(args):
    from motionforge.export.batch_runner import batch

    result = batch(args.projects, args.output, workers=args.workers, format=args.format, bitrate=args.bitrate)
    report({"pass": result["pass"], "clips": result["clips"], "workers": result["workers"],
            "seconds": result["seconds"], "report": str(args.output.resolve() / "batch-report.json")})
    return int(not result["pass"])


def inspire_command(args):
    from motionforge.knowledge import search

    report({"query": args.query, "matches": search(args.query, args.top, dynamic=args.dynamic)}, args.json)
    return 0


def backgrounds_command(args):
    from motionforge.importers.video_backgrounds import run_pipeline

    if args.wait <= 0:
        raise ValueError("--wait must be positive")
    result = run_pipeline(args.approval, args.projects, args.gfx, args.work, args.title, args.wait)
    report(result)
    return 0


def dsh_check_command(args):
    if sys.platform == "darwin":
        install = Path(os.environ.get("DSH_HARNESS_DIR", "/Applications/DSH NEXT.app"))
        binary = install / "Contents/MacOS/DSH NEXT"
        cli = install / "Contents/Resources/app.asar/lib/desktop-cli.js"
    else:
        install = Path(os.environ.get("DSH_HARNESS_DIR", "C:/Program Files/DSH NEXT"))
        binary = install / "DSH NEXT.exe"
        cli = install / "resources/app.asar/lib/desktop-cli.js"
    if not binary.is_file():
        raise ValueError("找不到 DSH NEXT，可用 DSH_HARNESS_DIR 指定安装目录")
    command = [str(binary), "--expose-internals", str(cli), "--profile", args.profile]
    env = {**os.environ, "ELECTRON_RUN_AS_NODE": "1", "OPENMOTION_TELEMETRY": "0"}
    options = {"env": env, "capture_output": True, "encoding": "utf-8", "errors": "replace"}
    if os.name == "nt":
        options["creationflags"] = subprocess.CREATE_NO_WINDOW
    checked = subprocess.run([*command, "--help"], timeout=25, **options)
    available = checked.returncode == 0 and "--json" in checked.stdout and "--permission-mode" in checked.stdout
    result = {"profile": args.profile, "headlessAvailable": available, "exitCode": checked.returncode}
    if not available and checked.returncode != 0:
        detail = (checked.stderr or "").strip().splitlines()
        if detail:
            result["error"] = detail[0]
        if args.profile == "desktop":
            result["hint"] = (
                "The desktop profile is managed exclusively by the Electron application and cannot be "
                "probed from a CLI process. Use --profile headless."
            )
    if available and args.smoke:
        provider, separator, model = args.model.partition(":")
        if not separator or not provider or not model:
            raise ValueError("--model expects provider:model")
        cache = Path(__file__).resolve().parents[1] / "tasks/_cache"
        cache.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=cache, suffix=".yml", delete=False, mode="w", encoding="utf-8") as overlay:
            path = Path(overlay.name)
            json.dump([{"id": "agent-default-model", "name": "@deepseek-ai/dsh-agent-default-model",
                        "config": {"provider": provider, "model": model}}], overlay)
        try:
            smoke = subprocess.run([*command, "--patch", str(path), "--json", "--permission-mode", "read-only",
                                    "--approval-policy", "never", "-"], cwd=cache, timeout=35, **options,
                                   input="Reply only with MOTIONFORGE_DSH_OK. Do not call tools.\n")
            final = next((json.loads(line) for line in reversed(smoke.stdout.splitlines())
                          if line.startswith('{"type":"final"')), {})
            passed = smoke.returncode == 0 and final.get("text", "").strip() == "MOTIONFORGE_DSH_OK"
            result.update(model=args.model, smokePassed=passed, exitCode=smoke.returncode,
                          errorCode=final.get("reason", {}).get("error", {}).get("code"))
        except subprocess.TimeoutExpired:
            result.update(model=args.model, smokePassed=False, errorCode="timeout")
        finally:
            path.unlink(missing_ok=True)
    report(result)
    return int(not (available and result.get("smokePassed", True)))


def parser():
    app = argparse.ArgumentParser(prog="motionforge", description=__doc__)
    commands = app.add_subparsers(dest="command", required=True)
    render = commands.add_parser("render", help="Render MP4, ProRes 4444 MOV, or VP9 Alpha WebM")
    render.add_argument("project", type=Path)
    render.add_argument("-o", "--output", type=Path)
    render.add_argument("--format", choices=("mp4", "mov", "webm"))
    render.add_argument("--bitrate", type=float, default=25)
    render.set_defaults(handler=render_command)
    validate = commands.add_parser("validate", help="Validate the schema and font coverage")
    validate.add_argument("project", type=Path)
    validate.set_defaults(handler=validate_command)
    snapshot = commands.add_parser("snapshot", help="Draw a deterministic PNG frame")
    snapshot.add_argument("project", type=Path)
    snapshot.add_argument("-o", "--output", type=Path, required=True)
    snapshot.add_argument("--time", type=float, default=0)
    snapshot.add_argument("--scale", type=float, default=1)
    snapshot.add_argument("--alpha", action="store_true", default=None)
    snapshot.add_argument("--boxes", action="store_true")
    snapshot.set_defaults(handler=snapshot_command)
    sheet = commands.add_parser("contact-sheet", help="Render a labeled multi-frame contact sheet for Agent review")
    sheet.add_argument("project", type=Path)
    sheet.add_argument("-o", "--output", type=Path)
    sheet.add_argument("--times", type=float, nargs="+")
    sheet.add_argument("--count", type=int, default=8)
    sheet.add_argument("--columns", type=int, default=4)
    sheet.add_argument("--scale", type=float, default=0.35)
    sheet.set_defaults(handler=contact_sheet_command)
    inspect = commands.add_parser("verify", help="Decode and check an exported video")
    inspect.add_argument("video", type=Path)
    inspect.add_argument("--project", type=Path)
    inspect.add_argument("--still", nargs=2, type=float, action="append", metavar=("START", "END"))
    inspect.add_argument("--motion", nargs=2, type=float, action="append", metavar=("START", "END"))
    inspect.add_argument("--reference", type=Path)
    inspect.add_argument("--at", type=float)
    inspect.add_argument("--frames", type=Path)
    inspect.add_argument("--json", type=Path)
    inspect.set_defaults(handler=verify_command)
    ae = commands.add_parser("export-ae", help="Compile and build the native After Effects project")
    ae.add_argument("project", type=Path)
    mode = ae.add_mutually_exclusive_group()
    mode.add_argument("--verify", action="store_true", help="Render the saved queue and compare eight frames")
    mode.add_argument("--compile-only", action="store_true", help="Write the manifest and collected assets")
    ae.add_argument("--support-files", type=Path)
    ae.set_defaults(handler=export_ae_command)
    ae_verify = commands.add_parser("verify-ae", help="Compare an existing AE render against Skia")
    ae_verify.add_argument("project", type=Path)
    ae_verify.add_argument("movie", type=Path)
    ae_verify.set_defaults(handler=verify_ae_command)
    studio = commands.add_parser("studio", help="Serve the zero-build local Studio Lite editor")
    studio.add_argument("project", nargs="?", help="Task ID, project directory, or spec.json path")
    studio.add_argument("--port", type=int, default=8765)
    studio.add_argument("--replace", action="store_true", help="Replace an existing Studio Lite instance on this port")
    studio.add_argument("--detach", action="store_true", help="Start or reuse Studio Lite independently and exit")
    studio.add_argument("--serve", action="store_true", help=argparse.SUPPRESS)
    studio.set_defaults(handler=studio_command)
    extract = commands.add_parser("extract", help="Extract editable Illustrator, PDF or PSD data")
    extract.add_argument("kind", choices=("ai", "pdf", "psd"))
    extract.add_argument("source", type=Path)
    extract.add_argument("-o", "--output", type=Path, required=True)
    extract.add_argument("--pages-spec", type=Path)
    extract.add_argument("--page", type=int, action="append")
    extract.add_argument("--fps", type=float, default=30)
    extract.add_argument("--duration", type=float, default=6)
    extract.add_argument("--width", type=int)
    extract.add_argument("--animate", action="store_true")
    extract.set_defaults(handler=extract_command)
    batch_parser = commands.add_parser("batch", help="Render and check task projects concurrently")
    batch_parser.add_argument("projects", type=Path, nargs="+")
    batch_parser.add_argument("-o", "--output", type=Path, required=True)
    batch_parser.add_argument("--workers", type=int, default=3)
    batch_parser.add_argument("--format", choices=("mp4", "mov", "webm"), default="mp4")
    batch_parser.add_argument("--bitrate", type=float, default=25)
    batch_parser.set_defaults(handler=batch_command)
    inspire = commands.add_parser("inspire", help="Search local style recipes and reference storyboards")
    inspire.add_argument("--query", required=True)
    inspire.add_argument("--top", type=int, default=5)
    inspire.add_argument("--dynamic", action="store_true", help="Only return cases with a playable OpenMotion demo")
    inspire.add_argument("--json", type=Path, help="Save the shortlist to a task's working directory")
    inspire.set_defaults(handler=inspire_command)

    backgrounds = commands.add_parser("backgrounds", help="Apply confirmed local or Dreamina artboard backgrounds")
    backgrounds.add_argument("projects", type=Path, help="Directory containing the extracted pNN projects")
    backgrounds.add_argument("--approval", type=Path, required=True)
    backgrounds.add_argument("--gfx", type=Path, help="Isolated source plates (defaults to gfx under --work)")
    backgrounds.add_argument("--work", type=Path, required=True, help="Task working directory for job state and reports")
    backgrounds.add_argument("--title", default="MotionForge 视频底图")
    backgrounds.add_argument("--wait", type=int, default=600, help="Time budget in seconds")
    backgrounds.set_defaults(handler=backgrounds_command)

    dsh = commands.add_parser("dsh-check", help="Check the installed external DSH headless profile")
    dsh.add_argument("--profile", default="headless",
                     help="DSH profile to probe; must be a CLI profile (headless, acp, web). "
                          "The desktop profile is managed exclusively by the Electron application")
    dsh.add_argument("--smoke", action="store_true", help="Send a fixed read-only prompt through the configured model")
    dsh.add_argument("--model", default="workbuddy-ai:deepseek-v4.1-flash", help="Provider and model for the smoke test")
    dsh.set_defaults(handler=dsh_check_command)
    return app


def main(argv=None):
    os.environ["PYTHONUTF8"] = "1"
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    args = parser().parse_args(argv)
    try:
        return args.handler(args)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"motionforge: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
