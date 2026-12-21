"""Prepare graded source ranges for VE. Never modify the source, title layers or audio."""
import json
import math
import tempfile
from contextlib import contextmanager
from fractions import Fraction
from pathlib import Path
from threading import Event, Lock

import av
import skia

from motionforge.core import cut_color
from motionforge.core.animation import source_time
from motionforge.core.media_video import VideoClip
from motionforge.export import neural

_gpu = Lock()


def ranges(project, first=0, stop=None):
    fps = project.meta.fps
    def frame(t):
        return math.ceil(t * fps - 1e-8)

    for layer in project.compositions["main"].layers:
        if not layer.enabled or layer.type != "video":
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
                yield layer, fx, start, end


def write_input(project, root, layer, start, end, path, edge, cancel, capture=None, *, delivery=False):
    fps = Fraction(project.meta.fps).limit_denominator(100000)
    asset = project.assets[layer.assetId]
    clip = VideoClip(cut_color.original(root, asset), max_edge=edge)
    try:
        if not clip.opaque or clip.stream.codec_context.color_trc in (16, 18):
            raise ValueError("AI 效果条仅支持不透明 SDR 视频")
        with av.open(str(path), "w") as out:
            stream = out.add_stream("libx264", rate=fps)
            stream.pix_fmt = "yuv420p"
            stream.options = {"preset":"veryfast" if delivery else "ultrafast",
                              "crf":"17" if delivery else "0", "threads":"4"}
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
            out.mux(stream.encode())
            return stream.width, stream.height, fps
    finally:
        clip.close()


def enhance(work, source, dest, settings, amount, dims, count, cancel):
    cli = neural.executable()
    config = work / "preset.json"
    config.write_text(json.dumps(neural.preset(settings)), encoding="utf-8")
    raw = work / "raw.mp4"
    raw.unlink(missing_ok=True)
    cmd = [cli, "render", source, "--preset", config, "--nr-preset", settings.profile,
           "--style", settings.style, "--strength", settings.strength, "--codec", "hevc",
           "--quality", "max", "--container", "mp4", "-o", raw, "--json", "--quiet"]
    stop = Event()
    with _gpu:
        if cancel:
            cancel()
        neural.check_plan(json.loads(neural.run([*cmd, "--dry-run"], stop, work)), *dims)
        result = json.loads(neural.run(cmd, stop, work))
    if not result.get("ok") or result.get("completed") != 1:
        raise ValueError("神经渲染失败")
    weight = amount * (1-settings.original)
    if weight == 1:
        raw.replace(dest)
    else:
        neural.run(["ffmpeg", "-nostdin", "-v", "error", "-i", source, "-i", raw,
                    "-filter_complex", f"[0:v][1:v]blend=all_expr=A*{1-weight}+B*{weight}:shortest=1",
                    "-c:v", "libx264", "-preset", "fast", "-crf", "12", dest], stop, work)
    if neural.inspect(dest, stop)[:4] != (*dims, count):
        raise ValueError("增强结果与剪辑区间不一致")


@contextmanager
def prepared(project, root, *, frame=None, count=1, cancel=None, progress=None, preview_edge=1280):
    spans = list(ranges(project, frame or 0, None if frame is None else frame+count))
    if not spans:
        yield {}
        return
    cache = root / ".cache" / "cut-fx"
    cache.mkdir(parents=True, exist_ok=True)
    fps = project.meta.fps
    with tempfile.TemporaryDirectory(dir=cache) as directory:
        work = Path(directory)
        result = {}
        for i, (layer, fx, start, end) in enumerate(spans):
            if progress:
                progress(i, len(spans))
            source = work / "input.mp4"
            path = work / f"enhanced-{i}.mp4"
            dims = write_input(project, root, layer, start, end, source, preview_edge if frame is not None else None, cancel)
            enhance(work, source, path, fx.settings, fx.amount, dims, end-start, cancel)
            if layer.finishMix is not None:
                from motionforge.export.cut_finish import refine
                with _gpu:
                    refine(root, source, path, layer.finishMix, dims, end-start, cancel)
            result.setdefault(layer.id, []).append((start/fps, end/fps, path))
        yield result

