"""Stream frames to FFmpeg and publish the output atomically."""

import math
import os
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

from motionforge.export.audio_mix import audio_args
from motionforge.renderer.skia_engine import Renderer
from motionforge.schema import Project


FORMATS = {"mp4": ".mp4", "mov": ".mov", "webm": ".webm"}


def frame_count(duration, fps):
    return math.ceil(duration * fps - 1e-9)


def encoder_options(ext, bitrate_mbps, threads=4):
    scale709 = "scale=out_color_matrix=bt709:out_range=tv,format="
    if ext == ".mp4":
        rate = f"{bitrate_mbps:g}M"
        return ["-vf", scale709 + "yuv420p", "-c:v", "libx264", "-preset", "veryfast",
                "-threads:v", str(threads), "-b:v", rate, "-maxrate", rate, "-minrate", rate, "-bufsize", rate,
                "-x264-params", "nal-hrd=cbr:filler=1:vbv-init=1", "-movflags", "+faststart"]
    if ext == ".mov":
        return ["-vf", scale709 + "yuva444p10le", "-c:v", "prores_aw", "-threads:v", str(threads)]
    if ext == ".webm":
        return ["-vf", scale709 + "yuva420p", "-c:v", "libvpx-vp9", "-lossless", "1", "-b:v", "0",
                "-deadline", "realtime", "-cpu-used", "8", "-threads:v", str(min(8, threads + 2)),
                "-row-mt", "1", "-tile-columns", "2", "-lag-in-frames", "0", "-auto-alt-ref", "0"]
    raise ValueError(f"unsupported export extension: {ext}")


def render_project(project: Project, root: Path, output: Path, *, bitrate_mbps=25.0, progress=None, threads=None,
                   check_cancel=None):
    ext = output.suffix.lower()
    if ext not in FORMATS.values():
        raise ValueError(f"expected an output ending in {', '.join(FORMATS.values())}")
    if not math.isfinite(bitrate_mbps) or bitrate_mbps <= 0:
        raise ValueError("bitrate must be finite and greater than 0")
    alpha = ext != ".mp4"
    threads = threads or (6 if alpha else 4)
    width, height = project.meta.renderCanvas.width, project.meta.renderCanvas.height
    if ext != ".mov" and (width % 2 or height % 2):
        odd = ", ".join(f"{name}={value}" for name, value in (("width", width), ("height", height)) if value % 2)
        raise ValueError(f"{ext} requires even render canvas dimensions ({odd} is odd); "
                         f"run `motionforge canvas <project> --write` to normalise the render canvas")
    fps = project.meta.fps
    count = frame_count(project.meta.duration, fps)
    if count < 1:
        raise ValueError("duration has no output frames")
    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    partial = output.with_name(f".{output.stem}.{uuid.uuid4().hex}.tmp{ext}")
    more_inputs, mix = audio_args(project.audio, project.assets, root, count / fps, ext)
    args = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-filter_threads", str(threads),
            "-filter_complex_threads", str(threads), "-f", "rawvideo", "-pixel_format", "rgba", "-video_size",
            f"{width}x{height}", "-framerate", f"{fps:.12g}", "-i", "pipe:0", *more_inputs, "-map", "0:v:0",
            *mix, *encoder_options(ext, bitrate_mbps, threads), "-colorspace", "bt709", "-color_primaries", "bt709",
            "-color_trc", "bt709", str(partial)]
    started = time.perf_counter()
    try:
        with Renderer(project, root) as renderer, tempfile.TemporaryFile(
                dir=output.parent, mode="w+", encoding="utf-8", errors="replace") as log:
            # Raw RGBA must retain its byte values instead of passing through a text stream.
            process = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=log)
            try:
                for n in range(count):
                    process.stdin.write(renderer.rgba(n / fps, alpha=alpha))
                    if progress is not None:
                        progress(n + 1, count)
                process.stdin.close()
                if check_cancel is None:
                    process.wait(timeout=180)
                else:
                    deadline = time.monotonic() + 180
                    while process.poll() is None:
                        check_cancel()
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise subprocess.TimeoutExpired(args, 180)
                        try:
                            process.wait(timeout=min(.25, remaining))
                        except subprocess.TimeoutExpired:
                            continue
            except BrokenPipeError:
                process.wait(timeout=30)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()
                if not process.stdin.closed:
                    try:
                        process.stdin.close()
                    except BrokenPipeError:
                        pass
            if process.returncode or not partial.is_file() or not partial.stat().st_size:
                log.seek(0)
                raise RuntimeError(f"FFmpeg render failed ({process.returncode}): {log.read().strip()}")
        os.replace(partial, output)
    finally:
        partial.unlink(missing_ok=True)
    return {"output": str(output), "width": width, "height": height, "fps": fps, "frames": count,
            "alpha": alpha, "audio": bool(more_inputs), "seconds": round(time.perf_counter() - started, 3)}
