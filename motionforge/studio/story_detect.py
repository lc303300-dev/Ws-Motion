"""Local hard-cut proposals for short generated source clips. No file writes."""
from functools import lru_cache
from threading import BoundedSemaphore

import av
import numpy as np

from motionforge.core.cadence import cadence_24

_slots = BoundedSemaphore(2)


@lru_cache(maxsize=96)
def suggest(path, stamp):
    with _slots, av.open(str(path), options={"protocol_whitelist":"file"}) as container:
        stream = container.streams.video[0]
        stream.codec_context.thread_count = 2
        normalized = cadence_24(path, stream)
        rate = 24.0 if normalized else float(stream.average_rate or 25)
        times, scores = [], []
        previous = None
        for n, frame in enumerate(container.decode(stream)):
            seconds = (float((frame.pts - (stream.start_time or 0))*stream.time_base)
                       if frame.pts is not None and not normalized else n/rate)
            if seconds>90 or n>=9000:
                raise ValueError("超过短片分析范围，请手动标记剪点")
            rgb = frame.reformat(width=64, height=36, format="rgb24").to_ndarray().astype(np.float32)
            if previous is not None:
                scores.append(float(np.abs(rgb-previous).mean()))
                times.append(seconds)
            previous = rgb
        if not scores:
            raise ValueError("素材不足两帧")
        duration = times[-1]+1/rate
        candidates = []
        for i, diff in enumerate(scores):
            local = scores[max(0,i-6):i]+scores[i+1:i+7]
            baseline = float(np.median(local)) if local else 0
            if diff >= max(20, baseline*3.2) and .22 < times[i] < duration-.22:
                candidates.append((diff-baseline,times[i]))
        cuts = []
        for _, at in sorted(candidates, reverse=True):
            if all(abs(at-other)>.25 for other in cuts):
                cuts.append(at)
        return dict(cuts=sorted(round(v,6) for v in cuts[:159]),duration=round(duration,6),fps=rate)
