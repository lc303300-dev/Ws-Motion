"""MotionForge local command-line interface."""

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from motionforge.core.canvas import LONG_EDGE, plan as canvas_plan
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
    render = project.meta.renderCanvas
    # Odd sides break MP4/WebM encoders outright; a different long edge is only a preference.
    blocking, advisories = [], []
    if render.width % 2 or render.height % 2:
        blocking.append(f"renderCanvas {render.width}×{render.height} is odd; MP4/WebM export will fail")
    longest = max(render.width, render.height)
    if longest != LONG_EDGE:
        advisories.append(f"renderCanvas longest edge is {longest}, standard is {LONG_EDGE}")
    return {
        "valid": not any(item["missing"] for item in warnings) and not blocking,
        "schemaVersion": project.schemaVersion,
        "project": str(path),
        "title": project.meta.title,
        "duration": project.meta.duration,
        "fps": project.meta.fps,
        "canvas": {"width": render.width, "height": render.height},
        "designCanvas": {"width": project.meta.designCanvas.width, "height": project.meta.designCanvas.height},
        "canvasIssues": blocking,
        "canvasAdvisories": advisories,
        "layerCount": len(project.compositions["main"].layers),
        "audioTrackCount": len(project.audio.tracks),
        "fontWarnings": warnings,
    }


def validate_command(args):
    summary = validate_project(args.project)
    report(summary)
    return int(not summary["valid"])


def canvas_command(args):
    """Report or rewrite render canvases onto the encoder-safe standard."""
    from motionforge.io import atomic_json
    from motionforge.schema.project import read_spec

    long_edge = args.long_edge
    targets = []
    for location in args.paths:
        location = location.resolve()
        if location.is_file():
            targets.append(location)
        elif location.is_dir() and (location / "spec.json").is_file():
            targets.append(location / "spec.json")
        elif location.is_dir():
            targets.extend(path for path in sorted(location.rglob("spec.json"))
                           if not {"_cache", "_archive"} & set(path.relative_to(location).parts))
        else:
            raise ValueError(f"{location}: expected a project directory or spec.json")
    if not targets:
        raise ValueError("no spec.json was selected")
    results = []
    for path in targets:
        spec = read_spec(path)
        meta = spec["meta"]
        design = meta["designCanvas"]
        current = dict(meta["renderCanvas"])
        wanted = canvas_plan(design, long_edge)["render"]
        row = {"project": str(path), "design": design, "current": current, "target": wanted,
               "changed": current != wanted}
        if args.write and row["changed"]:
            meta["renderCanvas"] = wanted
            atomic_json(path, spec)
            row["written"] = True
        results.append(row)
    report({"longEdge": long_edge, "projects": results,
            "changed": sum(1 for row in results if row["changed"])})
    return 0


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


RESTART_EXIT_CODE = 75


def _wait_health(port, timeout=6.0, process=None, previous_pid=None):
    import time

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process is not None and process.poll() is not None:
            break
        try:
            code, info = _http_json(f"http://127.0.0.1:{port}/api/health")
            if (code == 200 and isinstance(info, dict) and info.get("service") == "motionforge-studio"
                    and (previous_pid is None or info.get("pid") != previous_pid)):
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


def _studio_python():
    root = Path(__file__).resolve().parents[1]
    relative = "Scripts/python.exe" if os.name == "nt" else "bin/python"
    workspace_python = root / ".venv" / relative
    if workspace_python.is_file():
        return workspace_python
    current = Path(sys.executable)
    if os.name == "nt" and current.name.lower() == "pythonw.exe":
        return current.with_name("python.exe")
    return current


