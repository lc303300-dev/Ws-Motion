"""Per-layer sequential video decode and file-backed low-latency proxies."""

import hashlib
import os
import shutil
import subprocess
import uuid
from collections import OrderedDict
from functools import lru_cache
from pathlib import Path

import av
import skia

from motionforge.io import replace_file, writer_lock
from motionforge.core.cadence import cadence_24, pts_24
from motionforge.core.raster_cache import cpu_image


ALPHA_FORMATS = ("yuva", "gbrap", "rgba", "bgra", "argb", "abgr", "ya", "ayuv")


def _stream_has_alpha(pix_fmt: str | None, metadata: dict) -> bool:
    return (bool(pix_fmt and pix_fmt.startswith(ALPHA_FORMATS))
            or metadata.get("alpha_mode", metadata.get("ALPHA_MODE")) == "1")


def stream_duration(container, stream):
    if stream.duration and stream.time_base:
        return float(stream.duration * stream.time_base)
    # WebM usually has a stream tag, while container duration includes Opus padding.
    tag = stream.metadata.get("DURATION")
    if tag:
        try:
            h, m, s = tag.split(":")
            return int(h) * 3600 + int(m) * 60 + float(s)
        except ValueError:
            pass
    return (container.duration or 0) / av.time_base


def _alpha_decoder(stream):
    if _stream_has_alpha(stream.pix_fmt, stream.metadata):
        return {"vp9": "libvpx-vp9", "vp8": "libvpx"}.get(stream.codec_context.name)
    return None


def decode_video(container, stream):
    """FFmpeg's native VP8/9 decoders silently discard the WebM alpha plane."""
    decoder = _alpha_decoder(stream)
    if not decoder:
        yield from container.decode(stream)
        return
    codec = av.CodecContext.create(decoder, "r")
    codec.thread_count = stream.codec_context.thread_count
    for packet in container.demux(stream):
        for frame in codec.decode(packet):
            # libvpx exposes keyframe information on the packet only.
            if packet.is_keyframe:
                frame.key_frame = True
            yield frame


def probe_video_size(source: Path) -> tuple[int, int] | None:
    """Return the native (width, height) of the first video stream, if available."""
    return probe_video_metadata(source)[0]


def probe_video_metadata(source: Path) -> tuple[tuple[int, int] | None, float | None]:
    """Read dimensions and the usable video span together, without decoding."""
    return video_clock(source)[:2]


def video_clock(source: Path) -> tuple[tuple[int, int] | None, float | None, float]:
    """The same dimensions, span and effective rate used by the timeline decoder."""
    return video_details(source)[:3]


def video_details(source: Path):
    """Include the verified 60 Hz phase needed to seek an unmodified source in HTML media."""
    source = Path(source)
    info = source.stat()
    return _metadata(source, (info.st_size, info.st_mtime_ns, info.st_ino))


@lru_cache(maxsize=1024)
def _metadata(source, stamp):
    with av.open(str(source), options={"protocol_whitelist": "file"}) as container:
        stream = container.streams.video[0]
        width = stream.codec_context.width or stream.width
        height = stream.codec_context.height or stream.height
        duration = stream_duration(container, stream)
        rate = float(stream.average_rate or 30)
        cadence = cadence_24(source, stream)
        if cadence:
            rate, duration = 24.0, stream.frames / 24
    size = (width, height) if width > 0 and height > 0 else None
    return size, duration if duration > 0 else None, rate, cadence


def _has_alpha(source: Path) -> bool:
    with av.open(str(source)) as container:
        stream = container.streams.video[0]
        return _stream_has_alpha(stream.pix_fmt, stream.metadata)


