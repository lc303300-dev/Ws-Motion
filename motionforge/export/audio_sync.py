"""Clip-local varispeed. Sample the picture clock, without time-stretching unrelated audio."""

import math
import mmap

import av
import numpy as np

from motionforge.core.audio_timing import sync_segments
from motionforge.export.audio_mix import BAND_GUARD, RATE, SyncInput
from motionforge.export.process import run_checked


def _sample(pcm, positions, speed):
    """Windowed sinc at fractional source positions, low-pass before speeding up."""
    stretch = np.maximum(1., speed)[:, None]
    radius = math.ceil(16 * stretch.max())
    indices = np.floor(positions).astype(np.int64)[:, None] + np.arange(1-radius, radius+1)
    distance = (indices - positions[:, None]) / stretch
    # Blackman taper. Both channels use the same weights and time coordinates.
    c = np.cos(np.minimum(1., np.abs(distance)/16) * np.pi)
    weights = np.sinc(distance) * (.34 + .5*c + .16*c*c)
    weights /= weights.sum(axis=1, keepdims=True)
    weights[(indices < 0) | (indices >= len(pcm))] = 0.
    values = pcm[np.clip(indices, 0, len(pcm)-1)]
    return np.einsum("ij,ijc->ic", weights, values).astype("<f4")


def _write(curve, pcm, source_start, first, stop, dest, cancel):
    for part in curve:
        a = max(first, math.ceil(part.start * RATE - 1e-7))
        b = min(stop, math.ceil(part.end * RATE - 1e-7))
        # Limit scratch space even for a steep ramp. The neighbouring samples
        # come from the original source, including across velocity keyframes.
        chunk = int(4096 / max(1., part.speed_range()[1]))
        for index in range(a, b, chunk):
            if cancel:
                cancel()
            t = np.arange(index, min(b, index + chunk)) / RATE
            positions = part.position(t)*RATE - source_start
            speed = part.speed((t - part.start) / (part.end - part.start))
            dest.write(_sample(pcm, positions, speed).tobytes())


def _map_window(track, source, curve, work, target, cancel, first, stop):
    def position(index):
        t = index / RATE
        part = next((p for p in curve if t <= p.end), curve[-1])
        return part.position(t)*RATE

    # Decode only to the end of the requested range. Keep filter support on
    # both sides of a range boundary, never beyond the linked clip's source.
    pad = 162
    length = round((curve[-1].source + curve[-1].span) * RATE)
    lo = max(0, math.floor(position(first))-pad)
    hi = min(length, math.ceil(position(stop))+pad)
    raw = work / "source.f32le"
    filters = (f"atrim=start={track.mediaStart:.9f},asetpts=PTS-STARTPTS,aresample={RATE},"
               f"aformat=channel_layouts=stereo,atrim=start_sample={lo}:end_sample={hi}")
    try:
        run_checked(["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i", source, "-map", "0:a:0",
                     "-af", filters, "-c:a", "pcm_f32le", "-f", "f32le", raw], cancel, work)
        if not raw.stat().st_size or raw.stat().st_size // 8 + lo + 2 < min(length, math.ceil(position(stop))):
            raise ValueError(f"audio:{track.id} 同期声音源时长不足")
        with raw.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as file, \
                target.open("wb") as dest:
            pcm = np.ndarray((len(file)//8, 2), dtype="<f4", buffer=file)
            try:
                _write(curve, pcm, lo, first, stop, dest, cancel)
            finally:
                del pcm
        if target.stat().st_size != 8 * (stop-first):
            raise ValueError(f"audio:{track.id} 同期声采样数不符")
    finally:
        raw.unlink(missing_ok=True)


def _source_duration(path):
    # Linked camera files can contain a video stream longer than their actual
    # audio. Do not silently pad missing production sound to the video length.
    with av.open(str(path), options={"protocol_whitelist":"file"}) as media:
        if not media.streams.audio:
            raise ValueError("同期声素材没有音轨")
        audio = media.streams.audio[0]
        if audio.duration and audio.time_base:
            tolerance = max(float(audio.time_base), 1/(audio.rate or RATE))
            return float(audio.duration * audio.time_base) + tolerance
    return None


def sync_inputs(tracks, project, work, cancel, start, end):
    result, durations = [], {}
    for i, (track, source) in enumerate(tracks):
        if not track.syncLayerId:
            result.append((track, source))
            continue
        curve = sync_segments(project, track)
        if source not in durations:
            if cancel:
                cancel()
            durations[source] = _source_duration(source)
        available = durations[source]
        if available is not None and track.mediaStart + curve[-1].source + curve[-1].span > available:
            raise ValueError(f"audio:{track.id} 同期声音源时长不足")
        if len(curve) == 1 and available is not None:
            low, high = curve[0].speed_range()
            clock = round(low * RATE)
            # The FFmpeg resampler can do this in the regular graph with no
            # PCM staging, provided integer sample rates reproduce the clock.
            if max(abs(low*RATE-clock), abs(high*RATE-clock)) * track.dur < 1e-5:
                result.append((track, source if clock == RATE else SyncInput(source, clock)))
                continue
        origin = round(track.start*RATE)
        guard = BAND_GUARD if track.bandDuck else 0
        first = max(0, round(start*RATE)-origin-guard)
        stop = min(round(track.dur*RATE), round(end*RATE)-origin+guard)
        if first >= stop:
            raise ValueError(f"audio:{track.id} 同期声片段不足一个采样")
        target = work / f"sync-{i}.f32le"
        _map_window(track, source, curve, work, target, cancel, first, stop)
        result.append((track.model_copy(update={"mediaStart": 0}), SyncInput(target, skip=first)))
    return result