def _open_studio_terminal(target: Path, port: int, tasks_dir: Path):
    import shlex

    from motionforge.studio.server import is_isolated_desktop

    root = Path(__file__).resolve().parents[1]
    exe = _studio_python()
    args = ["-m", "motionforge", "studio", str(target), "--port", str(port)]
    if os.name == "nt" and not is_isolated_desktop():
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = 1  # SW_SHOWNORMAL
        return subprocess.Popen([str(exe), *args], cwd=root, startupinfo=startup,
                                creationflags=subprocess.CREATE_NEW_CONSOLE)
    if sys.platform == "darwin":
        cache = tasks_dir / "_cache"
        cache.mkdir(exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=cache, suffix=".command", delete=False,
                                         mode="w", encoding="utf-8") as stream:
            launcher = Path(stream.name)
            stream.write("#!/bin/sh\n"
                         f"rm -f -- {shlex.quote(str(launcher))}\n"
                         f"cd {shlex.quote(str(root))} || exit 1\n"
                         f"exec {shlex.join([str(exe), *args])}\n")
        try:
            launcher.chmod(0o700)
            subprocess.run(["open", "-a", "Terminal", str(launcher)], check=True,
                           capture_output=True, encoding="utf-8", timeout=8)
        except (OSError, subprocess.SubprocessError):
            launcher.unlink(missing_ok=True)
            raise
        return None
    command = subprocess.list2cmdline([str(exe), *args]) if os.name == "nt" else shlex.join([str(exe), *args])
    raise RuntimeError(f"当前会话无法打开可见终端。请在本机终端运行 {command}")


def ensure_studio(project=None, *, port: int = 8765, replace: bool = False, open_terminal: bool = False):
    from urllib.parse import quote

    from motionforge.studio.server import studio_signature

    target, project_id, tasks_dir = resolve_studio_target(project)
    if not 1 <= port <= 65535:
        raise RuntimeError(f"Studio Lite 端口须在 1–65535 之间：{port}")
    try:
        validation = validate_project(target)
    except (OSError, ValueError) as error:
        template = tasks_dir / "_template/project"
        call = "& " if os.name == "nt" else ""
        raise RuntimeError(
            f"无法加载 Studio Lite 项目 {target}\n{error}\n"
            f'可显式启动空白模板：{call}"{sys.executable}" -m motionforge studio "{template}" --port {port}'
        ) from error
    query = "" if project_id == "." else f"?project={quote(project_id, safe='')}"
    base_url = f"http://127.0.0.1:{port}"
    details = {"url": f"{base_url}/{query}", "projectId": project_id, "validation": validation}

    if _port_open(port):
        try:
            code, info = _http_json(f"{base_url}/api/health")
        except OSError:
            code, info = None, None
        if code == 200 and isinstance(info, dict) and info.get("service") == "motionforge-studio":
            if Path(info.get("tasksRoot", "")).resolve() != tasks_dir.resolve():
                raise RuntimeError(f"端口 {port} 上运行着另一工作区的 Studio Lite，请指定备用端口。")
            foreground = info.get("foreground") is True
            same_initial = project_id != "." or info.get("initialSpec") == str(target)
            same_python = Path(info.get("pythonExecutable", "")) == _studio_python()
            if foreground and same_initial and same_python and info.get("signature") == studio_signature() and not replace:
                return {"action": "reused", **details, "health": info}
            if foreground and same_initial and same_python and info.get("canRestart"):
                code, response = _http_json(f"{base_url}/api/restart", method="POST")
                if code == 200 and response and response.get("restarting"):
                    restarted = _wait_health(port, 15.0, previous_pid=info["pid"])
                    if restarted and restarted.get("foreground") and restarted.get("signature") == studio_signature():
                        return {"action": "restarted", **details, "health": restarted}
                    raise RuntimeError(f"Studio Lite 未能在原终端重启，请查看端口 {port} 的终端输出。")
            _http_json(f"{base_url}/api/shutdown", method="POST")
            _wait_port_closed(port, 6.0)
        if _port_open(port):
            raise RuntimeError(f"端口 {port} 仍被占用，请通过 --port 或 MCP 的 port 参数指定备用端口。")

    if not open_terminal:
        return {"action": "serve", **details, "target": target}
    process = _open_studio_terminal(target, port, tasks_dir)
    health = _wait_health(port, 15.0, process=process)
    if not health or not health.get("foreground"):
        raise RuntimeError(f"Studio Lite 未能在可见终端启动，请查看端口 {port} 的终端输出。")
    return {"action": "started", **details, "health": health}


