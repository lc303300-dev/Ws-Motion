"""Agent workbench for paired camera grades and single-stage neural renders."""

import hashlib
import json
from fractions import Fraction
from pathlib import Path
from uuid import uuid4

import av
import cv2
import numpy as np
from PIL import Image

from motionforge.core.animation import source_time
from motionforge.core.encoding import seek_interval
from motionforge.io import atomic_json
from motionforge.schema import Project, read_spec
from motionforge.schema.project import resolve_asset
from motionforge.versions import version_name

from . import finish, mattes
from .neural_mix import Mix, Mixer
from .workflow import (
    check_streams,
    digest,
    edit_hash,
    read_frames,
    video_layers,
    work_dir,
)

SCHEMA = "neural-finish-v1"


def folder(spec):
    return work_dir(spec) / "workbench"


def stamp(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, allow_nan=False).encode()
    ).hexdigest()


def masks(spec, row):
    path = mattes.cache_path(
        finish.tracking_dir(spec), row["plateHash"], row["modelHash"]
    )
    if not path.exists():
        raise ValueError("需要按原相机计划重建人物遮罩缓存")
    raw = np.load(path, mmap_mode="r", allow_pickle=False)
    if raw.dtype != np.uint8 or raw.shape != (row["frames"], 144, 256, 3):
        raise ValueError("人物遮罩尺寸或帧数异常")
    return mattes.BoundedMasks(raw, row["bounds"]) if row["bounds"] else raw


def check_plate(path):
    with av.open(str(path)) as con:
        v = con.streams.video[0]
        if (
            con.streams.audio
            or not v.frames
            or v.format.name != "yuv420p10le"
            or v.average_rate != 25
            or (v.start_time or 0) != 0
            or (v.color_range, v.colorspace, v.color_trc, v.color_primaries)
            != (1, 1, 1, 1)
            or v.width * 9 != v.height * 16
            or v.width % 2
            or v.height % 2
        ):
            raise ValueError(f"需要 16:9、25p、10 位 BT.709 限幅无声底片 · {path.name}")
        return v.frames


def frame(path, index):
    with av.open(str(path)) as c:
        v = c.streams.video[0]
        v.thread_type = "AUTO"
        v.codec_context.thread_count = 5
        return finish.seek(c, v, index * 2)


def single(pair, mask, mix):
    ctx = finish.get_context()
    try:
        processor = Mixer(ctx, pair, mix)
        try:
            return processor.render(pair, mask, 0)
        finally:
            processor.close()
    finally:
        ctx.release()


def luma(f):
    p = f.planes[0]
    y = np.frombuffer(p, "<u2").reshape(p.height, -1)[:, : f.width]
    if f.format.name == "p010le":
        y = y >> 6
    return (y.astype("f") - 64) / 8.76


def suggest(pair, mask):
    a, b = [cv2.resize(luma(f), (256, 144), interpolation=cv2.INTER_AREA) for f in pair]
    areas = mask[..., 0] > 128
    skin = (
        float(np.percentile(abs(a[areas] - b[areas]), 90)) if areas.sum() > 50 else None
    )
    hi = float(np.percentile(b, 99.9) - np.percentile(a, 99.9))
    dark = float(np.percentile(b, 10) - np.percentile(a, 10))
    mix = Mix(
        skin=round(min(82, 32 + 6 * (skin if skin is not None else 3))),
        highlights=85 if hi > 1 else 60,
        shadows=65 if dark < -1 else 30,
    )
    return mix.model_dump(), {
        "skinP90": None if skin is None else round(skin, 2),
        "highlights": round(hi, 2),
        "shadows": round(dark, 2),
    }


def paths(spec, doc, key, row):
    keys = (key, row["neural"])
    if doc["assets"][keys[1]]["neural"]["sourceId"] != key:
        raise ValueError("调色底片与神经素材不对应")
    return [resolve_asset(spec.parent, doc["assets"][k]["src"]) for k in keys]


