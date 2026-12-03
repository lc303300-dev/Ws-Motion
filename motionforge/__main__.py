"""MotionForge local command-line interface."""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from motionforge.export.ffmpeg_pipe import render_project
from motionforge.export.verify import verify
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
    output = args.output or (path.parent.parent / "04-deliver" / f"motion.{args.format or 'mp4'}")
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


def validate_command(args):
    path = spec_path(args.project)
    project = load_project(path)
    from motionforge.core.font_registry import FontRegistry
    from motionforge.schema.project import resolve_asset

    for key, asset in project.assets.items():
        try:
            resolve_asset(path.parent, asset.src)
        except (OSError, ValueError) as error:
            raise ValueError(f"assets.{key}.src: {error}") from error
    warnings = FontRegistry(project, path.parent).warnings()
    report({"schemaVersion": project.schemaVersion, "project": str(path), "fontWarnings": warnings})
    return int(any(item["missing"] for item in warnings))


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


def studio_command(args):
    import uvicorn

    from motionforge.studio.server import create_app

    uvicorn.run(create_app(spec_path(args.project)), host="127.0.0.1", port=args.port,
                ws="websockets-sansio", log_level="info")
    return 0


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

    report({"query": args.query, "matches": search(args.query, args.top)})
    return 0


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
    studio.add_argument("project", type=Path)
    studio.add_argument("--port", type=int, default=8765)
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
    inspire.set_defaults(handler=inspire_command)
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