class VideoClip:
    @staticmethod
    def _open_container(path):
        return av.open(str(path), options={"protocol_whitelist": "file"})

    def __init__(self, path: Path, *, random_access=False, cache_size=0, max_edge=None, interactive=False,
                 cpu_raster=False):
        self.container = self._open_container(path)
        if not self.container.streams.video:
            self.container.close()
            raise ValueError("media contains no video stream")
        self.stream = self.container.streams.video[0]
        codec = self.stream.codec_context
        # Most camera and proxy H.264 frames contain one slice. Slice-only
        # decoding then serializes an entire GOP on each scrub.
        interframe = codec.name in {"hevc", "h264"}
        self.stream.thread_type = "AUTO" if interframe or not random_access else "SLICE"
        codec.thread_count = min(8 if interactive and interframe else 4, os.cpu_count() or 4)
        self.cpu_raster = cpu_raster
        self.converter = av.video.reformatter.VideoReformatter()
        self.origin = (self.stream.start_time or 0) * float(self.stream.time_base)
        self.duration = stream_duration(self.container, self.stream)
        self.cadence = cadence_24(path, self.stream)
        self.decoder = decode_video(self.container, self.stream)
        self.pts_tolerance = min(.0005, float(self.stream.time_base) / 2) + 1e-7
        self.current = None
        self.next = None
        self.opaque = bool(self.stream.pix_fmt) and not _stream_has_alpha(self.stream.pix_fmt, self.stream.metadata)
        self.previous_time = None
        self.cached_frame = None
        self.cached_image = None
        self.cache = OrderedDict()
        self.cache_size = cache_size
        self.cache_bytes = 0
        self.rate = float(self.stream.average_rate or 30)
        if self.cadence:
            self.rate, self.duration = 24.0, self.stream.frames / 24
            self.pts_tolerance = 1e-9
        self.max_edge = max_edge
        self.frame_size = None

    def close(self):
        self.decoder.close()
        self.container.close()
        self.cache.clear()
        self.cache_bytes = 0
        self.current = self.next = self.cached_frame = self.cached_image = None

    def time(self, frame):
        actual = float(frame.pts * frame.time_base) - self.origin if frame.pts is not None else 0.0
        return round(actual * 24) / 24 if self.cadence else actual

    def _seek_ahead(self, seconds, previous, timestamp):
        """Keep a live decoder when seeking would replay the same GOP."""
        if self.current is None or seconds - previous > 12:
            return True
        if self.next is None:
            return False
        entries = self.stream.index_entries
        if not self.stream.frames or len(entries) != self.stream.frames or self.current.pts is None:
            return True
        # MP4 indexes can use DTS. Estimate the reordering delay from the
        # first keyframe. This only informs cost, never frame selection.
        lead = max(0, (self.stream.start_time or 0) - entries[0].timestamp)
        key = entries.search_timestamp(timestamp - lead)
        return key < 0 or entries[key].timestamp > self.current.pts

    def picture(self, seconds, *, intra=False):
        """Return the held video frame without allocating a full-size raster."""
        # Exact frame selection keeps variable-rate sources aligned with their proxy.
        # A worker's first frame can be minutes into a clip. Start at the
        # preceding keyframe, then use the same PTS walk as a subsequent seek.
        previous = self.previous_time if self.previous_time is not None else 0
        rewind = seconds < previous - 1e-7
        if rewind or seconds - previous > (1.5 / self.rate if intra else .45):
            seek = pts_24(seconds, self.stream.frames, self.cadence) if self.cadence else seconds
            timestamp = int((seek + self.origin) / self.stream.time_base + 1e-7)
            if rewind or self._seek_ahead(seconds, previous, timestamp):
                self.decoder.close()
                self.container.seek(timestamp, stream=self.stream, backward=True, any_frame=False)
                self.decoder = decode_video(self.container, self.stream)
                self.current = None
        if self.current is None:
            self.next = next(self.decoder, None)
            if self.next is not None:
                self.opaque = not _stream_has_alpha(self.next.format.name, self.stream.metadata)
        while self.next is not None and (self.current is None or self.time(self.next) <= seconds + self.pts_tolerance):
            self.current, self.next = self.next, next(self.decoder, None)
        self.previous_time = seconds
        if self.current is None:
            raise ValueError("video contains no decodable frame")
        return self.current

    def at(self, seconds):
        key = seconds = max(0, seconds)
        if seconds == self.previous_time and self.cached_frame is self.current and self.cached_image is not None:
            self.frame_size = self.cached_frame.width, self.cached_frame.height
            return self.cached_image
        if key in self.cache:
            self.cache.move_to_end(key)
            image, self.frame_size, _ = self.cache[key]
            return image
        self.picture(seconds)
        if self.current is not self.cached_frame:
            # Some decoded widths retain FFmpeg's padded row stride.
            width, height = self.current.width, self.current.height
            scale = min(1, self.max_edge / max(width, height)) if self.max_edge else 1
            # Decode straight to BGRA: the raster canvas draws in BGRA, and an
            # RGBA source image makes every blit pay a per-pixel channel swap
            # (measured 76ms per full-frame video draw vs ~7ms when formats match).
            frame = self.converter.reformat(self.current, format="bgra", width=max(1, round(width * scale)),
                                            height=max(1, round(height * scale)))
            plane = frame.planes[0]
            info = skia.ImageInfo.Make(frame.width, frame.height, skia.kBGRA_8888_ColorType,
                                       skia.kOpaque_AlphaType if self.opaque else skia.kUnpremul_AlphaType)
            if self.cpu_raster:
                self.cached_image = cpu_image(info, plane, plane.line_size)
            else:
                self.cached_image = skia.Image.MakeRasterCopy(skia.Pixmap(info, plane, plane.line_size))
            self.cached_bytes = plane.line_size * frame.height
            self.cached_frame = self.current
        self.frame_size = self.current.width, self.current.height
        if self.cache_size:
            self.cache[key] = self.cached_image, self.frame_size, self.cached_bytes
            self.cache_bytes += self.cached_bytes
            while len(self.cache) > self.cache_size or self.cache_bytes > 64 * 1024**2:
                self.cache_bytes -= self.cache.popitem(last=False)[1][2]
        return self.cached_image


