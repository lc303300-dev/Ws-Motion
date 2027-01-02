"""Compile independently trimmed and delayed audio tracks for FFmpeg."""

import math
import subprocess
import tempfile
from bisect import bisect_right
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path

from motionforge.core.render_plan import audio_tracks
from motionforge.export.process import run_checked
from motionforge.schema.project import Audio, Track, resolve_asset

RATE = 48000
BAND_GUARD = 768  # Group delay of a 32 ms symmetric FIR at the mix rate.
MAX_INPUTS = 64
MAX_BRANCHES = 384
MAX_ARGUMENTS = 20000  # UTF-16 code units. Leave room for video, codec options and output.


@dataclass(frozen=True)
class SyncInput:
    path: Path
    clock: int | None = None  # None for an already remapped floating-point input.
    skip: int = 0


def apply_mix_gain(project, db):
    """A per-version trim. Never touch a track shared by two export snapshots."""
    if type(db) not in (int, float) or not -60 <= db <= 0:
        raise ValueError("版本混音增益只允许 −60 到 0 dB")
    if not db:
        return project
    tracks = [t.model_copy(update={"gainDb":t.gainDb+db}) if t.enabled else t for t in project.audio.tracks]
    return project.model_copy(update={"audio":project.audio.model_copy(update={"tracks":tracks})})


def envelope_db(points, t):
    if not points:
        return 0.
    i = bisect_right(points, t, key=lambda p: p.t)
    if not i or i == len(points):
        return points[max(0, i-1)].db
    a, b = points[i-1], points[i]
    return a.db + (b.db-a.db) * (t-a.t) / (b.t-a.t)


def gain_at(track, t):
    """Linear gain on the local playback clock, including independent fades."""
    if t < -1e-9 or t > track.dur + 1e-9:
        return 0.
    t = min(track.dur, max(0., t))
    db = track.gainDb + envelope_db(track.gainEnvelope, t) + envelope_db(track.duckEnvelope, t)
    value = 10**(db/20)
    if track.fadeIn:
        value *= min(1., t / track.fadeIn)
    if track.fadeOut:
        value *= min(1., (track.dur-t) / track.fadeOut)
    return value


def _automation(track, *, band=False):
    # A balanced expression keeps per-sample work logarithmic. The volume
    # filter alone only updates at frame boundaries, audible on short attacks.
    curves = (track.bandDuck.envelope,) if band else (track.gainEnvelope, track.duckEnvelope)
    times = sorted({0., track.dur, *(p.t for curve in curves for p in curve)})
    values = [sum(envelope_db(curve,t) for curve in curves) for t in times]

    def segment(lo, hi):
        if hi == lo + 1:
            if values[lo] == values[hi]:
                return f"{values[lo]:.12g}"
            slope = (values[hi]-values[lo])/((times[hi]-times[lo])*RATE)
            return f"({values[lo]:.12g}+(n-{times[lo]*RATE:.12f})*{slope:.14g})"
        mid = (lo+hi)//2
        return f"if(lt(n,{times[mid]*RATE:.12f}),{segment(lo,mid)},{segment(mid,hi)})"

    gain = f"pow(10,({segment(0,len(times)-1)})/20)"
    if band:
        gain = f"({gain}-1)"
    return f"aeval=exprs='val(ch)*{gain}':c=same"


def _band_filter(track, label):
    # dry + (linearGain - 1) * bandpass(dry). Remove the FIR group delay
    # before multiplying, so zero-dB regions retain the original samples.
    band = track.bandDuck
    dry, wet, delta = (f"[{label}{name}]" for name in ("dry","wet","delta"))
    return (f"asplit=2{dry}{wet};{wet}firequalizer=delay={BAND_GUARD/RATE}:accuracy=10:"
            f"wfunc=blackman:scale=linlin:gain='between(f,{band.lowHz:.6f},{band.highHz:.6f})',"
            f"atrim=start_sample={BAND_GUARD}:end_sample={BAND_GUARD+round(track.dur*RATE)},"
            f"asetpts=N/SR/TB,{_automation(track,band=True)}{delta};"
            f"{dry}{delta}amix=inputs=2:normalize=0:duration=first:dropout_transition=0,asetpts=N/SR/TB")


def _selected(audio, assets, root, duration, start=0):
    selected, files = [], {}
    for track in audio_tracks(audio, start, duration):
        src = assets[track.assetId].src
        if src not in files:
            files[src] = resolve_asset(root, src)
        selected.append((track, files[src]))
    return selected


