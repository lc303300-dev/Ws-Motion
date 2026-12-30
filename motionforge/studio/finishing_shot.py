"""Read-only AE shot scoping and media-backed return candidates.

The existing native editor remains the only writer of the timeline. A candidate
is a reference to an already imported local asset, never an arbitrary filepath.
"""
import math

import av

from motionforge.core.cadence import cadence_24
from motionforge.core.media_video import decode_video
from motionforge.core.timebase import frame_count
from motionforge.io import file_digest, file_version, regular_file
from motionforge.schema import Project
from motionforge.schema.project import resolve_asset
from .continuity import _rate
from .finishing_package import preflight
from .finishing_plan import label
from .media_import import FORMATS
from .review import fingerprint


def _span(project, use_id):
    """Map a layer occurrence through its particular chain of trim/speed offsets."""
    cid, path = "main", use_id
    start, end, origin, scale = 0., project.meta.duration, 0., 1.
    while True:
        comp = project.compositions[cid]
        matches = [l for l in comp.layers if l.id == path or l.compId and path.startswith(l.id + "/")]
        if len(matches) != 1:
            raise ValueError("请指定唯一的可见画面图层或合成使用位置。")
        layer, = matches
        start = max(start, origin + layer.start * scale)
        end = min(end, origin + min(comp.duration, layer.out or comp.duration) * scale)
        if not layer.enabled or end <= start or layer.type == "null":
            raise ValueError("目标图层在此处没有可见区间。")
        if layer.id == path:
            break
        if layer.timeRemap or layer.loop or layer.playbackRate <= 0:
            raise ValueError("嵌套合成有循环、倒放或时间重映射，请先按外层使用位置核对。")
        cid, path = layer.compId, path[len(layer.id)+1:]
        origin += scale * (layer.start - layer.mediaStart / layer.playbackRate)
        scale /= layer.playbackRate
    first, stop = [frame_count(t, project.meta.fps) for t in (start, end)]
    if first >= stop:
        raise ValueError("目标区间不足一个工程帧。")
    source = None
    if layer.type in ("video", "precomp") and not layer.timeRemap and not layer.loop:
        source = [round(layer.mediaStart + ((n/project.meta.fps - origin)/scale - layer.start
                                            + layer.reverseTrim)*layer.playbackRate, 9) for n in (first, stop)]
    return first, stop, dict(comp=cid, layer=layer.id, assetId=layer.assetId, sourceSeconds=source,
                             playbackRate=layer.playbackRate, loop=layer.loop, remapped=bool(layer.timeRemap))


