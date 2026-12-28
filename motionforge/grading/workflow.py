"""Offline grade plans. Only a verified render can update a named version."""

import hashlib
import json
import math
import subprocess
from collections import defaultdict
from uuid import uuid4

import av
import cv2
import numpy as np
from PIL import Image, ImageDraw

from motionforge.core.animation import source_time
from motionforge.core.encoding import mp4_options, sdr_yuv
from motionforge.io import atomic_json
from motionforge.schema import Project, read_spec
from motionforge.schema.project import resolve_asset
from motionforge.versions import version_name

from . import lighting
from .match import Sample, drift, propose, safe, signature, transform, write_cube
from .scenes import Routing, joint_fit


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def work_dir(spec):
    return spec.parent.parent / "02-work" / "grading" / (version_name(spec) or "main")


def timing(stream):
    if stream.duration is None or not stream.average_rate:
        raise ValueError("Cannot determine video duration or rate")
    return float(stream.duration * stream.time_base), float(stream.average_rate)


def video_stream(container):
    if not container.streams.video:
        raise ValueError("Expected a video stream")
    v = container.streams.video[0]
    if v.colorspace != 1 or v.color_trc not in (1, 2, 13) or v.color_primaries not in (1, 2):
        raise ValueError(
            f"{container.name}: expected display-ready BT.709 video. Convert Log/HDR first."
        )
    return v


def used_times(layers, duration, fps):
    points = set()
    for layer, end in layers:
        if end <= layer.start:
            continue
        for frac in (0.23, 0.5, 0.77):
            t = layer.start + frac * (end - layer.start)
            source = source_time(layer, t, duration, fps)
            points.add(round(min(max(0.0, duration - 1 / fps), max(0.0, source)), 6))
    return sorted(points)


def read_frames(path, layers=None, times=None, detector=None):
    with av.open(str(path)) as con:
        v = video_stream(con)
        duration, fps = timing(v)
        if times is None:
            times = (
                used_times(layers, duration, fps)
                if layers is not None
                else list(np.linspace(0.06 * duration, 0.94 * duration, 12))
            )
        if not times:
            raise ValueError(f"No usable samples in {path}")
        start = v.start_time or 0
        width = min(v.width, 512)
        height = max(2, round(width * v.height / v.width / 2) * 2)
        samples = {}
        for sec in times:
            if not math.isfinite(sec) or not 0 <= sec < duration:
                raise ValueError(f"Sample {sec} outside {path.name}")
            tick = start + round(sec / float(v.time_base))
            con.seek(tick, stream=v)
            frame = None
            for f in con.decode(v):
                if f.pts is None:
                    continue
                if f.pts > tick and frame is not None:
                    break
                frame = f
                if f.pts >= tick:
                    break
            if frame is None:
                raise ValueError(f"Cannot decode {path.name} at {sec}")
            actual = round(float((frame.pts - start) * v.time_base), 8)
            if actual in samples:
                continue
            rgb = frame.reformat(
                width=width, height=height, format="rgb24", src_colorspace="ITU709"
            ).to_ndarray()
            boxes = []
            if detector is not None:
                detector.setInputSize((width, height))
                faces = detector.detect(cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR))[1]
                if faces is not None:
                    for x, y, w, h, *_ in faces:
                        boxes.append(
                            [
                                max(0, int(x + 0.18 * w)),
                                max(0, int(y + 0.22 * h)),
                                min(width, int(x + 0.82 * w)),
                                min(height, int(y + 0.81 * h)),
                            ]
                        )
            samples[actual] = Sample(actual, rgb.astype(np.float32) / 255, boxes)
    return list(samples.values())


