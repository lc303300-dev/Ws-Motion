"""Prepare graded source ranges for VE. Never modify the source, title layers or audio."""
import json
import re
import subprocess
import tempfile
import threading
import time
from contextlib import contextmanager
from fractions import Fraction
from pathlib import Path
from threading import Lock

import av
import cv2
import numpy as np
import skia

from motionforge.io import replace_file
from motionforge.core import cut_color
from motionforge.core.animation import source_time
from motionforge.core.encoding import mp4_options, seek_interval
from motionforge.core.media_video import VideoClip, _stream_has_alpha
from motionforge.core.timebase import frame_count
from motionforge.export import neural
from motionforge.export.process import run_checked

_gpu = Lock()
_PCT = re.compile(r"(\d+(?:\.\d+)?)%")


def _run_ve_with_progress(cmd, cancel, cwd, on_progress=None):
    if cancel:
        cancel()
    with subprocess.Popen(
        [str(arg) for arg in cmd],
        cwd=cwd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        encoding="utf-8",
        errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ) as proc:
        out_parts, err_parts = [], []
        last_pct = -1.0

        def drain_stdout():
            out_parts.append(proc.stdout.read())

        def drain_stderr():
            nonlocal last_pct
            buf = ""
            while True:
                ch = proc.stderr.read(1)
                if not ch:
                    break
                if ch in ("\r", "\n"):
                    line = buf.strip()
                    buf = ""
                    if line:
                        err_parts.append(line)
                        if on_progress:
                            m = _PCT.search(line)
                            if m:
                                pct = max(0.0, min(100.0, float(m.group(1))))
                                if pct > last_pct:
                                    last_pct = pct
                                    on_progress(pct / 100.0)
                else:
                    buf += ch
            if buf.strip():
                err_parts.append(buf.strip())

        t_out = threading.Thread(target=drain_stdout, daemon=True)
        t_err = threading.Thread(target=drain_stderr, daemon=True)
        t_out.start()
        t_err.start()
        deadline = time.monotonic() + 21600
        try:
            while proc.poll() is None:
                if cancel:
                    cancel()
                if time.monotonic() > deadline:
                    raise RuntimeError("神经渲染超时")
                time.sleep(0.1)
        except BaseException:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            raise
        finally:
            t_out.join(timeout=5)
            t_err.join(timeout=5)
        out = "".join(out_parts)
        err = "\n".join(err_parts[-20:])
        if proc.returncode:
            raise RuntimeError((err.strip() or out.strip() or f"退出码 {proc.returncode}")[-800:])
        return out


def _needs_color_pass(project, root, layer, start, end):
    fps = project.meta.fps
    asset = project.assets[layer.assetId]
    if asset.inputLut:
        return True
    if layer.grade is not None and layer.grade.enabled:
        return True
    t0, t1 = start / fps, end / fps
    for fx in project.adjustments:
        if fx.kind == "lut" and fx.enabled and fx.amount and fx.start < t1 and fx.end > t0:
            return True
    return False


def _on_grid(container, stream, fps, first, count, cancel):
    """Only bypass the timeline sampler for a proven one-to-one frame span."""
    if (stream.start_time != 0 or stream.average_rate != fps or not stream.time_base
            or not stream.frames or not 0 < count <= stream.frames - first or first < 0):
        return False
    unit = 1 / (stream.time_base * fps)
    if unit.denominator != 1:
        return False
    step = int(unit)
    start, stop = first * step, (first + count) * step
    seen = bytearray(count)
    # Demux just this span. PTS values can arrive out of order with B frames.
    container.seek(start, stream=stream)
    for index, packet in enumerate(container.demux(stream)):
        if cancel and not index % 64:
            cancel()
        if not packet.size:
            continue
        if packet.dts is not None and packet.dts >= stop:
            break
        if packet.pts is None or packet.is_corrupt:
            return False
        if start <= packet.pts < stop:
            number, remainder = divmod(packet.pts - start, step)
            if remainder or seen[number]:
                return False
            seen[number] = 1
    return 0 not in seen