def needs_web_proxy(source: Path) -> bool:
    if source.suffix.lower() not in {".mp4", ".m4v", ".webm"}:
        return True
    with av.open(str(source)) as container:
        stream = container.streams.video[0]
        # HEVC Main10 in an MP4 container is not universally decodable by WebCodecs.
        if source.suffix.lower() == ".webm" and stream.codec_context.name in {"vp8", "vp9"}:
            return False
        return stream.codec_context.name == "hevc" or _stream_has_alpha(stream.pix_fmt, stream.metadata)


def native_preview(source: Path) -> bool:
    """Skip downscaling only for small, browser-ready formats."""
    suffix = source.suffix.lower()
    if suffix not in {".mp4", ".m4v", ".webm"}:
        return False
    with av.open(str(source), options={"protocol_whitelist": "file"}) as container:
        stream = container.streams.video[0]
        if not 0 < max(stream.width, stream.height) <= 960:
            return False
        if suffix == ".webm":
            return stream.codec_context.name in {"vp8", "vp9"}
        return (stream.codec_context.name == "h264" and stream.pix_fmt in {"yuv420p", "yuvj420p"}
                and not _stream_has_alpha(stream.pix_fmt, stream.metadata))


def proxy_target(source, directory, *, alpha=False):
    """Recognize existing proxy libraries without transcoding the entire project again."""
    stat = source.stat()
    prefix, suffix = ("alpha-webm:", ".alpha.webm") if alpha else ("", ".mp4")
    if alpha and source.suffix.lower() == ".webm":
        prefix = "alpha-webm-vpx:"
    key = f"{prefix}{source.resolve()}:{stat.st_size}:{stat.st_mtime_ns}"
    current = directory / (hashlib.sha256(f"{key}:{stat.st_ino}".encode("utf-8")).hexdigest()[:24] + suffix)
    if current.is_file():
        return current
    old = directory / (hashlib.sha256(key.encode("utf-8")).hexdigest()[:24] + suffix)
    if old.is_file() and old.stat().st_mtime_ns >= max(stat.st_mtime_ns, stat.st_ctime_ns):
        return old
    return current


