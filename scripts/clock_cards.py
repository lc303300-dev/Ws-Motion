"""Small H.264 fixture with a one-based frame number encoded as eight stripes."""

from fractions import Fraction

import av
import numpy as np


def clock_cards(path, frames, *, fps=24, phase=0, bframes=3, shift=None, gop=12):
    """phase=2 or 3 encodes 24 fps on a 60 Hz presentation clock."""
    rate = Fraction(60 if phase else fps).limit_denominator(1001)
    with av.open(str(path), "w") as container:
        stream = container.add_stream("libx264", rate=rate)
        stream.width, stream.height = 160, 96
        stream.options = {"crf": "11", "g": str(gop), "bf": str(bframes), "sc_threshold": "0"}
        if phase:
            stream.time_base = stream.codec_context.time_base = Fraction(1, 60)
        pixels = np.empty((96, 160, 3), dtype=np.uint8)
        for i in range(frames):
            for bit in range(8):
                pixels[:, 20 * bit:20 * (bit + 1), :] = 221 if (i + 1) & (1 << bit) else 22
            frame = av.VideoFrame.from_ndarray(pixels, format="rgb24")
            if phase:
                frame.time_base = Fraction(1, 60)
                frame.pts = (i // 2) * 5 + (phase if i % 2 else 0) + int(i == shift)
            container.mux(stream.encode(frame))
        container.mux(stream.encode())
    return path