def shot(spec, key, document, use_id):
    try:
        project = Project.model_validate(document)
    except ValueError:
        raise ValueError("请先检查原生工程的合成与图层依赖。") from None
    fps = project.meta.fps
    first, stop, target = _span(project, use_id)
    a, b = first / fps, stop / fps
    scoped, layers, refs, windows = {}, [], {}, set()
    shared = {}
    for comp in project.compositions.values():
        for layer in comp.layers:
            if layer.compId:
                shared[layer.compId] = shared.get(layer.compId, 0) + 1

    def collect(cid, lo, hi):
        if (cid, lo, hi) in windows:
            return
        windows.add((cid, lo, hi))
        comp = project.compositions[cid]
        index = {l.id: l for l in comp.layers}
        active = {l.id for l in comp.layers if l.enabled and l.start < hi and (l.out or comp.duration) > lo}
        required = set(active)
        for name in active:
            parent = index[name].parent
            while parent and parent not in required:
                required.add(parent)
                parent = index[parent].parent
        selected = refs.setdefault(cid, set())
        for layer in comp.layers:
            if layer.id not in required:
                continue
            if layer.compId:
                refs.setdefault(layer.compId, set())
            if layer.id not in selected:
                layers.append(dict(comp=cid, id=layer.id, type=layer.type, parent=layer.parent, child=layer.compId,
                                   assetId=layer.assetId, fontId=layer.fontId, masks=len(layer.masks),
                                   effects=[fx.type for fx in layer.effects], fallback=layer.aeFallback))
                selected.add(layer.id)
            if layer.compId and layer.id in active:
                child = project.compositions[layer.compId]
                if layer.timeRemap or layer.loop or layer.playbackRate <= 0:
                    collect(layer.compId, 0, child.duration)
                else:
                    begin = max(lo, layer.start) - layer.start
                    length = min(hi, layer.out or comp.duration) - layer.start
                    collect(layer.compId, layer.mediaStart + begin*layer.playbackRate,
                            layer.mediaStart + length*layer.playbackRate)

    collect("main", a, b)
    for cid, ids in refs.items():
        comp = project.compositions[cid]
        scoped[cid] = comp.model_copy(update={"layers": [l for l in comp.layers if l.id in ids]})
    audio = [t for t in project.audio.tracks if t.enabled and t.start < b and t.start + t.dur > a]
    grades = [fx for fx in project.adjustments if fx.enabled and fx.start < b and fx.end > a]
    view = project.model_copy(update=dict(compositions=scoped, adjustments=grades,
                                          audio=project.audio.model_copy(update={"tracks": audio})))
    check = preflight(spec, key, "ae", {}, view)
    assets = {layer["assetId"] for layer in layers if layer["assetId"]}
    cameras = sorted(k for k in assets if project.assets[k].cameraSync)
    reused = sorted(cid for cid in scoped if shared.get(cid, 0) > 1)
    if reused:
        check["warnings"].append("共享合成涉及其他使用位置，需独立副本。")
    if cameras:
        check["warnings"].append("另核对摄影机投影、锚点与渲染源匹配。")
    check["warnings"].append("预检覆盖原生已登记依赖。宿主表达式、外部链接及视觉效果仍须另行核实。")
    return dict(check, useId=use_id, target=target, fps=_rate(fps), frameRange=[first, stop], interval="[in,out)",
                layers=layers, audio=[t.id for t in audio], adjustments=[fx.id for fx in grades],
                cameras=cameras, sharedCompositions=reused, hostChecked=False, exported=False)


def _file(spec, document, asset_id):
    asset = document.get("assets", {}).get(asset_id, {})
    if asset.get("type") != "video" or asset.get("sourceKey"):
        raise ValueError("候选需要已导入当前工程的本地视频素材。")
    try:
        path = resolve_asset(spec.parent, asset["src"])
        if path.suffix.lower() not in FORMATS["video"] or not regular_file(path.lstat()):
            raise ValueError
        return path
    except (OSError, ValueError, KeyError):
        raise ValueError("未找到可核对的本地回传视频。") from None


def _clip(doc, use_id):
    return next((l for l in doc["compositions"]["main"]["layers"]
                 if l["id"] == use_id and l["type"] == "video"), None)


def _protection(doc, clip):
    rest = [l for l in doc["compositions"]["main"]["layers"] if l is not clip]
    return dict(timing=fingerprint([doc["meta"]["fps"], doc["meta"]["duration"],
                                    clip.get("in", 0), clip.get("out", doc["meta"]["duration"])]),
                audio=fingerprint(doc.get("audio", {})), otherLayers=fingerprint(rest),
                adjustments=fingerprint(doc.get("adjustments", [])),
                appearance=fingerprint({k:v for k,v in clip.items()
                                        if k not in ("assetId", "mediaStart", "in", "out", "playbackRate")}))


