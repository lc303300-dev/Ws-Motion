"""Premiere interchange via Final Cut Pro XML v5 and linked original media."""

from pathlib import Path
import tempfile
import uuid
from xml.etree import ElementTree as ET

import av
from PIL import Image

from motionforge.ae.handoff import collect_color
from motionforge.core.media_video import stream_duration
from motionforge.core.timebase import frame_count
from motionforge.export.interchange import aligned_sources, audio_spans, gain_envelope, keyframes, prepare
from motionforge.export.native_grade import editing_copy
from motionforge.io import atomic_json, publish_new
from motionforge.schema.project import resolve_asset
from motionforge.versions import version_name


BLENDS = {"normal", "add", "subtract", "difference", "multiply", "screen", "hardlight", "softlight",
          "darken", "lighten"}


def fields(node, **items):
    for key, value in items.items():
        ET.SubElement(node, key).text = str(value)


def _timebase(fps):
    base = round(fps)
    if base and abs(fps - base) < 1e-6:
        return base, False
    if base and abs(fps - base * 1000/1001) < .001:
        return base, True
    raise ValueError(f"Pr XML 无法表示帧率 {fps:g}")


def rate(node, fps):
    base, fractional = _timebase(fps)
    fields(ET.SubElement(node, "rate"), timebase=base, ntsc=str(fractional).upper())


def _value(node, value):
    if isinstance(value, dict):
        fields(ET.SubElement(node, "value"), **value)
    else:
        fields(node, value=value)


def effect(clip, name, code, kind, params):
    fx = ET.SubElement(ET.SubElement(clip, "filter"), "effect")
    category = "audiolevels" if kind == "audio" else "motion"
    fields(fx, name=name, effectid=code, effecttype=category, mediatype=kind)
    for key, value in params.items():
        param = ET.SubElement(fx, "parameter")
        fields(param, parameterid=key, name=key.title())
        if isinstance(value, list):
            for when, item in value:
                k = ET.SubElement(param, "keyframe")
                fields(k, when=when)
                _value(k, item)
                fields(ET.SubElement(k, "interpolation"), name="linear")
        else:
            _value(param, value)


def stamp(seconds):
    ms = round(seconds * 1000)
    return f"{ms//3600000:02}:{ms//60000%60:02}:{ms//1000%60:02},{ms%1000:03}"


def _media_info(path, kind, fps, duration, still):
    if still:
        with Image.open(path) as image:
            image.verify()
            return fps, duration, dict(width=image.width, height=image.height, pixelaspectratio="square")
    with av.open(str(path)) as source:
        stream = getattr(source.streams, kind)[0]
        seconds = stream_duration(source, stream)
        if kind == "audio":
            return fps, seconds, dict(depth=24, samplerate=stream.rate, channelcount=stream.channels)
        native = float(stream.average_rate or stream.base_rate or fps)
        try:
            _timebase(native)
        except ValueError:
            # For variable-rate files the average is not a timebase.
            native = float(stream.base_rate or fps)
            try:
                _timebase(native)
            except ValueError:
                native = fps
        return native, seconds, dict(width=stream.width, height=stream.height, pixelaspectratio="square")


def _motion(item, clip, poses, clock, source_in):
    blend = clip.use.layer.blend.replace("-", "")
    if blend not in BLENDS:
        raise ValueError(f"{clip.use.path} 的混合模式 {blend} 不受 Pr XML 支持")
    if blend != "normal":
        fields(item, compositemode=blend)

    def prop(i, factor):
        keys = keyframes(poses, i)
        if not keys:
            return poses[0][1][i] * factor
        return list({source_in + round(t*clock): val*factor for t, val in keys}.items())

    def center(p):
        return dict(horiz=p[2], vert=p[3])

    position = center(poses[0][1])
    if keyframes(poses, 2) or keyframes(poses, 3):
        position = list({source_in + round(t*clock): center(p) for t, p in poses}.items())
    effect(item, "Basic Motion", "basic", "video",
           dict(scale=prop(0, 100), rotation=prop(4, 1), center=position))
    opacity = prop(5, 100)
    if opacity != 100:
        effect(item, "Opacity", "opacity", "video", dict(opacity=opacity))


