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
from motionforge.io import is_golden_fixture, project_delivery_directory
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


def render_three_command(args):
    from motionforge.export.three import render_script
    report(render_script(args))
    return 0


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


def _schema_changed():
    # MCP reloads this CLI module but existing model classes in the renderer
    # still belong to the previous schema. Never mix those class identities.
    from motionforge import schema
    if __name__ == "__main__":
        return False
    folder = Path(schema.__file__).parent
    stamp = tuple(sorted((file.name, file.stat().st_mtime_ns) for file in folder.glob("*.py")))
    return stamp != getattr(schema, "SOURCE_STAMP", None)


def _fresh_cli(*arguments):
    result = subprocess.run([sys.executable, "-X", "utf8", "-m", "motionforge", *arguments],
                            cwd=Path(__file__).resolve().parents[1], capture_output=True, encoding="utf-8")
    if not result.stdout.strip():
        raise ValueError(result.stderr.strip() or "MotionForge CLI returned no result")
    return json.loads(result.stdout)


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
    if _schema_changed():
        args = ["contact-sheet", str(path), "--count", str(count), "--columns", str(columns), "--scale", str(scale)]
        if output is not None:
            args.extend(["-o", str(output.resolve())])
        if times:
            args.extend(["--times", *map(str, times)])
        return _fresh_cli(*args)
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
    if _schema_changed():
        return _fresh_cli("validate", str(path))
    project = load_project(path)
    from motionforge.core.font_registry import FontRegistry
    from motionforge.schema.project import resolve_asset

    for key, asset in project.assets.items():
        try:
            resolve_asset(path.parent, asset.src)
        except (OSError, ValueError) as error:
            raise ValueError(f"assets.{key}.src ({path.parent / asset.src}): {error}") from error
    for key in {obj.model for scene in project.scenes3d.values() for obj in scene.objects if obj.model}:
        import hashlib
        model = resolve_asset(path.parent, f"assets/three/models/{key}.glb")
        with model.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != key:
                raise ValueError(f"scenes3d: GLB content changed: {model}")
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


def resolve_studio_target(project=None, *, for_test=False):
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
    elif str(project).casefold() == "golden":
        target = TASKS / "golden/project/spec.json"
    elif isinstance(project, str) and project in projects_map:
        target = projects_map[project]
    else:
        target = spec_path(Path(project)).resolve()
    if is_golden_fixture(target, TASKS):
        if not for_test:
            raise ValueError("黄金样例仅供 Agent 回归测试，不能在 Studio 中打开。")
        return target, "golden", TASKS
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




def handoff_command(args):
    from motionforge.handoff import handoff

    result = handoff(args.project)
    report(result)
    return {"found": 0, "not_found": 1, "ambiguous": 2}[result["result"]]


def blender_command(args):
    try:
        from motionforge.blender.bridge import command
    except ModuleNotFoundError as error:
        if error.name not in {"motionforge.blender", "motionforge.blender.bridge"}:
            raise
        raise ValueError("当前安装未包含可选 Blender 模块") from error
    return command(args)


