"""Stream frames to FFmpeg and publish the output atomically."""

import json
import math
import os
import subprocess
import tempfile
import time
import uuid
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, wait
from contextlib import ExitStack, nullcontext
from fractions import Fraction
from functools import lru_cache
from multiprocessing.shared_memory import SharedMemory
from pathlib import Path

from motionforge.io import replace_file
from motionforge.core.encoding import mp4_options, sdr_yuv, seek_interval
from motionforge.core.render_plan import continuous_plate, per_frame_filters, video_cuts
from motionforge.core.timebase import frame_count
from motionforge.export.audio_mix import prepared_audio
from motionforge.renderer.skia_engine import Renderer
from motionforge.schema import Project


FORMATS = {"mp4": ".mp4", "mov": ".mov", "webm": ".webm"}

# Skia CPU rendering is GIL-bound:
# a thread pool gives almost no speedup. Workers render disjoint frame blocks in
# separate processes. Measured on 16-core Windows: 6 processes beat 4 by ~15%
# with a larger 512MB frame pool so 4K timelines still batch efficiently.
MAX_RENDER_PROCESSES = 6
FRAME_POOL_BYTES = 512 * 1024**2
STARTUP_FRAMES = 24
_PROCESS_RENDERER = None
_PROCESS_FRAMES = None
_STOP_INDEX = None


def _process_worker_init(root, name, offset, length, end):
    """Read the immutable project snapshot from past the last pixel slot."""
    global _PROCESS_RENDERER, _PROCESS_FRAMES, _STOP_INDEX
    _STOP_INDEX = end
    _PROCESS_FRAMES = SharedMemory(name=name)
    data = _PROCESS_FRAMES.buf
    project = Project.model_validate_json(bytes(data[offset:offset + length]))
    _PROCESS_RENDERER = Renderer(project, Path(root), streaming=True)
    if end > offset + length:
        plates = json.loads(bytes(data[offset + length:end]))
        _PROCESS_RENDERER.enhanced = {
            key: [(a, b, Path(path)) for a, b, path in segments] for key, segments in plates.items()}


def _process_render_block(start, stop, offset, stride, alpha):
    """Only send completion over IPC. The parent owns and recycles each slot."""
    renderer = _PROCESS_RENDERER
    for index in range(start, stop):
        if _PROCESS_FRAMES.buf[_STOP_INDEX]:
            return
        with _PROCESS_FRAMES.buf[offset:offset + stride] as frame:
            renderer.write_bgra(index / renderer.project.meta.fps, frame, alpha=alpha, premul=alpha)
        offset += stride


def _stream_local(project, root, pipe, stop, count, stride, alpha, check_cancel, progress, enhanced=None,
                  first_frame=0):
    """Render into one buffer while the other drains to the encoder."""
    with Renderer(project, root, streaming=True) as renderer, ThreadPoolExecutor(max_workers=1) as writer:
        renderer.enhanced = enhanced or {}
        buffers = [bytearray(stride) for _ in range(min(stop, 2))]
        pending = None
        for index in range(stop):
            if check_cancel is not None:
                check_cancel()
            frame = buffers[index % 2]
            renderer.write_bgra((first_frame + index) / project.meta.fps, frame, alpha=alpha, premul=alpha)
            if pending is not None:
                pending.result()
                if progress is not None:
                    progress(index, count)
            pending = writer.submit(pipe.write, frame)
        if pending is not None:
            pending.result()
            if progress is not None:
                progress(stop, count)


