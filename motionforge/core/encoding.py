"""Random-access policy shared by delivery files and Studio playback media."""
import os
import struct
from pathlib import Path


def seek_interval(fps):
    """Bound decoding after a seek to roughly half a second, at most 30 frames."""
    return max(1, min(30, round(float(fps) / 2)))


def mp4_options(fps):
    return ["-g", str(seek_interval(fps)), "-flags", "+cgop", "-movflags", "+faststart"]


def sdr_yuv(pixel_format, *, transfer="bt709", square_pixels=True):
    """Convert full-range RGB, then set both the matrix and frame-level SDR tags."""
    # Some FFmpeg encoders take color metadata from the filter outputs,
    # discarding -color_trc and -color_primaries passed on the command line.
    sar = "setsar=1," if square_pixels else ""
    return (f"scale=out_color_matrix=bt709:out_range=tv,format={pixel_format},{sar}"
            f"setparams=range=tv:colorspace=bt709:color_primaries=bt709:color_trc={transfer}")


def fast_start(path: Path):
    """Read only top-level MP4 headers, including extended (64-bit) boxes."""
    with path.open("rb") as file:
        size = os.fstat(file.fileno()).st_size
        while file.tell() + 8 <= size:
            start = file.tell()
            length, tag = struct.unpack(">I4s", file.read(8))
            if tag == b"mdat":
                return False
            header = 8
            if length == 1:
                if file.tell() + 8 > size:
                    return False
                length, = struct.unpack(">Q", file.read(8))
                header = 16
            if length < header or start + length > size:
                return False
            if tag == b"moov":
                return True
            file.seek(start + length)
    return False
