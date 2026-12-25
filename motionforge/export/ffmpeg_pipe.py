"""Stream frames to FFmpeg and publish the output atomically."""

import math
import os
import subprocess
import tempfile
import time
import uuid
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, wait
from fractions import Fraction
from functools import lru_cache
from multiprocessing.shared_memory import SharedMemory
from pathlib import Path

from motionforge.core.render_plan import continuous_plate, per_frame_filters
from motionforge.export.audio_mix import audio_args
from motionforge.renderer.skia_engine import Renderer
from motionforge.schema import Project


FORMATS = {"mp4": ".mp4", "mov": ".mov", "webm": ".webm"}

# Skia CPU rendering is GIL-bound:
# a thread pool gives almost no speedup. Workers render disjoint frame blocks in
# separate processes. Measured on 16-core Windows: 6 processes beat 4 by ~15%
# with a larger 512MB frame pool so 4K timelines still batch efficiently.
MAX_RENDER_PROCESSES = 6
FRAME_POOL_BYTES = 512 * 1024**2
_PROCESS_RENDERER = None
_PROCESS_FRAMES = None


def _process_worker_init(project_json, root, name, enhanced=None):
    """Use the export's project snapshot, including any canvas override."""
    global _PROCESS_RENDERER, _PROCESS_FRAMES
    _PROCESS_RENDERER = Renderer(Project.model_validate_json(project_json), Path(root))
    _PROCESS_RENDERER.enhanced = enhanced or {}
    _PROCESS_FRAMES = SharedMemory(name=name)


def _process_render_block(start, stop, offset, stride, alpha):
    """Only send completion over IPC. The parent owns and recycles each slot."""
    renderer = _PROCESS_RENDERER
    for index in range(start, stop):
        with _PROCESS_FRAMES.buf[offset:offset + stride] as frame:
            renderer.write_bgra(index / renderer.project.meta.fps, frame, alpha=alpha, premul=alpha)
        offset += stride


def _stream_local(project, root, pipe, stop, count, stride, alpha, check_cancel, progress, enhanced=None):
    """Render into one buffer while the other drains to the encoder."""
    with Renderer(project, root) as renderer, ThreadPoolExecutor(max_workers=1) as writer:
        renderer.enhanced = enhanced or {}
        buffers = [bytearray(stride) for _ in range(min(stop, 2))]
        pending = None
        for index in range(stop):
            if check_cancel is not None:
                check_cancel()
            frame = buffers[index % 2]
            renderer.write_bgra(index / project.meta.fps, frame, alpha=alpha, premul=alpha)
            if pending is not None:
                pending.result()
                if progress is not None:
                    progress(index, count)
            pending = writer.submit(pipe.write, frame)
        if pending is not None:
            pending.result()
            if progress is not None:
                progress(stop, count)


