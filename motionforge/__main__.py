"""MotionForge local command-line interface."""

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from motionforge.core.canvas import plan as canvas_plan
from motionforge.core.defaults import DEFAULT_FPS, LONG_EDGE
from motionforge.versions import (REGRESSION_TASKS, Library, create_version, delivery_for, regression_fixture_id,
                                  split_key, task_projects, version_key, version_name, versions)


def spec_path(location: Path):
    return (location / "spec.json" if location.is_dir() else location).resolve()


def report(value, destination=None, *, display=None):
    if destination:
        rendered = json.dumps(value, ensure_ascii=False, indent=2)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(rendered + "\n", encoding="utf-8")
    if display is not None:
        value = display
    from motionforge.agent_output import brief
    value = brief(value)
    if os.environ.get("MOTIONFORGE_PRETTY") == "1":
        print(json.dumps(value, ensure_ascii=False, indent=2))
    else:
        print(json.dumps(value, ensure_ascii=False, separators=(",", ":")))


def pack_command(args):
    from motionforge.export.bundle import pack_bundle
    from motionforge.schema import load_project
    from motionforge.studio.export_destination import export_name, next_output
    path = spec_path(args.project)
    project = load_project(path)
    if args.all_versions:
        all_versions = True
    elif args.single_version:
        all_versions = False
    else:
        all_versions = path.name == "spec.json"
    if args.output:
        output = args.output.resolve()
    else:
        deliver = delivery_for(path)
        deliver.mkdir(parents=True, exist_ok=True)
        suffix_label = "全量工程包" if args.mode == "full" else "轻量工程包"
        base_name = f"{export_name(project.meta.title)}-{suffix_label}"
        output = next_output(deliver, base_name, ".zip")
    report(pack_bundle(
        path,
        output,
        mode=args.mode,
        all_versions=all_versions,
        include_refs=args.include_refs,
    ))
    return 0


def unpack_command(args):
    from motionforge.export.bundle import unpack_bundle
    report(unpack_bundle(
        args.bundle,
        dest_root=args.dest,
        name=args.name,
        relink_root=args.relink,
    ))
    return 0


def relink_command(args):
    from motionforge.export.bundle import relink_project
    report(relink_project(
        args.project,
        args.source_root,
        manifest_path=args.manifest,
    ))
    return 0


def render_three_command(args):
    from motionforge.export.three import render_script
    report(render_script(args))
    return 0


def render_command(args):
    from motionforge.core.font_registry import FontRegistry
    from motionforge.export.batch_runner import render_checked
    from motionforge.export.movie_range import hide_layers, mute, resolve_range
    from motionforge.schema import load_project

    path = spec_path(args.project)
    project = load_project(path)
    frame_range = resolve_range(project.meta, *args.frames) if args.frames else None
    if args.mute:
        project = mute(project)
    hidden = {}
    for composition, layer in args.hide_layer or ():
        hidden.setdefault(composition, []).append(layer)
    project = hide_layers(project, hidden, text=args.hide_text)
    warnings = FontRegistry(project, path.parent).warnings()
    if warnings:
        from motionforge.agent_output import brief, compact
        print(compact(brief({"fontWarnings": warnings})), file=sys.stderr)
    if args.output:
        output = args.output
    else:
        from motionforge.studio.export_destination import export_name
        deliver = delivery_for(path)
        title = export_name(project.meta.title, version=version_name(path))
        if frame_range:
            title += f"-F{frame_range[0]}-{frame_range[1]-1}"
        if args.hide_text:
            title += "-no-text"
        if hidden:
            title += "-filtered"
        if args.mute:
            title += "-silent"
        output = deliver / f"{title}.{args.format or 'mp4'}"
    if args.format and output.suffix.lower() != f".{args.format}":
        raise ValueError("output extension does not match --format")
    result = render_checked(path, project, output, args.bitrate, frame_range=frame_range,
                            resume_mib=getattr(args, "resume_mib", 0))
    video = Path(result["render"]["output"])
    report({**result["render"], "pass": result["pass"], "warnings": result["warnings"],
            "report": str(video.with_suffix(".verify.json")), "video": result["verification"]["video"]})
    return 0 if result["pass"] else 1


