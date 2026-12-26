"""Read-only timeline audio features. Keep only timing and normalized strengths."""
import math
import subprocess

import numpy as np

from motionforge.core.motion import grid
from motionforge.export.audio_mix import audio_args
from motionforge.schema import Project
from .cut_retime import number

RATE = 12000
HOP = RATE//100


def decode(project, track, root, start, end):
    # Reuse export's exact trim, timeline offset, fade and gain filters.
    audio = project.audio.model_copy(update={"tracks": [track]})
    inputs, filters = audio_args(audio, project.assets, root, end, ".mov")
    if not inputs:
        raise ValueError("所选时间段没有启用的音频")
    # Input 0 is reserved for video in audio_args. No intermediate file.
    command = ["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "anullsrc=d=0.01",
               "-protocol_whitelist", "file,pipe", *inputs, *filters[:-2],
               "-ss", str(start), "-t", str(end-start), "-ar", str(RATE), "-ac", "2",
               "-c:a", "pcm_f32le", "-f", "f32le", "pipe:1"]
    try:
        result = subprocess.run(command, capture_output=True, timeout=60,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError("节奏分析无法解码音频，请检查本地 FFmpeg 和素材") from exc
    if result.returncode or not result.stdout:
        raise ValueError("节奏分析解码失败 "+result.stderr.decode("utf-8", "replace")[-240:])
    samples = np.frombuffer(result.stdout, dtype="<f4").reshape(-1, 2)
    if not np.isfinite(samples).all():
        raise ValueError("音轨含无效采样")
    return samples


def spectral_rise(samples, bins):
    """A short spectral flux catches attacks even with a sustained loud bed."""
    block = 2*HOP
    padded = np.pad(samples, ((HOP, bins*HOP-len(samples)), (0,0)), mode="edge")
    windows = np.lib.stride_tricks.sliding_window_view(padded, block, axis=0)[::HOP]
    hann = np.hanning(block)
    flux = np.zeros(bins)
    previous = None
    for start in range(0, bins, 512):
        chunk = windows[start:start+512]*hann
        power = np.abs(np.fft.rfft(chunk))**2
        spectrum = np.sqrt(power.mean(axis=1))
        if previous is None:
            previous = spectrum[:1]
        diff = np.diff(spectrum, axis=0, prepend=previous)
        flux[start:start+len(chunk)] = np.linalg.norm(np.maximum(diff,0), axis=1)
        previous = spectrum[-1:]
    # The leading padded window has no reliable preceding spectral context.
    flux[:2] = 0
    return flux / (np.linalg.norm(hann)*math.sqrt(block/2))


def detect(samples):
    """10 ms bins. Stereo energy avoids losing hits from opposite-phase channels."""
    energy = np.mean(np.square(samples, dtype=np.float64), axis=1)
    energy = np.pad(energy, (0, -len(energy) % HOP))
    rms = np.sqrt(energy.reshape(-1, HOP).mean(axis=1))
    peak = float(rms.max())
    if peak < 1e-5:
        return np.zeros_like(rms), [], None
    level = rms / peak
    # Use positive changes in short-window energy above the local background.
    previous = np.pad(level, (4, 0), mode="edge")
    baseline = np.convolve(previous, np.ones(4)/4, mode="valid")[:-1]
    rise = np.maximum(0., level-baseline)
    if len(rise) >= 4 and level[0] > 2*level[1:4].min():
        rise[0] = level[0]
    flux = spectral_rise(samples, len(level))/peak
    # Retain the energy timestamp for clear transients.
    spectral = np.minimum(1., flux)
    strong = rise >= .09
    spectral[strong | np.r_[False,strong[:-1]]] = 0
    rise = np.maximum(rise, spectral)
    threshold = max(.09, float(np.median(rise)+2*np.mean(rise)))
    hits = []
    for j in np.flatnonzero(rise >= threshold):
        if not hits or j-hits[-1] >= 9:
            hits.append(int(j))
        elif rise[j] > rise[hits[-1]]:
            hits[-1] = int(j)
    bpm = None
    if len(hits) >= 4:
        gaps = np.diff(hits)
        period = float(np.median(gaps))
        if 25 <= period <= 150 and np.mean(np.abs(gaps-period) <= max(2, .08*period)) >= .8:
            bpm = round(6000/period, 2)
    return level, [(i, float(rise[i])) for i in hits], bpm


def analyze(doc, root, request, *, snapshot=False):
    if root is None:
        raise ValueError("分析音轨需要工程路径")
    project = Project.model_validate(doc)
    target = request.get("target")
    track = next((t for t in project.audio.tracks if "audio:"+t.id == target), None)
    if track is None or not track.enabled:
        raise ValueError("请指定已启用的 audio:稳定ID")
    if snapshot and (request.keys()-{"target","path","start","end"} or request.get("path") not in ("pulse","level")):
        raise ValueError("音频参考仅支持 pulse 或 level，可选 start、end")
    start = number(request.get("start", track.start))
    stop = min(project.meta.duration, track.start+track.dur)
    end = number(request.get("end", stop))
    if not track.start <= start < end <= stop+1e-8 or end-start > 180:
        raise ValueError("节奏分析区间须在音轨内且不超过 180 秒")
    fps = project.meta.fps
    times = grid(start, end, fps) if snapshot else None
    samples = decode(project, track, root, start, end)
    level, hits, bpm = detect(samples)
    onsets = [(round(start+j/100, 9), strength) for j, strength in hits if start+j/100 < end]
    if not snapshot:
        limit = len(onsets) if request.get("details") else 48
        return dict(target=target, window=[start, end], fps=fps, regularPulseBpm=bpm,
                    silent=not bool(level.any()), onsetCount=len(onsets),
                    onsets=[dict(time=t, frame=math.floor(t*fps+.5), strength=round(s, 4))
                            for t, s in onsets[:limit]], omitted=max(0, len(onsets)-limit))
    # Max pool the envelope so a short hit between frames cannot disappear.
    keys = []
    j = 0
    pulse = 0.
    for i, t in enumerate(times):
        right = (t+times[i+1])/2 if i+1 < len(times) else end
        left = (t+times[i-1])/2 if i else start
        if request["path"] == "level":
            lo = max(0, math.floor((left-start)*100))
            hi = max(lo+1, math.ceil((right-start)*100))
            v = float(level[lo:hi].max(initial=0))
        else:
            if i:
                pulse *= math.exp(-(t-times[i-1])/.09)
            while j < len(onsets) and onsets[j][0] < right:
                pulse = max(pulse, onsets[j][1])
                j += 1
            v = pulse
        keys.append(dict(t=t, v=round(v, 7)))
    if start > 0:
        keys.insert(0, dict(t=max(0,start-1/fps), v=0.))
    keys[-1]["v"] = 0.
    return dict(target=target, path=request["path"], samples=keys)
