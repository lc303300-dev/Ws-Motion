"""Optional per-shot finishing using the grade desk's existing shader and skin model."""
from functools import lru_cache
from threading import Event

import av
import numpy as np

from motionforge.core.encoding import seek_interval
from motionforge.export import neural
from motionforge.grading import finish, mattes
from motionforge.grading.neural_mix import Mixer


@lru_cache(maxsize=1)
def session(model, stamp):
    return mattes.create_session(model)


def model_path(root):
    return root.parent / "02-work" / "selfie_multiclass_256.onnx"


def matte(root, frame):
    path = model_path(root)
    if not path.is_file():
        raise ValueError("本任务缺少肤色分区模型 selfie_multiclass_256.onnx")
    rgb = frame.reformat(format="rgb24", src_colorspace="ITU709").to_ndarray()
    mask = mattes.segment(session(path, path.stat().st_mtime_ns), rgb)
    return np.rint(mask * 255).astype("uint8")


def plates(frames):
    return tuple(f.reformat(format="yuv420p10le") for f in frames)


def refine(root, source, path, mix, dims, count, cancel):
    dest = path.with_suffix(".finish.mp4")
    w, h, fps = dims
    with av.open(str(source)) as a, av.open(str(path)) as b, av.open(str(dest), "w", options={"movflags": "+faststart"}) as out:
        stream = out.add_stream("hevc_nvenc", rate=fps)
        stream.codec_context.gop_size = seek_interval(fps)
        stream.width, stream.height = w, h
        stream.pix_fmt = "p010le"
        stream.options = {"preset":"p5", "rc":"vbr", "cq":"14", "b":"0", "profile":"main10"}
        cc = stream.codec_context
        cc.codec_tag = "hvc1"
        cc.colorspace = cc.color_primaries = cc.color_trc = cc.color_range = 1
        ctx = finish.get_context()
        proc = None
        try:
            for i, frames in enumerate(zip(a.decode(video=0), b.decode(video=0), strict=True)):
                if cancel:
                    cancel()
                if any(f.pts * f.time_base != i / fps for f in frames):
                    raise ValueError("精修底片未对帧")
                pair = plates(frames)
                if proc is None:
                    proc = Mixer(ctx, pair, mix)
                frame = proc.render(pair, matte(root, pair[0]), i)
                frame.time_base = 1 / fps
                out.mux(stream.encode(frame))
            out.mux(stream.encode())
        finally:
            if proc:
                proc.close()
            ctx.release()
    if neural.inspect(dest, Event())[:4] != (*dims, count):
        raise ValueError("精修帧数与剪辑区间不一致")
    dest.replace(path)

