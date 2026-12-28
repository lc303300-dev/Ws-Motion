"""Collect confirmed 3:2 timestamp sources on a 24 fps clock without re-encoding."""

import hashlib
import struct
from fractions import Fraction

import av

from motionforge.core.cadence import cadence_24


def _packets(container, digests, cancel):
    for i, packet in enumerate(container.demux()):
        if not i % 64:
            cancel()
        if not packet.size:
            continue
        if packet.is_corrupt or packet.pts is None or packet.dts is None:
            raise ValueError("素材损坏或时间戳不完整，未调整帧率。")
        digest = digests[packet.stream.index]
        digest.update(struct.pack("<Q", packet.size))
        digest.update(packet)
        if packet.stream.type != "video":
            digest.update(struct.pack("<qqq", packet.pts, packet.dts, packet.duration or 0))
        yield packet


def align_24(source, dest, cancel=lambda: None):
    """Write only to a private staging path. Verify all copied packets before publication."""
    cancel()
    if dest.exists() or dest.is_symlink():
        raise FileExistsError(dest)
    with av.open(str(source), options={"protocol_whitelist": "file"}) as media:
        video = media.streams.video[0]
        if len(media.streams.video) != 1 or not cadence_24(source, video):
            raise ValueError("仅对逐帧验证了 24 帧节奏的单视频素材调整时间戳。")
        frames = video.frames
        original = [hashlib.sha256() for _ in media.streams]
        clocks = [(s.type, s.time_base) for s in media.streams if s.type != "video"]
        with av.open(str(dest), "w", format="mp4", options={"movflags": "+faststart"}) as result:
            streams = [result.add_stream_from_template(s) for s in media.streams]
            clock = Fraction(1, 24)
            streams[video.index].time_base = clock
            for packet in _packets(media, original, cancel):
                index = packet.stream.index
                if index == video.index:
                    packet.pts = round(packet.pts * packet.time_base * 24)
                    packet.dts = round(packet.dts * packet.time_base * 24)
                    packet.duration = 1
                    packet.time_base = clock
                packet.stream = streams[index]
                result.mux(packet)
    with av.open(str(dest)) as saved:
        video = saved.streams.video[0]
        if (video.average_rate != 24 or video.frames != frames or video.start_time != 0
                or len(saved.streams) != len(original)
                or [(s.type, s.time_base) for s in saved.streams if s.type != "video"] != clocks):
            raise ValueError("调整时间戳后帧数或音轨时钟不一致。")
        copies = [hashlib.sha256() for _ in saved.streams]
        seen = bytearray(frames)
        for packet in _packets(saved, copies, cancel):
            if packet.stream.index == video.index:
                at = packet.pts * video.time_base * 24
                if at.denominator != 1 or not 0 <= at < frames or seen[int(at)]:
                    raise ValueError("调整时间戳后出现重复或偏移。")
                seen[int(at)] = 1
        if 0 in seen or any(a.digest() != b.digest() for a, b in zip(original, copies)):
            raise ValueError("调整时间戳后压缩数据不一致。")
    cancel()
    return dest
