"""Per-layer sequential video decode and file-backed low-latency proxies."""

import hashlib
import os
import subprocess
import uuid
from collections import OrderedDict
from pathlib import Path

import av
import skia


ALPHA_FORMATS = ("yuva", "gbrap", "rgba", "bgra", "argb", "abgr", "ya", "ayuv")


def _stream_has_alpha(pix_fmt: str | None, metadata: dict) -> bool:
    return bool(pix_fmt and pix_fmt.startswith(ALPHA_FORMATS)) or metadata.get("alpha_mode") == "1"


def probe_video_size(source: Path) -> tuple[int, int] | None:
    """Return the native (width, height) of the first video stream, if available."""
    return probe_video_metadata(source)[0]


def probe_video_metadata(source: Path) -> tuple[tuple[int, int] | None, float | None]:
    """Read dimensions and the usable video span together, without decoding."""
    with av.open(str(source)) as container:
        stream = container.streams.video[0]
        width = stream.codec_context.width or stream.width
        height = stream.codec_context.height or stream.height
        duration = (float(stream.duration * stream.time_base) if stream.duration and stream.time_base
                    else (container.duration or 0) / av.time_base)
    size = (width, height) if width > 0 and height > 0 else None
    return size, duration if duration > 0 else None


def _has_alpha(source: Path) -> bool:
    with av.open(str(source)) as container:
        stream = container.streams.video[0]
        return _stream_has_alpha(stream.pix_fmt, stream.metadata)


class VideoClip:
    def __init__(self, path: Path, *, random_access=False, cache_size=0, max_edge=None, interactive=False):
        self.container = av.open(str(path))
        self.stream = self.container.streams.video[0]
        codec = self.stream.codec_context
        # A seek into a long GOP may decode hundreds of reference frames.
        # Let an interactive original-source decoder use the CPU on its own.
        parallel = interactive and codec.name in {"hevc", "h264"}
        self.stream.thread_type = "SLICE" if random_access and not parallel else "AUTO"
        codec.thread_count = min(12, os.cpu_count() or 4) if parallel else 4
        self.origin = (self.stream.start_time or 0) * float(self.stream.time_base)
        self.duration = ((self.stream.duration * float(self.stream.time_base)) if self.stream.duration
                         else (self.container.duration or 0) / 1_000_000)
        self.decoder = iter(self.container.decode(self.stream))
        self.current = None
        self.next = None
        self.opaque = bool(self.stream.pix_fmt) and not _stream_has_alpha(self.stream.pix_fmt, self.stream.metadata)
        self.previous_time = None
        self.cached_frame = None
        self.cached_image = None
        self.cache = OrderedDict()
        self.cache_size = cache_size
        self.rate = float(self.stream.average_rate or 30)
        self.max_edge = max_edge
        self.frame_size = None

    def close(self):
        self.decoder.close()
        self.container.close()

    def time(self, frame):
        return float(frame.pts * frame.time_base) - self.origin if frame.pts is not None else 0.0

    def at(self, seconds):
        seconds = max(0, seconds)
        key = round(seconds, 6)
        if key in self.cache:
            self.cache.move_to_end(key)
            return self.cache[key]
        # Exact frame selection keeps variable-rate sources aligned with their proxy.
        # A worker's first frame can be minutes into a clip. Start at the
        # preceding keyframe, then use the same PTS walk as a subsequent seek.
        previous = self.previous_time if self.previous_time is not None else 0
        if seconds < previous - 1e-7 or seconds - previous > .45:
            self.decoder.close()
            self.container.seek(int((seconds + self.origin) / self.stream.time_base), stream=self.stream,
                                backward=True, any_frame=False)
            self.decoder = iter(self.container.decode(self.stream))
            self.current = None
        if self.current is None:
            self.next = next(self.decoder, None)
            if self.next is not None:
                self.opaque = not _stream_has_alpha(self.next.format.name, self.stream.metadata)
        while self.next is not None and (self.current is None or self.time(self.next) <= seconds + 1e-7):
            self.current, self.next = self.next, next(self.decoder, None)
        self.previous_time = seconds
        if self.current is None:
            raise ValueError("video contains no decodable frame")
        if self.current is not self.cached_frame:
            # Some decoded widths retain FFmpeg's padded row stride.
            width, height = self.current.width, self.current.height
            self.frame_size = width, height
            scale = min(1, self.max_edge / max(width, height)) if self.max_edge else 1
            # Decode straight to BGRA: the raster canvas draws in BGRA, and an
            # RGBA source image makes every blit pay a per-pixel channel swap
            # (measured 76ms per full-frame video draw vs ~7ms when formats match).
            frame = self.current.reformat(format="bgra", width=max(1, round(width * scale)),
                                          height=max(1, round(height * scale)))
            plane = frame.planes[0]
            info = skia.ImageInfo.Make(frame.width, frame.height, skia.kBGRA_8888_ColorType,
                                       skia.kOpaque_AlphaType if self.opaque else skia.kUnpremul_AlphaType)
            # Consume padded FFmpeg rows directly. One owned copy lets the
            # decoder recycle its frame without invalidating cached images.
            self.cached_image = skia.Image.MakeRasterCopy(skia.Pixmap(info, plane, plane.line_size))
            self.cached_frame = self.current
        if self.cache_size:
            self.cache[key] = self.cached_image
            if len(self.cache) > self.cache_size:
                self.cache.popitem(last=False)
        return self.cached_image


