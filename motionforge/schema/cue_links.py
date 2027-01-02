"""Reusable source speech and its frame-aligned projections on independent clocks."""
from bisect import bisect_right
from dataclasses import dataclass
from hashlib import sha256
import json
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from motionforge.core.timebase import CUT_EPSILON, frame_count


# Only the in-process edit compiler has a transient graph awaiting projection.
DEFER_CUE_PROJECTION = object()
Key = Annotated[str, StringConstraints(min_length=1, max_length=160, pattern=r"\S")]
Words = Annotated[str, StringConstraints(min_length=1, max_length=2048, pattern=r"\S")]
Check = Literal["pending", "checked", "uncertain", "failed"]
Positive = Annotated[float, Field(gt=0)]
EDIT_HINT = "字幕跟随原片。请用 cueFix 共同改字、cueOverride 单例改字或隐藏，改时长请编辑绑定片段"


class CueModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class CueEntry(CueModel):
    id: Key
    start: float = Field(ge=0)
    end: Positive
    text: str = Field(max_length=2048)
    correction: Words | None = None
    status: Check = "pending"
    confidence: float | None = Field(default=None, ge=0, le=1)
    paragraph: Key | None = None
    protected: bool = False

    @model_validator(mode="after")
    def valid_line(self):
        if self.start >= self.end:
            raise ValueError(f"{self.id}: 源字幕需要递增的半开区间")
        if not (self.text.strip() or self.correction or self.status == "failed"):
            raise ValueError(f"{self.id}: 缺少原文时请标记 failed，不能猜测补字")
        return self

    @property
    def wording(self):
        return self.correction or self.text


class CueMediaCheck(CueModel):
    method: Literal["full", "sample-v1"]
    size: int = Field(gt=0)
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


class CueSource(CueModel):
    assetId: Key
    version: Key
    assetStamp: str = Field(pattern=r"^[a-f0-9]{64}$")
    mediaCheck: CueMediaCheck | None = Field(default=None, exclude_if=lambda value: value is None)
    revision: int = Field(default=1, ge=1)
    language: Key = "und"
    synopsis: str = Field(default="", max_length=2048)
    entries: list[CueEntry] = Field(min_length=1, max_length=100000)

    @model_validator(mode="after")
    def ordered(self):
        if len({entry.id for entry in self.entries}) != len(self.entries):
            raise ValueError("同一字幕源的条目 ID 不可重复")
        if any(a.end > b.start for a, b in zip(self.entries, self.entries[1:])):
            raise ValueError("同一字幕源请按时间排序，区间不能重叠")
        return self


class CueStyle(CueModel):
    fontId: Key | None = None
    fontSize: Positive | None = None
    fontWeight: float | None = Field(default=None, ge=1, le=1000)
    fill: str | None = Field(default=None, pattern=r"^#[\da-fA-F]{6}([\da-fA-F]{2})?$")
    maxWidth: Positive | None = None
    lineHeight: Positive | None = None
    letterSpacing: float | None = None
    align: Literal["left", "center", "right", "justify"] | None = None
    x: float | None = None
    y: float | None = None


class CueOverride(CueModel):
    text: Words | None = None
    style: CueStyle | None = None
    hidden: bool = False


class CueBinding(CueModel):
    source: Key
    style: CueStyle
    overrides: dict[Key, CueOverride] = Field(default_factory=dict)


class CueRef(CueModel):
    source: Key
    target: str = Field(min_length=1)
    entry: Key


