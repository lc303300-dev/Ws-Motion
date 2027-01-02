"""Opt-in, audio-only level trials from original project mixes. No movie or project writes."""

import math
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from pathlib import Path
from threading import Event

import av
import numpy as np

from motionforge.core.render_plan import audio_tracks
from motionforge.core.timebase import frame_count
from motionforge.schema.project import resolve_asset
from motionforge.studio.music_variants import MusicVariant, music_variants
from .archives import SourceFiles
from .audio_delivery import AudioMeter, REFERENCE_DBTP
from .audio_mix import RATE, apply_mix_gain, prepared_audio
from .movie_range import resolve_range
from .verify import _decode_audio


def _float_meter(stream):
    meter, count = AudioMeter(), 0
    while data := stream.read(65536):
        if len(data) % 8:
            raise ValueError("试算浮点音频采样不完整")
        frame = av.AudioFrame.from_ndarray(np.frombuffer(data, "<f4").reshape(1,-1), format="flt", layout="stereo")
        frame.sample_rate = RATE
        frame.time_base = Fraction(1,RATE)
        frame.pts = count
        count += frame.samples
        meter.feed(frame)
    return meter.finish(), count


def _encode(command, work, duration):
    # Pipe the unclipped float branch while the same FFmpeg graph writes
    # one temporary AAC track. Only the compressed copy ever needs seeking.
    with tempfile.TemporaryFile(dir=work) as log, subprocess.Popen(
            command, cwd=work, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=log,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as proc, \
            ThreadPoolExecutor(max_workers=1) as pool:
        try:
            measured, count = pool.submit(_float_meter, proc.stdout).result(timeout=max(120, 3*duration))
            code = proc.wait(timeout=30)
        except BaseException:
            if proc.poll() is None:
                proc.kill()
            proc.wait()
            raise
        if code:
            log.seek(max(0,log.tell()-800))
            raise RuntimeError(log.read().decode("utf-8","replace") or "AAC 试算编码失败")
        if abs(count-duration*RATE) > 1:
            raise ValueError("浮点试算时长不符")
    return measured


def _measure(project, root, start, end):
    with tempfile.TemporaryDirectory(dir=root, prefix=".mix-trial-") as tmp:
        work = Path(tmp).resolve()
        path = work / "trial.m4a"
        with prepared_audio(project.audio, project.assets, root, end, ".mp4", work, start=start,
                            project=project, meter=True) as (inputs, mix):
            if not inputs:
                return None
            cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-xerror", "-n",
                   "-f", "lavfi", "-i", "anullsrc=d=0.01", *inputs, *mix, "-f", "ipod", path,
                   "-map", "[floatMix]", "-c:a", "pcm_f32le", "-f", "f32le", "pipe:1"]
            floating = _encode(cmd, work, (round(end*RATE)-round(start*RATE))/RATE)
        aac = {}
        _, error = _decode_audio(path, Event(), aac)
        if error:
            raise ValueError(f"AAC 试算回读失败 {error}")
        return {stage:{k:report[k] for k in ("status","truePeakDbtp","integratedLufs","error") if k in report}
                for stage, report in (("floatMix",floating),("aac",aac))}


def _level(measured):
    if not measured or any(r["truePeakDbtp"] is None or r["status"] in {"failed","unavailable"}
                           for r in measured.values()):
        return None
    return max(r["truePeakDbtp"] for r in measured.values())


def _trial(project, root, start, end, prior, target, maximum, *, allow_sets):
    current = _measure(project, root, start, end)
    result = dict(before=current, mixGainDb=prior, reductionDb=0., attempts=0)
    if not current:
        return dict(result, status="noTrack")
    if all(row["status"] == "silent" for row in current.values()):
        return dict(result, status="silent")
    level = _level(current)
    if level is None:
        return dict(result, status="unavailable")
    if level <= target:
        return dict(result, status="withinTarget")

    limit = min(maximum, 60+prior)
    for attempt in range(1,3):
        # AAC can change peak height on a fresh encode. Leave a tenth of a
        # decibel for that variation and verify the decoded trial again.
        reduction = min(limit, math.ceil((result["reductionDb"]+level-target+.1)*100)/100)
        if reduction <= result["reductionDb"]:
            break
        candidate = apply_mix_gain(project, -reduction)
        after = _measure(candidate, root, start, end)
        result.update(after=after, reductionDb=reduction, attempts=attempt)
        level = _level(after)
        if level is None:
            return dict(result, status="unavailable")
        if level <= target:
            result.update(status="suggested", suggestedMixGainDb=max(-60.,prior-reduction))
            if allow_sets:
                tracks = list(audio_tracks(candidate.audio, start, end))
                if len(tracks) <= 128:
                    result["sets"] = {"audio:"+track.id:dict(gainDb=track.gainDb) for track in tracks}
            return result
    return dict(result, status="limited" if result["reductionDb"] >= limit else "unresolved")


def report(path, project, options, *, tasks=None):
    if not isinstance(options,dict) or options.keys()-{"targetDbtp","maxReductionDb","bgmVariants","firstFrame","lastFrame"}:
        raise ValueError("mixTrial 只接受目标峰值、最大衰减、配乐版本和首末帧")
    target = options.get("targetDbtp",REFERENCE_DBTP)
    maximum = options.get("maxReductionDb",6.)
    if type(target) not in (int,float) or not -60 <= target <= 0 or type(maximum) not in (int,float) or not 0 <= maximum <= 60:
        raise ValueError("targetDbtp 需为 −60 到 0，maxReductionDb 需为 0 到 60")
    span = resolve_range(project.meta, options.get("firstFrame"), options.get("lastFrame"))
    fps = project.meta.fps
    first, stop = span or (0, frame_count(project.meta.duration, fps))
    start, end = first/fps, stop/fps
    root = path.parent.resolve()
    watched = SourceFiles()
    explicit = "bgmVariants" in options
    if explicit:
        raw = options["bgmVariants"]
        if not isinstance(raw,list) or not raw:
            raise ValueError("bgmVariants 需要非空版本列表")
        variants = [MusicVariant.model_validate(v) for v in raw]
        mixes = music_variants(project,root,watched,"试算",variants,span)
        jobs = [(variant.name, mix, variant.mixGainDb) for variant, (_,mix) in zip(variants,mixes,strict=True)]
    else:
        jobs = [("当前混音",project,0.)]
    for _, mix, _ in jobs:
        for track in audio_tracks(mix.audio,start,end):
            watched.watch(resolve_asset(root,mix.assets[track.assetId].src))
    rows = []
    for name, mix, prior in jobs:
        try:
            measured = _trial(mix, root, start, end, prior, target, maximum, allow_sets=not explicit and span is None)
        except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
            measured = dict(status="failed", error=str(exc)[-300:])
        rows.append(dict(name=name, **measured))
    watched.verify(lambda: None)
    return dict(trial=True, applied=False, codec="AAC 256 kb/s", firstFrame=first, lastFrame=stop-1, fps=fps,
                targetDbtp=target, maxReductionDb=maximum, variants=rows,
                scope="试算只测选定区间。版本增益作用于该版本全部已启用音轨，正式交付仍需复测。")