def _levels(tr, length, fps, source_in):
    if not (tr.fadeIn or tr.fadeOut or tr.gainEnvelope or tr.duckEnvelope):
        return 10**(tr.gainDb/20)
    return list({source_in + round(t*fps): value for t, value in gain_envelope(tr, length, fps)}.items())

def _build(path, project, work, side, cancel):
    fps = project.meta.fps
    canvas = project.meta.renderCanvas
    duration = frame_count(project.meta.duration, fps) / fps
    root = path.parent
    xml = ET.Element("xmeml", version="5")
    seq = ET.SubElement(xml, "sequence", id="sequence-1")
    fields(seq, name=project.meta.title+" · "+(version_name(path) or "主版"), duration=frame_count(duration, fps))
    rate(seq, fps)
    media = ET.SubElement(seq, "media")
    video = ET.SubElement(media, "video")
    fmt = ET.SubElement(ET.SubElement(video, "format"), "samplecharacteristics")
    rate(fmt, fps)
    fields(fmt, width=canvas.width, height=canvas.height, pixelaspectratio="square", fielddominance="none")
    known, grades = {}, []
    count = 0

    def segment(track, file, kind, start, stop, at, speed=1, still=False):
        nonlocal count
        cancel()
        count += 1
        first = (file, kind) not in known
        if first:
            info = _media_info(file, kind, fps, duration, still)
            known[file, kind] = (f"file-{len(known)+1}", *info)
        key, native, seconds, sample_info = known[file, kind]
        if at + (stop - start) * speed > seconds + .001 or at < 0:
            raise ValueError(f"{file.name} 原片余量不足")
        item = ET.SubElement(track, "clipitem", id=f"clipitem-{count}")
        fields(item, name=file.name, duration=frame_count(seconds/speed, native))
        rate(item, native)
        # Legacy XML expresses source in/out on the speed-adjusted clip clock.
        source_in = round(at*native/speed)
        a, b = frame_count(start, fps), frame_count(stop, fps)
        if b <= a:
            raise ValueError(f"{file.name} 片段不足一帧")
        fields(item, start=a, end=b, **{"in": source_in, "out": source_in + max(1, round((b-a)*native/fps))})
        if still:
            fields(item, stillframe="TRUE", alphatype="straight")
        entry = ET.SubElement(item, "file", id=key)
        if first:
            location = side / file.name if file.parent == work else file
            fields(entry, name=file.name, pathurl=location.as_uri(), duration=frame_count(seconds, native))
            rate(entry, native)
            sub = ET.SubElement(ET.SubElement(entry, "media"), kind)
            sample = ET.SubElement(sub, "samplecharacteristics")
            if kind == "video":
                rate(sample, native)
                fields(sample, **sample_info)
                if still:
                    fields(sub, stillframe="TRUE")
            else:
                fields(sample, depth=sample_info["depth"], samplerate=sample_info["samplerate"])
                fields(sub, channelcount=sample_info["channelcount"])
        fields(ET.SubElement(item, "sourcetrack"), mediatype=kind, trackindex=1)
        if speed != 1:
            effect(item, "Time Remap", "timeremap", "video",
                   dict(variablespeed=0, speed=speed*100, reverse="FALSE", frameblending="FALSE"))
        return item, sample_info, native, source_in

    lanes, lines = prepare(project, root, work, cancel, premiere=True)
    aligned = aligned_sources(clip for lane in lanes for clip in lane)
    isolated, linked_main = [], []
    for lane in lanes:
        track = ET.SubElement(video, "track")
        for clip in lane:
            use, l = clip.use, clip.use.layer
            linked = clip.kind == "source"
            at = max(0, use.source_in) if linked else 0.
            speed = l.playbackRate if linked else 1.
            item, props, clock, source_in = segment(track, clip.file, "video", use.start, use.end,
                                                    at, speed, still=clip.kind == "graphic")
            poses = clip.poses(project, props["width"], props["height"])
            _motion(item, clip, poses, clock, source_in)
            if clip.kind == "isolated":
                isolated.append(use.path)
                fields(item, alphatype="straight")
            if linked:
                if use.composition == "main":
                    linked_main.append(use.on_timeline())
                grades.append(dict(id=use.path, file=clip.file.name, start=use.start, end=use.end,
                                   sourceIn=at, speed=speed,
                                   grade=l.grade.model_dump() if l.grade and use.composition == "main" else None,
                                   inputLut=project.assets[l.assetId].inputLut if use.composition == "main" else None))
    audio = ET.SubElement(media, "audio")
    fades = 0
    for tr, end in audio_spans(project, root):
        if frame_count(end, fps) <= frame_count(tr.start, fps):
            continue
        track = ET.SubElement(audio, "track")
        src = resolve_asset(root, project.assets[tr.assetId].src)
        item, _, _, source_in = segment(track, src, "audio", tr.start, end, tr.mediaStart)
        level = _levels(tr, end - tr.start, fps, source_in)
        fades += isinstance(level, list)
        effect(item, "Audio Levels", "audiolevels", "audio", dict(level=level))
    if not count and not lines:
        raise ValueError("没有启用的图层或声音")
    (work / "dialogue.srt").write_text("".join(
        f"{i}\n{stamp(use.start)} --> {stamp(use.end)}\n{use.layer.text}\n\n"
        for i, use in enumerate(lines, 1)), encoding="utf-8-sig")
    color = collect_color(project, root, work, application="Pr", linked_main=linked_main)
    atomic_json(work / "clip-grades.json", dict(shots=grades, colorSidecar=color, alignedSources=aligned,
                isolatedLayers=isolated, adjustments=[f.model_dump() for f in project.adjustments]))
    ET.indent(xml)
    content = b'<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n' + ET.tostring(xml, encoding="utf-8")
    parsed = ET.fromstring(content)
    items = parsed.findall(".//clipitem")
    if (len(items) != count or len(parsed.findall(".//pathurl")) != len(known)
            or len({n.get("id") for n in items}) != count
            or any(int(n.findtext("start")) >= int(n.findtext("end")) for n in items)):
        raise ValueError("Pr XML 的轨道、素材或时间回读不一致")
    return content, dict(resources=str(side), shots=len(grades), subtitles=len(lines), audioFades=fades,
                         isolatedLayers=isolated, alignedSources=aligned,
                         tracks=len(parsed.findall(".//track")), colorSidecar=color)


def export_xml(path, project, target, cancel, publish, *, originals_only=False):
    project, settings = editing_copy(project, originals_only)
    target = Path(target).absolute()
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() or target.is_symlink():
        raise FileExistsError(target)
    side = target.parent / (target.stem + "-素材-" + uuid.uuid4().hex[:8])
    with tempfile.TemporaryDirectory(prefix=".studio-pr-", dir=target.parent) as staging:
        work = Path(staging) / "resources"
        work.mkdir()
        content, result = _build(path, project, work, side, cancel)
        if settings:
            atomic_json(work / "neural-settings.json", settings)
            result["neuralSettings"] = "neural-settings.json"
        pending = Path(staging) / "sequence.xml"
        pending.write_bytes(content)
        cancel()
        publish()
        parent = target.parent.resolve()
        if (work.resolve().parent.parent != parent or side.resolve().parent != parent
                or side.exists() or side.is_symlink()):
            raise FileExistsError(side)
        work.rename(side)
        try:
            publish_new(pending, target)
        except BaseException:
            if side.resolve().parent == parent and not side.is_symlink():
                side.rename(work)
            raise
    return dict(output=str(target), **result)
