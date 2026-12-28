"""Camera-original grading on locked, silent picture plates. Dialogue stays on the edit."""

import hashlib
import shutil
from fractions import Fraction
from pathlib import Path
from uuid import uuid4

import av
import cv2
import numpy as np

from motionforge.core.encoding import seek_interval
from motionforge.io import atomic_json
from motionforge.schema import Project, read_spec
from motionforge.schema.project import resolve_asset
from motionforge.versions import version_name

from . import lighting, mattes
from .gpu import Processor
from .sony import Finish
from .workflow import (
    check_streams,
    contact,
    digest,
    edit_hash,
    read_frames,
    video_layers,
    work_dir,
)

SCHEMA = "sony-finish-v1"


def source_stamp(path):
    # Sample the head, centre and end of large camera media, and retain exact stat fields.
    stat = path.stat()
    checksum = hashlib.sha256()
    with path.open("rb") as f:
        for offset in (0, stat.st_size // 2, max(0, stat.st_size - 1048576)):
            f.seek(offset)
            checksum.update(f.read(1048576))
    return [stat.st_size, stat.st_mtime_ns, checksum.hexdigest()]


def inspect(take, proxy):
    with av.open(str(take.path)) as c, av.open(str(proxy)) as p:
        v = c.streams.video[0]
        old = p.streams.video[0]
        if (
            v.format.name != "yuv422p10le"
            or v.color_range != 2
            or v.average_rate != 50
            or not v.frames
            or v.width % 2
            or v.height % 2
        ):
            raise ValueError(
                f"{take.path.name}: expected full-range 50p YUV422 10-bit camera media"
            )
        if (
            old.average_rate != 25
            or not old.frames
            or p.streams.audio
            or (v.width, v.height) != (old.width, old.height)
            or take.first + (old.frames - 1) * take.stride >= v.frames
        ):
            raise ValueError(f"{proxy.name}: expected a matching silent 25p picture plate")
        with take.path.open("rb") as f:
            f.seek(max(0, take.path.stat().st_size - 4000000))
            metadata = f.read()
            for field, value in (
                (b"CaptureGammaEquation", b"s-log3-cine"),
                (b"CaptureColorPrimaries", b"s-gamut3-cine"),
            ):
                if b'name="' + field + b'" value="' + value + b'"' not in metadata:
                    raise ValueError(f"{take.path.name}: missing Sony metadata for {field!r}")
        return old.frames


def frame_number(v, f):
    return round((f.pts - (v.start_time or 0)) * v.time_base * 50)


def seek(c, v, index):
    c.seek((v.start_time or 0) + int(Fraction(index, 50) / v.time_base), stream=v)
    for frame in c.decode(v):
        j = frame_number(v, frame)
        if j == index:
            return frame
        if j > index:
            break
    raise ValueError(f"Camera frame unavailable: {index}")


def preview_rgb(frame):
    return (
        frame.reformat(width=512, height=288, format="rgb24", src_colorspace="ITU709")
        .to_ndarray()
        .astype("float32")
        / 255
    )


def get_context():
    import moderngl

    return moderngl.create_standalone_context(require=430)


def tracking_dir(spec):
    return spec.parent / ".cache" / "grading-mattes"


def plan(spec, config_path):
    if not version_name(spec):
        raise ValueError("Create a named version before grading camera originals")
    config = Finish.model_validate(read_spec(config_path))
    spec_hash = digest(spec)
    project = Project.model_validate(read_spec(spec))
    layers = video_layers(project)
    if not config.assets.keys() <= layers.keys():
        raise ValueError("Unknown camera asset")
    result = {
        "schema": SCHEMA,
        "spec": spec.name,
        "sha256": spec_hash,
        "editHash": edit_hash(layers),
        "config": config.model_dump(mode="json"),
        "sources": {},
        "modelHash": digest(config.model),
        "faceHash": digest(config.faceModel),
        "referenceHash": digest(config.reference),
        "assets": {},
    }
    cv2.setNumThreads(2)
    model = mattes.create_session(config.model)
    detector = cv2.FaceDetectorYN.create(str(config.faceModel), "", (512, 288), 0.62)
    ctx = get_context()
    rows = []
    result["gpu"] = ctx.info["GL_RENDERER"]
    try:
        for key, take in config.assets.items():
            if take.look not in config.looks:
                raise ValueError(f"Missing look: {take.look}")
            look = config.looks[take.look]
            proxy = resolve_asset(spec.parent, take.plate or project.assets[key].src)
            if take.plate:
                check_streams(resolve_asset(spec.parent, project.assets[key].src), proxy)
            count = inspect(take, proxy)
            result["sources"][str(take.path)] = source_stamp(take.path)
            refs = read_frames(config.reference, times=look.references, detector=detector)
            samples = read_frames(proxy, layers=layers[key], detector=detector)
            mid = samples[len(samples) // 2]
            n = round(mid.time * 25)
            with av.open(str(take.path)) as c:
                v = c.streams.video[0]
                frame = seek(c, v, take.first + n * take.stride)
                processor = Processor(ctx, frame, look)
                rgb = np.uint8(np.rint(mid.rgb * 255))
                mask = mattes.segment(
                    model, cv2.resize(rgb, (256, 144), interpolation=cv2.INTER_AREA)
                )
                mask = mattes.restrict(mask, take.peopleBounds)
                try:
                    predicted = preview_rgb(
                        processor.render(frame, np.uint8(np.rint(mask * 255)), n)
                    )
                finally:
                    processor.close()
            rows.append(
                [
                    (f"Ref {refs[0].time:.2f}s", refs[0].rgb),
                    (f"{key} | plate {mid.time:.2f}s", mid.rgb),
                    (f"{take.look} | camera {take.first + n * take.stride}", predicted),
                ]
            )
            result["assets"][key] = {
                "source": take.plate or project.assets[key].src,
                "frames": count,
                "hash": digest(proxy),
                "times": [s.time for s in samples],
                "boxes": [s.boxes for s in samples],
                "baseline": [lighting.measure(s.rgb, s.boxes) for s in samples],
                "target": lighting.profile(refs),
            }
    finally:
        ctx.release()
    folder = work_dir(spec) / uuid4().hex[:12]
    folder.mkdir(parents=True)
    contact(rows, folder / "preview.jpg")
    atomic_json(folder / "plan.json", result)
    return {
        "plan": str(folder / "plan.json"),
        "preview": str(folder / "preview.jpg"),
        "gpu": result["gpu"],
    }


def encode(ctx, take, look, masks, dest, times):
    """Conform by exact source frame, preserving 50p slow motion or normal 25p duration."""
    expected = {}
    sample_at = {round(t * 25) for t in times}
    with (
        av.open(str(take.path)) as c,
        av.open(str(dest), "w", options={"movflags": "+faststart"}) as output,
    ):
        v = c.streams.video[0]
        v.thread_type = "AUTO"
        v.codec_context.thread_count = 6
        stream = output.add_stream("hevc_nvenc", rate=25)
        stream.width, stream.height = v.width, v.height
        stream.pix_fmt = "p010le"
        stream.options = {
            "preset": "p5",
            "rc": "vbr",
            "cq": "14",
            "b": "0",
            "g": str(seek_interval(25)),
            "profile": "main10",
        }
        cc = stream.codec_context
        cc.codec_tag = "hvc1"
        cc.colorspace = cc.color_primaries = cc.color_trc = cc.color_range = 1
        c.seek((v.start_time or 0) + int(Fraction(take.first, 50) / v.time_base), stream=v)
        processor = None
        i = 0
        try:
            for frame in c.decode(v):
                number = frame_number(v, frame)
                wanted = take.first + take.stride * i
                if number < wanted:
                    continue
                if number != wanted:
                    raise ValueError(f"Source gap: need {wanted}, got {number}")
                if processor is None:
                    processor = Processor(ctx, frame, look)
                out = processor.render(frame, masks[i], i)
                out.time_base = Fraction(1, 25)
                if i in sample_at:
                    expected[i] = preview_rgb(out)
                output.mux(stream.encode(out))
                i += 1
                if i == len(masks):
                    break
            if i != len(masks):
                raise ValueError("Truncated camera original")
            output.mux(stream.encode(None))
        finally:
            if processor:
                processor.close()
    return expected


def quality(proxy, dest, item, expected, masks):
    check_streams(proxy, dest)
    with av.open(str(dest)) as con:
        video = con.streams.video[0]
        if (
            video.format.name != "yuv420p10le"
            or video.color_range != 1
            or video.color_trc != 1
            or video.color_primaries != 1
        ):
            raise ValueError("Output must be limited-range BT.709 10-bit")
    frames = read_frames(dest, times=item["times"])
    old = read_frames(proxy, times=item["times"])
    checks = []
    after = []
    rows = []
    for before, s, at, boxes in zip(old, frames, item["times"], item["boxes"], strict=True):
        if abs(s.time - at) > 0.0001 or abs(before.time - at) > 0.0001:
            raise ValueError("Unexpected frame time")
        n = round(s.time * 25)
        mae = float(np.mean(abs(expected[n] - s.rgb)) * 255)
        after.append(lighting.measure(s.rgb, boxes))

        # Reject wrong camera trims using edge similarity, independent of exposure.
        def edges(rgb):
            gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
            return cv2.Laplacian(
                cv2.resize(gray, (160, 90), interpolation=cv2.INTER_AREA), cv2.CV_32F
            )

        a, b = edges(before.rgb), edges(s.rgb)
        correlation = float((a * b).sum() / max(np.linalg.norm(a) * np.linalg.norm(b), 1e-9))
        clipped = float((s.rgb.max(-1) > 0.995).mean() - (before.rgb.max(-1) > 0.995).mean())
        checks.append(
            {
                "time": at,
                "mae": round(mae, 4),
                "alignment": round(correlation, 4),
                "newWhite": round(clipped, 6),
                "skin": round(float(masks[n, ..., 0].mean() / 255), 5),
            }
        )
        if len(after) == len(frames) // 2 + 1:
            rows = [
                ("Edit", before.rgb),
                ("Skin / clothes / environment", masks[n].astype(np.float32) / 255),
                ("10-bit decode", s.rgb),
            ]
    review = lighting.review(item["baseline"], after, item["target"])
    passed = all(c["mae"] <= 4 and c["alignment"] >= 0.72 and c["newWhite"] < 0.01 for c in checks)
    return {"checks": checks, "exposure": review, "technical": passed}, rows


def reusable(spec, data, resume):
    """Only reuse a checked intermediate for an identical take, grade and input."""
    if resume is None:
        return {}
    root = work_dir(spec).resolve()
    if resume.resolve().parent.parent != root or resume.name != "report.json":
        raise ValueError("Expected a previous camera report in this version")
    prior = read_spec(resume)
    previous = Path(prior["plan"]).resolve()
    if not previous.is_relative_to(root) or prior["published"]:
        raise ValueError("Resume requires an unpublished run")
    base = read_spec(previous)
    if any(
        data[k] != base[k] for k in ("schema", "sha256", "modelHash", "faceHash", "referenceHash")
    ):
        raise ValueError("Resume inputs have changed")
    found = {}
    for key, result in prior["assets"].items():
        if not result["technical"] or result["exposure"]["violations"] or key not in data["assets"]:
            continue
        take = data["config"]["assets"][key]
        if (
            take != base["config"]["assets"][key]
            or data["assets"][key] != base["assets"][key]
            or data["sources"][take["path"]] != base["sources"][take["path"]]
            or data["config"]["looks"][take["look"]] != base["config"]["looks"][take["look"]]
        ):
            continue
        path = (resume.parent / result["file"]).resolve()
        if (
            path.is_file()
            and path.parent == resume.parent.resolve()
            and path.suffix == ".mp4"
            and result.get("sha256") == digest(path)
        ):
            found[key] = path
    return found


def sample_expected(ctx, take, look, masks, times):
    expected = {}
    with av.open(str(take.path)) as c:
        v = c.streams.video[0]
        v.thread_type = "AUTO"
        v.codec_context.thread_count = 5
        processor = None
        try:
            for t in times:
                i = round(t * 25)
                f = seek(c, v, take.first + take.stride * i)
                if processor is None:
                    processor = Processor(ctx, f, look)
                expected[i] = preview_rgb(processor.render(f, masks[i], i))
        finally:
            if processor:
                processor.close()
    return expected


def apply(spec, plan_path, resume=None):
    if not version_name(spec) or not plan_path.resolve().is_relative_to(work_dir(spec).resolve()):
        raise ValueError("Use a named version and its own camera plan")
    data = read_spec(plan_path)
    if data["schema"] != SCHEMA or spec.name != data["spec"] or digest(spec) != data["sha256"]:
        raise ValueError("Stale camera plan")
    config = Finish.model_validate(data["config"])
    previous = reusable(spec, data, resume)
    doc = read_spec(spec)
    project = Project.model_validate(doc)
    proxies = {
        k: resolve_asset(spec.parent, t.plate or project.assets[k].src)
        for k, t in config.assets.items()
    }
    if config.assets.keys() != data["assets"].keys():
        raise ValueError("Camera plan assets changed")
    if (
        digest(config.model) != data["modelHash"]
        or digest(config.faceModel) != data["faceHash"]
        or digest(config.reference) != data["referenceHash"]
    ):
        raise ValueError("Reference or inference model changed")

    def unchanged():
        if (
            any(
                source_stamp(t.path) != data["sources"][str(t.path)] for t in config.assets.values()
            )
            or any(digest(p) != data["assets"][k]["hash"] for k, p in proxies.items())
            or digest(spec) != data["sha256"]
        ):
            raise ValueError("Source or version changed during grading")

    unchanged()
    cv2.setNumThreads(2)
    model = mattes.create_session(config.model)
    ctx = get_context()
    uid = uuid4().hex[:12]
    run = work_dir(spec) / f"camera-{uid}"
    run.mkdir(parents=True)
    rows = []
    publish = {}
    report = {"plan": str(plan_path), "assets": {}, "published": False}
    try:
        for i, (key, take) in enumerate(config.assets.items()):
            proxy = proxies[key]
            item = data["assets"][key]
            if inspect(take, proxy) != item["frames"]:
                raise ValueError(f"Frame count changed: {key}")
            masks = mattes.matte_cache(proxy, model, data["modelHash"], tracking_dir(spec))
            if take.peopleBounds:
                masks = mattes.BoundedMasks(masks, take.peopleBounds)
            dest = run / f"camera-{uid}-{i}.mp4"
            if key in previous:
                shutil.copyfile(previous[key], dest)
                expected = sample_expected(ctx, take, config.looks[take.look], masks, item["times"])
            else:
                expected = encode(ctx, take, config.looks[take.look], masks, dest, item["times"])
            result, row = quality(proxy, dest, item, expected, masks)
            result.update(reused=key in previous, sha256=digest(dest))
            row[0] = (key, row[0][1])
            rows.append(row)
            result["file"] = dest.name
            report["assets"][key] = result
            atomic_json(run / "report.json", report)
            contact(rows, run / "verified.jpg")
            publish[key] = dest
    finally:
        ctx.release()
    failed = [
        key
        for key, r in report["assets"].items()
        if not r["technical"] or r["exposure"]["violations"]
    ]
    if not failed:
        unchanged()
        directory = spec.parent / "assets"
        if directory.resolve().parent != spec.parent.resolve():
            raise ValueError("Expected a local media directory")
        for key, dest in publish.items():
            doc["assets"][key]["src"] = f"assets/{dest.name}"
        Project.model_validate(doc)
        directory.mkdir(exist_ok=True)
        for dest in publish.values():
            dest.rename(directory / dest.name)
        if digest(spec) != data["sha256"]:
            raise ValueError("Version changed during publishing")
        atomic_json(spec, doc)
        report["published"] = True
    atomic_json(run / "report.json", report)
    return {
        "report": str(run / "report.json"),
        "failed": failed,
        "applied": len(publish) if not failed else 0,
    }
