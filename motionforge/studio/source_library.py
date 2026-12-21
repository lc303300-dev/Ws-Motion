"""Task-local source root. No browser-supplied filesystem paths or clip-derived entries."""

import hashlib
import io
import json
import math
import subprocess
from functools import lru_cache
from pathlib import Path
from threading import BoundedSemaphore

import av
from PIL import Image
from motionforge.studio.media_import import FORMATS

_video = FORMATS["video"] | {".mxf", ".mts"}
_images = FORMATS["image"] | {".tiff"}
_audio = FORMATS["audio"]
_decoders = BoundedSemaphore(2)


def files(spec):
    from .source_bin import imported, read
    local = imported(spec, read(spec))
    try:
        return {**original_files(spec), **local}
    except FileNotFoundError:
        if not local:
            raise
        return local


def original_files(spec):
    config = spec.parent.parent / "02-work" / "source-library.json"
    if not config.is_file():
        return {}
    base = json.loads(config.read_text(encoding="utf-8"))["root"]
    if not isinstance(base, str) or not Path(base).is_absolute():
        raise ValueError("Expected absolute source directory")
    root = Path(base).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Source directory unavailable")
    result = {}
    for path in sorted(root.rglob("*")):
        ext = path.suffix.lower()
        if ext not in _video | _images | _audio or not path.is_file() or not path.resolve().is_relative_to(root):
            continue
        rel = path.relative_to(root).as_posix()
        key = hashlib.sha256(str(path).encode("utf-8")).hexdigest()[:24]
        kind = "image" if ext in _images else "audio" if ext in _audio else "video"
        result[key] = (path, rel, kind)
    return result


@lru_cache(maxsize=512)
def metadata(path, kind, stamp):
    if kind == "image":
        return {}
    with av.open(str(path), options={"protocol_whitelist": "file"}) as media:
        stream = (media.streams.video if kind == "video" else media.streams.audio)[0]
        duration = float(stream.duration * stream.time_base) if stream.duration else media.duration / av.time_base
        fps = float(stream.average_rate or 25) if kind == "video" else 0
        return dict(duration=duration, fps=fps)


def inventory(spec):
    rows = []
    for key, (path, rel, kind) in files(spec).items():
        row = dict(id=key, name=path.name, relative=rel, kind=kind)
        try:
            stamp = path.stat().st_mtime_ns
            row.update(metadata(path, kind, stamp), stamp=str(stamp))
        except (OSError, ValueError, IndexError, ArithmeticError, TypeError, av.error.FFmpegError):
            row["unavailable"] = True
        rows.append(row)
    return rows


def preview(path, time):
    """Short in-memory source proxies for 10-bit camera codecs unsupported by browsers."""
    if not math.isfinite(time) or time < 0:
        raise ValueError
    with _decoders:
        cmd = ["ffmpeg", "-nostdin", "-v", "error", "-protocol_whitelist", "file,pipe",
               "-ss", str(time), "-threads", "3", "-i", str(path), "-t", "8",
               "-map", "0:v:0", "-map", "0:a:0?", "-vf", "fps=25,scale=768:-2",
               "-c:v", "libx264", "-threads", "3", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
               "-c:a", "aac", "-ac", "2", "-movflags", "frag_keyframe+empty_moov", "-f", "mp4", "pipe:1"]
        try:
            return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True,
                                  timeout=25, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        except subprocess.SubprocessError as error:
            raise ValueError("Preview unavailable") from error


@lru_cache(maxsize=64)
def frame(path, kind, stamp, time, thumb):
    with _decoders:
        width = 288 if thumb else 1080
        if kind == "image":
            with Image.open(path) as image:
                image.thumbnail((width, width))
                rgb = image.convert("RGB")
        else:
            if kind != "video" or not math.isfinite(time) or time < 0:
                raise ValueError
            with av.open(str(path), options={"protocol_whitelist": "file"}) as media:
                stream = media.streams.video[0]
                stream.codec_context.thread_count = 2
                target = (stream.start_time or 0) + round(time / stream.time_base)
                media.seek(target, stream=stream)
                for picture in media.decode(stream):
                    if picture.pts is not None and picture.pts >= target:
                        break
                else:
                    raise ValueError("No frame")
                scale = min(width / max(picture.width, picture.height), 1)
                rgb = picture.reformat(width=max(1, round(picture.width * scale)),
                                       height=max(1, round(picture.height * scale)), format="rgb24").to_image()
        output = io.BytesIO()
        rgb.save(output, "JPEG", quality=84 if thumb else 93)
        return output.getvalue()

