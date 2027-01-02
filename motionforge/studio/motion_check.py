"""Screen-space diagnostics from isolated renders at the project's frame times."""
from contextlib import ExitStack
import math

import numpy as np
import skia

from motionforge.renderer.skia_engine import Renderer
from motionforge.schema import Project
from .cut_retime import number


def isolated(project, first, last):
    # Keep omitted parents in the composition for world transforms.
    from motionforge.schema.cue_links import playback_snapshot
    project = playback_snapshot(project)
    comp = project.compositions["main"]
    layers = [layer if first <= i < last else layer.model_copy(update={"enabled": False})
              for i, layer in enumerate(comp.layers)]
    # Splitting the two sources is only permitted outside the active transition.
    enabled = {layer.id for layer in layers if layer.enabled}
    layers = [l.model_copy(update={"transitionOut":None}) if l.transitionOut and
              (l.id not in enabled or l.transitionOut.to not in enabled) else l for l in layers]
    comps = {**project.compositions, "main": comp.model_copy(update={"layers": layers})}
    return project.model_copy(update={"compositions": comps})


def pixels(renderer, t, scale, *, boxes=False):
    surface, bounds = renderer.render(t, scale=scale, alpha=True, collect_boxes=boxes)
    data = surface.makeImageSnapshot().toarray(colorType=skia.kRGBA_8888_ColorType,
                                               alphaType=skia.kPremul_AlphaType)
    return data, bounds


def sync_report(rows, events):
    """Time difference to local peaks in the visible contribution of the target."""
    changes = [row["change"] for row in rows]
    peaks = [row for i, row in enumerate(rows) if i and changes[i] > changes[i-1]
             and (i+1 == len(rows) or changes[i] >= changes[i+1])]
    matches = []
    for event in events:
        t = event["time"]
        near = [row for row in peaks if abs(row["time"]-t) <= .120001]
        best = min(near, key=lambda row: (abs(row["time"]-t), -row["change"])) if near else None
        matches.append(dict(onset=t, peakFrame=best["frame"] if best else None,
                            offsetMs=round(1000*(best["time"]-t), 2) if best else None))
    return matches


def analyze(doc, root, request):
    project = Project.model_validate(doc)
    comp = project.compositions["main"]
    target = request.get("target")
    idx = next((i for i, layer in enumerate(comp.layers) if "layer:"+layer.id == target), None)
    if idx is None or comp.layers[idx].type == "null" or not comp.layers[idx].enabled:
        raise ValueError("请选择单个启用的可见图层 layer:稳定ID")
    layer = comp.layers[idx]
    fps = project.meta.fps
    start = number(request.get("start", layer.start))
    stop = min(layer.out or comp.duration, comp.duration)
    end = number(request.get("end", min(stop, start+120/fps)))
    if not layer.start <= start < end <= stop+1e-8:
        raise ValueError("检查区间须在图层时间内")
    first, last = (math.ceil(t*fps-1e-7) for t in (start,end))
    if first/fps < layer.start:
        first += 1
    if not 1 <= last-first <= 120:
        raise ValueError("请用 start/end 选取 1–120 个连续帧")
    from motionforge.schema.temporal import transition_windows
    if any(layer.id in (w.left,w.right) and first < w.end and last > w.start for w in transition_windows(project)):
        raise ValueError("双源转场的有效画面来自两层，请检查完整合成或选转场以外的区间")
    canvas = project.meta.renderCanvas
    scale = min(1., 640/max(canvas.width, canvas.height))
    above = [x for x in comp.layers[idx+1:] if x.enabled and x.type != "null"
             and x.start < end and (x.out or comp.duration) > start]
    normal = all(x.blend == "normal" for x in [layer, *above])
    if "audio" in request:
        from .rhythm import analyze as analyze_audio
        track = next((t for t in project.audio.tracks if "audio:"+t.id == request["audio"]), None)
        if not track or not track.enabled or track.start >= end or track.start+track.dur <= start:
            raise ValueError("请指定与画面区间重叠的已启用音轨 audio:id")
        events = analyze_audio(doc, root, dict(target=request["audio"], details=True,
                               start=max(start,track.start), end=min(end,track.start+track.dur)))["onsets"]
    rows = []
    previous = None
    spans = {}
    with ExitStack() as stack:
        subject = stack.enter_context(Renderer(isolated(project, idx, idx+1), root))
        cover = stack.enter_context(Renderer(isolated(project, idx+1, len(comp.layers)), root)) if above and normal else None
        width, height = subject.size(scale)
        for frame in range(first, last):
            t = frame/fps
            rgba, boxes = pixels(subject, t, scale, boxes=True)
            box = next((b for b in boxes if b["id"] == layer.id and b["composition"] == "main"), None)
            if box is None:
                raise ValueError(f"{target} 在第 {frame} 帧没有可检查的边界")
            xs, ys = zip(*box["vertices"])
            l, r, top, bottom = min(xs), max(xs), min(ys), max(ys)
            flags = []
            if r <= 0 or bottom <= 0 or l >= comp.width or top >= comp.height:
                flags.append("outside")
            elif l < -1e-6 or top < -1e-6 or r > comp.width+1e-6 or bottom > comp.height+1e-6:
                flags.append("clippedBounds")
            mass = float(rgba[:,:,3].sum())
            visible = None
            if not mass:
                if "outside" not in flags:
                    flags.append("noPixels")
            elif normal:
                if cover:
                    upper, _ = pixels(cover, t, scale)
                    transmission = (255-upper[:,:,3].astype(np.float32))/255
                    rgba = np.rint(rgba*transmission[:,:,None]).astype(np.uint8)
                visible = round(float(rgba[:,:,3].sum())/mass, 5)
                if visible <= .01:
                    flags.append("hidden")
                elif visible < .95:
                    flags.append("occluded")
            change = (float(np.abs(rgba.astype(np.int16)-previous).sum())/(4*255)
                      if previous is not None else 0.)
            if previous is not None and mass and visible != 0 and not change:
                flags.append("unchanged")
            previous = rgba
            for flag in flags:
                ranges = spans.setdefault(flag, [])
                if ranges and ranges[-1][1] == frame:
                    ranges[-1][1] += 1
                else:
                    ranges.append([frame, frame+1])
            rows.append(dict(frame=frame, time=t, bounds=[l,top,r,bottom], flags=flags, change=round(change,4),
                             visibleFraction=visible, alphaPixels=round(mass/255, 2)))
    result = dict(target=target, fps=fps, frames=[first,last], resolution=[width,height],
                  checked=len(rows), spans=spans, occlusionMeasured=normal)
    peak = max(rows, key=lambda row: row["change"])
    result["largestChangeFrame"] = peak["frame"] if peak["change"] else None
    if "audio" in request:
        result["sync"] = sync_report(rows, events)
    if not normal:
        result["warning"] = "特殊混合模式无法按透明度判断遮挡，停顿仅检查目标层"
    if request.get("details"):
        result["samples"] = rows
    return result