def plan(spec, camera):
    data, doc = read_spec(camera), read_spec(spec)
    project = Project.model_validate(doc)
    if (
        not version_name(spec)
        or data.get("schema") != finish.SCHEMA
        or project.meta.fps != 25
    ):
        raise ValueError("需要命名版本和 25p 相机调色计划")
    cfg = data["config"]
    ref = Path(cfg["reference"])
    if digest(ref) != data["referenceHash"]:
        raise ValueError("参考片已变化")
    out = folder(spec)
    out.mkdir(parents=True, exist_ok=True)
    result = {
        "schema": SCHEMA,
        "spec": spec.name,
        "projectHash": stamp(doc),
        "cameraHash": digest(camera),
        "title": project.meta.title,
        "assets": {},
        "shots": [],
    }
    groups = video_layers(project)
    for nr, layers in groups.items():
        receipt = project.assets[nr].neural
        if not receipt or receipt.sourceId in result["assets"]:
            raise ValueError("每段底片须对应唯一的神经渲染素材")
        key = receipt.sourceId
        take, item = cfg["assets"][key], data["assets"][key]
        row = {
            "neural": nr,
            "settings": receipt.settings.model_dump(),
            "look": take["look"],
            "frames": item["frames"],
            "plateHash": item["hash"],
            "modelHash": data["modelHash"],
            "bounds": take.get("peopleBounds"),
            "samples": item,
            "references": [],
        }
        before, after = paths(spec, doc, key, row)
        check_streams(before, after)
        if any(check_plate(path) != item["frames"] for path in (before, after)):
            raise ValueError("源素材帧数有变化")
        row["hashes"] = [digest(path) for path in (before, after)]
        mat = masks(spec, row)
        middle = round(25 * item["times"][len(item["times"]) // 2])
        pair = [frame(path, middle) for path in (before, after)]
        row["auto"], row["analysis"] = suggest(pair, mat[middle])
        row["analysis"]["frame"] = middle
        row["mix"] = row["auto"].copy()
        result["assets"][key] = row
        for sample in read_frames(ref, times=cfg["looks"][take["look"]]["references"]):
            ref_id = f"ref-{round(sample.time * 1000)}"
            Image.fromarray(np.rint(sample.rgb * 255).astype("uint8")).save(
                out / (ref_id + ".jpg"), quality=95
            )
            row["references"].append({"id": ref_id, "time": sample.time})
        for layer, end in layers:
            if layer not in project.compositions["main"].layers or end <= layer.start:
                raise ValueError("工作台只支持主时间线上的有效视频镜头")
            result["shots"].append(
                {
                    "key": key,
                    "id": layer.id,
                    "title": layer.name or layer.id,
                    "start": layer.start,
                    "end": end,
                }
            )
    result["shots"].sort(key=lambda s: s["start"])
    # Match the locked edit even though the neural render has new asset IDs.
    for layer in project.compositions["main"].layers:
        if layer.type == "video" and layer.enabled:
            layer.assetId = project.assets[layer.assetId].neural.sourceId
    if data.get("editHash") and data["editHash"] != edit_hash(video_layers(project)):
        raise ValueError("剪口或素材与相机计划不匹配")
    dest = out / "plan.json"
    if dest.exists():
        old = read_spec(dest)
        if (
            old["projectHash"] == result["projectHash"]
            and old["cameraHash"] == result["cameraHash"]
        ):
            for key, row in result["assets"].items():
                row["mix"] = Mix.model_validate(old["assets"][key]["mix"]).model_dump()
        atomic_json(out / ("history-" + digest(dest)[:16] + ".json"), old)
    atomic_json(dest, result)
    return {
        "plan": str(dest),
        "assets": len(result["assets"]),
        "shots": len(result["shots"]),
    }


def index_at(project, shot, row, t):
    layer = next(l for l in project.compositions["main"].layers if l.id == shot["id"])
    if not shot["start"] <= t < shot["end"]:
        raise ValueError("时间超出当前镜头")
    return round(25 * source_time(layer, t, row["frames"] / 25, 25))


def encode(ctx, files, dest, row, mat):
    mix = Mix.model_validate(row["mix"])
    sampled = {round(t * 25) for t in row["samples"]["times"]}
    expected = {}
    with (
        av.open(str(files[0])) as a,
        av.open(str(files[1])) as b,
        av.open(str(dest), "w", options={"movflags": "+faststart"}) as out,
    ):
        streams = [c.streams.video[0] for c in (a, b)]
        for v in streams:
            v.thread_type = "AUTO"
            v.codec_context.thread_count = 6
        stream = out.add_stream("hevc_nvenc", rate=25)
        stream.width, stream.height = streams[0].width, streams[0].height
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
        proc = None
        count = 0
        try:
            for i, pair in enumerate(
                zip(a.decode(video=0), b.decode(video=0), strict=True)
            ):
                if any(f.pts * f.time_base != Fraction(i, 25) for f in pair):
                    raise ValueError(f"底片对帧失败 · {i}")
                if proc is None:
                    proc = Mixer(ctx, pair, mix)
                output = proc.render(pair, mat[i], i)
                output.time_base = Fraction(1, 25)
                if i in sampled:
                    expected[i] = finish.preview_rgb(output)
                out.mux(stream.encode(output))
                count += 1
            if count != row["frames"] or expected.keys() != sampled:
                raise ValueError("底片解码不完整")
            out.mux(stream.encode(None))
        finally:
            if proc:
                proc.close()
    return expected


def validate_target(spec, plan_path):
    plan = read_spec(plan_path)
    source = spec.parent / plan["spec"]
    if (
        plan.get("schema") != SCHEMA
        or not version_name(spec)
        or source == spec
        or source.resolve().parent != spec.parent.resolve()
        or plan_path.resolve() != (folder(source) / "plan.json").resolve()
    ):
        raise ValueError("请从工作台基准版本另存一个命名版本，再应用本任务的计划")
    doc = read_spec(spec)
    if stamp(doc) != plan["projectHash"] or doc != read_spec(source):
        raise ValueError("版本已修改，请从工作台基准重新创建版本")
    project = Project.model_validate(doc)
    if {row["neural"] for row in plan["assets"].values()} != video_layers(
        project
    ).keys():
        raise ValueError("素材集合不一致")
    for row in plan["assets"].values():
        Mix.model_validate(row["mix"])
    return plan, doc


def develop(spec, plan_path, progress=None):
    from motionforge.versions import delivery_for

    from .workflow import contact

    spec_hash = digest(spec)
    plan, doc = validate_target(spec, plan_path)
    run = folder(spec) / uuid4().hex[:12]
    run.mkdir(parents=True)
    atomic_json(run / "recipe.json", plan)
    report = {
        "recipe": str(run / "recipe.json"),
        "run": run.name,
        "published": False,
        "assets": {},
    }
    publication = {}
    rows = []
    ctx = finish.get_context()
    try:
        for key, row in plan["assets"].items():
            files = paths(spec, doc, key, row)
            if [digest(f) for f in files] != row["hashes"]:
                raise ValueError(f"底片已改变 · {key}")
            mat = masks(spec, row)
            dest = run / f"finish-{run.name}-{len(rows)}.mp4"
            expected = encode(ctx, files, dest, row, mat)
            check_plate(dest)
            checks, sheet = finish.quality(
                files[0], dest, row["samples"], expected, mat
            )
            rows.append(sheet)
            checks.update(
                frames=row["frames"], mix=row["mix"], file=dest.name, hash=digest(dest)
            )
            report["assets"][key] = checks
            atomic_json(run / "report.json", report)
            if not checks["technical"]:
                raise ValueError(f"{key} 编码回读不合格，见 {run}")
            publication[row["neural"]] = dest
            if progress:
                progress(len(publication))
    finally:
        ctx.release()
    contact(rows, run / "verified.jpg")
    target = spec.parent / "assets"
    if target.resolve().parent != spec.parent.resolve():
        raise ValueError("需要项目内素材目录")
    # Preserve the neural baseline as well as the pre-neural source for rollback.
    replacements = {}
    for nr, dest in publication.items():
        k = "finish-" + digest(dest)
        replacements[nr] = k
        doc["assets"][k] = dict(doc["assets"][nr], src="assets/" + dest.name)
    for layers in doc["compositions"].values():
        for layer in layers["layers"]:
            if layer.get("type") == "video" and layer.get("enabled", True):
                layer["assetId"] = replacements[layer["assetId"]]
    Project.model_validate(doc)
    if digest(spec) != spec_hash or read_spec(plan_path) != plan:
        raise ValueError("渲染期间工程或配方被修改，保留原版本")
    for dest in publication.values():
        dest.rename(target / dest.name)
    if digest(spec) != spec_hash:
        raise ValueError("版本已修改")
    atomic_json(spec, doc)
    report["published"] = True
    report["outputHash"] = stamp(doc)
    report["review"] = {
        k: v["exposure"]["violations"]
        for k, v in report["assets"].items()
        if v["exposure"]["violations"]
    }
    atomic_json(run / "report.json", report)
    delivery = delivery_for(spec)
    delivery.mkdir(parents=True, exist_ok=True)
    atomic_json(delivery / "neural-finish.json", report)
    return {
        "report": str(run / "report.json"),
        "applied": len(publication),
        "review": report["review"],
    }


def measure_plate(path, item, cache):
    from . import lighting

    identity = stamp(["display-y-v1", digest(path), item["times"], item["boxes"]])
    saved = cache / (identity + ".json")
    if saved.is_file():
        cached = read_spec(saved)
        if len(cached) == len(item["times"]):
            return cached
    values = []
    with av.open(str(path)) as con:
        v = con.streams.video[0]
        v.thread_type = "AUTO"
        v.codec_context.thread_count = 6
        for t, boxes in zip(item["times"], item["boxes"], strict=True):
            f = finish.seek(con, v, round(t * 50))
            if abs(f.time - t) > 0.0001:
                raise ValueError("回读时间戳偏差")
            values.append(lighting.measure(finish.preview_rgb(f), boxes))
    cache.mkdir(parents=True, exist_ok=True)
    atomic_json(saved, values)
    return values


def compare_versions(spec, plan_path):
    """Measure all three stages at the same source times with fixed face boxes."""
    from motionforge.versions import delivery_for

    from . import lighting

    plan, doc = read_spec(plan_path), read_spec(spec)
    source = spec.parent / plan["spec"]
    if (
        source.resolve().parent != spec.parent.resolve()
        or plan_path.resolve() != (folder(source) / "plan.json").resolve()
    ):
        raise ValueError("需要同任务工作台计划")
    original = read_spec(source)
    if stamp(original) != plan["projectHash"]:
        raise ValueError("基准版本已变动")
    project = Project.model_validate(doc)
    lookup = {}
    for nr in video_layers(project):
        key = project.assets[nr].neural.sourceId
        if key in lookup:
            raise ValueError("同一底片对应了多个目标")
        lookup[key] = nr
    for comp in project.compositions.values():
        for layer in comp.layers:
            if layer.enabled and layer.type == "video":
                key = project.assets[layer.assetId].neural.sourceId
                layer.assetId = plan["assets"][key]["neural"]
    if edit_hash(video_layers(project)) != edit_hash(
        video_layers(Project.model_validate(original))
    ):
        raise ValueError("剪辑或源时间映射有变化")
    comparisons = {}
    for key, row in plan["assets"].items():
        before, neural = paths(spec, original, key, row)
        candidate = resolve_asset(spec.parent, doc["assets"][lookup[key]]["src"])
        if [digest(p) for p in [before, neural]] != row["hashes"]:
            raise ValueError("原素材已改变")
        check_streams(before, candidate)
        item = row["samples"]
        cache = spec.parent / ".cache" / "grade-measures"
        measures = [
            measure_plate(path, item, cache) for path in (before, neural, candidate)
        ]
        base, nr, final = measures
        target = item["target"]
        comparisons[key] = {
            "grade": lighting.summary(base),
            "neural": lighting.summary(nr),
            "finish": lighting.summary(final),
            "target": target,
            "frames": len(base),
            "fromGrade": lighting.review(base, final, target)["violations"],
            "fromNeural": lighting.review(nr, final, target)["violations"],
            "neuralFromGrade": lighting.review(base, nr, target)["violations"],
            "measurements": measures,
        }
    dest = delivery_for(spec) / "three-way.json"
    dest.parent.mkdir(exist_ok=True, parents=True)
    atomic_json(dest, comparisons)
    return {
        "report": str(dest),
        "frames": sum(s["frames"] for s in comparisons.values()),
        "review": {
            k: v["fromNeural"] for k, v in comparisons.items() if v["fromNeural"]
        },
    }


def material_profile():
    from motionforge.schema.project import NeuralSettings

    return NeuralSettings(
        passes=1,
        strength=1,
        tone=0.15,
        structure=1,
        original=0,
        flow="High",
        profile="b",
        style=0,
    )


def render_plate(source, dest, run):
    """Ask Visual Enhancer to keep native size, rate and precision, with no extra stages."""
    from threading import Event

    from motionforge.export import neural

    count = check_plate(source)
    with av.open(str(source)) as c:
        v = c.streams.video[0]
        size = (v.width, v.height)
    settings = material_profile()
    recipe = run / "material.json"
    atomic_json(recipe, neural.preset(settings))
    cmd = [
        neural.executable(),
        "render",
        source,
        "--preset",
        recipe,
        "--nr-preset",
        settings.profile,
        "--style",
        settings.style,
        "--strength",
        settings.strength,
        "--codec",
        "hevc",
        "--quality",
        "max",
        "--container",
        "mp4",
        "-o",
        dest,
        "--json",
        "--quiet",
    ]
    stop = Event()
    dry = json.loads(neural.run(cmd + ["--dry-run"], stop, run))
    neural.check_plan(dry, *size, 25)
    atomic_json(run / (dest.stem + "-plan.json"), dry)
    result = json.loads(neural.run(cmd, stop, run))
    atomic_json(run / (dest.stem + "-result.json"), result)
    if (
        not result.get("ok")
        or result.get("completed") != 1
        or result.get("failed")
        or Path(result["items"][0]["input_path"]) != source
        or Path(result["items"][0]["output_path"]) != dest
    ):
        raise ValueError("神经渲染未完成")
    check_streams(source, dest)
    if check_plate(dest) != count:
        raise ValueError("神经渲染后帧数改变")
    for i in (0, count // 2, count - 1):
        old, new = [finish.preview_rgb(frame(path, i)) for path in (source, dest)]
        if (
            float(abs(old - new).mean()) * 255 > 32
            or abs(float((new - old).mean())) * 255 > 20
        ):
            raise ValueError("神经渲染前后画面偏差过大")
    return count


def prepare(spec, camera):
    """Run on a fresh copy of a graded version. Keep pre-neural asset IDs for restore."""
    from motionforge.versions import versions

    doc, data = read_spec(spec), read_spec(camera)
    project = Project.model_validate(doc)
    if not version_name(spec) or data.get("schema") != finish.SCHEMA:
        raise ValueError("需要从相机调色版本另存命名副本")
    if not camera.is_relative_to(work_dir(spec).parent.resolve()):
        raise ValueError("需要同任务内的相机计划")
    if not any(
        read_spec(p) == doc
        for _, p in versions(spec.with_name("spec.json"))
        if p != spec
    ):
        raise ValueError("请先从完成分区调色的版本另存副本")
    groups = video_layers(project)
    if (
        data.get("editHash") != edit_hash(groups)
        or data["assets"].keys() != groups.keys()
        or any(project.assets[k].neural for k in groups)
    ):
        raise ValueError("剪辑与分区计划不符或已应用神经渲染")
    if digest(Path(data["config"]["reference"])) != data["referenceHash"]:
        raise ValueError("参考片已变化")
    sources = {}
    for key in groups:
        info = data["assets"][key]
        source = resolve_asset(spec.parent, project.assets[key].src)
        if check_plate(source) != info["frames"] or digest(source) == info["hash"]:
            raise ValueError("需要已完成调色的底片")
        masks(
            spec,
            {
                "plateHash": info["hash"],
                "modelHash": data["modelHash"],
                "frames": info["frames"],
                "bounds": None,
            },
        )
        sources[key] = (source, digest(source))
    run = work_dir(spec) / ("material-" + uuid4().hex[:12])
    run.mkdir(parents=True)
    target = spec.parent / "assets"
    if target.resolve().parent != spec.parent.resolve():
        raise ValueError("需要项目内素材目录")
    initial = stamp(doc)
    jobs = {}
    for n, (key, (source, _)) in enumerate(sources.items()):
        dest = run / f"{run.name}-{n}.mp4"
        count = render_plate(source, dest, run)
        nr = "nr-" + stamp([key, digest(dest)])
        doc["assets"][nr] = {
            "type": "video",
            "src": "assets/" + dest.name,
            "fps": 25,
            "duration": count / 25,
            "neural": {"sourceId": key, "settings": material_profile().model_dump()},
        }
        jobs[key] = (nr, dest)
    for comp in doc["compositions"].values():
        for layer in comp["layers"]:
            if layer.get("type") == "video" and layer.get("enabled", True):
                layer["assetId"] = jobs[layer["assetId"]][0]
    Project.model_validate(doc)
    if any(digest(p) != old for p, old in sources.values()) or initial != stamp(
        read_spec(spec)
    ):
        raise ValueError("素材或版本已改变")
    for _, dest in jobs.values():
        dest.rename(target / dest.name)
    if initial != stamp(read_spec(spec)):
        raise ValueError("版本已改变")
    atomic_json(spec, doc)
    return plan(spec, camera)


def refine(spec, plan_path):
    """Revise a plan only from a matching prior render and corresponding reference audit."""
    from motionforge.versions import delivery_for

    dest = delivery_for(spec)
    report = read_spec(dest / "neural-finish.json")
    audit = read_spec(dest / "three-way.json")
    plan = read_spec(plan_path)
    source = spec.parent / plan["spec"]
    if (
        source.resolve().parent != spec.parent.resolve()
        or plan_path.resolve() != (folder(source) / "plan.json").resolve()
        or report["outputHash"] != stamp(read_spec(spec))
        or audit.keys() != plan["assets"].keys()
        or plan != read_spec(folder(spec) / report["run"] / "recipe.json")
    ):
        raise ValueError("请使用同任务、同一配方生成的精修版本和三版报告")
    old_hash = stamp(plan)
    changes = []
    for key, row in plan["assets"].items():
        measured = audit[key]
        if (
            measured["frames"] != len(row["samples"]["times"])
            or measured["target"] != row["samples"]["target"]
        ):
            raise ValueError("取样或参考光影已变化")
        params = row["mix"].copy()
        # A v1 recipe tied broad skin damping to its texture damping.
        params.setdefault("skinTone", round(0.55 * params["skin"]))
        reasons = measured["fromNeural"]
        if set(reasons) & {"faceP50", "faceP90", "separation", "excessSeparation"}:
            params.update(light=100, skinTone=0)
            changes.append(key)
        row["auto"] = Mix.model_validate(params).model_dump()
        row["mix"] = row["auto"].copy()
        row["analysis"]["review"] = reasons
    if stamp(read_spec(plan_path)) != old_hash:
        raise ValueError("配方已更新")
    atomic_json(
        plan_path.with_name(f"history-{old_hash[:16]}.json"), read_spec(plan_path)
    )
    atomic_json(plan_path, plan)
    return {"plan": str(plan_path), "preserveLighting": changes}
