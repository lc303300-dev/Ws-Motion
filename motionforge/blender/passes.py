"""Offline Cycles pass conversion. The display image stays separate from scene-linear EXR data."""
from contextlib import nullcontext
import math
from pathlib import Path
import re
import tempfile

import numpy as np
from PIL import Image

from motionforge.io import atomic_json


def indexed(directory, suffix):
    if not directory.is_dir():
        raise ValueError(f"序列目录不存在 {directory}")
    found = {}
    for path in directory.iterdir():
        if path.suffix.lower() != suffix or not path.is_file():
            continue
        match = re.search(r"([0-9]+)$", path.stem)
        if not match or int(match[1]) in found:
            raise ValueError(f"文件名需要唯一的尾部帧号 {path.name}")
        found[int(match[1])] = path
    if not found:
        raise ValueError(f"目录没有 {suffix} 序列 {directory}")
    return found


def shots(numbers, cuts):
    ordered = sorted(numbers)
    if not ordered or ordered[-1]-ordered[0]+1 != len(ordered):
        raise ValueError("序列缺帧")
    if not set(cuts).issubset(numbers):
        raise ValueError("切点超出序列")
    starts = sorted({ordered[0], *cuts})
    return [range(a, b) for a, b in zip(starts, starts[1:]+[ordered[-1]+1])]


def convert(z, x, y, *, near, far, projection, reset):
    """Cycles stores positive camera Z, and previous-minus-current in a Y-up raster."""
    if not (0 < near < far < math.inf and projection in {"PERSP", "ORTHO"}):
        raise ValueError("需要有效的摄影机投影及近远裁剪距离")
    if z.ndim != 2 or x.shape != z.shape or y.shape != z.shape:
        raise ValueError("Z、Vector.X、Vector.Y 需要相同尺寸")
    if np.isnan(z).any() or np.any(z < 0) or not np.isfinite(x).all() or not np.isfinite(y).all():
        raise ValueError("无效的深度或向量数值")
    depth = np.zeros(z.shape, dtype=np.float32)
    valid = (z > 0) & (z < far)
    distance = np.maximum(z[valid].astype(np.float64), near)
    reversed_z = (far-distance)/(far-near)
    if projection == "PERSP":
        reversed_z *= near/distance
    depth[valid] = reversed_z
    motion = np.zeros((*z.shape, 2), dtype=np.float32)
    if not reset:
        motion[..., 0] = x
        motion[..., 1] = -y
    return depth, motion


def read_planes(path, layer, shape):
    try:
        import OpenEXR
    except ImportError as error:
        raise ValueError("读取多层 EXR 需要可选依赖 OpenEXR，见 docs/studio/BLENDER.md") from error
    with OpenEXR.File(str(path), separate_channels=True) as exr:
        if len(exr.parts) != 1:
            raise ValueError("需要单部件多层 EXR")
        header = exr.header()
        if not np.array_equal(header["dataWindow"], header["displayWindow"]):
            raise ValueError("EXR 存在裁剪窗口，需与颜色图完整对齐")
        data = exr.channels()
        names = [layer+"."+key for key in ("Depth.Z", "Vector.X", "Vector.Y")]
        missing = [key for key in names if key not in data]
        if missing:
            raise ValueError("EXR 缺少通道 "+", ".join(missing))
        planes = [np.asarray(data[name].pixels, dtype=np.float32) for name in names]
        if any(p.shape != shape for p in planes):
            raise ValueError("通道尺寸与颜色图不符")
        return planes


def color_frame(path):
    with Image.open(path) as image:
        if image.format != "PNG" or image.mode not in ("RGB", "RGBA"):
            raise ValueError("需要显示变换后的 RGB/RGBA PNG")
        with path.open("rb") as stream:
            if stream.read(25)[24] != 8:
                raise ValueError("颜色图需为 8 位 SDR，避免静默截断")
        return np.asarray(image.convert("RGBA"))


def process(args):
    from motionforge.export.dlss5 import passes_session

    colors = indexed(args.color, ".png")
    exrs = indexed(args.exr, ".exr")
    if colors.keys() != exrs.keys():
        raise ValueError("PNG 与 EXR 帧号不一致")
    groups = shots(colors, args.cuts)
    height, width = color_frame(colors[min(colors)]).shape[:2]
    if min(width, height) < 64 or max(width, height) > 4096:
        raise ValueError("增强组件要求单边 64–4096 像素")
    output = args.output.absolute() if args.output else None
    if output:
        if output.exists() or output.is_symlink():
            raise ValueError("请指定新的输出目录，原序列和已有结果均保留")
        output.parent.mkdir(parents=True, exist_ok=True)
    report = dict(mode="style0-passes-v1" if output else "validate", width=width, height=height,
                  frames=len(colors), shotStarts=[group.start for group in groups],
                  layer=args.layer, near=args.near, far=args.far, projection=args.projection,
                  framesWithDepth=0, framesWithMotion=0, output=str(output) if output else None)
    # Keep unpublished output on the destination volume. One process per temporal history.
    stage = tempfile.TemporaryDirectory(dir=output.parent, prefix=".passes-") if output else nullcontext()
    with stage as tmp:
        for group in groups:
            session = passes_session(width, height, len(group)) if output else nullcontext()
            with session as worker:
                for number in group:
                    try:
                        rgba = color_frame(colors[number])
                        if rgba.shape[:2] != (height, width):
                            raise ValueError("颜色序列尺寸变化")
                        depth, motion = convert(*read_planes(exrs[number], args.layer, (height, width)),
                                                near=args.near, far=args.far, projection=args.projection,
                                                reset=number == group.start)
                    except (ValueError, RuntimeError, OSError) as error:
                        raise ValueError(f"帧 {number} · {error}") from error
                    report["framesWithDepth"] += int(np.any(depth))
                    report["framesWithMotion"] += int(np.any(motion))
                    if worker:
                        pixels = worker.apply_passes(rgba, depth, motion)
                        Image.frombytes("RGBA", (width, height), pixels).save(Path(tmp)/colors[number].name)
        if not report["framesWithDepth"]:
            raise ValueError("整段没有有效深度，请检查 Z 通道及裁剪范围")
        if not report["framesWithMotion"] and len(colors) > len(groups):
            report["warning"] = "整段运动向量为零，请确认是静止镜头或检查 Cycles 运动模糊设置"
        if output:
            atomic_json(Path(tmp)/"passes.json", report)
            Path(tmp).rename(output)
    return report