def candidate(spec, document, link, payload):
    asset_id = label(payload.get("assetId"), "已导入的素材 ID")
    source_in = payload.get("sourceInFrame", 0)
    if type(source_in) is not int or source_in < 0:
        raise ValueError("请给出非负的原片入点帧。")
    layer = _clip(document, link["useId"])
    if not layer or not layer.get("enabled", True):
        raise ValueError("回传候选目前仅支持主合成中启用的视频片段。")
    path = _file(spec, document, asset_id)
    if document["assets"][layer["assetId"]]["src"] == document["assets"][asset_id]["src"]:
        raise ValueError("回传候选应独立于当前入轨文件。")
    stamp = file_version(path.stat())
    fps = document["meta"]["fps"]
    first, stop, _ = _span(Project.model_validate(document), link["useId"])
    count = 0
    try:
        with av.open(str(path), options={"protocol_whitelist": "file"}) as container:
            streams = container.streams.video
            if len(streams) != 1 or streams[0].disposition & streams[0].disposition.attached_pic:
                raise ValueError("回传需要单一视频流。")
            stream = streams[0]
            cadence = cadence_24(path, stream)
            rate = 24 if cadence else float(stream.average_rate or 0)
            if not math.isclose(rate, fps, rel_tol=.00001):
                raise ValueError("回传视频帧率与原生时间线不一致。")
            for frame in decode_video(container, stream):
                if frame.pts is None or frame.is_corrupt:
                    raise ValueError("回传文件含损坏帧或缺失时间戳。")
                if count == 0:
                    origin = frame.pts
                if not cadence and abs(float((frame.pts - origin) * stream.time_base) * rate - count) > .15:
                    raise ValueError("回传视频时间戳不连续，请核对帧率。")
                count += 1
            size = [stream.width, stream.height]
            has_audio = bool(container.streams.audio)
    except (av.FFmpegError, OSError):
        raise ValueError("回传视频无法完整解码。") from None
    if count < source_in + stop - first:
        raise ValueError("回传视频可用帧不足。")
    result = dict(assetId=asset_id, originalAsset=layer["assetId"], sourceInFrame=source_in,
                  frameRange=[first, stop], size=size,
                  fps=_rate(rate), frames=count, hasAudio=has_audio, fileSha256=file_digest(path),
                  assetFingerprint=fingerprint(document["assets"][asset_id]), protection=_protection(document, layer),
                  evidence=label(payload.get("evidence"), "回传依据", limit=256))
    if stamp != file_version(path.stat()):
        raise ValueError("核对期间回传文件已改变。")
    return result, stamp


def check_stamp(spec, document, media, stamp):
    path = _file(spec, document, media["assetId"])
    if stamp != file_version(path.stat()):
        raise ValueError("核对期间回传文件已变化。")


def readback(spec, document, item):
    """Only a fresh match on the exact timeline occurrence can show adoption."""
    from .cut_edits import compile_edits
    asset_id, use_id = item["assetId"], item["useId"]
    current = _clip(document, use_id)
    result = dict(item, adopted=False, state="candidate")
    if not current:
        return dict(result, state="targetMissing")
    if fingerprint(document.get("assets", {}).get(asset_id)) != item["assetFingerprint"]:
        return dict(result, state="assetChanged")
    try:
        path = _file(spec, document, asset_id)
        stamp = file_version(path.stat())
        if file_digest(path) != item["fileSha256"] or stamp != file_version(path.stat()):
            return dict(result, state="mediaChanged")
    except (OSError, ValueError):
        return dict(result, state="mediaUnavailable")
    observed = _protection(document, current)
    result["changed"] = [k for k,v in item["protection"].items() if observed[k] != v]
    source = item["sourceInFrame"] / document["meta"]["fps"]
    normal = not current.get("timeRemap") and not current.get("loop") and current.get("playbackRate", 1) == 1
    if current["assetId"] == asset_id:
        result["adopted"] = (normal and current.get("enabled", True) and "timing" not in result["changed"]
                             and abs(current.get("mediaStart", 0) - source) <= 1e-7)
        return dict(result, state="inUse" if result["adopted"] else "useChanged")
    if not normal or not current.get("enabled", True) or current["assetId"] != item["originalAsset"]:
        return dict(result, state="targetChanged")
    if not result["changed"]:
        edit = dict(op="replace", target="layer:" + use_id, asset=asset_id, sourceIn=source, inherit=True)
        try:
            _, _, touched, removed = compile_edits(document, [edit])
            if touched == [edit["target"]] and not removed:
                result["trialEdit"] = edit
        except ValueError:
            result["warning"] = "原生替换试算不通过，请核对候选范围和依赖。"
    return result
