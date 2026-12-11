"""Stream frames to FFmpeg and publish the output atomically."""

import math
import os
import subprocess
import tempfile
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path
from queue import SimpleQueue
from threading import Lock

from motionforge.export.audio_mix import audio_args
from motionforge.renderer.skia_engine import Renderer
from motionforge.schema import Project


FORMATS = {"mp4": ".mp4", "mov": ".mov", "webm": ".webm"}


def frame_count(duration, fps):
    return math.ceil(duration * fps - 1e-9)


@lru_cache(maxsize=1)
def _nvenc_available() -> bool:
    try:
        probe = subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
             "-i", "color=c=black:s=64x64:d=0.1", "-frames:v", "1",
             "-c:v", "h264_nvenc", "-f", "null", "-"],
            capture_output=True, timeout=5,
        )
        return probe.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def encoder_options(ext, bitrate_mbps, threads=4, *, use_nvenc=None):
    scale709 = "scale=out_color_matrix=bt709:out_range=tv,format="
    if ext == ".mp4":
        rate = f"{bitrate_mbps:g}M"
        nvenc = _nvenc_available() if use_nvenc is None else use_nvenc
        if nvenc:
            return ["-vf", scale709 + "yuv420p", "-c:v", "h264_nvenc", "-preset", "p4", "-rc", "cbr",
                    "-b:v", rate, "-maxrate", rate, "-minrate", rate, "-bufsize", rate, "-movflags", "+faststart"]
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
                   check_cancel=None, use_nvenc=None):
    ext = output.suffix.lower()
    if ext not in FORMATS.values():
        raise ValueError(f"expected an output ending in {', '.join(FORMATS.values())}")
    if not math.isfinite(bitrate_mbps) or bitrate_mbps <= 0:
        raise ValueError("bitrate must be finite and greater than 0")
    alpha = ext != ".mp4"
    cpu = os.cpu_count() or 4
    threads = threads or (min(12, max(6, cpu)) if alpha else min(12, cpu))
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
            *mix, *encoder_options(ext, bitrate_mbps, threads, use_nvenc=use_nvenc), "-colorspace", "bt709",
            "-color_primaries", "bt709", "-color_trc", "bt709", str(partial)]
    started = time.perf_counter()
    render_workers = min(6, max(2, cpu // 2)) if count >= 16 else 1
    chunk_frames = 12 if width * height > 2_500_000 else 24
    worker_slots = [[Lock(), None] for _ in range(render_workers)]
    free_slots = SimpleQueue()
    for slot_idx in range(render_workers):
        free_slots.put(slot_idx)
    try:
        with tempfile.TemporaryFile(dir=output.parent, mode="w+", encoding="utf-8", errors="replace") as log:
            # Raw RGBA must retain its byte values instead of passing through a text stream.
            process = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=log)
            try:
                if render_workers == 1:
                    with Renderer(project, root) as renderer:
                        for n in range(count):
                            if check_cancel is not None:
                                check_cancel()
                            process.stdin.write(renderer.rgba(n / fps, alpha=alpha))
                            if progress is not None:
                                progress(n + 1, count)
                else:
                    def render_chunk(start_f, stop_f):
                        slot_idx = free_slots.get()
                        try:
                            slot_lock, r = worker_slots[slot_idx]
                            with slot_lock:
                                if r is None:
                                    r = Renderer(project, root)
                                    worker_slots[slot_idx][1] = r
                                return [bytes(r.rgba(i / fps, alpha=alpha)) for i in range(start_f, stop_f)]
                        finally:
                            free_slots.put(slot_idx)

                    chunks = [(s, min(count, s + chunk_frames)) for s in range(0, count, chunk_frames)]
                    max_in_flight = render_workers + 2
                    written = 0
                    with ThreadPoolExecutor(max_workers=render_workers, thread_name_prefix="mf-export") as pool:
                        pending = {}
                        next_submit = 0
                        while next_submit < len(chunks) and len(pending) < max_in_flight:
                            s, e = chunks[next_submit]
                            pending[next_submit] = pool.submit(render_chunk, s, e)
                            next_submit += 1
                        for idx in range(len(chunks)):
                            if check_cancel is not None:
                                check_cancel()
                            frames = pending.pop(idx).result()
                            if next_submit < len(chunks):
                                s, e = chunks[next_submit]
                                pending[next_submit] = pool.submit(render_chunk, s, e)
                                next_submit += 1
                            for raw in frames:
                                if check_cancel is not None:
                                    check_cancel()
                                process.stdin.write(raw)
                                written += 1
                                if progress is not None:
                                    progress(written, count)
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
                for slot_lock, r in worker_slots:
                    with slot_lock:
                        if r is not None:
                            r.close()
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