def contact(rows, dest, max_edge=1536):
    sheet = Image.new("RGB", (1200, len(rows) * 256), "#111719")
    draw = ImageDraw.Draw(sheet)
    for i, row in enumerate(rows):
        for j, (label, rgb) in enumerate(row):
            img = Image.fromarray(np.rint(rgb * 255).astype("uint8"))
            img.thumbnail((394, 222), Image.Resampling.LANCZOS)
            x, y = 400 * j, 256 * i
            sheet.paste(img, (x + (400 - img.width) // 2, y + 25 + (222 - img.height) // 2))
            draw.text((x + 8, y + 5), label, fill="#e6eee8")
    if max_edge and max_edge > 0 and max(sheet.width, sheet.height) > max_edge:
        ratio = max_edge / max(sheet.width, sheet.height)
        sheet = sheet.resize(
            (max(1, int(sheet.width * ratio)), max(1, int(sheet.height * ratio))),
            Image.Resampling.LANCZOS,
        )
    sheet.save(dest, quality=94)


def video_layers(project):
    groups = defaultdict(list)
    for comp in project.compositions.values():
        for layer in comp.layers:
            if layer.enabled and layer.type == "video":
                groups[layer.assetId].append(
                    (layer, min(layer.out or comp.duration, comp.duration))
                )
    if not groups:
        raise ValueError("No video layers")
    return groups


def edit_hash(groups):
    # Media paths differ between grades. Layer edits, retimes and cuts must still match.
    layout = {
        key: [[layer.model_dump(mode="json"), end] for layer, end in layers]
        for key, layers in groups.items()
    }
    return hashlib.sha256(json.dumps(layout, sort_keys=True).encode("utf-8")).hexdigest()


def plan(spec, reference, times=None, model=None, scenes=None):
    if scenes and times is not None:
        raise ValueError("Use either --times or --scenes")
    spec_hash = digest(spec)
    project = Project.model_validate(read_spec(spec))
    groups = video_layers(project)
    routing = Routing.model_validate(read_spec(scenes)) if scenes else None
    selected = routing.check(groups, model) if routing else set(groups)
    try:
        detector = cv2.FaceDetectorYN.create(str(model), "", (512, 288), 0.62) if model else None
    except cv2.error as exc:
        raise ValueError(f"Cannot load YuNet model: {model}") from exc
    result = {
        "schema": 2,
        "spec": spec.name,
        "sha256": spec_hash,
        "editHash": edit_hash(groups),
        "reference": str(reference),
        "referenceHash": digest(reference),
        "faceModel": str(model) if model else None,
        "faceModelHash": digest(model) if model else None,
        "scenes": {},
        "assets": {},
    }
    sources = {}
    for key in groups:
        if key not in selected:
            result["assets"][key] = {
                "strength": 0,
                "params": {},
                "reason": "outside selected scenes",
            }
            continue
        source = resolve_asset(spec.parent, project.assets[key].src)
        sources[key] = source
        result["assets"][key] = {
            "sourceHash": digest(source),
            "source": project.assets[key].src,
        }
    rows = []
    if routing:
        jobs = [(s.id, s.assets, s.times, s.requireFaces) for s in routing.scenes]
    else:
        jobs = [(key, [key], times, False) for key in groups]
        default_refs = read_frames(reference, times=times, detector=detector)
        result.update(times=[s.time for s in default_refs], signature=signature(default_refs))
    for scene_id, keys, points, required in jobs:
        ref = read_frames(reference, times=points, detector=detector) if routing else default_refs
        target = lighting.profile(ref)
        sig = signature(ref) if routing else result["signature"]
        batch = {
            key: read_frames(sources[key], layers=groups[key], detector=detector) for key in keys
        }
        scene = {
            "assets": keys,
            "times": [s.time for s in ref],
            "light": target,
            "signature": sig,
            "requireFaces": required,
        }
        result["scenes"][scene_id] = scene
        if routing:
            joint = joint_fit(batch, sig, target, required)
            scene["fit"] = joint
        reviews = {}
        for key, frames in batch.items():
            if routing:
                item = {k: joint[k] for k in ("params", "strength", "reason")}
            elif len(frames) < 2:
                item = {"params": {}, "strength": 0, "reason": "insufficient distinct frames"}
            else:
                item = propose(frames, sig)
            before = [lighting.measure(s.rgb, s.boxes) for s in frames]
            predicted = [
                lighting.measure(transform(s.rgb, item["params"], item["strength"]), s.boxes)
                for s in frames
            ]
            review = lighting.review(before, predicted, target)
            reviews[key] = review
            item.update(
                times=[s.time for s in frames],
                boxes=[s.boxes for s in frames],
                scene=scene_id,
                baseline=before,
                exposure=review,
            )
            result["assets"][key].update(item)
        if any(r["violations"] for r in reviews.values()):
            for key in keys:
                result["assets"][key].update(strength=0, reason="exposure veto")
        for key, frames in batch.items():
            item = result["assets"][key]
            sample = frames[len(frames) // 2]
            after = transform(sample.rgb, item["params"], item["strength"])
            guide = ref[len(ref) // 2]
            rows.append(
                [
                    (f"{scene_id}  ref {guide.time:.2f}s", guide.rgb),
                    (f"{key}   {sample.time:.2f}s", sample.rgb),
                    (f"{item['strength']:.0%}   {item['reason']}", after),
                ]
            )
    folder = work_dir(spec) / uuid4().hex[:12]
    folder.mkdir(parents=True)
    contact(rows, folder / "preview.jpg")
    atomic_json(folder / "plan.json", result)
    return {
        "plan": str(folder / "plan.json"),
        "preview": str(folder / "preview.jpg"),
        "strengths": {k: v["strength"] for k, v in result["assets"].items() if k in selected},
        "skipped": sorted(set(groups) - selected),
    }


def audit(spec, plan_path):
    """Compare a candidate of the same edit with frozen pre-grade measurements."""
    if not plan_path.resolve().is_relative_to(work_dir(spec).parent.resolve()):
        raise ValueError("Expected a grading plan from the same task")
    data = read_spec(plan_path)
    spec_hash = digest(spec)
    project = Project.model_validate(read_spec(spec))
    camera = data.get("schema") == "sony-finish-v1"
    if (not camera and data.get("schema") != 2) or data.get("editHash") != edit_hash(
        video_layers(project)
    ):
        raise ValueError("Audit requires a v2 or camera plan and the same video edit")
    try:
        if camera:
            data["scenes"] = {}
            for key, item in data["assets"].items():
                scene = data["config"]["assets"][key]["look"]
                item.update(scene=scene, sourceHash=item["hash"])
                data["scenes"][scene] = {"light": item["target"]}
        else:
            validate_scenes(data)
        if not set(data["assets"]) <= set(video_layers(project)) or (
            not camera and set(data["assets"]) != set(video_layers(project))
        ):
            raise ValueError("Audit requires matching asset IDs")
        for item in data["assets"].values():
            if "scene" in item and (
                not item["times"]
                or not item["sourceHash"]
                or not item["source"]
                or len(item["times"]) != len(item["baseline"])
                or len(item["times"]) != len(item["boxes"])
            ):
                raise ValueError("Missing audit samples")
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError("Invalid audit plan") from exc
    assets = {}
    for key, item in data["assets"].items():
        if "scene" not in item:
            continue
        path = resolve_asset(spec.parent, project.assets[key].src)
        original = resolve_asset(spec.parent, item["source"])
        if digest(original) != item["sourceHash"]:
            raise ValueError(f"Audit baseline changed: {key}")
        if original != path:
            check_streams(original, path)
        frames = read_frames(path, times=item["times"])
        actual = []
        for s, at, boxes in zip(frames, item["times"], item["boxes"], strict=True):
            if abs(s.time - at) > 0.0001:
                raise ValueError(f"Sample timing changed: {key}")
            actual.append(lighting.measure(s.rgb, boxes))
        target = data["scenes"][item["scene"]]["light"]
        assets[key] = lighting.review(item["baseline"], actual, target)
        assets[key].update(scene=item["scene"], target=target, measurements=actual)
    if digest(spec) != spec_hash:
        raise ValueError("Project changed during audit")
    if not assets:
        raise ValueError("No graded assets in plan")
    output = work_dir(spec) / f"audit-{uuid4().hex[:12]}.json"
    failed = {k: r["violations"] for k, r in assets.items() if r["violations"]}
    atomic_json(
        output,
        {
            "spec": spec.name,
            "sha256": spec_hash,
            "plan": str(plan_path),
            "assets": assets,
            "violations": failed,
        },
    )
    return {"audit": str(output), "violations": failed}


def encode(src, dest, lut, encoder):
    with av.open(str(src)) as container:
        fps = container.streams.video[0].average_rate or 25
    options = {
        "libx264": ["-preset", "fast", "-crf", "15"],
        "h264_nvenc": ["-preset", "p5", "-rc", "vbr", "-cq", "14", "-b:v", "0"],
    }
    filters = (
        "scale=in_color_matrix=bt709:out_range=full,format=gbrp16le,"
        f"lut3d={lut.name}:interp=tetrahedral,"
        + sdr_yuv("yuv420p", square_pixels=False)
    )
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-nostdin",
        "-n",
        "-filter_threads",
        "6",
        "-i",
        str(src),
        "-map",
        "0:v:0",
        "-map",
        "0:a?",
        "-c:a",
        "copy",
        "-vf",
        filters,
        "-c:v",
        encoder,
        *options[encoder],
        *mp4_options(fps),
        "-fps_mode",
        "passthrough",
        "-colorspace",
        "bt709",
        "-color_primaries",
        "bt709",
        "-color_trc",
        "bt709",
        "-color_range",
        "tv",
        str(dest.resolve()),
    ]
    proc = subprocess.run(
        cmd, cwd=lut.parent, capture_output=True, check=False, encoding="utf-8", errors="replace"
    )
    if proc.returncode:
        raise ValueError(f"{src.name}: {proc.stderr[-1200:]}")


def check_streams(src, dest):
    with av.open(str(src)) as a, av.open(str(dest)) as b:
        old, new = video_stream(a), video_stream(b)

        def layout(v):
            return v.width, v.height, v.frames, v.average_rate

        if (
            not old.frames
            or layout(old) != layout(new)
            or abs(timing(old)[0] - timing(new)[0]) > 0.001
            or len(a.streams.audio) != len(b.streams.audio)
        ):
            raise ValueError(f"Stream layout or timing changed: {src.name}")

        def timestamps(container, stream):
            return sorted(
                (p.pts - (stream.start_time or 0)) * stream.time_base
                for p in container.demux(stream)
                if p.pts is not None
            )

        if timestamps(a, old) != timestamps(b, new):
            raise ValueError(f"Presentation timestamps changed: {src.name}")


def verify(src, dest, item, target=None):
    check_streams(src, dest)
    before = read_frames(src, times=item["times"])
    after = read_frames(dest, times=item["times"])
    checks = []
    for x, y, at, boxes in zip(before, after, item["times"], item["boxes"], strict=True):
        if abs(x.time - at) > 0.0001 or abs(y.time - at) > 0.0001:
            raise ValueError(f"Frame timing changed: {src.name} at {at}")
        x.boxes = boxes
        expected = transform(x.rgb, item["params"], item["strength"])
        error = float(np.mean(abs(expected - y.rgb)) * 255)
        checks.append(dict(time=at, mae=round(error, 3), **drift(x, y.rgb)))
    passed = all(safe(c) and c["mae"] <= 4 for c in checks)
    report = {"accepted": passed, "checks": checks}
    if target is not None:
        exposure = lighting.review(
            [lighting.measure(s.rgb, s.boxes) for s in before],
            [lighting.measure(s.rgb, x.boxes) for x, s in zip(before, after, strict=True)],
            target,
        )
        report["exposure"] = exposure
        if exposure["violations"]:
            report.update(accepted=False, reason="encoded exposure outside limits")
    i = len(before) // 2
    return report, before[i], after[i]


def validate_item(item):
    strength = item["strength"]
    if not (0 <= strength <= 1):
        raise ValueError("Invalid grade strength")
    if strength == 0:
        return
    limits = {
        "black": (0, 1),
        "c1": (0, 1),
        "c2": (0, 1),
        "c3": (0, 1),
        "c4": (0, 1),
        "white": (0, 1),
        "teal": (-1, 1),
        "orange": (-1, 1),
        "sat": (0, 2),
        "teal_mid": (-1, 1),
        "knee": (0, 1),
        "knee_gain": (0, 1),
        "yellowBalance": (0, 1),
        "shadowLift": (-0.025, 0.066),
        "highlightTrim": (-0.063, 0.015),
    }
    params = item["params"]
    if not {"black", "c1", "c2", "c3", "c4", "white", "sat", "teal", "orange"} <= params.keys():
        raise ValueError("Missing grade parameters")
    for key, value in params.items():
        if key not in limits or not limits[key][0] <= value <= limits[key][1]:
            raise ValueError(f"Invalid grade parameter: {key}")
    if len(set(item["times"])) < 2 or len(item["times"]) != len(item["boxes"]):
        raise ValueError("Expected at least two distinct verification frames")


def validate_scenes(data):
    assigned = set()
    for scene_id, scene in data["scenes"].items():
        members = scene["assets"]
        if not members or not {"outsideP25", "outsideP50", "darkFraction"} <= scene["light"].keys():
            raise ValueError("Incomplete scene plan")
        first = data["assets"][members[0]]
        for key in members:
            item = data["assets"][key]
            if key in assigned or item["scene"] != scene_id:
                raise ValueError("Inconsistent scene membership")
            assigned.add(key)
            if (first["params"], first["strength"]) != (item["params"], item["strength"]):
                raise ValueError("Apply the same parameters to every member of a scene")
            if (
                item["strength"]
                and scene["requireFaces"]
                and (
                    "faceP90" not in scene["light"]
                    or not any(item["boxes"][::2])
                    or not any(item["boxes"][1::2])
                )
            ):
                raise ValueError("Scene requires face coverage")
    if any(item["strength"] and key not in assigned for key, item in data["assets"].items()):
        raise ValueError("Cannot grade unassigned assets")


def apply(spec, plan_path, encoder="libx264"):
    if not version_name(spec) or not plan_path.resolve().is_relative_to(work_dir(spec).resolve()):
        raise ValueError("Apply requires a named version and its own local plan")
    data = read_spec(plan_path)
    try:
        if (
            data["schema"] not in (1, 2)
            or data["spec"] != spec.name
            or data["sha256"] != digest(spec)
        ):
            raise ValueError("Stale or incompatible plan. Analyse this version again.")
        for item in data["assets"].values():
            validate_item(item)
        if data["schema"] == 2:
            validate_scenes(data)
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError("Invalid grading plan") from exc
    doc = read_spec(spec)
    project = Project.model_validate(doc)
    groups = video_layers(project)
    if groups.keys() != data["assets"].keys():
        raise ValueError("Stale or incompatible plan. Analyse this version again.")
    sources = {
        key: resolve_asset(spec.parent, project.assets[key].src)
        for key in groups
        if data["assets"][key]["strength"]
    }
    for key, src in sources.items():
        item = data["assets"][key]
        if digest(src) != item.get("sourceHash"):
            raise ValueError(f"Source changed: {key}")
    uid = uuid4().hex[:12]
    run = work_dir(spec) / f"apply-{uid}"
    run.mkdir(parents=True)
    report = {"plan": str(plan_path), "encoder": encoder, "assets": {}, "schema": data["schema"]}
    rows, candidates, publish = [], {}, {}
    for index, key in enumerate(groups):
        item = data["assets"][key]
        if item["strength"] == 0:
            report["assets"][key] = {"accepted": False, "reason": item.get("reason", "disabled")}
            continue
        src = sources[key]
        lut = run / f"look_{index}.cube"
        dest = run / f"grade-{uid}-{index}.mp4"
        write_cube(lut, item["params"], item["strength"])
        encode(src, dest, lut, encoder)
        target = data["scenes"][item["scene"]]["light"] if data["schema"] == 2 else None
        result, old, new = verify(src, dest, item, target)
        report["assets"][key] = result
        predicted = transform(old.rgb, item["params"], item["strength"])
        candidates[key] = (dest, old, new, predicted)
    for scene in data.get("scenes", {}).values():
        members = [report["assets"][key] for key in scene["assets"]]
        if not all(member["accepted"] for member in members):
            for member in members:
                if member["accepted"]:
                    member.update(accepted=False, reason="another member of the scene was rejected")
    for key, (dest, old, new, predicted) in candidates.items():
        result = report["assets"][key]
        if result["accepted"]:
            target = spec.parent / "assets" / dest.name
            publish[dest] = target
            result["src"] = doc["assets"][key]["src"] = f"assets/{dest.name}"
        else:
            result.setdefault("reason", "encoded image outside limits")
            dest.unlink()
        label = "Accepted" if result["accepted"] else "Rejected"
        rows.append(
            [(f"{key}  {old.time:.2f}s", old.rgb), ("Planned", predicted), (label, new.rgb)]
        )
    if rows:
        contact(rows, run / "verified.jpg")
    atomic_json(run / "report.json", report)
    if publish:
        Project.model_validate(doc)
        if any(digest(path) != data["assets"][key]["sourceHash"] for key, path in sources.items()):
            raise ValueError("Project changed during grading")
        if (spec.parent / "assets").resolve().parent != spec.parent.resolve():
            raise ValueError("Expected a local assets directory")
        for dest, target in publish.items():
            target.parent.mkdir(exist_ok=True)
            dest.rename(target)
        if digest(spec) != data["sha256"]:
            raise ValueError("Project changed during grading")
        atomic_json(spec, doc)
    return {
        "report": str(run / "report.json"),
        "applied": len(publish),
        "unchanged": [k for k, v in report["assets"].items() if not v["accepted"]],
    }