def snapshot_command(args):
    from motionforge.renderer.skia_engine import Renderer
    from motionforge.schema import load_project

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
    result = subprocess.run([sys.executable, "-X", "utf8", "-m", "motionforge", "--raw", *arguments],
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
    start: float | None = None,
    end: float | None = None,
    max_edge: int | None = 1536,
    output: Path | None = None,
    region=None,
    since=None,
    auto_crop=False,
    offset=0,
):
    from PIL import Image, ImageDraw
    from motionforge.renderer.skia_engine import Renderer
    from motionforge.schema import load_project

    path = spec_path(location)
    if type(offset) is not int or offset < 0 or (offset and not since):
        raise ValueError("验帧 offset 仅用于 since 的后续窗口")
    if _schema_changed():
        args = ["contact-sheet", str(path), "--count", str(count), "--columns", str(columns), "--scale", str(scale)]
        if offset:
            args.extend(["--offset", str(offset)])
        if start is not None:
            args.extend(["--start", str(start)])
        if end is not None:
            args.extend(["--end", str(end)])
        if max_edge is not None:
            args.extend(["--max-edge", str(max_edge)])
        if output is not None:
            args.extend(["-o", str(output.resolve())])
        if times:
            args.extend(["--times", *map(str, times)])
        if auto_crop:
            args.append("--auto-crop")
        if region is not None:
            args.extend(["--region", *map(str, region)])
        if since is not None:
            args.extend(["--since", since])
        return _fresh_cli(*args)
    if region is not None:
        if (not isinstance(region, (list, tuple)) or len(region) != 4
                or any(type(x) not in (int, float) for x in region)
                or not (0 <= region[0] < region[2] <= 1 and 0 <= region[1] < region[3] <= 1)):
            raise ValueError("region requires normalized left top right bottom")
    scope, coverage = "timeline", {}
    if since is not None:
        if times is not None or start is not None or end is not None:
            raise ValueError("since cannot be combined with times/start/end")
        from motionforge.schema import Project, read_spec
        from motionforge.studio.agent_context import preview_page
        doc = read_spec(path)
        project = Project.model_validate(doc)
        times, coverage = preview_page(path, doc, since, count, offset)
        if times == []:
            return {"output": None, "times": [], "scope": "noVisualSpecChanges"}
        scope = "global" if times is None or coverage.pop("global", False) else "changed"
    else:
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
        win_start = 0.0 if start is None else float(start)
        if not 0 <= win_start < duration:
            raise ValueError(f"contact-sheet start {win_start} must lie in [0, {duration})")
        if end is not None and float(end) > duration + 1e-6:
            raise ValueError(f"contact-sheet end {end} exceeds project duration {duration}")
        win_end = last if end is None else min(last, float(end))
        if win_end < win_start:
            raise ValueError(f"contact-sheet end {win_end} must be >= start {win_start}")
        n = max(1, min(24, int(count)))
        if n == 1 or win_end == win_start:
            sampled = [min(last, round(win_start * fps) / fps)]
        else:
            span = win_end - win_start
            sampled = sorted({min(last, round((win_start + span * i / (n - 1)) * fps) / fps) for i in range(n)})

    cols = max(1, min(len(sampled), int(columns)))
    rows = (len(sampled) + cols - 1) // cols
    # A follow-up page must not overwrite the samples the Agent still needs to compare.
    name = f"agent-contact-sheet-{offset}.jpg" if offset else "agent-contact-sheet.jpg"
    out_path = (output if output is not None else path.parent / ".cache" / name).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    with Renderer(project, path.parent) as renderer:
        pad, label_h = 8, 22
        effective_scale = scale
        def layout(scale):
            import math
            w, h = renderer.size(scale)
            x, y, r, b = region if region is not None else (0, 0, 1, 1)
            box = (int(x*w), int(y*h), math.ceil(r*w), math.ceil(b*h))
            return (w, h), box, box[2]-box[0], box[3]-box[1]

        size, box, tw, th = layout(effective_scale)
        cap = int(max_edge) if max_edge is not None else 0
        if cap > 0:
            sheet_w = cols * (tw + pad) + pad
            sheet_h = rows * (th + pad + label_h) + pad
            if max(sheet_w, sheet_h) > cap:
                avail_w = max(16, (cap - pad) // cols - pad)
                avail_h = max(16, (cap - pad) // rows - pad - label_h)
                ratio = min(avail_w / max(1, tw), avail_h / max(1, th))
                effective_scale = max(0.05, scale * ratio)
                size, box, tw, th = layout(effective_scale)
                while max(cols * (tw + pad) + pad, rows * (th + pad + label_h) + pad) > cap and effective_scale > 0.05:
                    effective_scale = max(0.05, effective_scale * 0.98)
                    size, box, tw, th = layout(effective_scale)
        cell_w, cell_h = tw + pad, th + pad + label_h
        sheet = Image.new("RGB", (cols * cell_w + pad, rows * cell_h + pad), "#181A1F")
        draw = ImageDraw.Draw(sheet)
        for idx, t in enumerate(sampled):
            pixels = renderer.rgba(t, scale=effective_scale)
            tile = Image.frombytes("RGBA", size, pixels)
            if region is not None:
                tile = tile.crop(box)
            tile = tile.convert("RGB")
            x = pad + (idx % cols) * cell_w
            y = pad + (idx // cols) * cell_h
            sheet.paste(tile, (x, y))
            draw.text((x + 4, y + th + 4), f"{t:.2f}s  f{round(t * fps)}", fill="#E6E8EE")
    crop = None
    if auto_crop:
        from motionforge.studio.sheet_delta import compare
        sheet, sampled, (tw, th), scope, crop = compare(
            path, sheet, sampled, fps, cols, (tw, th), pad, label_h, region)
        if sheet is None:
            return {"output": None, "times": [], "scope": scope,
                    **({"coverage": coverage} if coverage else {})}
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
        "sheetSize": {"width": sheet.width, "height": sheet.height},
        "times": sampled, "scope": scope, "region": region, "cropPixels": crop,
        **({"coverage": coverage} if coverage else {}),
    }


def review_sheet(location, *, validate=False, expected=None, **options):
    """Optionally run the usual project validation and localized frame check together."""
    if not validate and expected is None:
        return render_contact_sheet(location, **options)
    from motionforge.io import file_version, read_spec
    from motionforge.studio.agent_context import dependency_stamp
    from motionforge.studio.review import fingerprint
    path = spec_path(location)
    stamp = file_version(path.stat())
    doc = read_spec(path)
    if expected is not None and fingerprint(doc) != expected:
        raise ValueError("工程已变化，不能将当前画面作为本次改动的验收")
    media = dependency_stamp(path.parent, doc)
    validation = validate_project(path) if validate else None
    if not validate or validation["valid"]:
        result = render_contact_sheet(path, **options)
    else:
        result = {"output": None, "times": [], "scope": "validationFailed"}
    if file_version(path.stat()) != stamp or dependency_stamp(path.parent, doc) != media:
        raise ValueError("校验或验帧期间工程已变化，请重新核对")
    return dict(result, validation=validation) if validate else result


def contact_sheet_command(args):
    result = review_sheet(
        args.project, validate=args.validate, times=args.times, count=args.count,
        columns=args.columns, scale=args.scale, start=args.start, end=args.end,
        max_edge=args.max_edge, output=args.output, region=args.region,
        since=args.since, auto_crop=args.auto_crop, offset=args.offset, expected=args.fingerprint,
    )
    report(result)
    return int(not result.get("validation", {}).get("valid", True))


def spec_command(args):
    """Offline token-efficient spec.json inspector (no Studio server required)."""
    from motionforge.schema.project import read_spec
    from motionforge.studio.cut_agent import DEFAULT_INSPECT_CAP, _project_row, outline, paged
    from motionforge.studio.cut_edits import select

    candidate = Path(args.project)
    if candidate.exists():
        path = spec_path(candidate)
    else:
        path, _, _ = resolve_studio_target(args.project, for_test=True)
    doc = read_spec(path)

    filters = {}
    if args.group is not None:
        filters["group"] = args.group
    if args.track is not None:
        filters["track"] = args.track
    if args.type is not None:
        filters["type"] = args.type
    if args.search is not None:
        filters["search"] = args.search
    if args.at is not None:
        filters["at"] = args.at
    if args.range is not None:
        filters["range"] = list(args.range)

    if args.key and filters:
        raise ValueError("--key cannot be combined with --group/--track/--type/--search/--at/--range")
    target = args.key if args.key else (filters or None)

    selected = select(doc, target)
    if args.summary or (target is None and not args.full and args.limit is None and not args.assets):
        out = paged({"project": str(path), **outline(doc, selected, details=args.full)},
                    {"offset": args.offset, "limit": args.limit, "full": args.full})
        if args.assets:
            out["assets"] = doc.get("assets", {})
            out["fonts"] = doc.get("fonts", {})
        report(out)
        return 0

    total = len(selected)
    offset = int(args.offset or 0)
    if offset < 0:
        raise ValueError("--offset must be >= 0")
    limit = args.limit
    if limit is not None and limit <= 0:
        raise ValueError("--limit must be > 0")
    auto_capped = False
    if not args.full and limit is None and total > DEFAULT_INSPECT_CAP:
        limit = DEFAULT_INSPECT_CAP
        auto_capped = True
    page = selected[offset:offset + limit] if limit is not None else selected[offset:]
    fields = [f.strip() for f in args.fields.split(",") if f.strip()] if args.fields is not None else None
    projected = [_project_row(r, full=bool(args.full), fields=fields) for r in page]
    out = {
        "project": str(path),
        "meta": doc["meta"],
        "rows": projected,
        "totalRows": total,
        "omittedRows": max(0, total - len(projected)),
    }
    if auto_capped:
        out["nextOffset"] = offset + len(page) if offset + len(page) < total else None
    if args.assets:
        out["assets"] = doc.get("assets", {})
        out["fonts"] = doc.get("fonts", {})
    report(out)
    return 0


def edit_command(args):
    """Offline validated spec.json editor (no Studio server required)."""
    from motionforge.core.cut_color import cube_path, read_cube
    from motionforge.core.font_registry import FontRegistry
    from motionforge.studio import native_log
    from motionforge.studio.state import ProjectStore
    from motionforge.studio.review import fingerprint
    from motionforge.schema.project import Project, resolve_asset
    from motionforge.studio.cut_agent import dry_run_preview
    from motionforge.studio.cut_edits import compile_edits, select

    candidate = Path(args.project)
    if candidate.exists():
        path = spec_path(candidate)
    else:
        path, _, _ = resolve_studio_target(args.project, for_test=True)
    store = ProjectStore(path)
    doc = store.document

    raw = args.request
    if args.file:
        raw = sys.stdin.read() if args.file == "-" else Path(args.file).read_text(encoding="utf-8-sig")
    payload = json.loads(raw)
    payload_dry_run = False
    payload_full = False
    if isinstance(payload, list):
        edits = payload
    elif isinstance(payload, dict) and isinstance(payload.get("edits"), list):
        edits = payload["edits"]
        payload_dry_run = bool(payload.get("dryRun"))
        payload_full = bool(payload.get("full"))
    else:
        raise ValueError("需要编辑操作数组，或包含 edits 数组的对象")

    dry_run = bool(args.dry_run or payload_dry_run)
    full = bool(args.full or payload_full)
    options = payload if isinstance(payload, dict) else {}
    request_id = options.get("requestId")
    intent = fingerprint(["offline", path.name, payload])
    if "requestId" in options:
        native_log.identify(request_id)
        if not dry_run:
            previous = native_log.lookup(path, request_id, intent)
            if previous and previous["state"] != "notApplied":
                report(dict(replayed=True, receipt=native_log.summary(previous)))
                return 0
            if "fingerprint" not in options:
                raise ValueError("请传试算返回的 fingerprint，再提交带请求号的编辑")
    guarded = "guard" in options and not dry_run
    if not guarded and "fingerprint" in options and options["fingerprint"] != store.digest():
        raise ValueError("工程已更改，请重新试算")
    updated, ops, changed, deleted = compile_edits(doc, edits, root=path.parent)
    guard = None
    if "protect" in options or guarded or dry_run and path.parent.name == "project":
        from motionforge.studio.continuity import edit_guard
        # Offline requests have no running Studio revision. Bind this preview
        # to the exact file, independently of all online sessions and copies.
        project = "offline-" + fingerprint(str(path)) if path.parent.name == "project" else "."
        preview = dict(options, edits=edits, revision=0,
                       fingerprint=options.get("fingerprint") if guarded else store.digest())
        guard = edit_guard(path, project, doc, updated, preview, changed, deleted)
        if guarded and (not guard or guard["token"] != options["guard"]):
            raise ValueError("原离线试算与目标、依赖或决定不符，请重新试算")
    checked = Project.model_validate(updated)
    for key, asset in checked.assets.items():
        if updated["assets"][key] != doc.get("assets", {}).get(key):
            resolve_asset(path.parent, asset.src)
            if asset.inputLut:
                read_cube(*cube_path(path.parent, asset.inputLut))
    for layer in checked.compositions["main"].layers:
        if layer.grade and layer.grade.inputLut:
            read_cube(*cube_path(path.parent, layer.grade.inputLut))
    for item in updated.get("adjustments", []):
        if item.get("lut"):
            read_cube(*cube_path(path.parent, item["lut"]))

    result = {
        "project": str(path),
        "dryRun": dry_run,
        "changed": changed,
        "deleted": deleted,
        "sections": [op["path"] for op in ops],
    }
    if updated.get("fonts") != doc.get("fonts") or any(
            r["item"].get("type") == "text" for r in select(updated, changed)):
        result["fontWarnings"] = FontRegistry(checked, path.parent).warnings()

    if dry_run:
        result["fingerprint"] = store.digest()
        if guard:
            result["guard"] = guard["token"]
        result.update(dry_run_preview(updated, edits, changed, full=full))
    elif ops or request_id:
        store.edit(ops, revision=0, operation="offline", request_id=request_id, intent=intent,
                   guard=(guard["scope"], guard["stamp"]) if guarded else None)
        if store.last_receipt:
            result["receipt"] = store.last_receipt
    report(result)
    return 0


def render_video_frames(
    video: Path,
    *,
    times=None,
    start: float | None = None,
    end: float | None = None,
    count: int = 8,
    columns: int = 4,
    max_edge: int | None = 1536,
    output: Path | None = None,
):
    """Build a labeled multi-frame contact sheet directly from a video file."""
    import av
    from PIL import Image, ImageDraw

    video_path = Path(video).resolve(strict=True)
    if not video_path.is_file():
        raise ValueError(f"video file not found: {video_path}")
    cap = int(max_edge) if max_edge is not None else 0
    if cap < 0:
        raise ValueError("max-edge must be >= 0")

    with av.open(str(video_path)) as container:
        if not container.streams.video:
            raise ValueError(f"no video stream: {video_path}")
        stream = container.streams.video[0]
        stream.thread_type = "AUTO"
        vw, vh = stream.width, stream.height
        fps = float(stream.average_rate or stream.guessed_rate or 0)
        if fps <= 0:
            fps = float(DEFAULT_FPS)
        if stream.duration is not None and stream.time_base is not None:
            duration = float(stream.duration * stream.time_base)
        elif container.duration is not None:
            duration = float(container.duration / av.time_base)
        else:
            raise ValueError(f"cannot determine video duration: {video_path}")
        if duration <= 0:
            raise ValueError(f"invalid video duration: {duration}")

        last = max(0.0, duration - 1.0 / fps)
        if times:
            targets = []
            for raw_t in times:
                t = float(raw_t)
                if not 0 <= t < duration:
                    raise ValueError(f"frames time {t} must lie in [0, {duration})")
                targets.append(t)
        else:
            win_start = 0.0 if start is None else float(start)
            if not 0 <= win_start < duration:
                raise ValueError(f"frames start {win_start} must lie in [0, {duration})")
            if end is not None and float(end) > duration + 1e-6:
                raise ValueError(f"frames end {end} exceeds video duration {duration}")
            win_end = last if end is None else min(last, float(end))
            if win_end < win_start:
                raise ValueError(f"frames end {win_end} must be >= start {win_start}")
            n = max(1, min(24, int(count)))
            if n == 1 or win_end == win_start:
                targets = [win_start]
            else:
                span = win_end - win_start
                targets = [win_start + span * i / (n - 1) for i in range(n)]

        cols = max(1, min(len(targets), int(columns)))
        rows = (len(targets) + cols - 1) // cols
        pad, label_h = 8, 22
        if cap > 0:
            avail_w = max(16, (cap - pad) // cols - pad)
            avail_h = max(16, (cap - pad) // rows - pad - label_h)
            ratio = min(avail_w / max(1, vw), avail_h / max(1, vh), 1.0)
        else:
            ratio = min(480.0 / max(1, vw), 1.0)
        tw = max(16, int(vw * ratio))
        th = max(16, int(vh * ratio))
        if cap > 0:
            while max(cols * (tw + pad) + pad, rows * (th + pad + label_h) + pad) > cap and tw > 16 and th > 16:
                ratio *= 0.98
                tw = max(16, int(vw * ratio))
                th = max(16, int(vh * ratio))

        origin = stream.start_time or 0
        tb = float(stream.time_base)
        tiles = []
        actual_times = []
        for target_t in targets:
            tick = origin + round(target_t / tb)
            container.seek(tick, stream=stream)
            frame = None
            for f in container.decode(stream):
                if f.pts is None:
                    continue
                if f.pts > tick and frame is not None:
                    break
                frame = f
                if f.pts >= tick:
                    break
            if frame is None:
                raise ValueError(f"cannot decode frame at {target_t:.3f}s from {video_path}")
            actual = float((frame.pts - origin) * tb)
            actual_times.append(round(actual, 4))
            rgb = frame.reformat(width=tw, height=th, format="rgb24").to_ndarray()
            tiles.append(Image.fromarray(rgb))

    out_path = (output if output is not None else video_path.parent / f"{video_path.stem}-frames.jpg").resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cell_w, cell_h = tw + pad, th + pad + label_h
    sheet = Image.new("RGB", (cols * cell_w + pad, rows * cell_h + pad), "#181A1F")
    draw = ImageDraw.Draw(sheet)
    for idx, (tile, actual) in enumerate(zip(tiles, actual_times)):
        x = pad + (idx % cols) * cell_w
        y = pad + (idx // cols) * cell_h
        sheet.paste(tile, (x, y))
        draw.text((x + 4, y + th + 4), f"{actual:.2f}s  f{round(actual * fps)}", fill="#E6E8EE")
    if out_path.suffix.lower() == ".png":
        sheet.save(out_path)
    else:
        sheet.save(out_path, quality=90)
    return {
        "output": str(out_path),
        "source": str(video_path),
        "duration": round(duration, 4),
        "fps": round(fps, 4),
        "sourceSize": {"width": vw, "height": vh},
        "tileSize": {"width": tw, "height": th},
        "sheetSize": {"width": sheet.width, "height": sheet.height},
        "times": actual_times,
    }


def frames_command(args):
    report(
        render_video_frames(
            args.video,
            times=args.times,
            start=args.start,
            end=args.end,
            count=args.count,
            columns=args.columns,
            max_edge=args.max_edge,
            output=args.output,
        )
    )
    return 0


def validate_project(location: Path):
    from motionforge.schema import load_project

    path = spec_path(location)
    if _schema_changed():
        return _fresh_cli("validate", str(path))
    project = load_project(path)
    from motionforge.core.font_registry import FontRegistry
    from motionforge.schema.project import resolve_asset

    from motionforge.core.cut_color import original, read_cube, cube_path
    for layer in project.compositions["main"].layers:
        if layer.grade and layer.grade.inputLut:
            read_cube(*cube_path(path.parent, layer.grade.inputLut))
    for fx in project.adjustments:
        if fx.lut:
            read_cube(*cube_path(path.parent, fx.lut))
    for key, asset in project.assets.items():
        try:
            if asset.sourceKey:
                original(path.parent, asset)
            if asset.inputLut:
                read_cube(*cube_path(path.parent, asset.inputLut))
            movie = resolve_asset(path.parent, asset.src)
            if asset.cameraSync:
                import av
                from motionforge.core.camera_sync import Capture
                sidecar = resolve_asset(path.parent, asset.cameraSync)
                with av.open(str(movie)) as media:
                    stream = media.streams.video[0]
                    Capture.load(sidecar, movie, stream.width, stream.height,
                                 float(stream.average_rate), stream.frames)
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


def cut_command(args):
    from motionforge.studio.cut_agent import execute
    raw = args.request
    if args.file:
        raw = sys.stdin.read() if args.file == "-" else Path(args.file).read_text(encoding="utf-8-sig")
    request = json.loads(raw) if raw is not None else {}
    if not isinstance(request, dict):
        raise ValueError("请提供 JSON 请求对象")
    if args.at is not None:
        if request.get("action", "inspect") != "inspect":
            raise ValueError("--at 用于查看播放头，其他操作请在请求中指定 at")
        request["target"] = {"at": args.at}
    report(execute(args.project, request, args.port))


def interview_command(args):
    if args.install_new:
        from motionforge.studio.local_apps import require_enabled
        require_enabled("jianying")
    from motionforge.export.interview import audit

    if (args.install_new or args.neural_layer is not None) and not args.jianying:
        raise ValueError("--install-new 和 --neural-layer 只能与 --jianying 同时使用")
    path = spec_path(args.project)
    summary = validate_project(path)
    if not summary["valid"] or summary["fontWarnings"]:
        report(summary)
        return 1
    check = audit(path, args.review)
    if check["ok"] and args.jianying:
        from motionforge.export.jianying import create_draft, install_new

        check["draft"] = create_draft(path, neural_percent=args.neural_layer)
        if args.install_new:
            check["installed"] = str(install_new(Path(check["draft"]["folder"]), args.install_new))
    report(check)
    return int(not check["ok"])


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


def verify(path, project=None, **options):
    """Keep the CLI verification entry point lightweight until it is invoked."""
    from motionforge.export.verify import verify as verify_movie
    return verify_movie(path, project, **options)


def seek_copy_command(args):
    from motionforge.export.seek_copy import make_copy, video_index

    if args.inspect:
        report(video_index(args.video))
        return 0
    mode = "mute" if args.mute else "index" if args.index_only else "align" if args.align_24 else None
    result, inspection = make_copy(args.video, args.output, expected=mode)
    report({**result, "pass": inspection["pass"], "video": inspection["video"]})
    return 0


def verify_command(args):
    from motionforge.export.movie_range import export_canvas, resolve_range
    from motionforge.schema import load_project

    project = load_project(spec_path(args.project)) if args.project else None
    if project is None and (args.selection or args.fps is not None or args.resolution != "native"):
        raise ValueError("核对选段、输出帧率或分辨率需要 --project 指定原工程。")
    frame_range = None
    if project:
        timeline = project.meta
        project = export_canvas(project, args.resolution, args.fps)
        if args.selection:
            frame_range = resolve_range(timeline, *args.selection, fps=project.meta.fps)
    result = verify(args.video, project, still=args.still, motion=args.motion, reference=args.reference,
                    reference_time=args.at, out_dir=args.frames, frame_range=frame_range, expect_silent=args.mute)
    report(result, args.json)
    return 0 if result["pass"] else 1


def export_ae_command(args):
    from motionforge.export.delivery import next_output
    from motionforge.schema import load_project

    path = spec_path(args.project)
    project = load_project(path)
    if args.support_files and (args.direct or args.compat or args.compile_only):
        raise ValueError("--support-files 仅用于本机 AE 脚本导出或对帧。")
    local = args.legacy or args.verify or args.support_files
    if local:
        from motionforge.studio.local_apps import require_enabled
        require_enabled("ae")
    if args.output:
        from motionforge.studio.export_destination import export_name

        name = export_name(args.output.name, "ae")
        directory = args.output.parent.resolve()
    else:
        name = "compiled" if args.compile_only else "legacy" if local else "direct"
        directory = delivery_for(path) / "after-effects"
    output = next_output(directory, name, "")
    if not (local or args.compile_only):
        from motionforge.ae.direct import export_direct

        report(export_direct(project, path.parent, progress=lambda *_: None,
                             output_dir=output, editable=not args.compat, exclusive=True,
                             filename=output.name + ".aep" if args.output else "project.aep"))
        return 0
    from motionforge.ae.handoff import needs_sidecar
    from motionforge.ae.runner import build_project

    if needs_sidecar(project):
        raise ValueError("当前调色或 AI 效果需随原片交接，请使用默认的可编辑分层导出。")
    result = build_project(path, inspect=args.verify, compile_only=args.compile_only, project_override=project,
                           support_files=args.support_files, output_dir=output, exclusive=True)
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
    from motionforge.studio.runtime import tasks_root
    TASKS = tasks_root()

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
    elif str(project).casefold() in REGRESSION_TASKS:
        target = TASKS / str(project).casefold() / "project/spec.json"
    elif isinstance(project, str) and split_key(project)[0] in projects_map:
        base, name = split_key(project)
        target = dict(versions(projects_map[base])).get(name)
        if target is None:
            raise ValueError("找不到指定版本。")
    else:
        target = spec_path(Path(project)).resolve()
    fixture = regression_fixture_id(target, TASKS)
    if fixture:
        if not for_test:
            raise ValueError("仓库验收样例仅供回归测试，不能在 Studio 中打开。")
        return target, fixture, TASKS
    name = version_name(target)
    main = target.with_name("spec.json") if name else target
    project_id = next((version_key(k, name) for k, v in projects_map.items() if v == main), ".")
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

    from motionforge.studio.runtime import is_isolated_desktop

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

    from motionforge.studio.build_id import studio_signature

    target, project_id, tasks_dir = resolve_studio_target(project)
    if project_id != ".":
        catalog = Library(tasks_dir, task_projects(tasks_dir))
        if project_id in catalog.trashed:
            if project:
                raise ValueError("该版本已删除，请先在 Studio 的「已删除」中恢复。")
            project_id = catalog.roots[split_key(project_id)[0]]
            target = catalog.paths[project_id]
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
            if not replace:
                if not (foreground and same_initial and same_python):
                    raise RuntimeError(f"端口 {port} 的 Studio 环境不匹配，请指定备用端口。")
                if info.get("signature") != studio_signature():
                    details["studioOutdated"] = True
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


def studio_ready(studio):
    """Check the served version once. Old servers may ignore brief and send a spec."""
    base, _, query = studio["url"].partition("?")
    try:
        code, data = _http_json(f"{base}api/project?brief=1" + ("&" + query if query else ""))
    except OSError:
        return False
    return bool(code == 200 and isinstance(data, dict) and not data.get("externalError")
                and data.get("projectId") == studio["projectId"] and type(data.get("revision")) is int
                and data.get("path") and Path(data["path"]).resolve() == Path(studio["validation"]["project"]).resolve())


def studio_command(args):
    from motionforge.studio.server import create_app, is_foreground_terminal

    if not args.detach and not is_foreground_terminal():
        raise RuntimeError("Studio Lite 需要在可见终端中运行。请打开终端，或使用 MCP 启动工具。")
    if not args.serve:
        result = ensure_studio(args.project, port=args.port, replace=args.replace, open_terminal=args.detach)
        if args.detach:
            if not studio_ready(result):
                raise RuntimeError("Studio 工程未就绪，请核对版本与端口")
            print(result["url"], flush=True)
            if result.get("studioOutdated"):
                print("Studio 仍在运行旧代码，已保留撤销历史。", file=sys.stderr)
            return 0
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
        # Open editor tabs may keep a streaming preview connection during a restart.
        holder["server"].config.timeout_graceful_shutdown = 6
        trigger_shutdown()

    app = create_app(target, shutdown=trigger_shutdown, restart=trigger_restart, port=args.port)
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
    from motionforge.knowledge import brief_record, lookup, search

    if args.id:
        report({"id": args.id, "match": lookup(args.id)}, args.json)
    else:
        hits = search(args.query, args.top, dynamic=args.dynamic, brief=args.brief)
        display = None
        if not args.full:
            display = {"query": args.query, "matches": [brief_record(hit) for hit in hits]}
            if args.json:
                display["output"] = str(args.json)
        report({"query": args.query, "matches": hits}, args.json, display=display)
    return 0


def score_command(args):
    from motionforge.importers.score import receive
    report(receive(args.package, spec_path(args.project), with_cues=args.cues))


def grade_command(args):
    from motionforge.grading import workflow

    spec, key, _ = resolve_studio_target(args.project)
    if key == ".":
        raise ValueError("请选择任务目录中的工程。")
    if args.resume and not args.apply:
        raise ValueError("--resume requires --apply and a camera plan")
    if args.workbench or args.develop or args.compare_grade or args.neural_master or args.refine_grade:
        from motionforge.grading import bench
        if args.times or args.scenes or args.face_model or args.encoder:
            raise ValueError("Workbench uses the camera plan and locked plate format")
        if args.neural_master:
            report(bench.prepare(spec, args.neural_master.resolve()))
        elif args.workbench:
            report(bench.plan(spec, args.workbench.resolve()))
        elif args.compare_grade:
            report(bench.compare_versions(spec, args.compare_grade.resolve()))
        elif args.refine_grade:
            report(bench.refine(spec, args.refine_grade.resolve()))
        else:
            report(bench.develop(spec, args.develop.resolve()))
    elif args.finish:
        from motionforge.grading import finish
        if args.times or args.face_model or args.scenes or args.encoder:
            raise ValueError("Camera finishing uses the source mappings and models in the manifest")
        report(finish.plan(spec, args.finish.resolve()))
    elif args.apply or args.audit:
        if args.times or args.face_model or args.scenes:
            raise ValueError("Apply and audit use the sampling and faces saved in the plan")
        if args.audit:
            result = workflow.audit(spec, args.audit.resolve())
            report(result)
            return 2 if result["violations"] else 0
        else:
            from motionforge.schema import read_spec
            from motionforge.grading import finish
            if read_spec(args.apply).get("schema") == finish.SCHEMA:
                if args.encoder:
                    raise ValueError("Camera finishing requires HEVC Main10 NVENC")
                result = finish.apply(spec, args.apply.resolve(), args.resume.resolve() if args.resume else None)
                report(result)
                return 2 if result["failed"] else 0
            if args.resume:
                raise ValueError("--resume requires a camera plan")
            report(workflow.apply(spec, args.apply.resolve(), args.encoder or "libx264"))
    else:
        report(workflow.plan(spec, args.reference.resolve(), args.times, args.face_model, args.scenes))
    return 0


def music_command(args):
    from motionforge.importers.music import generate
    report(generate(args.task, args.prompt, model=args.model, wait=args.wait,
                    instrumental=not args.vocal))


def image_command(args):
    from motionforge.importers.image_gen import generate
    report(generate(
        args.output,
        args.prompt,
        model=args.model,
        provider_id=args.provider,
        size=args.size,
        timeout=args.timeout,
    ))


def dreamina_command(args):
    from motionforge.studio.api_settings import APISettings
    from motionforge.importers.dreamina_refs import prepare_args
    if args.options[:1] == ["bind-prompt"]:
        print(json.dumps({"args": prepare_args(args.options)}, ensure_ascii=False))
        return 0
    args.options = prepare_args(args.options)
    settings = APISettings()
    if args.options[:1] == ["open-canvas"]:
        if len(args.options) != 2:
            raise ValueError("请传入即梦画布 webUrl。")
        _, key = settings.dreamina_command()
        settings.open_dreamina_canvas(args.options[1], key)
        return 0
    argv, key = settings.dreamina_command(args.options)
    if args.options[:2] == ["model", "find"] and any(
        value.startswith("video_upscale_") for value in args.options[2:]
    ):
        print("视频超清属于后处理，model find 只查生成模型。请查 "
              "python -m motionforge dreamina model upscale --kind post_edit --type video "
              "返回的 model_name 枚举。", file=sys.stderr)
    if args.options[:2] not in (["canvas", "create"], ["canvas", "use"]):
        return subprocess.run(argv, encoding="utf-8").returncode
    process = subprocess.run(argv, stdout=subprocess.PIPE, encoding="utf-8")
    print(process.stdout, end="", flush=True)
    if not process.returncode:
        try:
            data = json.loads(process.stdout)["data"]
            canvas = data.get("currentCanvas", {}).get("canvas") or data.get("canvas") or data
            if canvas.get("webUrl"):
                settings.open_dreamina_canvas(canvas["webUrl"], key)
        except (ValueError, AttributeError, TypeError, KeyError, OSError) as error:
            # Browser failures must not make a successful creation look retryable.
            print(f"画布操作已完成，未自动打开页面。{error}", file=sys.stderr)
    return process.returncode


def dreamina_guides_command(args):
    """Read live workspace instructions separately from renderable shot text."""
    from motionforge.importers.dreamina_prompt import AGENT_TEMPLATE

    root = Path(__file__).resolve().parents[1] / "knowledge" / "guides"
    guides = []
    for name in dict.fromkeys(["prompts", *args.sections]):
        path = root / f"dreamina-{name}.md"
        body = path.read_text(encoding="utf-8-sig")
        if not body.startswith(AGENT_TEMPLATE) or not body[len(AGENT_TEMPLATE):].strip():
            raise ValueError(f"请检查 Agent 模板标记和正文 {path}")
        guides.append(body)
    text = "\n".join(guides)
    if args.receipt or args.if_read:
        from motionforge.agent_output import digest
        token = digest(text)
        if args.if_read == token:
            report({"unchanged":True})
            return 0
        print(f"[guideId={token}]")
    print(text)
    return 0


def dreamina_prompt_command(args):
    from motionforge.importers.dreamina_prompt import MarkdownPrompt, video_prompt

    source = args.source.read_text(encoding="utf-8-sig")
    prompt = MarkdownPrompt(source) if args.source.suffix.lower() == ".md" else json.loads(source)
    print(video_prompt(prompt, duration=args.duration, sound_effects=not args.silent))
    return 0


def shot_plan_command(args):
    from motionforge.shot_plan import review_plan

    result = review_plan(args.plan, summary=args.summary, selected=args.shot, since=args.since)
    report(result)
    return 1 if result["needsReview"] else 0


def backgrounds_command(args):
    from motionforge.importers.video_backgrounds import run_pipeline

    if args.wait <= 0:
        raise ValueError("--wait must be positive")
    result = run_pipeline(args.approval, args.projects, args.gfx, args.work, args.title, args.wait)
    report(result)
    return 0




def version_command(args):
    from urllib.parse import quote

    path, key, tasks = resolve_studio_target(args.project)
    if key == ".":
        raise ValueError("请选择任务目录中的工程。")
    base, _ = split_key(key)
    library = Library(tasks, task_projects(tasks))
    if key in library.trashed:
        raise ValueError("该版本已删除，请先在 Studio 的「已删除」中恢复。")
    if args.create is not None:
        library.check_name(base, args.create)
        path = create_version(path, args.create)
        key = version_key(base, args.create)
    report({"projectId": key, "path": str(path), "delivery": str(delivery_for(path)), "url": "http://127.0.0.1:8765/?project=" + quote(key, safe=""),
            "versions": library.entries(base)})
    return 0


def handoff_command(args):
    from motionforge.handoff import handoff, quick_handoff

    if args.since or args.checkpoint:
        from motionforge.studio.cut_agent import execute
        found = quick_handoff(args.project)
        if found["result"] != "found":
            report(found)
            return 1 if found["result"] == "not_found" else 2
        result = execute(found["projectId"], {"action":"context", "since":args.since})
        report(result)
        return 0
    if args.full or args.compact:
        result = handoff(args.project, brief_limit=args.brief_limit, compact=args.compact)
    else:
        result = quick_handoff(args.project, brief_limit=args.brief_limit)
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


def quick_command(args):
    """Local shortcuts. Never infer a target for writes or page controls."""
    from motionforge.studio.cut_agent import execute, Studio
    op = args.operation
    if op in ("open", "status"):
        from motionforge.studio.mcp_server import _call_tool
        name = "wsmotion_studio_" + ("start" if op == "open" else "status")
        result = _call_tool(name, dict(project=args.project, port=args.port))
        report(result)
        return int(op == "open" and not result["apiReady"])
    if not args.project:
        raise ValueError("请指定完整工程或版本 ID")
    if op in ("undo", "redo"):
        if not _port_open(args.port):
            raise ValueError("Studio disconnected")
        client = Studio(args.project, args.port)
        result = client.run(dict(action=op, revision=client.state["revision"],
                                 fingerprint=client.state["fingerprint"]))
        report({k:result[k] for k in ("revision", "canUndo", "canRedo")})
        return 0
    request = {"action": op}
    if args.session:
        request["sessionId"] = args.session
    if op in ("extend", "seek"):
        if args.frames is None:
            raise ValueError("请指定帧数 --frames")
        request["frames" if op == "extend" else "value"] = args.frames
    if op in ("seek", "pause", "play", "refresh"):
        from uuid import uuid4
        state = execute(args.project, {k:v for k,v in dict(request, action="state").items() if k != "value"}, args.port)
        request.update(action="control", op=op, seq=state["seq"], sessionId=state["sessionId"], commandId=uuid4().hex)
    result = execute(args.project, request, args.port)
    report(result)
    return int(result.get("ok") is False)


def parser():
    app = argparse.ArgumentParser(prog="motionforge", description=__doc__)
    app.add_argument("--raw", action="store_true", help="Preserve full CLI output for automation")
    commands = app.add_subparsers(dest="command", required=True)
    from motionforge.workspace import add_command as add_workspace
    add_workspace(commands)
    from motionforge.delegation import add_command as add_delegation
    add_delegation(commands, report)
    from motionforge.wsdata import add_command as add_wsdata
    add_wsdata(commands)
    from motionforge.review_cli import add_command as add_review
    add_review(commands)
    quick = commands.add_parser("quick", help="Local Studio shortcuts without an Agent")
    quick.add_argument("operation", choices=("open", "status", "state", "sessions", "seek", "play",
                                            "pause", "refresh", "extend", "undo", "redo", "context"))
    quick.add_argument("project", nargs="?")
    quick.add_argument("--session")
    quick.add_argument("--port", type=int, default=8765)
    quick.add_argument("--frames", type=int)
    quick.set_defaults(handler=quick_command)
    from motionforge.cinema import add_command
    add_command(commands)
    from motionforge.studio.local_apps import live_command, mj_command
    mj = commands.add_parser("mj", help="Check or start the dedicated WsMJ browser via its Windows tray")
    mj.add_argument("operation", choices=("status", "enable", "disable", "update", "ensure", "doctor", "mcp",
                                          "call", "plan", "prepare", "run", "offline", "review", "picks", "timing"))
    mj.add_argument("options", nargs=argparse.REMAINDER, help="Paths relative to .motionforge/wsmj")
    mj.set_defaults(handler=mj_command)
    live = commands.add_parser("live", help="Run WsMusic Live commands with on-demand Windows tray startup")
    live.add_argument("operation", choices=("ensure", "status", "plan", "verify", "browse", "inspect",
                                            "build", "start", "stop", "mix", "parameter", "save", "export"))
    live.add_argument("options", nargs=argparse.REMAINDER)
    live.set_defaults(handler=live_command)
    blender = commands.add_parser("blender", help="Run native Blender and receive completed footage (optional)")
    blender.set_defaults(handler=blender_command)
    actions = blender.add_subparsers(dest="action", required=True)
    cast = actions.add_parser("cast", help="Prepare rigged MakeHuman actors and SOMA motion")
    cast.add_argument("operation", choices=("setup", "status", "motion", "build", "audit"))
    cast.add_argument("--library", type=Path, default=Path("tasks/_cache/blender-cast"))
    cast.add_argument("--work", type=Path, help="New output directory for motion, build or audit")
    cast.add_argument("--source", type=Path, help="Local .blend for audit, JSON plan for build or motion")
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
    three.add_argument("--width", type=int, default=LONG_EDGE)
    three.add_argument("--height", type=int, default=1080)
    three.add_argument("--fps", type=float, default=DEFAULT_FPS)
    three.add_argument("--duration", type=float, default=6)
    three.add_argument("--browser", type=Path)
    three.add_argument("--software", action="store_true", help="Force SwiftShader software rendering")
    three.add_argument("--replace", action="store_true", help="Replace an existing output after validation")
    three.set_defaults(handler=render_three_command)
    version = commands.add_parser("version", help="List named edits or create one without duplicating assets")
    version.add_argument("project", help="Task ID, version ID or spec path")
    version.add_argument("--create", help="New version name")
    version.set_defaults(handler=version_command)

    resume = commands.add_parser("handoff", help="Find a task by project name and read its handoff context")
    resume.add_argument("project", help="Project name, alias, or task ID")
    handoff_mode = resume.add_mutually_exclusive_group()
    handoff_mode.add_argument("--checkpoint", action="store_true", help="Save version snapshot and return cursor")
    handoff_mode.add_argument("--since", help="Compare against version snapshot cursor")
    handoff_mode.add_argument("--full", action="store_true", help="Include history, paths, timeline and exports")
    handoff_mode.add_argument("--compact", action="store_true", help="Return only current status, relative paths, and latest exports")
    resume.add_argument("--brief-limit", type=int, help="Override brief character cap")
    resume.set_defaults(handler=handoff_command)
    render = commands.add_parser("render", help="Render MP4, ProRes 4444 MOV, or VP9 Alpha WebM")
    render.add_argument("project", type=Path)
    render.add_argument("-o", "--output", type=Path, help="Requested path. Existing deliveries are preserved with numbered names.")
    render.add_argument("--format", choices=("mp4", "mov", "webm"))
    render.add_argument("--bitrate", type=float, default=25)
    render.add_argument("--resume-mib", type=int, default=0,
                        help="Local lossless interruption cache in MiB, 0 off, maximum 65536")
    render.add_argument("--frames", nargs=2, type=int, metavar=("FIRST", "LAST"),
                        help="Inclusive project frame numbers, starting at zero")
    render.add_argument("--mute", action="store_true", help="Omit audio from this movie only")
    render.add_argument("--hide-text", action="store_true", help="Hide editable text layers in this movie only")
    render.add_argument("--hide-layer", nargs=2, action="append", metavar=("COMP", "LAYER"),
                        help="Hide a layer by composition ID and layer ID in this movie only. Repeatable.")
    render.set_defaults(handler=render_command)
    validate = commands.add_parser("validate", help="Validate the schema and font coverage")
    validate.add_argument("project", type=Path)
    validate.set_defaults(handler=validate_command)
    spec_cli = commands.add_parser("spec", help="Inspect spec.json offline with summaries, filters, and field projection")
    spec_cli.add_argument("project", help="Task ID, version ID, project dir, or spec.json path")
    spec_cli.add_argument("--summary", action="store_true", help="Output track/group outline only")
    spec_cli.add_argument("--group", help="Filter by group substring (pass empty string for ungrouped)")
    spec_cli.add_argument("--track", help="Filter by track name")
    spec_cli.add_argument("--type", help="Filter by layer type, audio, or fx kind")
    spec_cli.add_argument("--search", help="Case-insensitive substring match across name/group/text/id/assetId")
    spec_cli.add_argument("--at", type=float, help="Filter items covering this timestamp (seconds)")
    spec_cli.add_argument("--range", type=float, nargs=2, metavar=("START", "END"), help="Filter items overlapping [START, END)")
    spec_cli.add_argument("--key", action="append", help="Exact key(s), e.g. layer:id, audio:id, fx:id")
    spec_cli.add_argument("--fields", help="Comma-separated item keys to return")
    spec_cli.add_argument("--full", action="store_true", help="Return full item dicts")
    spec_cli.add_argument("--limit", type=int, help="Max rows to return")
    spec_cli.add_argument("--offset", type=int, default=0, help="Row offset for paging")
    spec_cli.add_argument("--assets", action="store_true", help="Include assets and fonts maps")
    spec_cli.set_defaults(handler=spec_command)
    edit_cli = commands.add_parser("edit", help="Apply validated incremental spec.json edits offline without Studio")
    edit_cli.add_argument("project", help="Task ID, version ID, project dir, or spec.json path")
    edit_cli.add_argument("--dry-run", action="store_true", help="Validate and preview changes without saving")
    edit_cli.add_argument("--full", action="store_true", help="Return full proposed items during dry-run")
    edit_payload = edit_cli.add_mutually_exclusive_group(required=True)
    edit_payload.add_argument("--file", help="UTF-8 JSON file with edit list or {edits,dryRun,full} (or - for stdin)")
    edit_payload.add_argument("--request", help="Inline JSON edit list or {edits,dryRun,full,requestId,fingerprint}")
    edit_cli.set_defaults(handler=edit_command)
    frames_cli = commands.add_parser("frames", help="Extract a labeled multi-frame contact sheet from any video file")
    frames_cli.add_argument("video", type=Path, help="Input video path")
    frames_cli.add_argument("-o", "--output", type=Path)
    frames_cli.add_argument("--times", type=float, nargs="+")
    frames_cli.add_argument("--start", type=float, help="Optional window start in seconds")
    frames_cli.add_argument("--end", type=float, help="Optional window end in seconds")
    frames_cli.add_argument("--count", type=int, default=8)
    frames_cli.add_argument("--columns", type=int, default=4)
    frames_cli.add_argument("--max-edge", type=int, default=1536, help="Cap sheet longest edge in px; 0 disables")
    frames_cli.set_defaults(handler=frames_command)
    cut = commands.add_parser("cut", help="Agent timeline, live sessions/control, versions and review. Use describe for JSON actions")
    cut.add_argument("project", help="Task, explicit version ID or spec path")
    cut.add_argument("--port", type=int, default=8765)
    cut.add_argument("--at", type=float, help="Inspect a timeline position in seconds")
    payload = cut.add_mutually_exclusive_group()
    payload.add_argument("--file", help="UTF-8 JSON request file or - for stdin")
    payload.add_argument("--request", help='Inline request, e.g. {"action":"describe"}')
    cut.set_defaults(handler=cut_command)
    interview = commands.add_parser("interview", help="Check a locked interview cut and optionally create a local Jianying draft")
    interview.add_argument("project", type=Path)
    interview.add_argument("--review", type=Path, help="Script checklist (default: 02-work/interview.json)")
    interview.add_argument("--jianying", action="store_true",
                           help="Stage linked originals with editable trims, constant speeds, clip grades, captions and audio")
    interview.add_argument("--neural-layer", type=float, metavar="PERCENT",
                            help="Experimental A/B only: split graded and neural plates into tracks, with 0-100 opacity")
    interview.add_argument("--install-new", type=Path, metavar="LIBRARY",
                           help="Also add one new draft to this existing local library, never replace")
    interview.set_defaults(handler=interview_command)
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
    sheet.add_argument("--validate", action="store_true", help="Validate before rendering and report issues together")
    sheet.add_argument("--fingerprint", help="Require this exact saved document for review")
    sheet.add_argument("--offset", type=int, default=0, help="Next sample offset from a --since review")
    sheet.add_argument("project", type=Path)
    sheet.add_argument("-o", "--output", type=Path)
    sheet.add_argument("--times", type=float, nargs="+")
    sheet.add_argument("--region", type=float, nargs=4, metavar=("LEFT", "TOP", "RIGHT", "BOTTOM"))
    sheet.add_argument("--auto-crop", action="store_true", help="Compare matching samples with previous local baseline")
    sheet.add_argument("--since", help="Sample visual changes since context cursor")
    sheet.add_argument("--start", type=float, help="Optional window start in seconds")
    sheet.add_argument("--end", type=float, help="Optional window end in seconds")
    sheet.add_argument("--count", type=int, default=8)
    sheet.add_argument("--columns", type=int, default=4)
    sheet.add_argument("--scale", type=float, default=0.35)
    sheet.add_argument("--max-edge", type=int, default=1536, help="Cap sheet longest edge in px; 0 disables")
    sheet.set_defaults(handler=contact_sheet_command)
    copy = commands.add_parser("seek-copy", help="Make a separate MP4, re-encoding only long-GOP video")
    copy.add_argument("video", type=Path)
    copy.add_argument("-o", "--output", type=Path, help="Output MP4 (auto-numbered if present)")
    action = copy.add_mutually_exclusive_group()
    action.add_argument("--inspect", action="store_true", help="Read the index without writing a copy")
    action.add_argument("--index-only", action="store_true", help="Refuse any re-encoding")
    action.add_argument("--mute", action="store_true", help="Copy a short-GOP MP4 without audio or re-encoding")
    action.add_argument("--align-24", action="store_true",
                        help="Align verified 3:2 timestamps to 24 fps and re-encode long-GOP video")
    copy.set_defaults(handler=seek_copy_command)
    inspect = commands.add_parser("verify", help="Decode and check an exported video")
    inspect.add_argument("video", type=Path)
    inspect.add_argument("--project", type=Path)
    inspect.add_argument("--still", nargs=2, type=float, action="append", metavar=("START", "END"))
    inspect.add_argument("--motion", nargs=2, type=float, action="append", metavar=("START", "END"))
    inspect.add_argument("--reference", type=Path)
    inspect.add_argument("--at", type=float)
    inspect.add_argument("--frames", type=Path, help="Directory to write verification stills")
    inspect.add_argument("--selection", nargs=2, type=int, metavar=("FIRST", "LAST"),
                         help="Inclusive frame numbers in the project, starting at 0")
    inspect.add_argument("--fps", type=float, help="Output rate selected in Studio")
    inspect.add_argument("--resolution", choices=("native", "720", "1080", "1440", "2160"), default="native")
    inspect.add_argument("--mute", action="store_true", help="Require the exported movie to have no audio track")
    inspect.add_argument("--json", type=Path)
    inspect.set_defaults(handler=verify_command)
    ae = commands.add_parser("export-ae", help="Compile and build the native After Effects project")
    ae.add_argument("project", type=Path)
    ae.add_argument("-o", "--output", type=Path, help="Package folder (a numeric suffix preserves existing files)")
    mode = ae.add_mutually_exclusive_group()
    mode.add_argument("--direct", action="store_true", help="Write and verify editable AE layers (default)")
    mode.add_argument("--legacy", action="store_true", help="Build through After Effects and ExtendScript")
    mode.add_argument("--compat", action="store_true", help="Use the original raster fallback for complex layers")
    mode.add_argument("--verify", action="store_true", help="Render the saved queue and compare eight frames")
    mode.add_argument("--compile-only", action="store_true", help="Write the manifest and collected assets")
    ae.add_argument("--support-files", type=Path)
    ae.set_defaults(handler=export_ae_command)
    ae_verify = commands.add_parser("verify-ae", help="Compare an existing AE render against Skia")
    ae_verify.add_argument("project", type=Path)
    ae_verify.add_argument("movie", type=Path)
    ae_verify.set_defaults(handler=verify_ae_command)
    pack = commands.add_parser("pack", help="Collect a portable MotionForge project bundle (.zip)")
    pack.add_argument("project", type=Path, help="Task/project directory or spec.json path")
    pack.add_argument("--mode", choices=("full", "light"), default="full",
                      help="full includes camera originals; light omits them for relinking")
    pack.add_argument("-o", "--output", type=Path, help="Output .zip path")
    pack_versions = pack.add_mutually_exclusive_group()
    pack_versions.add_argument("--all-versions", action="store_true", help="Bundle main spec and all named versions")
    pack_versions.add_argument("--single-version", action="store_true", help="Bundle only the specified spec")
    pack.add_argument("--include-refs", action="store_true", help="Also include 01-ref/ files")
    pack.set_defaults(handler=pack_command)
    unpack = commands.add_parser("unpack", help="Unpack a MotionForge project bundle into a task directory")
    unpack.add_argument("bundle", type=Path, help="Bundle .zip path")
    unpack.add_argument("--dest", type=Path, help="Destination tasks root directory")
    unpack.add_argument("--name", help="Target task directory name")
    unpack.add_argument("--relink", type=Path, help="Optional camera originals root to relink immediately")
    unpack.set_defaults(handler=unpack_command)
    relink = commands.add_parser("relink", help="Relink external camera originals for an unpacked project")
    relink.add_argument("project", type=Path, help="Task directory, project directory, or spec.json")
    relink.add_argument("--source-root", type=Path, required=True, help="Directory containing original media files")
    relink.add_argument("--manifest", type=Path, help="Optional path to bundle-manifest.json")
    relink.set_defaults(handler=relink_command)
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
    extract.add_argument("--fps", type=float, default=DEFAULT_FPS)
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
    inspire_pick = inspire.add_mutually_exclusive_group(required=True)
    inspire_pick.add_argument("--query", help="Search keywords")
    inspire_pick.add_argument("--id", help="Lookup a single recipe or storyboard record by exact ID")
    inspire.add_argument("--top", type=int, default=5)
    inspire.add_argument("--dynamic", action="store_true", help="Only return cases with a playable OpenMotion demo")
    inspire_mode = inspire.add_mutually_exclusive_group()
    inspire_mode.add_argument("--full", action="store_true", help="Print full search results")
    inspire_mode.add_argument("--brief", action="store_true", help="Return compact shortlist cards without full timing tables")
    inspire.add_argument("--json", type=Path, help="Save the shortlist to a task's working directory")
    inspire.set_defaults(handler=inspire_command)

    score = commands.add_parser("score", help="Receive a verified local music mix")
    accept = score.add_subparsers(dest="action", required=True).add_parser("receive")
    accept.add_argument("package", type=Path, help="Directory with manifest.json and master WAV")
    accept.add_argument("--project", type=Path, required=True, help="Project directory or spec.json")
    accept.add_argument("--cues", action="store_true", help="Return verified cues without changing animation")
    accept.set_defaults(handler=score_command)

    grade = commands.add_parser("grade", help="Match SDR video to a reference or apply a reviewed plan")
    grade.add_argument("project", help="Task, version ID or spec path")
    mode = grade.add_mutually_exclusive_group(required=True)
    mode.add_argument("--workbench", type=Path, help="Pair neural plates with a camera plan for interactive finishing")
    mode.add_argument("--neural-master", type=Path, help="Create single-pass 10-bit neural plates from a graded copy and open a workbench plan")
    mode.add_argument("--develop", type=Path, help="Render a workbench plan into a separate named copy")
    mode.add_argument("--compare-grade", type=Path, help="Audit grade, neural and finished plates on identical samples")
    mode.add_argument("--refine-grade", type=Path, help="Revise workbench lighting after three-way review")
    mode.add_argument("--reference", type=Path, help="BT.709 reference video")
    mode.add_argument("--finish", type=Path, help="Analyse a Sony camera-original grading manifest")
    grade.add_argument("--resume", type=Path, help="Recheck and reuse unchanged clips from a failed camera report")
    mode.add_argument("--apply", type=Path, help="Grading plan for this named version")
    mode.add_argument("--audit", type=Path, help="Compare another grade of the same edit against a captured plan")
    grade.add_argument("--scenes", type=Path, help="JSON mapping asset groups to reference times")
    grade.add_argument("--times", nargs="+", type=float, help="Reference times in seconds")
    grade.add_argument("--face-model", type=Path, help="Local YuNet ONNX model")
    grade.add_argument("--encoder", choices=("libx264", "h264_nvenc"), help="SDR apply only (default libx264)")
    grade.set_defaults(handler=grade_command)

    music = commands.add_parser("music", help="Prepare approved BGM for Agent Sound or run an explicit Suno model")
    music.add_argument("task", type=Path, help="Task directory containing 02-work/intake.json")
    music.add_argument("--prompt", required=True)
    music.add_argument("--model", help="sound (Agent handoff, default) or explicitly requested suno/chirp-v…")
    music.add_argument("--vocal", action="store_true", help="Allow vocals on an explicitly selected Suno model")
    music.add_argument("--wait", type=int, default=600, help="Polling budget in seconds")
    music.set_defaults(handler=music_command)

    image = commands.add_parser(
        "image",
        help="Generate an image via an authorized AI Services API (fallback only when Agent built-in image model is unavailable)",
    )
    image.add_argument("output", type=Path, help="Output image file path")
    image.add_argument("--prompt", required=True)
    image.add_argument("--model", help="Authorized model ID from AI Services")
    image.add_argument("--provider", help="Optional enabled provider ID")
    image.add_argument("--size", help="Optional image size (e.g. 1024x1024)")
    image.add_argument("--timeout", type=int, default=120, help="Request timeout in seconds")
    image.set_defaults(handler=image_command)

    from motionforge.drama import check_command
    drama = commands.add_parser("drama-check", help="离线核对短剧执行脚本与逐镜提示词")
    drama.add_argument("script", type=Path)
    drama.add_argument("--prompts", type=Path)
    drama.add_argument("--target-seconds", type=float)
    drama.set_defaults(handler=check_command)

    dreamina = commands.add_parser("dreamina", help="仅用设置中指定的账号调用即梦 CLI")
    dreamina.add_argument("options", nargs=argparse.REMAINDER, help="命令在前，例如 model list --type video")
    dreamina.set_defaults(handler=dreamina_command)

    from motionforge.dreamina_credits import add_command as add_credit_command
    add_credit_command(commands, report)

    guides = commands.add_parser("dreamina-guides", help="只读即梦提示词总则和适用分册，仅供 Agent 阅读")
    guides.add_argument("sections", nargs="+", choices=("ad", "drama", "pickup"),
                        help="广告实景 ad、人物戏 drama、补拍 pickup，可组合")
    guides.add_argument("--receipt", action="store_true", help="Print guide ID with complete instructions")
    guides.add_argument("--if-read", help="Reuse only instructions already read in this conversation")
    guides.set_defaults(handler=dreamina_guides_command)

    prompt = commands.add_parser("dreamina-prompt", help="本地预览即梦镜头提示词，不上传或生成视频")
    prompt.add_argument("source", type=Path, help="单镜头 Markdown 手稿或 JSON 对象")
    prompt.add_argument("--duration", type=float, help="校验单镜头时长（秒）")
    prompt.add_argument("--silent", action="store_true", help="省略音效并使用静音备注")
    prompt.set_defaults(handler=dreamina_prompt_command)

    plan = commands.add_parser("shot-plan", help="离线复核逐镜制作方案，见 knowledge/guides/shot-plan.md")
    plan.add_argument("plan", type=Path, help="02-work/shot-plan.json")
    plan.add_argument("--summary", action="store_true", help="合并相同建议，保留全部待复核及改案镜号")
    plan.add_argument("--since", help="同一计划同一选镜复核，内容未变只回整批复核状态")
    plan.add_argument("--shot", action="append", default=[], help="在整批摘要中展开指定镜号，可重复")
    plan.set_defaults(handler=shot_plan_command)

    backgrounds = commands.add_parser("backgrounds", help="Apply confirmed local or Dreamina artboard backgrounds")
    backgrounds.add_argument("projects", type=Path, help="Directory containing the extracted pNN projects")
    backgrounds.add_argument("--approval", type=Path, required=True)
    backgrounds.add_argument("--gfx", type=Path, help="Isolated source plates (defaults to gfx under --work)")
    backgrounds.add_argument("--work", type=Path, required=True, help="Task working directory for job state and reports")
    backgrounds.add_argument("--title", default="MotionForge 视频底图")
    backgrounds.add_argument("--wait", type=int, default=600, help="Time budget in seconds")
    backgrounds.set_defaults(handler=backgrounds_command)

    return app


def error_text(error):
    """Avoid echoing large model inputs and hundreds of repeated schema errors."""
    from pydantic import ValidationError
    cause = error if isinstance(error, ValidationError) else error.__cause__
    if not isinstance(cause, ValidationError):
        return str(error)
    issues = cause.errors(include_url=False, include_input=False, include_context=False)
    lines = [".".join(map(str, row["loc"])) + ": " + row["msg"][:240] for row in issues[:3]]
    return f"{len(issues)} validation errors ({cause.title}): " + " | ".join(lines)


def main(argv=None):
    os.environ["PYTHONUTF8"] = "1"
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    args = parser().parse_args(argv)
    from motionforge.agent_output import COMMAND
    # These commands already have explicit paging or a protocol/text contract.
    direct = {"review", "workspace", "cut", "spec", "edit", "handoff", "quick", "studio",
              "dreamina", "dreamina-guides", "dreamina-prompt", "inspire", "shot-plan",
              "pack", "unpack", "relink", "wsdata"}
    raw = args.raw or os.environ.get("MOTIONFORGE_RAW") == "1" or args.command in direct
    token = COMMAND.set(None if raw else args.command)
    try:
        return args.handler(args)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"motionforge: {error_text(error)}", file=sys.stderr)
        return 1
    finally:
        COMMAND.reset(token)


if __name__ == "__main__":
    raise SystemExit(main())
