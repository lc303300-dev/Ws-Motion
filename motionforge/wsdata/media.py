"""Only local, single-video SDR MP4s. Compare every presentation timestamp."""
from contextlib import contextmanager
from fractions import Fraction
from hashlib import sha256

import av


@contextmanager
def movie(stream, *, proxy=False):
    # A file object and a fixed demuxer prevent playlist or URL selection.
    with av.open(stream, format="mov", options={"enable_drefs":"0"}) as data:
        if len(data.streams.video) != 1 or (proxy and len(data.streams) != 1):
            raise ValueError("需要单视频轨，代理不能含音频或其他流")
        v = data.streams.video[0]
        if proxy and v.codec_context.name != "h264":
            raise ValueError("代理编码不匹配")
        if v.width <= 0 or v.height <= 0 or (proxy and max(v.width, v.height) > 960):
            raise ValueError("视频尺寸无效")
        if v.sample_aspect_ratio not in (None, 1) or v.metadata.get("rotate","0") != "0":
            raise ValueError("当前代理不支持非方形像素或旋转元数据")
        v.codec_context.thread_count = 2
        yield data, v


def dimensions(width, height, edge):
    if edge not in (640, 960):
        raise ValueError("代理长边仅支持 640 或 960")
    scale = min(1, edge / max(width,height))
    return [max(2, 2*round(side*scale/2)) for side in (width,height)]


class Clock:
    def __init__(self):
        self.sequence = sha256()
        self.start = self.last = None
        self.count = 0

    def push(self, frame):
        if frame.pts is None or not frame.time_base:
            raise ValueError("视频缺失呈现时间")
        t = frame.pts * frame.time_base
        if self.start is None:
            self.start = t
        if self.last is not None and t <= self.last:
            raise ValueError("视频时间戳未严格递增")
        self.last = t
        self.count += 1
        self.sequence.update((str(t-self.start)+"\n").encode("ascii"))
        return t-self.start

    def result(self, size):
        if not self.count:
            raise ValueError("视频无可用帧")
        return dict(size=size, frames=self.count, pts_sha256=self.sequence.hexdigest())


def readback(stream):
    clock = Clock()
    with movie(stream, proxy=True) as (data, v):
        size = [v.width, v.height]
        for frame in data.decode(v):
            if [frame.width, frame.height] != size or frame.format.name != "yuv420p":
                raise ValueError("代理像素格式异常")
            clock.push(frame)
    return clock.result(size)


def transcode(path, dest, edge):
    clock = Clock()
    with path.open("rb") as src, movie(src) as (data, v):
        size = dimensions(v.width, v.height, edge)
        with av.open(str(dest), mode="w", format="mp4") as out:
            st = out.add_stream("libx264", rate=v.average_rate or Fraction(25))
            st.width, st.height = size
            st.pix_fmt = "yuv420p"
            st.options = {"preset":"veryfast", "crf":"23", "threads":"2"}
            st.time_base = st.codec_context.time_base = v.time_base
            for frame in data.decode(v):
                if (frame.rotation or frame.color_trc in (16,18) or
                        any(c.is_alpha for c in frame.format.components) or
                        (frame.width,frame.height) != (v.width,v.height)):
                    raise ValueError("旋转、HDR、透明或动态分辨率视频需单独处理")
                offset = clock.push(frame)
                picture = frame.reformat(*size, format="yuv420p")
                picture.pts = int(offset / v.time_base)
                picture.time_base = v.time_base
                picture.pict_type = 0
                for packet in st.encode(picture):
                    out.mux(packet)
            for packet in st.encode():
                out.mux(packet)
    return clock.result(size)


def timeline_inputs(spec):
    """Resolve enabled visual dependencies inside this project, never unrelated takes."""
    from motionforge.schema import load_project
    from motionforge.schema.project import resolve_asset

    project = load_project(spec)
    deps = set()
    def add(name):
        if name:
            deps.add(resolve_asset(spec.parent, name))

    seen = set()
    def visit(name):
        if name in seen:
            return
        seen.add(name)
        for layer in project.compositions[name].layers:
            if not layer.enabled:
                continue
            if layer.compId:
                visit(layer.compId)
            if layer.assetId:
                asset = project.assets[layer.assetId]
                add(asset.src)
                add(asset.inputLut)
                if asset.neural:
                    add(project.assets[asset.neural.sourceId].src)
            if layer.grade:
                add(layer.grade.inputLut)
            if layer.fontId:
                font = project.fonts[layer.fontId]
                add(font.file)
                add(font.subsetFile)

    visit("main")
    if not any(l.enabled and l.type != "null" for l in project.compositions["main"].layers):
        raise ValueError("当前项目没有启用的画面，可使用 --structure-only")
    for adj in project.adjustments:
        if adj.enabled and adj.amount:
            if adj.kind == "neural":
                raise ValueError("启用了神经增强，请用 --movie 指定已渲染的版本")
            add(adj.lut)
    return project, sorted(deps)


def render_timeline(spec, project, dest, edge):
    import numpy as np
    from motionforge.core.timebase import frame_count
    from motionforge.renderer.skia_engine import Renderer

    canvas = project.meta.renderCanvas
    size = dimensions(canvas.width, canvas.height, edge)
    scale = min(1.0, edge / max(canvas.width, canvas.height))
    fps = Fraction(str(project.meta.fps)).limit_denominator(100000)
    count = frame_count(project.meta.duration, float(fps))
    clock = Clock()
    with Renderer(project, spec.parent, streaming=True) as renderer, av.open(
            str(dest), "w", format="mp4", options={"movflags":"+faststart"}) as out:
        w, h = renderer.size(scale)
        st = out.add_stream("libx264", rate=fps)
        st.width, st.height = size
        st.pix_fmt = "yuv420p"
        st.codec_context.time_base = 1 / fps
        st.options = {"preset":"veryfast", "crf":"23", "threads":"2"}
        for i in range(count):
            rgba = renderer.rgba(float(i / fps), scale=scale, alpha=False)
            pixels = np.frombuffer(rgba, dtype=np.uint8).reshape(h,w,4)
            frame = av.VideoFrame.from_ndarray(pixels, format="rgba").reformat(*size, format="yuv420p")
            frame.time_base = 1 / fps
            frame.pts = i
            clock.push(frame)
            for packet in st.encode(frame):
                out.mux(packet)
        for packet in st.encode():
            out.mux(packet)
    return clock.result(size)