def audio_args(audio: Audio, assets, root: Path, duration: float, extension: str):
    selected = _selected(audio, assets, root, duration)
    if any(t.syncLayerId for t, _ in selected):
        raise ValueError("同期声请用 prepared_audio 并传入 project")
    return _compile(selected, duration, extension)


def _compile(tracks, duration, extension, *, offset=0, first_input=1, meter=False):
    inputs, filters, outputs = [], [], []
    source_indexes = {}
    for track, media in tracks:
        sync = media if isinstance(media, SyncInput) else None
        source = sync.path if sync else media
        if source not in source_indexes:
            source_indexes[source] = len(source_indexes) + first_input
            if sync and not sync.clock:
                inputs.extend(("-f", "f32le", "-ar", str(RATE), "-ac", "2"))
            inputs.extend(("-i", str(source)))
        label = f"a{len(outputs)}"
        i = source_indexes[source]
        span = track.dur * sync.clock / RATE if sync and sync.clock else track.dur
        filters_for_track = [f"atrim=start={track.mediaStart:.9f}:duration={span:.9f}",
                             "asetpts=PTS-STARTPTS", "aresample=48000", "aformat=channel_layouts=stereo"]
        if sync and sync.clock:
            filters_for_track.extend((f"asetrate={sync.clock}", "aresample=48000",
                                      f"atrim=end_sample={round(track.dur*RATE)}", "asetpts=N/SR/TB"))
        if sync and sync.skip:
            # Restore clip time for existing fades/envelopes before windowing.
            filters_for_track.append(f"adelay={sync.skip}S:all=1")
        filters_for_track.append(f"volume={track.gainDb:.6f}dB")
        if track.bandDuck and any(p.db for p in track.bandDuck.envelope):
            filters_for_track.append(_band_filter(track,label))
        if track.gainEnvelope or track.duckEnvelope:
            filters_for_track.append(_automation(track))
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
    tail = ",asplit=2[audio][floatMix]" if meter else "[audio]"
    filters.append("".join(outputs) + f"amix=inputs={len(outputs)}:normalize=0:dropout_transition=0,"
                   f"apad=whole_dur={duration:.9f},asetpts=N/SR/TB,atrim=duration={duration:.9f}" + tail)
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
def prepared_audio(audio, assets, root, duration, extension, folder, *, cancel=None, start=0, project=None, meter=False):
    """Mix [start, duration) in project seconds. The returned stream starts at sample zero."""
    tracks = _selected(audio, assets, root, duration, start)
    if not tracks:
        yield [], ["-an"]
        return
    with ExitStack() as stack:
        if any(t.syncLayerId for t, _ in tracks):
            from motionforge.export.audio_sync import sync_inputs
            if project is None:
                raise ValueError("同期声需要工程中的画面时间映射")
            work = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=folder, prefix=".sync-"))).resolve()
            tracks = sync_inputs(tracks, project, work, cancel, start, duration)
        yield from _prepared(tracks, start, duration, extension, folder, cancel, meter)


def _prepared(tracks, start, duration, extension, folder, cancel, meter):
    groups = list(_groups(tracks))
    first = round(start * RATE)
    length = (round(duration * RATE) - first) / RATE if start else duration
    if len(groups) == 1:
        inputs, mix = _compile(tracks, length, extension, offset=first, meter=meter)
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
            inputs, mix = _compile(groups[0], length, extension, offset=first, meter=meter)
        yield inputs, _filter_file(inputs, mix, work)


def decode_window(project, track, root, start, end, rate=12000):
    """Stereo float PCM for local analysis, with the same filtering and offsets as delivery."""
    import numpy as np

    audio = project.audio.model_copy(update={"tracks": [track]})
    with prepared_audio(audio, project.assets, root, end, ".mov", root, start=start,
                        project=project) as (inputs, mix):
        if not inputs:
            raise ValueError("所选时间段没有启用的音频")
        cmd = ["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "anullsrc=d=0.01",
               "-protocol_whitelist", "file,pipe", *inputs, *mix[:-2], "-ar", str(rate), "-ac", "2",
               "-c:a", "pcm_f32le", "-f", "f32le", "pipe:1"]
        try:
            result = subprocess.run(cmd, capture_output=True, timeout=120,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ValueError("音频窗口无法解码，请检查本地 FFmpeg 和素材") from exc
    if result.returncode or not result.stdout:
        raise ValueError("音频解码失败 " + result.stderr.decode("utf-8", "replace")[-240:])
    samples = np.frombuffer(result.stdout, dtype="<f4").reshape(-1, 2)
    if not np.isfinite(samples).all():
        raise ValueError("音轨含无效采样")
    return samples