def _verify_output(path, dims, count, cancel):
    with av.open(str(path)) as container:
        stream = container.streams.video[0]
        if stream.width != dims[0] or stream.height != dims[1]:
            raise ValueError("增强结果与剪辑区间尺寸不一致")
        if stream.frames:
            if stream.frames != count:
                raise ValueError("增强结果与剪辑区间帧数不一致")
            if _on_grid(container, stream, dims[2], 0, count, cancel):
                return
    stop = threading.Event()
    if cancel:
        cancel()
    if neural.inspect(path, stop)[:4] != (*dims, count):
        raise ValueError("增强结果与剪辑区间不一致")


def ranges(project, first=0, stop=None):
    fps = project.meta.fps
    def frame(t):
        return frame_count(t, fps)

    layers = project.compositions["main"].layers
    # Match the picture lane in cut.js. Never treat overlays in video edits as plates.
    video_lane = not cut_color.still_lane(project)
    for layer in layers:
        if not layer.enabled or layer.type != ("video" if video_lane else "image"):
            continue
        for fx in project.adjustments:
            if fx.kind != "neural" or not fx.enabled or not fx.amount:
                continue
            start = max(first, frame(max(layer.start, fx.start)))
            end = min(stop if stop is not None else frame(project.meta.duration),
                      frame(min(layer.out or project.meta.duration, fx.end)))
            if start < end:
                if project.assets[layer.assetId].neural:
                    raise ValueError("请从未增强的原片启用 AI，不能重复增强")
                if layer.type == "image":
                    cuts = sorted({frame(t) for look in project.adjustments
                                   if look.kind == "lut" and look.enabled and look.amount
                                   for t in (look.start, look.end) if start < frame(t) < end})
                    for cut in cuts:
                        yield layer, fx, start, cut
                        start = cut
                yield layer, fx, start, end


def write_input(project, root, layer, start, end, path, edge, cancel, capture=None, *, delivery=False, on_progress=None):
    fps = Fraction(project.meta.fps).limit_denominator(100000)
    asset = project.assets[layer.assetId]
    clip = VideoClip(cut_color.original(root, asset), max_edge=edge, cpu_raster=True)
    lookup = cut_color.StreamLookup() if delivery else None
    try:
        if not clip.opaque or clip.stream.codec_context.color_trc in (16, 18):
            raise ValueError("AI 效果条仅支持不透明 SDR 视频")
        total = max(1, end - start)
        with av.open(str(path), "w", options={"movflags": "+faststart"}) as out:
            stream = out.add_stream("libx264", rate=fps)
            stream.codec_context.gop_size = seek_interval(fps)
            stream.pix_fmt = "yuv420p"
            stream.options = {"preset": "veryfast", "crf": "14" if delivery else "0", "threads": "8" if delivery else "4"}
            for i in range(start, end):
                if cancel:
                    cancel()
                t = i / project.meta.fps
                image = clip.at(source_time(layer, t, clip.duration, clip.rate))
                pixmap = skia.Pixmap()
                if not image.peekPixels(pixmap) or not image.isOpaque():
                    raise ValueError("AI 效果条仅支持不透明 SDR 视频")
                pixels = np.asarray(pixmap)
                if capture is not None:
                    capture.append(cv2.cvtColor(pixels, cv2.COLOR_BGRA2RGB))
                bgra = cut_color.grade_pixels(pixels, cut_color.recipe(project, root, layer, t),
                                              opaque_bgra=True, lookup=lookup)
                # Encoding converts BGRA to YUV while the decoder image is pinned.
                frame = av.VideoFrame.from_numpy_buffer(bgra, format="bgra")
                # Only the temporary yuv420 preview requires even dimensions.
                # The monitor composites back to the exact viewport (e.g. 240 x 135).
                if edge is not None and (frame.width % 2 or frame.height % 2):
                    frame = frame.reformat(width=frame.width + frame.width % 2,
                                           height=frame.height + frame.height % 2)
                if i == start:
                    stream.width = frame.width
                    stream.height = frame.height
                    if stream.width % 2 or stream.height % 2:
                        raise ValueError("AI 效果条要求偶数画幅")
                frame.pts = i-start
                out.mux(stream.encode(frame))
                if on_progress and ((i - start) % 10 == 0 or i + 1 == end):
                    on_progress((i - start + 1) / total)
            out.mux(stream.encode())
            return stream.width, stream.height, fps
    finally:
        clip.close()