def studio_command(args):
    from motionforge.studio.server import create_app, is_foreground_terminal

    if not args.detach and not is_foreground_terminal():
        raise RuntimeError("Studio Lite 需要在可见终端中运行。请打开终端，或使用 MCP 启动工具。")
    if not args.serve:
        result = ensure_studio(args.project, port=args.port, replace=args.replace, open_terminal=args.detach)
        if result["action"] == "reused":
            print(f"Studio Lite 已在可见终端运行：{result['url']}", flush=True)
            return 0
        if result["action"] == "restarted":
            print(f"Studio Lite 已在原终端重启：{result['url']}", flush=True)
            return 0
        if result["action"] == "started":
            print(result["url"], flush=True)
            return 0
        target = result["target"]
        if os.name == "nt":
            import ctypes

            ctypes.windll.kernel32.SetConsoleTitleW(f"MotionForge Studio Lite - 127.0.0.1:{args.port}")
        print(f"Studio Lite: {result['url']}（按 Ctrl+C 或关闭终端退出）", flush=True)
        cmd = [str(_studio_python()), "-m", "motionforge", "studio", str(target), "--port", str(args.port), "--serve"]
        while True:
            try:
                process = subprocess.run(cmd)
            except KeyboardInterrupt:
                return 130
            if process.returncode != RESTART_EXIT_CODE:
                return process.returncode
            _wait_port_closed(args.port, 4.0)

    import uvicorn

    target, _, _ = resolve_studio_target(args.project)
    holder = {"restart": False}

    def trigger_shutdown():
        if holder.get("server"):
            holder["server"].should_exit = True

    def trigger_restart():
        holder["restart"] = True
        trigger_shutdown()

    app = create_app(target, shutdown=trigger_shutdown, restart=trigger_restart)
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
                            animate=args.animate, long_edge=args.long_edge)
    elif args.kind == "pdf":
        from motionforge.importers.pdf2spec import extract_pdf

        result = extract_pdf(args.source.resolve(strict=True), args.output.resolve(), pages=args.page,
                             fps=args.fps, duration=args.duration, render_width=args.width, long_edge=args.long_edge)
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


def handoff_command(args):
    from motionforge.handoff import handoff

    result = handoff(args.project)
    report(result)
    return {"found": 0, "not_found": 1, "ambiguous": 2}[result["result"]]


def parser():
    app = argparse.ArgumentParser(prog="motionforge", description=__doc__)
    commands = app.add_subparsers(dest="command", required=True)
    resume = commands.add_parser("handoff", help="Find a task by project name and read its handoff context")
    resume.add_argument("project", help="Project name, alias, or task ID")
    resume.set_defaults(handler=handoff_command)
    render = commands.add_parser("render", help="Render MP4, ProRes 4444 MOV, or VP9 Alpha WebM")
    render.add_argument("project", type=Path)
    render.add_argument("-o", "--output", type=Path)
    render.add_argument("--format", choices=("mp4", "mov", "webm"))
    render.add_argument("--bitrate", type=float, default=25)
    render.set_defaults(handler=render_command)
    validate = commands.add_parser("validate", help="Validate the schema and font coverage")
    validate.add_argument("project", type=Path)
    validate.set_defaults(handler=validate_command)
    canvas = commands.add_parser("canvas", help="Report or rewrite render canvases to the standard long edge")
    canvas.add_argument("paths", type=Path, nargs="+")
    canvas.add_argument("--long-edge", type=int, default=LONG_EDGE,
                        help=f"Longest render edge to target (default {LONG_EDGE})")
    canvas.add_argument("--write", action="store_true", help="Rewrite meta.renderCanvas in place")
    canvas.set_defaults(handler=canvas_command)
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
    studio = commands.add_parser("studio", help="Serve Studio Lite in a visible terminal")
    studio.add_argument("project", nargs="?", help="Task ID, project directory, or spec.json path")
    studio.add_argument("--port", type=int, default=8765)
    studio.add_argument("--replace", action="store_true", help="Replace an existing Studio Lite instance on this port")
    studio.add_argument("--detach", action="store_true", help="Open or reuse a visible Studio Lite terminal and exit")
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
    extract.add_argument("--long-edge", type=int, default=LONG_EDGE,
                         help=f"Encode the longest render edge at this size (default {LONG_EDGE})")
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
