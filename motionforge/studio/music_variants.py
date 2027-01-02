"""Build export-only BGM mixes against a single, unchanged picture snapshot."""

from hashlib import sha256
from pathlib import Path

from pydantic import Field

from motionforge.core.render_plan import audio_tracks
from motionforge.schema.project import Audio, BandDuck, GainPoint, Model, Positive, Source, Time, Track, resolve_asset
from .export_destination import export_name
from .media_import import FORMATS, probe_import


class MusicClip(Model):
    src: Source
    start: Time = 0
    mediaStart: Time = 0
    dur: Positive | None = None
    gainDb: float = 0
    fadeIn: Time = 0
    fadeOut: Time = 0
    gainEnvelope: list[GainPoint] | None = None
    duckEnvelope: list[GainPoint] | None = None
    bandDuck: BandDuck | None = None


class MusicVariant(Model):
    name: str = Field(min_length=1, max_length=64)
    mixGainDb: float = Field(default=0, ge=-60, le=0, strict=True, exclude_if=lambda db: db==0)
    # Omit for the current mix. An explicit empty list removes only the music.
    tracks: list[str | MusicClip] | None = None


def music_variants(project, root, sources, name, variants, frame_range):
    from motionforge.export.audio_mix import apply_mix_gain
    music = {t.id: t for t in project.audio.tracks if t.group == "BGM"}
    other = [t for t in project.audio.tracks if t.group != "BGM"]
    start, end = (0, project.meta.duration) if frame_range is None else (
        frame_range[0] / project.meta.fps, frame_range[1] / project.meta.fps)
    names, probed, mixes = set(), {}, []
    for variant in variants:
        label = export_name(variant.name, "mp4")
        title = export_name(f"{name} - {label}", "mp4")
        if title.casefold() in names:
            raise ValueError("配乐方案名称不能重复。")
        names.add(title.casefold())
        if variant.tracks is None:
            mixes.append((title, apply_mix_gain(project,variant.mixGainDb)))
            continue
        assets, tracks = dict(project.assets), list(other)
        used = {t.id for t in other}
        for index, clip in enumerate(variant.tracks):
            if isinstance(clip, str):
                if clip not in music or clip in used:
                    raise ValueError(f"请核对配乐轨 ID，不能重复或选择非配乐轨：{clip}")
                track = music[clip].model_copy(update={"enabled": True})
            else:
                if clip.src not in probed:
                    path = resolve_asset(root, clip.src)
                    if Path(clip.src).suffix.lower() not in FORMATS["audio"]:
                        raise ValueError("配乐需要工程内的音频文件。")
                    sources.watch(path)
                    probed[clip.src] = probe_import(path, "audio", clip.src)
                asset = probed[clip.src]
                available = asset.duration - clip.mediaStart if asset.duration else None
                duration = clip.dur or min(project.meta.duration - clip.start,
                                           available if available is not None else project.meta.duration)
                if (duration <= 0 or (available is not None and duration > available + .001)
                        or max(clip.fadeIn, clip.fadeOut) > duration):
                    raise ValueError(f"请核对「{label}」的音乐长度、入点和淡入淡出。")
                key = "export-music-" + sha256(clip.src.encode()).hexdigest()[:16]
                while key in assets and assets[key] != asset:
                    key += "_"
                assets[key] = asset
                identifier = f"{key}-{index}"
                while identifier in music or identifier in used:
                    identifier += "_"
                track = Track(id=identifier, group="BGM", assetId=key, dur=duration,
                              **clip.model_dump(exclude={"src", "dur"},exclude_none=True))
            tracks.append(track)
            used.add(track.id)
        audio = Audio(tracks=tracks)
        if variant.tracks and not any(t.group == "BGM" for t in audio_tracks(audio, start, end)):
            raise ValueError(f"「{label}」的配乐与导出范围没有交集。")
        mix=project.model_copy(update={"assets": assets, "audio": audio})
        mixes.append((title, apply_mix_gain(mix,variant.mixGainDb)))
    return mixes
