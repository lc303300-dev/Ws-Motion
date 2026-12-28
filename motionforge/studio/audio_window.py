"""Bounded, sample-exact reads of long mono/stereo PCM tracks for Web Audio."""
from dataclasses import dataclass
from functools import lru_cache
import struct

from motionforge.schema.project import resolve_asset
from motionforge.studio.media_cache import file_stamp, media_token


# Decode a little past the joining sample at both ends so browser sample-rate
# conversion sees the surrounding waveform, not padding at a file boundary.
_SECONDS = 8
_PCM_GUID = bytes.fromhex("01000000 0000 1000 8000 00aa00389b71")


@dataclass(frozen=True)
class _PCM:
    offset: int
    samples: int
    rate: int
    channels: int
    width: int

    @property
    def guard(self):
        return self.rate // 50

    def block(self, source, number):
        step = _SECONDS * self.rate
        start = number * step
        if start < 0 or start >= self.samples:
            raise ValueError("Outside audio")
        first = max(0, start - self.guard)
        last = min(self.samples, start + step + self.guard)
        stride = self.width * self.channels
        size = (last - first) * stride
        data = bytearray(44 + size + size % 2)
        struct.pack_into("<4sI8sIHHIIHH4sI", data, 0, b"RIFF", len(data) - 8, b"WAVEfmt ", 16, 1,
                         self.channels, self.rate, self.rate * stride, stride, self.width * 8, b"data", size)
        with source.open("rb") as stream:
            stream.seek(self.offset + first * stride)
            if stream.readinto(memoryview(data)[44:44 + size]) != size:
                raise ValueError("Incomplete audio")
        return memoryview(data)


@lru_cache(maxsize=256)
def _layout(root, src, token):
    """Accept only contiguous little-endian PCM. Other formats keep their normal media URL."""
    if not token or not src.lower().endswith(".wav"):
        return None
    try:
        source = resolve_asset(root, src)
        stamp = file_stamp(source)
        if token != media_token(src, stamp):
            return None
        with source.open("rb") as stream:
            tag, length, kind = struct.unpack("<4sI4s", stream.read(12))
            if tag != b"RIFF" or kind != b"WAVE" or length + 8 > stamp[0]:
                return None
            fmt = None
            for _ in range(64):
                chunk, size = struct.unpack("<4sI", stream.read(8))
                offset = stream.tell()
                if offset + size > length + 8:
                    return None
                if chunk == b"fmt ":
                    header = stream.read(min(size, 40))
                    codec, channels, rate, _, stride, bits = struct.unpack_from("<HHIIHH", header)
                    if codec == 0xFFFE and header[24:40] == _PCM_GUID:
                        codec = 1
                    if (codec != 1 or channels not in (1, 2) or not 8000 <= rate <= 96000
                            or bits not in (16, 24, 32) or stride * 8 != channels * bits):
                        return None
                    fmt = rate, channels, bits // 8
                elif chunk == b"data" and fmt:
                    samples = size // stride
                    if samples > rate * (_SECONDS + 2) and not size % stride:
                        return _PCM(offset, samples, *fmt)
                    return None
                stream.seek(offset + size + size % 2)
    except (OSError, ValueError, struct.error):
        return None
    return None


def describe(root, src, token):
    if layout := _layout(root, src, token):
        return dict(seconds=_SECONDS, guard=layout.guard / layout.rate, duration=layout.samples / layout.rate)
    return None


def read(root, src, token, number):
    layout = _layout(root, src, token)
    if not layout:
        raise ValueError("Not a supported audio track")
    source = resolve_asset(root, src)
    stamp = file_stamp(source)
    if token != media_token(src, stamp):
        raise ValueError("Audio changed")
    block = layout.block(source, number)
    if file_stamp(source) != stamp:
        raise ValueError("Audio changed")
    return block