def parser():
    app = argparse.ArgumentParser(prog="motionforge", description=__doc__)
    commands = app.add_subparsers(dest="command", required=True)
    from motionforge.cinema import add_command
    add_command(commands)
    blender = commands.add_parser("blender", help="Run native Blender and receive completed footage (optional)")
    blender.set_defaults(handler=blender_command)
    actions = blender.add_subparsers(dest="action", required=True)
    fab = actions.add_parser("fab", help="Find, acquire owned files, or stage Quixel assets from Fab")
    fab.add_argument("operation", choices=["index", "search", "stage", "login", "cloud", "files", "fetch"])
    fab.add_argument("query", nargs="?", help="Keywords, listing UUID for files/fetch, or package key for stage")
    fab.add_argument("--library", type=Path, help="Epic Launcher FabLibrary directory")
    fab.add_argument("--variant", help="FBX variant, e.g. A")
    fab.add_argument("--lod", type=int, help="FBX LOD index")
    fab.add_argument("--limit", type=int, default=20)
    fab.add_argument("--file-id", help="Exact owned file ID returned by files")
    fab.add_argument("--format", choices=["fbx","gltf","texture-set"], help="Select with --quality instead of --file-id")
    fab.add_argument("--quality", choices=["low","mid","high","raw"])
    fab.add_argument("--cursor", help="Next page cursor from cloud")
    fab.add_argument("--max-mib", type=int, default=512, help="Single archive size limit in MiB")
    fab.add_argument("-o", "--output", type=Path, help="New task-local directory for staged files")
    batch = actions.add_parser("workflow", help="Resume trusted native scripts with checkpoints and review gates")
    batch.add_argument("plan", type=Path)
    batch.add_argument("--work", type=Path, required=True)
    batch.add_argument("--status", action="store_true", help="Inspect progress without running scripts")
    fit = actions.add_parser("match", help="Solve reference camera and measure planar points from control pairs")
    fit.add_argument("source", type=Path)
    fit.add_argument("-o", "--output", type=Path, required=True)
    actions.add_parser("doctor", help="Probe Blender, Cycles devices and media tools")
    passes = actions.add_parser("passes", help="Validate or enhance existing Cycles PNG and multilayer EXR sequences")
    passes.add_argument("--color", required=True, type=Path, help="Display-referred PNG sequence directory")
    passes.add_argument("--exr", required=True, type=Path, help="Multilayer EXR directory with Depth and Vector")
    passes.add_argument("--layer", required=True, help="View layer name")
    passes.add_argument("--near", type=float, required=True)
    passes.add_argument("--far", type=float, required=True)
    passes.add_argument("--projection", choices=["PERSP", "ORTHO"], required=True)
    passes.add_argument("--cuts", type=int, nargs="+", default=[], help="Frame numbers starting new shots")
    passes.add_argument("-o", "--output", type=Path, help="New directory. Omit for CPU validation only")
    raw = actions.add_parser("geo-raw", help="Check local OSM XML buildings against classified LAS/LAZ")
    raw.add_argument("source", type=Path)
    raw.add_argument("--points", required=True, type=Path)
    raw.add_argument("--cell", required=True, type=float, help="Grid spacing in metres")
    raw.add_argument("--fill", type=int, default=0, help="Optional terrain interpolation radius in pixels")
    raw.add_argument("-o", "--output", required=True, type=Path)
    geo = actions.add_parser("geo", help="Check local GeoJSON footprints against metric DTM and DSM raster files")
    geo.add_argument("source", type=Path)
    geo.add_argument("--dtm", type=Path, required=True)
    geo.add_argument("--dsm", type=Path, required=True)
    geo.add_argument("-o", "--output", type=Path, required=True, help="New data report, no Blender geometry")
    for name, help_text in (("api", "Query installed RNA types, node sockets or operators"),
                            ("inspect", "Inventory a saved Blender scene without saving changes"),
                            ("review", "Render camera samples and diagnostic views"),
                            ("motion", "Analyze consecutive frames of a finished video without Blender")):
        tool = actions.add_parser(name, help=help_text)
        tool.add_argument("--work", type=Path, required=True, help="Task-local directory for review artifacts")
        if name == "api":
            tool.add_argument("queries", nargs="+", help="Camera.lens, bpy.ops.render.render, ShaderNodeBsdfPrincipled")
        else:
            tool.add_argument("source", type=Path)
        if name in {"inspect", "review"}:
            tool.add_argument("--scene", help="Scene name, defaults to the active scene")
        if name == "review":
            tool.add_argument("--frames", type=int, nargs="+", help="Blender frame numbers")
            tool.add_argument("--views", nargs="+", choices=("front", "side", "top", "iso"))
            tool.add_argument("--subject", help="Object or hierarchy to measure and frame in diagnostic views")
            tool.add_argument("--ground-z", type=float, help="Check subject lower bound against this world Z")
            tool.add_argument("--tolerance", type=float, default=.001, help="Ground gap tolerance in scene units")
            tool.add_argument("--size", type=int, default=640, help="Preview long edge")
            tool.add_argument("--samples", type=int, default=4, help="Cycles preview sample cap")
            tool.add_argument("--previous", type=Path, help="Prior review.json for matched A/B sheets")
        if name == "motion":
            tool.add_argument("--cuts", nargs="+", type=int, default=[], help="First frame after each cut (zero-based)")
            tool.add_argument("--loop", action="store_true", help="Also measure the end to start transition")
            tool.add_argument("--alpha", action="store_true", help="Measure full-resolution silhouette margins")
    run = actions.add_parser("run", help="Pass arguments after -- to the local Blender executable")
    run.add_argument("--work", type=Path, required=True, help="Blender working directory, e.g. task/02-work/blender")
    run.add_argument("--expect", type=Path, action="append", default=[], help="Require a new file relative to work")
    run.add_argument("--video", type=Path, help="Verify a newly rendered video relative to work")
    run.add_argument("native", nargs=argparse.REMAINDER, help="-- <native Blender arguments, in order>")
    receive = actions.add_parser("receive", help="Check existing Blender footage without re-rendering")
    receive.add_argument("video", type=Path)
    for sub in (run, receive):
        sub.add_argument("--project", help="Optionally place the verified video in a task or project directory")
        sub.add_argument("--at", type=float, default=0, help="Timeline in point in seconds")
        sub.add_argument("--shot", help="Stable shot name for replacing a previous import")
        sub.add_argument("--mute", action="store_true", help="Skip the embedded audio mix")
    three = commands.add_parser("render-3d", help="Render a custom local Three.js module directly to MP4 or MOV")
    from motionforge.export.dlss5 import add_switch
    add_switch(three)
    three.add_argument("source", type=Path)
    three.add_argument("-o", "--output", type=Path, required=True)
    three.add_argument("--assets", type=Path, help="Local resources exposed under ./assets/")
    three.add_argument("--width", type=int, default=2560)
    three.add_argument("--height", type=int, default=1440)
    three.add_argument("--fps", type=float, default=30)
    three.add_argument("--duration", type=float, default=6)
    three.add_argument("--browser", type=Path)
    three.add_argument("--software", action="store_true", help="Force SwiftShader software rendering")
    three.add_argument("--replace", action="store_true", help="Replace an existing output after validation")
    three.set_defaults(handler=render_three_command)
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