def _stamp(values):
    return sha256(json.dumps(values, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


def asset_stamp(asset):
    """Portable source identity. A camera registered by sourceKey may be relinked."""
    return _stamp([asset.type, asset.sourceKey or asset.src, asset.duration, asset.fps])


@dataclass(frozen=True, slots=True)
class Projection:
    key: str
    ref: CueRef
    start: float
    end: float
    text: str
    enabled: bool
    style: dict


def _video_clock(layer, stop, asset):
    from motionforge.core.animation import source_time
    from motionforge.core.easing import ease_parts

    if not asset.fps:
        raise ValueError(f"{layer.id}: 请登记真实视频帧率，避免末帧字幕漂移")
    curve = layer.timeRemap
    if layer.loop or layer.playbackRate <= 0 or (curve and curve.loop):
        raise ValueError("字幕只支持连续正向源时间，循环、倒放或冻结需另选独立对白时钟")
    if curve:
        if (len(curve.k) < 2 or abs(curve.k[0].t - layer.start) > CUT_EPSILON
                or abs(curve.k[-1].t - stop) > CUT_EPSILON):
            raise ValueError("字幕变速曲线须完整覆盖片段")
        for a, b in zip(curve.k, curve.k[1:]):
            kind, p = ease_parts(a.ease)
            if b.v <= a.v or not (kind == "linear" or kind == "cubic" and 0 <= p[1] <= p[3] <= 1):
                raise ValueError("字幕仅支持连续正向线性或单调三次曲线，不能倒放、冻结或跳变")
        source_end = curve.k[-1].v
    else:
        source_end = layer.mediaStart + (stop - layer.start) * layer.playbackRate
    if source_end > asset.duration + 1e-7:
        raise ValueError(f"{layer.id}: 视频源时长不足，不能以定格延长字幕")
    return lambda t: source_time(layer, t, asset.duration, asset.fps)


def _voice_clock(project, track, asset):
    if track.syncLayerId:
        from motionforge.core.audio_timing import sync_segments
        segments = sync_segments(project, track)

        def linked(t):
            local = max(0, t - track.start)
            i = bisect_right(segments, local, key=lambda s: s.start) - 1
            return track.mediaStart + segments[i].position(local)

        return linked
    if track.mediaStart + track.dur > asset.duration + 1e-7:
        raise ValueError(f"{track.id}: 对白源时长不足")
    return lambda t: track.mediaStart + (t - track.start)


def _spans(source, clock, start, stop, fps):
    """First visible frame at or beyond each source edge, using the renderer's clock."""
    first, end = frame_count(start, fps), frame_count(stop, fps)
    if first >= end:
        return

    def lower(seconds):
        lo, hi = first, end
        while lo < hi:
            mid = (lo + hi) // 2
            if clock(mid / fps) + CUT_EPSILON < seconds:
                lo = mid + 1
            else:
                hi = mid
        return lo

    lo = bisect_right(source.entries, clock(first / fps) + CUT_EPSILON, key=lambda e: e.end)
    hi = bisect_right(source.entries, clock((end - 1) / fps) + CUT_EPSILON, key=lambda e: e.start)
    for index in range(lo, hi):
        cue = source.entries[index]
        a, b = lower(cue.start), lower(cue.end)
        if a < b:
            yield cue, max(start, round(a / fps, 9)), min(stop, round(b / fps, 9))


def bound_items(project):
    for layer in project.compositions["main"].layers:
        if layer.cueBinding:
            yield "layer:" + layer.id, layer
    for track in project.audio.tracks:
        if track.cueBinding:
            yield "audio:" + track.id, track


def projections(project):
    sources = project.cueSources
    keys = {}
    for name, source in sources.items():
        asset = project.assets.get(source.assetId)
        if not asset or asset.type not in {"video", "audio"} or asset_stamp(asset) != source.assetStamp:
            raise ValueError(f"{name}: 字幕源素材版本已变更，请核实并重新登记")
        if not asset.duration or source.entries[-1].end > asset.duration + 1e-7:
            raise ValueError(f"{name}: 源字幕需要已登记的素材时长，且不能超出原片")
        keys[name] = {c.id for c in source.entries}

    limit = min(project.meta.duration, project.compositions["main"].duration)
    for target, owner in bound_items(project):
        binding = owner.cueBinding
        source = sources.get(binding.source)
        if not source or source.assetId != owner.assetId:
            raise ValueError(f"{target}: 绑定素材与字幕源不一致，请先用 cueBind 解除或重绑")
        if binding.overrides.keys() - keys[binding.source]:
            raise ValueError(f"{target}: 覆写的源字幕条目不存在")
        styles = [binding.style] + [o.style for o in binding.overrides.values() if o.style]
        if not binding.style.fontId or any(s.fontId and s.fontId not in project.fonts for s in styles):
            raise ValueError(f"{target}: 请指定工程中已登记的字幕字体 fontId")
        asset = project.assets[owner.assetId]
        if target.startswith("layer:"):
            stop = owner.out or limit
            clock = _video_clock(owner, stop, asset)
        else:
            stop = owner.start + owner.dur
            clock = _voice_clock(project, owner, asset)
        if stop > limit + 1e-7:
            raise ValueError(f"{target}: 绑定字幕的片段超过序列时长")
        base = binding.style.model_dump(exclude_none=True)
        for cue, start, end in _spans(source, clock, owner.start, min(stop, limit), project.meta.fps):
            override = binding.overrides.get(cue.id)
            text = override.text if override and override.text else cue.wording
            if not text.strip():
                continue  # A failed transcription is still present in the source and review plan.
            style = base
            if override and override.style:
                style = {**base, **override.style.model_dump(exclude_none=True)}
            key = "caption-" + _stamp([target, binding.source, cue.id])[:24]
            ref = CueRef(target=target, source=binding.source, entry=cue.id)
            yield Projection(key, ref, start, end, text, bool(owner.enabled and not (override and override.hidden)), style)


def validate_cue_links(project):
    main = project.compositions["main"]
    actual = {layer.id: layer for layer in main.layers if layer.cueRef}
    for line in projections(project):
        layer = actual.pop(line.key, None)
        if (not layer or layer.cueRef != line.ref or layer.text != line.text or layer.enabled != line.enabled
                or layer.out is None or abs(layer.start - line.start) > CUT_EPSILON
                or abs(layer.out - line.end) > CUT_EPSILON):
            raise ValueError(f"{line.ref.target}/{line.ref.entry}: {EDIT_HINT}")
    if actual:
        raise ValueError(f"{next(iter(actual))}: {EDIT_HINT}")


def playback_snapshot(project):
    """Keep the authored text rows, not edit dependencies, in isolated or muted renders."""
    if not project.cueSources:
        return project
    main = project.compositions["main"]
    layers = [l.model_copy(update={"cueRef": None, "cueBinding": None}) if l.cueRef or l.cueBinding else l
              for l in main.layers]
    tracks = [t.model_copy(update={"cueBinding": None}) if t.cueBinding else t for t in project.audio.tracks]
    return project.model_copy(update={
        "cueSources": {},
        "compositions": {**project.compositions, "main": main.model_copy(update={"layers": layers})},
        "audio": project.audio.model_copy(update={"tracks": tracks}),
    })
