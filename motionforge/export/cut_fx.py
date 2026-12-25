"""Prepare graded source ranges for VE. Never modify the source, title layers or audio."""
import json
import math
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
import skia

from motionforge.core import cut_color
from motionforge.core.animation import source_time
from motionforge.core.media_video import VideoClip
from motionforge.export import neural

_gpu = Lock()
_PCT = re.compile(r"(\d+(?:\.\d+)?)%")


def _run_checked(cmd, cancel, cwd):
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
        t_out = threading.Thread(target=lambda: out_parts.append(proc.stdout.read()), daemon=True)
        t_err = threading.Thread(target=lambda: err_parts.append(proc.stderr.read()), daemon=True)
        t_out.start()
        t_err.start()
        deadline = time.monotonic() + 21600
        try:
            while proc.poll() is None:
                if cancel:
                    cancel()
                if time.monotonic() > deadline:
                    raise RuntimeError("处理超时")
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
        err = "".join(err_parts)
        if proc.returncode:
            raise RuntimeError((err.strip() or out.strip() or f"退出码 {proc.returncode}")[-800:])
        return out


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


def _verify_output(path, dims, count, cancel):
    with av.open(str(path)) as container:
        stream = container.streams.video[0]
        if stream.width != dims[0] or stream.height != dims[1]:
            raise ValueError("增强结果与剪辑区间尺寸不一致")
        if stream.frames and stream.frames > 0:
            if stream.frames != count:
                raise ValueError("增强结果与剪辑区间帧数不一致")
            return
    stop = threading.Event()
    if cancel:
        cancel()
    if neural.inspect(path, stop)[:4] != (*dims, count):
        raise ValueError("增强结果与剪辑区间不一致")


def ranges(project, first=0, stop=None):
    fps = project.meta.fps
    def frame(t):
        return math.ceil(t * fps - 1e-8)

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
    clip = VideoClip(cut_color.original(root, asset), max_edge=edge)
    try:
        if not clip.opaque or clip.stream.codec_context.color_trc in (16, 18):
            raise ValueError("AI 效果条仅支持不透明 SDR 视频")
        total = max(1, end - start)
        with av.open(str(path), "w") as out:
            stream = out.add_stream("libx264", rate=fps)
            stream.pix_fmt = "yuv420p"
            stream.options = {"preset": "veryfast", "crf": "14" if delivery else "0", "threads": "8" if delivery else "4"}
            for i in range(start, end):
                if cancel:
                    cancel()
                t = i / project.meta.fps
                image = clip.at(source_time(layer, t, clip.duration, clip.rate))
                if capture is not None:
                    capture.append(image.toarray(colorType=skia.kRGBA_8888_ColorType)[:, :, :3].copy())
                image = cut_color.grade_image(image, cut_color.recipe(project, root, layer, t))
                frame = av.VideoFrame.from_ndarray(image.toarray(colorType=skia.kRGBA_8888_ColorType), format="rgba")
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


def prepare_input(project, root, layer, start, end, path, edge, cancel, *, delivery=False, on_progress=None):
    """Fast-path ungraded SDR full-size clips via direct pass-through or FFmpeg trim."""
    if (edge is None and not _needs_color_pass(project, root, layer, start, end)
            and not layer.timeRemap and not layer.loop and layer.playbackRate == 1):
        asset = project.assets[layer.assetId]
        src = cut_color.original(root, asset).resolve()
        path = Path(path).resolve()
        fps = Fraction(project.meta.fps).limit_denominator(100000)
        with av.open(str(src)) as container:
            stream = container.streams.video[0]
            if stream.codec_context.color_trc in (16, 18):
                raise ValueError("AI 效果条仅支持不透明 SDR 视频")
            if stream.width % 2 or stream.height % 2:
                raise ValueError("AI 效果条要求偶数画幅")
            src_rate = stream.average_rate or stream.guessed_rate
            src_frames = stream.frames
            first_frame = next(container.decode(stream), None)
            if first_frame is None:
                raise ValueError("未解码出视频帧")
            if any(c.is_alpha for c in first_frame.format.components):
                raise ValueError("AI 效果条仅支持不透明 SDR 视频")
            same_rate = src_rate is not None and abs(float(src_rate) - float(fps)) < 1e-3
            full_clip = (
                same_rate and layer.start == 0 and layer.mediaStart == 0
                and start == 0 and src_frames > 0 and end == src_frames
            )
            if full_clip:
                if on_progress:
                    on_progress(1.0)
                return stream.width, stream.height, fps, src
            from motionforge.export.ffmpeg_pipe import _nvenc_available
            src_start_s = layer.mediaStart + (start / project.meta.fps - layer.start)
            count = end - start
            codec_args = (
                ["-c:v", "h264_nvenc", "-preset", "p4", "-rc", "vbr", "-cq", "14", "-b:v", "0"]
                if _nvenc_available()
                else ["-c:v", "libx264", "-preset", "veryfast", "-crf", "14", "-threads", "8"]
            )
            cmd = [
                "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                "-ss", f"{max(0.0, src_start_s):.6f}", "-i", str(src),
                "-frames:v", str(count), "-r", str(fps), "-an",
                "-pix_fmt", "yuv420p", *codec_args, str(path),
            ]
            _run_checked(cmd, cancel, path.parent)
            if on_progress:
                on_progress(1.0)
            return stream.width, stream.height, fps, path
    dims = write_input(project, root, layer, start, end, path, edge, cancel, delivery=delivery, on_progress=on_progress)
    return (*dims, path)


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
        neural.check_plan(json.loads(_run_checked([*cmd, "--dry-run"], cancel, work)), *dims)
        result = json.loads(_run_ve_with_progress(cmd, cancel, work, on_progress=on_progress))
    if not result.get("ok") or result.get("completed") != 1:
        raise ValueError("神经渲染失败")
    weight = amount * (1-settings.original)
    if weight == 1:
        raw.replace(dest)
    else:
        _run_checked(["ffmpeg", "-nostdin", "-v", "error", "-i", source, "-i", raw,
                      "-filter_complex", f"[0:v][1:v]blend=all_expr=A*{1-weight}+B*{weight}:shortest=1",
                      "-c:v", "libx264", "-preset", "veryfast", "-crf", "12", "-threads", "8", dest], cancel, work)
    _verify_output(dest, dims, count, cancel)


def still_plates(project, root, layer, fx, t, edge, cancel=None):
    """Enhance once per source span, before the animated transform and masks."""
    import cv2
    import numpy as np
    from PIL import Image
    from motionforge.schema.project import resolve_asset
    from motionforge.studio import cut_live

    with Image.open(resolve_asset(root, project.assets[layer.assetId].src)) as source:
        image = source.convert("RGBA")
        if edge:
            image.thumbnail((edge, edge), Image.Resampling.LANCZOS)
        raw = np.asarray(image)
        cube = cut_color.recipe(project, root, layer, t)
        original = np.asarray(image.filter(cube[1])) if cube else raw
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
def prepared(project, root, *, frame=None, count=1, cancel=None, progress=None, preview_edge=1280):
    spans = list(ranges(project, frame or 0, None if frame is None else frame+count))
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

