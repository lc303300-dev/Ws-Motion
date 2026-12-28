"""Compile independently trimmed and delayed audio tracks for FFmpeg."""

import math
import tempfile
from contextlib import contextmanager
from pathlib import Path

from motionforge.core.render_plan import audio_tracks
from motionforge.export.process import run_checked
from motionforge.schema.project import Audio, Track, resolve_asset

RATE = 48000
MAX_INPUTS = 64
MAX_BRANCHES = 384
MAX_ARGUMENTS = 20000  # UTF-16 code units. Leave room for video, codec options and output.


def _selected(audio, assets, root, duration, start=0):
    selected, files = [], {}
    for track in audio_tracks(audio, start, duration):
        src = assets[track.assetId].src
        if src not in files:
            files[src] = resolve_asset(root, src)
        selected.append((track, files[src]))
    return selected


def audio_args(audio: Audio, assets, root: Path, duration: float, extension: str):
    return _compile(_selected(audio, assets, root, duration), duration, extension)


def _compile(tracks, duration, extension, *, offset=0, first_input=1):
    inputs, filters, outputs = [], [], []
    source_indexes = {}
    for track, source in tracks:
        if source not in source_indexes:
            source_indexes[source] = len(source_indexes) + first_input
            inputs.extend(("-i", str(source)))
        label = f"a{len(outputs)}"
        i = source_indexes[source]
        filters_for_track = [f"atrim=start={track.mediaStart:.9f}:duration={track.dur:.9f}",
                             "asetpts=PTS-STARTPTS", "aresample=48000",
                             "aformat=channel_layouts=stereo", f"volume={track.gainDb:.6f}dB"]
        if track.fadeIn:
            filters_for_track.append(f"afade=t=in:st=0:d={track.fadeIn:.9f}")
        if track.fadeOut:
            filters_for_track.append(f"afade=t=out:st={track.dur - track.fadeOut:.9f}:d={track.fadeOut:.9f}")
        delay = round(track.start * RATE) - offset
        if delay > 0:
            filters_for_track.append(f"adelay={delay}S:all=1")
        elif delay < 0:
            # Trim in the resampled clock *after* applying the original
            # fades. A shot cut out of a fade must not restart it.
            filters_for_track.extend((f"atrim=start_sample={-delay}", "asetpts=N/SR/TB"))
        filters.append(f"[{i}:a:0]" + ",".join(filters_for_track) + f"[{label}]")
        outputs.append(f"[{label}]")
    if not outputs:
        return [], ["-an"]
    # Delayed/resampled inputs can carry discontinuous PTS after amix. All
    # timeline offsets are already represented by samples of leading silence.
    filters.append("".join(outputs) + f"amix=inputs={len(outputs)}:normalize=0:dropout_transition=0,"
                   f"apad=whole_dur={duration:.9f},asetpts=N/SR/TB,atrim=duration={duration:.9f}[audio]")
    codec = {".mp4": ["-c:a", "aac", "-b:a", "256k"], ".mov": ["-c:a", "pcm_s24le"],
             ".wav": ["-c:a", "pcm_f32le", "-rf64", "auto"],
             ".webm": ["-c:a", "libopus", "-b:a", "192k"]}[extension]
    return inputs, ["-filter_complex", ";".join(filters), "-map", "[audio]", *codec]


def _groups(tracks):
    group, files, units = [], set(), 0
    for track, source in tracks:
        cost = len(str(source).encode("utf-16-le")) // 2 + 8
        new = source not in files
        if group and (len(group) >= MAX_BRANCHES or
                      new and (len(files) >= MAX_INPUTS or units + cost > MAX_ARGUMENTS)):
            yield group
            group, files, units = [], set(), 0
        if source not in files:
            units += cost
            files.add(source)
        group.append((track, source))
    if group:
        yield group


def _fits(inputs, mix):
    return len(mix[1]) + sum(len(s) * 2 + 3 for s in inputs) <= MAX_ARGUMENTS


def _filter_file(inputs, mix, folder):
    if _fits(inputs, mix):
        return mix
    graph = folder / "audio.ffgraph"
    graph.write_text(mix[1], encoding="utf-8")
    return ["-/filter_complex", str(graph), *mix[2:]]


@contextmanager
def prepared_audio(audio, assets, root, duration, extension, folder, *, cancel=None, start=0):
    """Mix [start, duration) in project seconds. The returned stream starts at sample zero."""
    tracks = _selected(audio, assets, root, duration, start)
    if not tracks:
        yield [], ["-an"]
        return
    groups = list(_groups(tracks))
    first = round(start * RATE)
    length = (round(duration * RATE) - first) / RATE if start else duration
    if len(groups) == 1:
        inputs, mix = _compile(tracks, length, extension, offset=first)
        if _fits(inputs, mix):
            yield inputs, mix
            return
    with tempfile.TemporaryDirectory(dir=folder, prefix=".mix-") as tmp:
        work = Path(tmp).resolve()
        level = 0
        while len(groups) > 1:
            stems = []
            for i, group in enumerate(groups):
                # Preserve leading silence as an integer sample offset. Intermediate
                # stems stay float so gain > 0 dB cannot clip before the final sum.
                offset = max(first, min(round(t.start * RATE) for t, _ in group))
                # atrim rounds in the source clock. The resampler may flush a
                # few more samples than a direct rounding to 48 kHz predicts.
                # Only the final mix trims to the exact requested boundary.
                end = min(duration, max(t.start + t.dur for t, _ in group) + .01)
                span = max(1, math.ceil(end * RATE) - offset) / RATE
                inputs, mix = _compile(group, span, ".wav", offset=offset, first_input=0)
                path = work / f"mix-{level}-{i}.wav"
                run_checked(["ffmpeg", "-nostdin", "-v", "error", "-filter_complex_threads", "4",
                             *inputs, *_filter_file(inputs, mix, work), path], cancel, work)
                track = Track(id="mix", assetId="mix", group="SFX", start=offset / RATE, dur=span)
                stems.append((track, path))
            groups = list(_groups(stems))
            if len(groups) >= len(stems):
                raise ValueError("临时混音目录路径过长。")
            level += 1
        if level:
            inputs, mix = _compile(groups[0], length, extension, offset=first)
        yield inputs, _filter_file(inputs, mix, work)