def _trim_input(src, path, first, count, dims, cancel):
    from motionforge.export.ffmpeg_pipe import _hardware_failure, _nvenc_available

    fps = dims[2]
    # Seek between frames, avoiding rounding the first timestamp forward at
    # the microsecond precision of FFmpeg's command line.
    args = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
            "-ss", f"{max(0, first - .25) / float(fps):.9f}", "-i", src,
            "-map", "0:v:0", "-frames:v", str(count), "-vf", "setpts=PTS-STARTPTS",
            "-r", str(fps), "-an", "-pix_fmt", "yuv420p"]
    nvenc = ["-c:v", "h264_nvenc", "-preset", "p4", "-rc", "vbr", "-cq", "14", "-b:v", "0"]
    x264 = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "14", "-threads", "8"]
    tail = [*mp4_options(fps), path]
    hardware = 146 <= dims[0] <= 4096 and 50 <= dims[1] <= 4096 and _nvenc_available()
    try:
        run_checked([*args, *(nvenc if hardware else x264), *tail], cancel, path.parent)
    except RuntimeError as exc:
        if not hardware or not _hardware_failure(str(exc)):
            raise
        run_checked([*args, *x264, *tail], cancel, path.parent)
    _verify_output(path, dims, count, cancel)


def _native_input(project, root, layer, start, end, path, cancel):
    asset = project.assets[layer.assetId]
    src = cut_color.original(root, asset).resolve()
    fps = Fraction(project.meta.fps).limit_denominator(100000)
    count = end - start
    with av.open(str(src)) as container:
        stream = container.streams.video[0]
        if stream.codec_context.color_trc in (16, 18) or _stream_has_alpha(stream.pix_fmt, stream.metadata):
            raise ValueError("AI 效果条仅支持不透明 SDR 视频")
        if stream.width % 2 or stream.height % 2:
            raise ValueError("AI 效果条要求偶数画幅")
        if not stream.time_base or stream.average_rate != fps:
            return None
        first_frame = next(container.decode(stream), None)
        if first_frame is None:
            raise ValueError("未解码出视频帧")
        if any(c.is_alpha for c in first_frame.format.components):
            raise ValueError("AI 效果条仅支持不透明 SDR 视频")
        if first_frame.rotation:
            return None
        seconds = source_time(layer, start / project.meta.fps, 0, float(fps))
        tolerance = min(.0005, float(stream.time_base) / 2) + 1e-7
        first = int((seconds + tolerance) * fps)
        if not _on_grid(container, stream, fps, first, count, cancel):
            return None
        dims = stream.width, stream.height, fps
        if first == 0 and count == stream.frames:
            return *dims, src
    _trim_input(src, path, first, count, dims, cancel)
    return *dims, path


def prepare_input(project, root, layer, start, end, path, edge, cancel, *, delivery=False, on_progress=None):
    """Use an ungraded source span only if its PTS already match the editor."""
    if (edge is None and not layer.timeRemap and not layer.loop and layer.playbackRate == 1
            and not _needs_color_pass(project, root, layer, start, end)):
        if cancel:
            cancel()
        native = _native_input(project, root, layer, start, end, Path(path).resolve(), cancel)
        if native is not None:
            if on_progress:
                on_progress(1.0)
            return native
    dims = write_input(project, root, layer, start, end, path, edge, cancel, delivery=delivery, on_progress=on_progress)
    return *dims, path


