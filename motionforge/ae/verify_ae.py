"""Compare eight frame-grid samples from AE and Skia using Gaussian SSIM and PSNR."""

import math
from pathlib import Path

import av
import cv2
import numpy as np
from PIL import Image, ImageDraw

from motionforge.core.timebase import frame_count
from motionforge.io import atomic_json
from motionforge.renderer.skia_engine import Renderer
from motionforge.schema import load_project


KERNEL = np.exp(-np.arange(-5, 6, dtype=np.float64) ** 2 / (2 * 1.5**2))
KERNEL /= KERNEL.sum()
LUMA = np.array([.2126, .7152, .0722], dtype=np.float64)


def gaussian(image):
    return cv2.sepFilter2D(image, -1, KERNEL, KERNEL, borderType=cv2.BORDER_REFLECT_101)


def _scores(left, right):
    # In bright, nearly flat patches E[x²] - E[x]² is ill-conditioned in float32.
    x, y = left @ LUMA, right @ LUMA
    mu, nu = gaussian(x), gaussian(y)
    var_x = np.maximum(0, gaussian(x * x) - mu * mu)
    var_y = np.maximum(0, gaussian(y * y) - nu * nu)
    cross = mu * nu
    covariance = gaussian(x * y) - cross
    c1, c2 = (255 * .01) ** 2, (255 * .03) ** 2
    return ((2 * cross + c1) * (2 * covariance + c2)
            / ((mu * mu + nu * nu + c1) * (var_x + var_y + c2)))


def ssim(left, right):
    height, width = left.shape[:2]
    if min(height, width) <= 10:
        return min(1., float(_scores(left, right).mean()))
    # Compute windows with a five-pixel halo. Memory stays bounded on 4K/8K
    # exports and internal stripe boundaries never contribute reflected pixels.
    stripe = max(16, (256 * 1024) // width)
    sums = []
    for start in range(0, height - 10, stripe):
        region = slice(start, min(height, start + stripe + 10))
        scores = _scores(left[region], right[region])
        sums.append(float(scores[5:-5, 5:-5].sum()))
    return min(1., math.fsum(sums) / ((height - 10) * (width - 10)))


def sample_points(project, points=8):
    if points < 1:
        raise ValueError("对帧数量至少为 1")
    count = frame_count(project.meta.duration, project.meta.fps)
    return sorted({min(count - 1, round((i + .5) * count / points)) for i in range(points)})


def samples(source, ids):
    if source.is_dir():
        for index in ids:
            files = [path for path in source.glob(f"sample-{index}-*") if path.suffix.lower() in {".tif", ".tiff"}]
            if len(files) != 1:
                raise ValueError(f"expected one TIFF for frame {index}, found {len(files)}")
            with Image.open(files[0]) as image:
                yield index, np.asarray(image.convert("RGB"))
    else:
        with av.open(str(source)) as stream:
            video = stream.streams.video[0]
            video.thread_type = "AUTO"
            video.codec_context.thread_count = 4
            for index, decoded in enumerate(stream.decode(video)):
                if index in ids:
                    yield index, decoded.to_ndarray(format="rgb24")
                if index >= ids[-1]:
                    break


def verify_ae(spec: Path, movie: Path, *, points=8, project=None, progress=None):
    project = project or load_project(spec)
    fps = project.meta.fps
    ids = sample_points(project, points)
    width, height = project.meta.renderCanvas.width, project.meta.renderCanvas.height
    thumb_w = min(640, width)
    thumb_h = max(1, round(thumb_w * height / width))
    sheet = Image.new("RGB", (2 * thumb_w, len(ids) * (thumb_h + 25)), "#121822")
    draw = ImageDraw.Draw(sheet)
    rows = []
    with Renderer(project, spec.resolve().parent) as renderer:
        for index, a in samples(movie, ids):
            b = np.frombuffer(renderer.rgba(index / fps), np.uint8).reshape(height, width, 4)[:, :, :3]
            if a.shape != b.shape:
                raise ValueError(f"AE frame {index} has shape {a.shape}, expected {b.shape}")
            b = np.ascontiguousarray(b)
            mse = cv2.norm(a, b, cv2.NORM_L2SQR) / a.size
            score = {"frame": index, "time": round(index / fps, 6), "ssim": round(ssim(a, b), 6) if mse else 1.,
                     "psnr": round(10 * math.log10(255**2 / mse), 3) if mse else None,
                     "meanAbsDiff": round(cv2.norm(a, b, cv2.NORM_L1) / a.size, 3) if mse else 0.}
            y = len(rows) * (thumb_h + 25)
            draw.text((6, y + 4), f"AE  {score['time']:5.3f}s  SSIM {score['ssim']:.4f}", fill="white")
            draw.text((thumb_w + 6, y + 4), "Skia", fill="white")
            for col, pixels in enumerate((a, b)):
                thumb = Image.fromarray(pixels).resize((thumb_w, thumb_h), Image.Resampling.LANCZOS)
                sheet.paste(thumb, (col * thumb_w, y + 25))
            rows.append(score)
            if progress:
                progress(len(rows), len(ids))
            if len(rows) == len(ids):
                break
    report_dir = movie if movie.is_dir() else movie.parent
    compare_path = report_dir / "compare.png"
    sheet.save(compare_path)
    mean = sum(row["ssim"] for row in rows) / len(rows) if rows else 0.0
    result = {"pass": len(rows) == len(ids) and mean >= .96, "meanSSIM": round(mean, 6),
              "threshold": .96, "points": rows, "compare": str(compare_path)}
    atomic_json(report_dir / "compare.json", result)
    return result
