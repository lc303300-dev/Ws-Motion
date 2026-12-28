"""Recognize 24 fps footage whose sample clock alternates 3 and 2 ticks at 60 Hz."""

from functools import lru_cache
from pathlib import Path

import av


def pts_24(seconds, frames, phase):
    """Map the logical 24 fps frame currently held to its physical PTS in seconds."""
    index = min(frames - 1, max(0, int((seconds + 1e-9) * 24)))
    return (index // 2 * 5 + index % 2 * phase) / 60


def cadence_24(path, stream):
    """Return the first interval in 60 Hz ticks, or zero for all other media.

    A 60 Hz time base or a near-24 average alone says nothing about cadence.
    Use the cheap stream fields to exclude ordinary video, then check every
    presentation timestamp. Decode order is different for B-frame sources.
    """
    if (stream.base_rate != 60 or not stream.time_base or not stream.duration
            or stream.start_time != 0 or not 9 <= stream.frames <= 14400
            or stream.codec_context.name != "h264"):
        return 0
    units = 1 / (stream.time_base * 60)
    if units.denominator != 1 or abs(stream.duration / units - stream.frames * 2.5) > 2:
        return 0
    path = Path(path)
    stamp = path.stat()
    return _phase(path, (stamp.st_size, stamp.st_mtime_ns, stamp.st_ino), stream.frames, units.numerator)


@lru_cache(maxsize=1024)
def _phase(path, stamp, frames, units):
    with av.open(str(path), options={"protocol_whitelist": "file", "analyzeduration": "1"}) as media:
        video = media.streams.video[0]
        seen = bytearray(frames)
        phase = 0
        for packet in media.demux(video):
            if not packet.size:
                continue
            if packet.pts is None or packet.is_corrupt:
                return 0
            pair, offset = divmod(packet.pts, 5 * units)
            index = 2 * pair
            if offset:
                if offset not in (2 * units, 3 * units) or phase and offset != phase * units:
                    return 0
                phase = offset // units
                index += 1
            if not 0 <= index < frames or seen[index]:
                return 0
            seen[index] = 1
    return phase if 0 not in seen else 0
