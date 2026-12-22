"""Agent-facing reports. Only the disposable probe imports bpy."""
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps

from motionforge.blender.bridge import digest, launch, signature
from motionforge.blender.critique import HINTS, changes, evaluate, coverage
from motionforge.io import atomic_json


def tile(path):
    with Image.open(path) as source:
        image = source.convert("RGBA")
    background = Image.new("RGBA", image.size, "#222930")
    background.alpha_composite(image)
    return background.convert("RGB")


def sheet(entries, path, columns=3, max_edge=1536):
    columns = min(len(entries), columns)
    w, h = 400, 250
    rows = (len(entries)+columns-1)//columns
    if max_edge and max_edge > 0 and max(columns*w, rows*h) > max_edge:
        ratio = min(max_edge/(columns*w), max_edge/(rows*h))
        w = max(80, int(w*ratio))
        h = max(60, int(h*ratio))
    label_h = min(24, max(16, h//6))
    sheet = Image.new("RGB", (columns*w, rows*h), "#10161d")
    draw = ImageDraw.Draw(sheet)
    for index, (label, filename) in enumerate(entries):
        image = ImageOps.contain(tile(filename), (w-10, max(16, h-label_h-6)))
        x, y = index%columns*w, index//columns*h
        sheet.paste(image, (x+(w-image.width)//2, y+(h-label_h-image.height)//2))
        draw.text((x+9, y+h-label_h+3), label, fill="#d0eee5")
    sheet.save(path)


def compare(samples, job, previous, options=None):
    prior = json.loads(previous.read_text(encoding="utf-8"))
    old = {(item["view"], item["frame"]): item for item in prior.get("samples", [])}
    entries = []
    updates = []
    comparable = options is not None and all(prior.get("options", {}).get(k) == options.get(k)
        for k in ("subject", "scene", "ground", "tolerance", "size", "samples"))
    for item in samples:
        key = item["view"], item["frame"]
        if key not in old:
            continue
        before = (previous.parent/old[key]["image"]).resolve(strict=True)
        if before.parent != previous.parent.resolve() or before.suffix != ".png":
            raise ValueError("旧预览图片必须位于原报告目录")
        label = f'{key[0]}  f{key[1]}'
        entries.extend([("A   "+label, before), ("B   "+label, job/item["image"])])
        if comparable and "issues" in item and "issues" in old[key]:
            updates.append(changes(old[key], item))
    if not entries:
        raise ValueError("两次预览没有相同视角和帧号")
    sheet(entries, job/"comparison.png", columns=2)
    return dict(previous=str(previous.resolve()), matched=len(entries)//2, comparison=str(job/"comparison.png"),
                issueChanges=updates)


def analyze(args):
    work = args.work.resolve()
    if args.action == "motion":
        from motionforge.blender.motion import analyze_video
        return analyze_video(args, work)
    options = dict(action=args.action)
    if args.action == "api":
        options.update(queries=args.queries)
    else:
        source = args.source.resolve(strict=True)
        if not source.is_file() or source.suffix.lower() != ".blend":
            raise ValueError("请指定 .blend 工程")
        initial = signature(source)
        options.update(source=str(source), scene=args.scene)
    if args.action == "review":
        import math
        if args.ground_z is not None and (not args.subject or not math.isfinite(args.ground_z)):
            raise ValueError("--ground-z 需要有限高度和 --subject")
        if not 0 <= args.tolerance < math.inf:
            raise ValueError("接地容差必须是非负有限数")
        if not 64 <= args.size <= 4096 or args.samples < 1:
            raise ValueError("预览长边应为 64–4096，采样数需为正")
        if args.frames and len(args.frames) > 48:
            raise ValueError("一次拼图最多指定 48 个帧号，长镜头请分段检查")
        options.update(frames=args.frames, views=args.views, subject=args.subject,
                       size=args.size, samples=args.samples, ground=args.ground_z, tolerance=args.tolerance)
    script = Path(__file__).with_name("probe.py").resolve()
    run = launch(work, ["-b", "--disable-autoexec", "--python", script, "--", json.dumps(options)], [],
                 timeout=getattr(args, "timeout", None))
    job = Path(run["log"]).parent
    data = json.loads((job/"probe.json").read_text(encoding="utf-8"))
    output = job/(args.action+".json")
    summary = dict(version=data["version"], report=str(output))
    if args.action == "api":
        summary.update(api=data["api"])
    else:
        data.update(source=str(source), sha256=digest(source))
        if signature(source) != initial:
            raise ValueError("检查期间源工程发生变化，结果已失效")
        summary.update({k: data[k] for k in ("scene", "camera", "frames", "fps", "engine", "counts",
                                             "current", "instanceCount", "missing")})
        if args.action == "review":
            samples = data["samples"]
            cameras = [s for s in samples if s["view"] == "camera"]
            for sample in cameras:
                evaluate(sample, job, args.ground_z, args.tolerance)
            summary["checks"] = [dict(issue=code, hint=hint,
                frames=[s["frame"] for s in cameras if code in s["issues"]])
                for code, hint in HINTS.items() if any(code in s["issues"] for s in cameras)]
            margins = [(s["frame"], min(s["coverage"]["marginsLTRB"])) for s in cameras
                       if "marginsLTRB" in s["coverage"]]
            summary.update(sampledFrames=[s["frame"] for s in cameras],
                           minMargin=min((v for _, v in margins), default=None),
                           edgeFrames=[s["frame"] for s in cameras if s["coverage"].get("touchesEdge")],
                           emptyFrames=[s["frame"] for s in cameras if s["coverage"].get("empty")])
            entries = [(f'{s["view"]}   f{s["frame"]}', job/s["image"]) for s in samples]
            sheet(entries, job/"sheet.png")
            outside = [s["frame"] for s in samples if (s["camera"] or {}).get("centerInFrame") is False]
            summary.update(sheet=str(job/"sheet.png"), subjectCenterOutside=outside)
            if args.previous:
                summary.update(compare(samples, job, args.previous, options))
            data.update(options=options, **summary)
    atomic_json(output, data)
    return summary