def _stream_frames(project, root, pipe, count, workers, alpha, check_cancel, progress, enhanced=None,
                   first_frame=0, startup_frames=STARTUP_FRAMES, pool_budget=None, observed=None):
    size = project.meta.renderCanvas
    stride = size.width * size.height * 4
    # Leave one block for the writer while all workers are busy. Bound live
    # pixel storage independently of duration and the process queue length.
    if pool_budget is None:
        from .resources import constrain, available_bytes
        workers, pool_budget = constrain(size.width,size.height,workers,FRAME_POOL_BYTES,
                                         available_bytes() if workers>1 else None)
    budget = pool_budget
    shared = None
    if workers > 1:
        slots = workers + 1
        block = min(16, budget // (slots * stride), math.ceil(count / slots))
        # A large initializer argument fills the Windows spawn pipe while the
        # child imports Python, serializing process startup. Send only offsets.
        from motionforge.schema.cue_links import playback_snapshot
        snapshot = playback_snapshot(project).model_dump_json(by_alias=True).encode("utf-8")
        plates = json.dumps(enhanced, default=str, ensure_ascii=False).encode("utf-8") if enhanced else b""
        pixel_end = slots * block * stride
        snapshot_end = pixel_end + len(snapshot)
        end = snapshot_end + len(plates)
        try:
            shared = SharedMemory(create=True, size=end + 1)
        except OSError:
            pass  # Low memory or unavailable shared storage: stream one frame at a time.
    if observed is not None:
        observed["peakWorkersUsed"]=max(observed.get("peakWorkersUsed",0),workers if shared is not None else 1)
        observed["peakSharedBytes"]=max(observed.get("peakSharedBytes",0),shared.size if shared is not None else 0)
        if shared is None and workers>1:
            observed["allocationFallback"]=True
    if shared is None:
        _stream_local(project, root, pipe, count, count, stride, alpha, check_cancel, progress, enhanced, first_frame)
        return

    try:
        shared.buf[pixel_end:snapshot_end] = snapshot
        shared.buf[snapshot_end:end] = plates
        shared.buf[end] = 0
        with (
            ProcessPoolExecutor(max_workers=workers, initializer=_process_worker_init,
                                initargs=(str(root), shared.name, pixel_end, len(snapshot), end)) as pool,
            ExitStack() as cleanup,
        ):
            # Signal all outstanding blocks before executor shutdown waits on them.
            cleanup.callback(shared.buf.__setitem__, end, 1)
            pending = {}

            first = min(startup_frames, count // 8) if os.name == "nt" and not per_frame_filters(project) else 0

            def submit(start):
                offset = ((start - first) % (slots * block)) * stride
                stop = min(count, start + block)
                future = pool.submit(_process_render_block, first_frame + start, first_frame + stop,
                                     offset, stride, alpha)
                pending[start] = future, offset, stop

            # On Windows the parent can produce the opening frames while
            # spawned workers import Skia and open their first assets.
            for start in range(first, min(count, first + slots * block), block):
                submit(start)
            if first:
                _stream_local(project, root, pipe, first, count, stride, alpha, check_cancel, progress, enhanced,
                              first_frame)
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


def encoder_options(ext, bitrate_mbps, threads=4, *, use_nvenc=None, fps=25):
    if ext == ".mp4":
        rate = f"{bitrate_mbps:g}M"
        nvenc = _nvenc_available() if use_nvenc is None else use_nvenc
        seekable = mp4_options(fps)
        if nvenc:
            # Keep rate control for stills, but bound random access by a closed GOP.
            return ["-vf", sdr_yuv("yuv420p"), "-c:v", "h264_nvenc", "-preset", "p4",
                    "-rc", "cbr", "-qp", "16", "-b:v", rate, "-maxrate", rate, "-bufsize", rate,
                    "-forced-idr", "1", "-no-scenecut", "1", *seekable]
        # Let FFmpeg convert Mbps into x264's kbps and enable CBR filler on stills.
        # CRF or an extra numeric vbv-maxrate would override the selected rate.
        return ["-vf", sdr_yuv("yuv420p"), "-c:v", "libx264", "-preset", "veryfast",
                "-threads:v", str(threads), "-b:v", rate, "-maxrate", rate, "-bufsize", rate,
                "-x264-params", "nal-hrd=cbr:open-gop=0", "-sc_threshold", "0", *seekable]
    unpremul = "format=gbrap,setparams=alpha_mode=premultiplied,unpremultiply=inplace=1,format=bgra,"
    if ext == ".mov":
        return ["-vf", unpremul + sdr_yuv("yuva444p10le"), "-c:v", "prores_aw", "-threads:v", str(threads)]
    if ext == ".webm":
        return ["-vf", unpremul + sdr_yuv("yuva420p"), "-c:v", "libvpx-vp9", "-lossless", "1", "-b:v", "0",
                "-deadline", "realtime", "-cpu-used", "8", "-threads:v", str(min(8, threads + 2)),
                "-row-mt", "1", "-tile-columns", "2", "-lag-in-frames", "0", "-auto-alt-ref", "0",
                "-g", str(seek_interval(fps))]
    raise ValueError(f"unsupported export extension: {ext}")


def alpha_snapshot(project: Project) -> Project:
    """Keep parent transforms and layer IDs intact while hiding explicit backing plates."""
    from motionforge.export.movie_range import hide_layers
    return hide_layers(project, {cid: [layer.id for layer in comp.layers if layer.excludeFromAlpha and layer.enabled]
                                 for cid, comp in project.compositions.items()})


def _encode(args, partial, stream, check_cancel):
    """Drain one FFmpeg attempt. Keep pipe/encoder failures distinct from renderer errors."""
    with tempfile.TemporaryFile(dir=partial.parent, mode="w+", encoding="utf-8", errors="replace") as log:
        process = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=log)
        broken_pipe = False
        try:
            stream(process.stdin)
            process.stdin.close()
            deadline = time.monotonic() + 180
            while process.poll() is None:
                if check_cancel:
                    check_cancel()
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(args, 180)
                try:
                    process.wait(timeout=min(.25, remaining) if check_cancel else remaining)
                except subprocess.TimeoutExpired:
                    continue
        except BrokenPipeError:
            broken_pipe = True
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
        if check_cancel:
            check_cancel()
        if broken_pipe or process.returncode or not partial.is_file() or not partial.stat().st_size:
            log.seek(0)
            return f"FFmpeg render failed ({process.returncode}): {log.read().strip()}"
    return None


def _hardware_failure(message):
    text = message.casefold()
    if any(reason in text for reason in ("no space left", "permission denied", "error writing",
                                          "input/output error", "error opening input")):
        return False
    return any(reason in text for reason in ("h264_nvenc", "nvencodeapi", "nvcuda.dll",
                                              "libcuda.so", "no nvenc capable devices"))


def resource_plan(project, count, alpha=False, worker_limit=None):
    """Use the same planner for diagnostics and actual renders, without starting an encoder."""
    from .resources import available_bytes, constrain, cpu_limit
    from motionforge.schema.temporal import has_temporal
    canvas = project.meta.renderCanvas
    filtered = per_frame_filters(project)
    frames_per_worker = 32 if filtered else 128
    workers = min(MAX_RENDER_PROCESSES, max(1, cpu_limit(os.cpu_count() or 4)//3), max(1,count//frames_per_worker))
    if worker_limit is not None:
        workers = min(workers,max(1,worker_limit))
    startup = STARTUP_FRAMES
    if continuous_plate(project):
        workers = min(workers,2 if count >= 480 else 1)
    elif (os.name == "nt" and not alpha and not filtered and 1_000_000 <= canvas.width*canvas.height <= 2_300_000
          and video_cuts(project) and count>=480):
        workers = min(workers,4)
        startup = 72
    preferred = workers
    free = available_bytes() if workers>1 else None
    temporal = workers>1 and has_temporal(project)
    workers, pool = constrain(canvas.width, canvas.height, workers, FRAME_POOL_BYTES, free,temporal=temporal)
    # Measure only real work, and only where decoder and effect buffers are uncertain.
    measure=3 if workers>1 and count>=480 and (filtered or temporal) else 0
    return dict(workers=workers, sharedPoolLimit=pool, startupFrames=startup, reduced=workers<preferred,
                memoryMeasured=free is not None, measureFrames=measure)


def _produce_frames(project, root, pipe, start, count, resources, alpha, cancel, notify, plates):
    """The measured prefix goes straight to the encoder, never rendered a second time."""
    workers,pool=resources["workers"],resources["sharedPoolLimit"]
    prefix=resources.get("measureFrames",0)
    completed=0
    if prefix and count>=480 and "measuredFrames" not in resources:
        from .resources import available_bytes, resident_bytes, constrain
        from motionforge.schema.temporal import has_temporal
        canvas=project.meta.renderCanvas
        before=resident_bytes()
        peak=before or 0
        def observe(n,total):
            nonlocal peak
            peak=max(peak,resident_bytes() or 0)
            if notify:
                notify(n,total)
        then=time.perf_counter()
        _stream_local(project,root,pipe,prefix,count,canvas.width*canvas.height*4,alpha,cancel,observe,plates,start)
        completed=prefix
        growth=peak-before if before is not None else 0
        resources.update(measuredFrames=prefix,prefixSeconds=round(time.perf_counter()-then,5))
        if before is not None:
            resources["sampleRssGrowthBytes"]=growth
        workers,pool=constrain(canvas.width,canvas.height,workers,pool,available_bytes(),
                               temporal=has_temporal(project),observed_growth=growth)
        if workers<resources["workers"]:
            resources["reduced"]=True
        resources.update(workers=workers,sharedPoolLimit=pool)
    def after(n,total):
        notify(completed+n,count)
    # Small gaps in a resumed job cannot amortize a fresh worker pool.
    if count<min(32,workers*8):
        workers=1
    _stream_frames(project,root,pipe,count-completed,workers,alpha,cancel,after if notify else None,
                   plates,start+completed,max(0,resources["startupFrames"]-completed),pool,resources)


def render_project(project: Project, root: Path, output: Path, *, bitrate_mbps=25.0, progress=None, threads=None,
                   check_cancel=None, use_nvenc=None, frame_range: tuple[int, int] | None = None,
                   worker_limit=None, resume_mib=0):
    """Render the timeline or a half-open range on its original absolute frame clock."""
    ext = output.suffix.lower()
    if ext not in FORMATS.values():
        raise ValueError(f"expected an output ending in {', '.join(FORMATS.values())}")
    if not math.isfinite(bitrate_mbps) or bitrate_mbps <= 0:
        raise ValueError("bitrate must be finite and greater than 0")
    if type(resume_mib) is not int or not 0 <= resume_mib <= 65536:
        raise ValueError("resumeMiB 需要 0–65536 的整数")
    alpha = ext != ".mp4"
    if alpha:
        project = alpha_snapshot(project)
    from .resources import cpu_limit
    cpu = cpu_limit(os.cpu_count() or 4)
    threads = threads or (min(12, max(6, cpu)) if alpha else min(12, cpu))
    width, height = project.meta.renderCanvas.width, project.meta.renderCanvas.height
    if ext != ".mov" and (width % 2 or height % 2):
        odd = ", ".join(f"{name}={value}" for name, value in (("width", width), ("height", height)) if value % 2)
        raise ValueError(f"{ext} requires even render canvas dimensions ({odd} is odd); "
                         f"run `motionforge canvas <project> --write` to normalise the render canvas")
    fps = project.meta.fps
    rate = Fraction(fps).limit_denominator(1000000)
    count = frame_count(project.meta.duration, fps)
    first_frame = 0
    if frame_range is not None:
        first_frame, stop = frame_range
        if not (0 <= first_frame < stop <= count):
            raise ValueError("render frame range must lie inside the timeline")
        count = stop - first_frame
    if count < 1:
        raise ValueError("duration has no output frames")
    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    partial = output.with_name(f".{output.stem}.{uuid.uuid4().hex}.tmp{ext}")
    if ext == ".mp4" and use_nvenc is None and not (146 <= width <= 4096 and 50 <= height <= 4096):
        use_nvenc = False
    encoding = encoder_options(ext, bitrate_mbps, threads, use_nvenc=use_nvenc, fps=fps)
    video_in = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-filter_threads", str(threads),
                "-filter_complex_threads", str(threads), "-f", "rawvideo", "-pixel_format", "bgra", "-video_size",
                f"{width}x{height}", "-framerate", str(rate), "-i", "pipe:0"]
    output_args = ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", str(partial)]
    started = time.perf_counter()
    resources = resource_plan(project, count, alpha, worker_limit)
    from motionforge.export.cut_fx import prepared
    split = count // 2 if any(x.enabled and x.kind == "neural" for x in project.adjustments) else 0
    before = (lambda i, n: progress(int(split * i / max(1, n)), count)) if progress else None
    reported = -1
    fallback = False

    def after(i, n):
        nonlocal reported
        completed = split + int((count - split) * i / n)
        if completed > reported:
            reported = completed
            progress(completed, count)

    resume = nullcontext((None, {}))
    if resume_mib:
        from .checkpoints import session
        resume = session(project, root, bitrate_mbps, (first_frame, first_frame + count),
                         (ext, tuple(encoding)), resume_mib, check_cancel)

    def produce(pipe, start, total, notify):
        _produce_frames(project,root,pipe,start,total,resources,alpha,check_cancel,notify,plates)

    stream_seconds=0.
    def stream(pipe):
        nonlocal stream_seconds
        then=time.perf_counter()
        notify = after if progress else None
        try:
            if runs is not None:
                runs.run(pipe, produce, notify)
            else:
                produce(pipe, first_frame, count, notify)
        finally:
            stream_seconds+=time.perf_counter()-then

    try:
        audio = prepared_audio(project.audio, project.assets, root, (first_frame + count) / fps, ext,
                               output.parent, cancel=check_cancel, start=first_frame / fps, project=project)
        with audio as (more_inputs, mix), prepared(project, root, cancel=check_cancel, progress=before,
                                                    frame_range=frame_range) as plates, resume as (runs, resume_report):
            inputs = [*video_in, *more_inputs, "-map", "0:v:0", *mix]
            prepared_at=time.perf_counter()
            error = _encode(inputs + encoding + output_args, partial, stream, check_cancel)
            if error and use_nvenc is None and "h264_nvenc" in encoding and _hardware_failure(error):
                # A successful probe cannot reserve a hardware session. Keep prepared
                # neural footage and restart just the encoder pass from frame zero.
                fallback = True
                partial.unlink(missing_ok=True)
                encoding = encoder_options(ext, bitrate_mbps, threads, use_nvenc=False, fps=fps)
                error = _encode(inputs + encoding + output_args, partial, stream, check_cancel)
            if error:
                raise RuntimeError(error)
            if check_cancel:
                check_cancel()
        if check_cancel:
            check_cancel()
        replace_file(partial, output)
    finally:
        partial.unlink(missing_ok=True)
    done=time.perf_counter()
    return {"output": str(output), "width": width, "height": height, "fps": fps, "frames": count,
            "alpha": alpha, "audio": bool(more_inputs), "encoder": encoding[encoding.index("-c:v") + 1],
            "encoderFallback": fallback, "resources": resources,
            **({"resume": resume_report} if resume_mib else {}),
            "phaseSeconds":{"prepare":round(prepared_at-started,4),"stream":round(stream_seconds,4),
                            "finish":round(max(0,done-prepared_at-stream_seconds),4)},
            "seconds": round(done - started, 3)}
