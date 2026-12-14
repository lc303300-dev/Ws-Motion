"""Stream frames to FFmpeg and publish the output atomically."""

import math
import os
import subprocess
import tempfile
import time
import uuid
from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache
from pathlib import Path

from motionforge.export.audio_mix import audio_args
from motionforge.renderer.skia_engine import Renderer
from motionforge.schema import Project


FORMATS = {"mp4": ".mp4", "mov": ".mov", "webm": ".webm"}

# Rendering is pure CPU in Skia and the GIF/PNG encoders, so it is GIL-bound:
# a thread pool gives almost no speedup. Workers render disjoint frame blocks in
# separate processes. Measured on the 293-layer project: 1 process 1.04 fps,
# 4 processes 3.61 fps, 6 processes 3.11 fps (oversubscribed), so cap at 4.
MAX_RENDER_PROCESSES = 4
_PROCESS_PROJECT = None
_PROCESS_ROOT = None


def _process_worker_init(project_json, root):
    """Use the export's project snapshot, including any canvas override."""
    global _PROCESS_PROJECT, _PROCESS_ROOT
    _PROCESS_PROJECT = Project.model_validate_json(project_json)
    _PROCESS_ROOT = Path(root)


def _process_render_block(spec):
    """Render one contiguous block of frames in this process."""
    start, stop, fps, alpha = spec
    with Renderer(_PROCESS_PROJECT, _PROCESS_ROOT) as renderer:
        return [bytes(renderer.rgba(index / fps, alpha=alpha)) for index in range(start, stop)]


def frame_count(duration, fps):
    return math.ceil(duration * fps - 1e-9)


@lru_cache(maxsize=1)
def _nvenc_available() -> bool:
    try:
        probe = subprocess.run(
            # NVENC rejects frames below its minimum (roughly 145x49), so a tiny
            # 64x64 probe fails even on a working RTX card and wrongly disables
            # hardware encoding. Use a comfortably coverable size.
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
             "-i", "color=c=black:s=256x256:d=0.1", "-frames:v", "1",
             "-c:v", "h264_nvenc", "-f", "null", "-"],
            capture_output=True, timeout=10,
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
            # CBR, pinned to the requested rate. constqp plus a rate target let the
            # encoder starve a nearly-flat plate: the 2026-12-13 观澜 export came out
            # at 0.39 Mbps and re-quantised the first sub-copy line by up to 55 levels
            # on 116 adjacent held frames, failing the anti-jitter gate. Padding to the
            # target keeps a held frame bit-stable, which is what that gate measures.
            # Also pin a single GOP longer than the clip: a periodic IDR inside the
            # closing hold re-quantises the frame and showed up as 1787 px jumping
            # by >8 at the IDR boundary, failing the same gate.
            return ["-vf", scale709 + "yuv420p", "-c:v", "h264_nvenc", "-preset", "p4",
                    "-rc", "cbr", "-qp", "16", "-b:v", rate, "-maxrate", rate, "-bufsize", rate,
                    "-g", "100000", "-forced-idr", "0", "-no-scenecut", "1",
                    "-movflags", "+faststart"]
        # -crf overrides -b:v in libx264, so a rate target alone cannot hold the plate:
        # that branch also produced 0.45 Mbps on this project. Keep CRF for quality and
        # additionally pin the VBV window to the requested rate.
        return ["-vf", scale709 + "yuv420p", "-c:v", "libx264", "-preset", "veryfast",
                "-threads:v", str(threads), "-b:v", rate, "-maxrate", rate, "-bufsize", rate,
                "-crf", "16", "-x264-params", f"vbv-maxrate={bitrate_mbps:g}:vbv-bufsize={bitrate_mbps:g}",
                "-g", "100000", "-sc_threshold", "0", "-movflags", "+faststart"]
    if ext == ".mov":
        return ["-vf", scale709 + "yuva444p10le", "-c:v", "prores_aw", "-threads:v", str(threads)]
    if ext == ".webm":
        return ["-vf", scale709 + "yuva420p", "-c:v", "libvpx-vp9", "-lossless", "1", "-b:v", "0",
                "-deadline", "realtime", "-cpu-used", "8", "-threads:v", str(min(8, threads + 2)),
                "-row-mt", "1", "-tile-columns", "2", "-lag-in-frames", "0", "-auto-alt-ref", "0"]
    raise ValueError(f"unsupported export extension: {ext}")


def alpha_snapshot(project: Project) -> Project:
    """Keep parent transforms and layer IDs intact while hiding explicit backing plates."""
    comps = {}
    for cid, comp in project.compositions.items():
        if any(layer.excludeFromAlpha and layer.enabled for layer in comp.layers):
            layers = [layer.model_copy(update={"enabled": False}) if layer.excludeFromAlpha else layer
                      for layer in comp.layers]
            comps[cid] = comp.model_copy(update={"layers": layers})
    if not comps:
        return project
    return project.model_copy(update={"compositions": {**project.compositions, **comps}})


def render_project(project: Project, root: Path, output: Path, *, bitrate_mbps=25.0, progress=None, threads=None,
                   check_cancel=None, use_nvenc=None):
    ext = output.suffix.lower()
    if ext not in FORMATS.values():
        raise ValueError(f"expected an output ending in {', '.join(FORMATS.values())}")
    if not math.isfinite(bitrate_mbps) or bitrate_mbps <= 0:
        raise ValueError("bitrate must be finite and greater than 0")
    alpha = ext != ".mp4"
    if alpha:
        project = alpha_snapshot(project)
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
    # Rendering is GIL-bound, so use processes rather than threads for real speedup.
    render_workers = min(MAX_RENDER_PROCESSES, max(1, cpu // 4)) if count >= 32 else 1
    chunk_frames = 12 if width * height > 2_500_000 else 24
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
                    chunks = [(s, min(count, s + chunk_frames)) for s in range(0, count, chunk_frames)]
                    # Keep a small window in flight so stdin writing stays ahead of the slowest block.
                    max_in_flight = render_workers * 2
                    written = 0
                    with ProcessPoolExecutor(max_workers=render_workers,
                                             initializer=_process_worker_init,
                                             initargs=(project.model_dump_json(by_alias=True), str(root))) as pool:
                        pending = {}
                        next_submit = 0
                        while next_submit < len(chunks) and len(pending) < max_in_flight:
                            s, e = chunks[next_submit]
                            pending[next_submit] = pool.submit(_process_render_block, (s, e, fps, alpha))
                            next_submit += 1
                        for idx in range(len(chunks)):
                            if check_cancel is not None:
                                check_cancel()
                            frames = pending.pop(idx).result()
                            if next_submit < len(chunks):
                                s, e = chunks[next_submit]
                                pending[next_submit] = pool.submit(_process_render_block, (s, e, fps, alpha))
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