def needs_web_proxy(source: Path) -> bool:
    if source.suffix.lower() not in {".mp4", ".m4v", ".webm"}:
        return True
    with av.open(str(source)) as container:
        stream = container.streams.video[0]
        # HEVC Main10 in an MP4 container is not universally decodable by WebCodecs.
        return stream.codec_context.name == "hevc" or _stream_has_alpha(stream.pix_fmt, stream.metadata)


def generate_proxy(source: Path, directory: Path):
    """Resize the long edge to at most 960 px and preserve the input timeline.

    Alpha-channel sources skip H.264 proxy generation because yuv420p drops alpha.
    """
    if _has_alpha(source):
        return None
    stat = source.stat()
    digest = hashlib.sha256(f"{source.resolve()}:{stat.st_size}:{stat.st_mtime_ns}".encode("utf-8")).hexdigest()[:24]
    path = directory / (digest + ".mp4")
    if path.is_file():
        return path
    directory.mkdir(parents=True, exist_ok=True)
    temporary = directory / f"{digest}.{uuid.uuid4().hex}.tmp.mp4"
    scale = "scale=w='if(gte(iw,ih),min(iw,960),-2)':h='if(gte(iw,ih),-2,min(ih,960))',scale=trunc(iw/2)*2:trunc(ih/2)*2"
    args = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(source), "-map", "0:v:0", "-an",
            "-vf", scale, "-fps_mode", "passthrough", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-g", "1",
            "-crf", "22", "-preset", "ultrafast", "-threads", "3", str(temporary)]
    try:
        subprocess.run(args, check=True, capture_output=True, encoding="utf-8", errors="replace")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return path


def generate_alpha_web_proxy(source: Path, directory: Path) -> Path | None:
    """Encode an alpha-channel video as VP9 WebM (yuva420p) for browser GPU preview."""
    if not _has_alpha(source):
        return None
    stat = source.stat()
    digest = hashlib.sha256(
        f"alpha-webm:{source.resolve()}:{stat.st_size}:{stat.st_mtime_ns}".encode("utf-8")
    ).hexdigest()[:24]
    path = directory / f"{digest}.alpha.webm"
    if path.is_file():
        return path
    directory.mkdir(parents=True, exist_ok=True)
    temporary = directory / f"{digest}.{uuid.uuid4().hex}.tmp.webm"
    scale = (
        "scale=w='if(gte(iw,ih),min(iw,960),-2)':h='if(gte(iw,ih),-2,min(ih,960))',"
        "scale=trunc(iw/2)*2:trunc(ih/2)*2,format=yuva420p"
    )
    args = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(source), "-map", "0:v:0", "-an",
        "-vf", scale, "-fps_mode", "passthrough",
        "-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p",
        "-auto-alt-ref", "0", "-g", "1", "-crf", "24", "-b:v", "0",
        "-deadline", "realtime", "-cpu-used", "5", "-threads", "4",
        str(temporary),
    ]
    try:
        subprocess.run(args, check=True, capture_output=True, encoding="utf-8", errors="replace")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return path
