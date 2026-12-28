"""Optional version-local evidence for the cut viewer. Never infer camera time from a plate."""

import hashlib
import json
import math
from functools import lru_cache

import av
import numpy as np

from motionforge.export.interview import captions, check_script
from motionforge.grading import bench
from motionforge.schema.project import resolve_asset
from motionforge.versions import delivery_for, version_name


@lru_cache(maxsize=48)
def waveform(path, mtime_ns, size, inode=None):
    """Reduce long clips one decoded frame at a time, bounded independently of duration."""
    with av.open(str(path)) as media:
        stream = media.streams.audio[0]
        rate = stream.rate
        if not rate:
            raise ValueError("No audio sample rate")
        duration = (float(stream.duration * stream.time_base) if stream.duration and stream.time_base
                    else (media.duration or 0) / av.time_base)
        if duration <= 0 or not math.isfinite(duration):
            # Some elementary audio streams have no declared duration. Count
            # samples without holding the decoded track in memory.
            with av.open(str(path)) as scan:
                duration = sum(frame.samples for frame in scan.decode(audio=0)) / rate
        samples = round(duration * rate)
        if samples <= 0:
            raise ValueError("Empty audio stream")
        count = min(8192, samples)
        peaks = np.zeros(count, dtype=np.float32)
        boundaries = (np.arange(count) * samples + count - 1) // count
        offset = 0
        for frame in media.decode(stream):
            n = frame.samples
            if not n:
                continue
            values = frame.to_ndarray().astype(np.float32, copy=False)
            if not frame.format.name.startswith(("flt", "dbl")):
                scale = 2 ** (8 * frame.format.bytes - 1)
                values /= scale
                if frame.format.name.startswith("u8"):
                    values -= 1
            # Reduce contiguous ranges. Allocating one bin index per sample
            # dominates stereo PCM decoding on long timelines.
            first = min(offset * count // samples, count - 1)
            last = min((offset + n - 1) * count // samples, count - 1)
            starts = boundaries[first:last+1] - offset
            starts[0] = 0
            if not frame.format.is_planar:
                starts *= values.shape[1] // n
            block = np.maximum.reduceat(np.abs(values), starts, axis=1).max(axis=0)
            target = peaks[first:last+1]
            np.maximum(target, block, out=target)
            offset += n
        if not offset:
            raise ValueError("Empty audio stream")
        return dict(duration=duration, peaks=peaks.clip(0, 1).astype(float).round(4).tolist())


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _mapping(edit, videos, duration):
    shots = edit["shots"]
    if not videos or len(shots) != len(videos) or edit["duration"] != duration:
        raise ValueError
    result = {}
    for layer, row in zip(videos, shots, strict=True):
        start, end = layer.start, layer.out or duration
        a, b, rate = row["sourceIn"], row["sourceOut"], row["speed"]
        if (row["start"] != start or row["end"] != end or row["reason"] != layer.name
                or not isinstance(row["file"], str) or not row["file"]
                or not 0 <= a < b or not 0 < rate < math.inf
                or not math.isclose(b - a, (end - start) * rate, abs_tol=1e-6)):
            raise ValueError
        result[layer.id] = {k: row[k] for k in ("file", "sourceIn", "sourceOut", "speed", "reason")}
    return result, _clips(edit, duration)


def _clips(edit, duration):
    clips = []
    for row in edit.get("clips", []):
        if not (0 <= row["start"] < row["end"] <= duration and 0 <= row["at"] < row["to"]
                and math.isfinite(row["to"]) and isinstance(row["id"], str)):
            raise ValueError
        clips.append({k: row[k] for k in ("id", "start", "end", "at", "to")})
    return clips


def evidence(store):
    doc, project, revision, _, _, error = store.state()
    path = store.path
    task = path.parent.parent
    folder = delivery_for(path)
    edit = folder / "edit.json"
    settings = task / "02-work" / "interview.json"
    result = dict(revision=revision, sources={}, clips=[], cues=[], warnings=[])
    warnings = result["warnings"]
    invalid = (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError)
    plan = bench.folder(path) / "plan.json"
    if plan.is_file():
        try:
            if _read(plan)["editHash"] != bench.edit_hash(bench.video_layers(project)):
                raise ValueError
        except invalid:
            warnings.append("调色计划与当前剪辑不匹配，请重新核对。")
    if not edit.is_file() and not settings.is_file() and not any(a.sourceKey for a in project.assets.values()):
        return result
    layers = sorted((l for l in project.compositions["main"].layers if l.enabled), key=lambda l: l.start)
    if any(a.sourceKey for a in project.assets.values()):
        from motionforge.studio.source_library import files
        try:
            originals = files(path)
            for l in layers:
                if l.type != "video" or l.loop or l.timeRemap or l.playbackRate <= 0:
                    continue
                asset = project.assets[l.assetId]
                if not asset.sourceKey:
                    continue
                source, relative, _ = originals[asset.sourceKey]
                result["sources"][l.id] = dict(file=source.name, relative=relative, sourceIn=l.mediaStart,
                    sourceOut=l.mediaStart+((l.out or project.meta.duration)-l.start)*l.playbackRate,
                    speed=l.playbackRate, reason=l.name)
        except invalid:
            warnings.append("部分原片离线，请核对素材目录。")
        dialogue = folder / "dialogue.json"
        if dialogue.is_file():
            try:
                mapping = _read(dialogue)
                keys = ("assetId", "start", "dur", "mediaStart", "enabled")
                actual = [{k:getattr(t, k) for k in keys} for t in project.audio.tracks if t.group != "BGM"]
                if mapping["tracks"] != actual:
                    raise ValueError
                result["clips"] = _clips(mapping, project.meta.duration)
            except invalid:
                warnings.append("对白剪点已变，请重新核对白音源。")
    version = version_name(path) or "主版"
    if settings.is_file():
        try:
            config = _read(settings)
            result["cues"] = check_script(config["cues"], [l for l in layers if captions(l)], version)
        except invalid:
            warnings.append("脚本核对表不可用。")
    if edit.is_file() and not result["sources"]:
        try:
            audit = _read(folder / "interview-audit.json")
            raw = path.read_bytes()
            if (error or not audit["ok"] or audit["version"] != version or json.loads(raw) != doc
                    or audit["specSha256"] != hashlib.sha256(raw).hexdigest()):
                raise ValueError
            videos = [l for l in layers if l.type == "video"]
            result["sources"], result["clips"] = _mapping(_read(edit), videos, project.meta.duration)
        except invalid:
            warnings.append("镜头表过期或未核验，原片时间未知。请核对剪点并更新映射。")
        else:
            try:
                script = resolve_asset(task, _read(settings)["script"])
                if hashlib.sha256(script.read_bytes()).hexdigest() != audit["scriptSha256"]:
                    raise ValueError
            except invalid:
                warnings.append("原脚本已变化或不可用，仅按核对表匹配。")
    return result