def _stream_frames(project, root, pipe, count, workers, alpha, check_cancel, progress, enhanced=None):
    size = project.meta.renderCanvas
    stride = size.width * size.height * 4
    # Leave one block for the writer while all workers are busy. Bound live
    # pixel storage independently of duration and the process queue length.
    budget = FRAME_POOL_BYTES
    if os.name == "posix" and os.path.isdir("/dev/shm"):
        stat = os.statvfs("/dev/shm")
        budget = min(budget, stat.f_bavail * stat.f_frsize // 2)
    workers = min(workers, budget // stride - 1)
    shared = None
    if workers > 1:
        slots = workers + 1
        block = min(16, budget // (slots * stride), math.ceil(count / slots))
        try:
            shared = SharedMemory(create=True, size=slots * block * stride)
        except OSError:
            pass  # Low memory or unavailable shared storage: stream one frame at a time.
    if shared is None:
        _stream_local(project, root, pipe, count, count, stride, alpha, check_cancel, progress, enhanced)
        return

    try:
        with ProcessPoolExecutor(max_workers=workers, initializer=_process_worker_init,
                                 initargs=(project.model_dump_json(by_alias=True), str(root), shared.name, enhanced)) as pool:
            pending = {}

            first = min(24, count // 8) if os.name == "nt" and not per_frame_filters(project) else 0

            def submit(start):
                offset = ((start - first) % (slots * block)) * stride
                stop = min(count, start + block)
                future = pool.submit(_process_render_block, start, stop, offset, stride, alpha)
                pending[start] = future, offset, stop

            # On Windows the parent can produce the opening frames while
            # spawned workers import Skia and open their first assets.
            for start in range(first, min(count, first + slots * block), block):
                submit(start)
            if first:
                _stream_local(project, root, pipe, first, count, stride, alpha, check_cancel, progress, enhanced)
            for start in range(first, count, block):
                future, offset, stop = pending.pop(start)
                if check_cancel is not None:
                    while not wait([future], timeout=.1).done:
                        check_cancel()
                future.result()
                for index in range(start, stop):
                    if check_cancel is not None:
                        check_cancel()
                    with shared.buf[offset:offset + stride] as frame:
                        pipe.write(frame)
                    offset += stride
                    if progress is not None:
                        progress(index + 1, count)
                # Reuse only after the last byte in this slot has been consumed.
                if start + slots * block < count:
                    submit(start + slots * block)
    finally:
        shared.close()
        shared.unlink()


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
        # Let FFmpeg convert Mbps into x264's kbps and enable CBR filler on stills.
        # CRF or an extra numeric vbv-maxrate would override the selected rate.
        return ["-vf", scale709 + "yuv420p", "-c:v", "libx264", "-preset", "veryfast",
                "-threads:v", str(threads), "-b:v", rate, "-maxrate", rate, "-bufsize", rate,
                "-x264-params", "nal-hrd=cbr",
                "-g", "100000", "-sc_threshold", "0", "-movflags", "+faststart"]
    unpremul = "format=gbrap,setparams=alpha_mode=premultiplied,unpremultiply=inplace=1,format=bgra,"
    if ext == ".mov":
        return ["-vf", unpremul + scale709 + "yuva444p10le", "-c:v", "prores_aw", "-threads:v", str(threads)]
    if ext == ".webm":
        return ["-vf", unpremul + scale709 + "yuva420p", "-c:v", "libvpx-vp9", "-lossless", "1", "-b:v", "0",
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
    rate = Fraction(fps).limit_denominator(1000000)
    count = frame_count(project.meta.duration, fps)
    if count < 1:
        raise ValueError("duration has no output frames")
    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    partial = output.with_name(f".{output.stem}.{uuid.uuid4().hex}.tmp{ext}")
    more_inputs, mix = audio_args(project.audio, project.assets, root, count / fps, ext)
    args = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-filter_threads", str(threads),
            "-filter_complex_threads", str(threads), "-f", "rawvideo", "-pixel_format", "bgra", "-video_size",
            f"{width}x{height}", "-framerate", str(rate), "-i", "pipe:0", *more_inputs, "-map", "0:v:0",
            *mix, *encoder_options(ext, bitrate_mbps, threads, use_nvenc=use_nvenc), "-colorspace", "bt709",
            "-color_primaries", "bt709", "-color_trc", "bt709", str(partial)]
    started = time.perf_counter()
    # Windows spawn/import costs dominate short clips. Keep a sequential
    # decoder for those and amortise worker startup over longer timelines.
    frames_per_worker = 32 if per_frame_filters(project) else 128
    render_workers = min(MAX_RENDER_PROCESSES, max(1, cpu // 3), max(1, count // frames_per_worker))
    if continuous_plate(project):
        # Keep long-GOP decoding sequential on short clips. Two workers suffice
        # to feed the encoder on long plates without decoding each GOP four times.
        render_workers = min(render_workers, 2 if count >= 480 else 1)
    try:
        with tempfile.TemporaryFile(dir=output.parent, mode="w+", encoding="utf-8", errors="replace") as log:
            # Keep Skia's native byte order all the way to FFmpeg's colour conversion.
            process = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=log)
            try:
                from motionforge.export.cut_fx import prepared
                split = count // 2 if any(x.enabled and x.kind == "neural" for x in project.adjustments) else 0
                before = (lambda i, n: progress(int(split * i / max(1, n)), count)) if progress else None
                after = (lambda i,n: progress(split+int((count-split)*i/n),count)) if progress and split else progress
                with prepared(project, root, cancel=check_cancel, progress=before) as plates:
                    _stream_frames(project, root, process.stdin, count, render_workers, alpha, check_cancel, after, plates)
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