BACKGROUND_PROXY_BYTES = 1024**3
PROXY_RESERVE_BYTES = 2 * 1024**3


class ProxyBudgetExceeded(RuntimeError):
    """Do not publish partial media or retry an oversized background job."""


def _proxy_room(directory, background):
    room = shutil.disk_usage(directory).free - PROXY_RESERVE_BYTES
    if background:
        with os.scandir(directory) as entries:
            used = sum(e.stat(follow_symlinks=False).st_size for e in entries
                       if e.name.endswith((".mp4", ".webm")) and e.is_file(follow_symlinks=False))
        room = min(room, BACKGROUND_PROXY_BYTES - used)
    return room


def _encode_proxy(args, temporary, path, background):
    directory = path.parent
    limit = _proxy_room(directory, background)
    if limit <= 0:
        raise ProxyBudgetExceeded
    try:
        # FFmpeg can exit successfully at -fs. Never publish that truncated clip.
        subprocess.run([*args, "-fs", str(limit), str(temporary)], check=True,
                       capture_output=True, encoding="utf-8", errors="replace")
        size = temporary.stat().st_size
        if not 0 < size < limit:
            raise ProxyBudgetExceeded
        # Count in-flight files too. Other versions/processes may have finished
        # since the initial estimate, so recheck before publishing.
        with writer_lock(directory / "publish.lock"):
            if _proxy_room(directory, background) < 0:
                raise ProxyBudgetExceeded
            replace_file(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return path


def generate_proxy(source: Path, directory: Path, *, background=False):
    """Resize the long edge to at most 960 px and preserve the input timeline.

    Alpha-channel sources skip H.264 proxy generation because yuv420p drops alpha.
    """
    path = proxy_target(source, directory)
    if path.is_file():
        return path
    if _has_alpha(source):
        return None
    directory.mkdir(parents=True, exist_ok=True)
    temporary = directory / f"{path.stem}.{uuid.uuid4().hex}.tmp.mp4"
    scale = "scale=w='if(gte(iw,ih),min(iw,960),-2)':h='if(gte(iw,ih),-2,min(ih,960))',scale=trunc(iw/2)*2:trunc(ih/2)*2"
    args = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(source), "-map", "0:v:0", "-an",
            "-vf", scale, "-fps_mode", "passthrough", "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-g", "6", "-bf", "0", "-crf", "22", "-preset", "veryfast", "-threads", "3",
            "-movflags", "+faststart"]
    return _encode_proxy(args, temporary, path, background)


def generate_alpha_web_proxy(source: Path, directory: Path, *, background=False) -> Path | None:
    """Encode an alpha-channel video as VP9 WebM (yuva420p) for browser GPU preview."""
    path = proxy_target(source, directory, alpha=True)
    if path.is_file():
        return path
    with av.open(str(source)) as container:
        stream = container.streams.video[0]
        if not _stream_has_alpha(stream.pix_fmt, stream.metadata):
            return None
        codec = _alpha_decoder(stream)
        if codec and source.suffix.lower() == ".webm" and max(stream.width, stream.height) <= 960:
            return source
    directory.mkdir(parents=True, exist_ok=True)
    temporary = directory / f"{path.stem}.{uuid.uuid4().hex}.tmp.webm"
    scale = (
        "scale=w='if(gte(iw,ih),min(iw,960),-2)':h='if(gte(iw,ih),-2,min(ih,960))',"
        "scale=trunc(iw/2)*2:trunc(ih/2)*2,format=yuva420p"
    )
    args = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        *(["-c:v", codec] if codec else []),
        "-i", str(source), "-map", "0:v:0", "-an",
        "-vf", scale, "-fps_mode", "passthrough",
        "-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p",
        "-auto-alt-ref", "0", "-g", "1", "-crf", "24", "-b:v", "0",
        "-deadline", "realtime", "-cpu-used", "5", "-threads", "4",
    ]
    return _encode_proxy(args, temporary, path, background)