def enhance(work, source, dest, settings, amount, dims, count, cancel, on_progress=None):
    work = Path(work).resolve()
    source = Path(source).resolve()
    dest = Path(dest).resolve()
    cli = neural.executable()
    config = work / "preset.json"
    config.write_text(json.dumps(neural.preset(settings)), encoding="utf-8")
    raw = work / "raw.mp4"
    raw.unlink(missing_ok=True)
    cmd = [cli, "render", source, "--preset", config, "--nr-preset", settings.profile,
           "--style", settings.style, "--strength", settings.strength, "--codec", "h264",
           "--quality", "max", "--container", "mp4", "-o", raw, "--json"]
    with _gpu:
        if cancel:
            cancel()
        neural.check_plan(json.loads(run_checked([*cmd, "--dry-run"], cancel, work)), *dims)
        result = json.loads(_run_ve_with_progress(cmd, cancel, work, on_progress=on_progress))
    if not result.get("ok") or result.get("completed") != 1:
        raise ValueError("神经渲染失败")
    weight = amount * (1-settings.original)
    if weight == 1:
        replace_file(raw, dest)
    else:
        run_checked(["ffmpeg", "-nostdin", "-v", "error", "-i", source, "-i", raw,
                      "-filter_complex", f"[0:v][1:v]blend=all_expr=A*{1-weight}+B*{weight}:shortest=1",
                      "-c:v", "libx264", "-preset", "veryfast", "-crf", "12", "-threads", "8",
                      *mp4_options(dims[2]), dest], cancel, work)
    _verify_output(dest, dims, count, cancel)


def still_plates(project, root, layer, fx, t, edge, cancel=None):
    """Enhance once per source span, before the animated transform and masks."""
    from PIL import Image
    from motionforge.schema.project import resolve_asset
    from motionforge.studio import cut_live

    with Image.open(resolve_asset(root, project.assets[layer.assetId].src)) as source:
        image = source.convert("RGBA")
        if edge:
            image.thumbnail((edge, edge), Image.Resampling.LANCZOS)
        raw = np.asarray(image)
        cube = cut_color.recipe(project, root, layer, t)
        original = cut_color.grade_pixels(raw, cube)
    if not fx:
        return raw, original, None
    full = fx.model_copy(update={"amount": 1, "settings": fx.settings.model_copy(update={"original": 0})})
    pixels = original.copy()
    for _ in range(fx.settings.passes):
        if cancel:
            cancel()
        pixels = cut_live.render(pixels, full, object(), 0)
    weight = fx.amount * (1 - fx.settings.original)
    if weight < 1:
        pixels = cv2.addWeighted(pixels, weight, original, 1-weight, 0)
    pixels[:, :, 3] = original[:, :, 3]
    return raw, original, pixels


@contextmanager
def prepared(project, root, *, frame=None, count=1, cancel=None, progress=None, preview_edge=1280,
             frame_range=None):
    if frame_range is not None and frame is not None:
        raise ValueError("Cannot combine a delivery range with a preview frame")
    first, stop = frame_range or (frame or 0, None if frame is None else frame+count)
    spans = list(ranges(project, first, stop))
    if not spans:
        yield {}
        return
    cache = (root / ".cache" / "cut-fx").resolve()
    cache.mkdir(parents=True, exist_ok=True)
    fps = project.meta.fps
    delivery = frame is None
    with tempfile.TemporaryDirectory(dir=cache) as directory:
        work = Path(directory)
        result = {}
        total_spans = len(spans)
        for i, (layer, fx, start, end) in enumerate(spans):
            def emit(frac):
                if progress:
                    progress(i + max(0.0, min(1.0, frac)), total_spans)

            emit(0.0)
            if layer.type == "image":
                path = work / f"enhanced-{i}.png"
                from PIL import Image
                _, _, pixels = still_plates(project, root, layer, fx, start/fps,
                                             None if delivery else preview_edge, cancel)
                Image.fromarray(pixels).save(path, compress_level=1)
                result.setdefault(layer.id, []).append((start/fps, end/fps, path))
                emit(1.0)
                continue
            source = work / "input.mp4"
            path = work / f"enhanced-{i}.mp4"
            w, h, rate, actual_source = prepare_input(
                project, root, layer, start, end, source,
                preview_edge if frame is not None else None,
                cancel, delivery=delivery,
                on_progress=lambda p: emit(0.15 * p),
            )
            emit(0.15)
            enhance(
                work, actual_source, path, fx.settings, fx.amount, (w, h, rate), end - start, cancel,
                on_progress=lambda p: emit(0.15 + 0.80 * p),
            )
            emit(0.95)
            if layer.finishMix is not None:
                from motionforge.export.cut_finish import refine
                with _gpu:
                    refine(root, actual_source, path, layer.finishMix, (w, h, rate), end - start, cancel)
            result.setdefault(layer.id, []).append((start/fps, end/fps, path))
            emit(1.0)
        yield result

