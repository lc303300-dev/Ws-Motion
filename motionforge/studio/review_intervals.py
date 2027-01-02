"""Stable-ID review positions. Only a whole-frame translation preserves the proposed interval."""
from fastapi import HTTPException

from motionforge.core.timebase import CUT_EPSILON, frame_count
from . import native_log
from .review import fingerprint


def _anchor(spec, doc, row):
    item = row["item"]
    source = native_log.dependencies(spec, doc, row)
    timing = {k: item[k] for k in ("mediaStart", "playbackRate", "timeRemap", "loop", "reverseTrim") if k in item}
    content = {k: v for k, v in item.items() if k not in {"in", "out", "start", "end", "dur", *timing}}
    return dict(start=row["start"], length=row["end"] - row["start"], source=source,
                timing=fingerprint(timing), content=fingerprint(content))


def _inside(row, meta, start, end):
    fps = meta["fps"]
    return (frame_count(row["start"], fps) <= start < end
            and end <= frame_count(min(row["end"], meta["duration"]), fps))


def bind(spec, doc, change):
    if doc is None or spec is None:
        raise HTTPException(422, "缺少审阅目标所属的工程版本。")
    try:
        row = native_log.by_key(doc).get(change.target)
    except ValueError:
        row = None
    if not row:
        raise HTTPException(422, "请核对本版唯一的 layer:、audio: 或 fx: 目标。")
    if not _inside(row, doc["meta"], change.frame, change.endFrame or change.frame + 1):
        raise HTTPException(422, "审阅区间超出所选目标的时间范围。")
    return _anchor(spec, doc, row)


def _location(note, anchor, row, current, meta, digest):
    def unclear(reason):
        return dict(state="ambiguous", reason=reason)

    if note.get("frame") is None:
        return unclear("noFrame")
    start, end = note["frame"], note.get("endFrame", note["frame"] + 1)
    if meta["fps"] != note["fps"]:
        return unclear("fpsChanged")
    if not note.get("target"):
        if note["fingerprint"] != digest:
            return unclear("noTarget")
        return dict(state="original", frame=start, endFrame=end)
    if not row:
        return unclear("targetMissing")
    if not current or not anchor:
        return unclear("missingEvidence")
    if current["source"] != anchor["source"]:
        return unclear("sourceChanged")
    if (current["timing"] != anchor["timing"] or
            abs(current["length"] - anchor["length"]) > CUT_EPSILON):
        return unclear("timingChanged")
    if current["content"] != anchor["content"]:
        return unclear("targetChanged")
    frames = (current["start"] - anchor["start"]) * meta["fps"]
    delta = round(frames)
    if abs(frames - delta) > CUT_EPSILON * meta["fps"] + 1e-8:
        return unclear("subframeMove")
    if not _inside(row, meta, start + delta, end + delta):
        return unclear("outsideTarget")
    if delta:
        item = row["item"]
        if item.get("timeRemap") or item.get("loop") or item.get("playbackRate", 1) != 1:
            return unclear("complexTiming")
    return dict(state="moved" if delta else "original", frame=start + delta, endFrame=end + delta)


def suggest(notes, spec, doc, digest):
    """Enrich only the API copy, sharing one dependency check per bound target."""
    try:
        rows = native_log.by_key(doc)
    except ValueError:
        rows = {}
    current = {}
    for note in notes:
        key = note.get("target")
        row = rows.get(key)
        if row and key not in current:
            try:
                current[key] = _anchor(spec, doc, row)
            except (OSError, RuntimeError, ValueError, KeyError):
                current[key] = None
        note["relocation"] = _location(note, note.pop("anchor", None), row, current.get(key), doc["meta"], digest)
