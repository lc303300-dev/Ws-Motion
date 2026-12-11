"""Compare eight frame-grid samples from AE and Skia using Gaussian SSIM and PSNR."""

import math
from pathlib import Path

import av
import numpy as np
from PIL import Image, ImageDraw

from motionforge.export.ffmpeg_pipe import frame_count
from motionforge.io import atomic_json
from motionforge.renderer.skia_engine import Renderer
from motionforge.schema import load_project


KERNEL = np.exp(-np.arange(-5, 6, dtype=np.float32) ** 2 / (2 * 1.5**2))
KERNEL /= KERNEL.sum()


def gaussian(image):
    height, width = image.shape
    horizontal = np.pad(image, ((0, 0), (5, 5)), mode="reflect")
    intermediate = sum(k * horizontal[:, i:i + width] for i, k in enumerate(KERNEL))
    vertical = np.pad(intermediate, ((5, 5), (0, 0)), mode="reflect")
    return sum(k * vertical[i:i + height] for i, k in enumerate(KERNEL))


def ssim(left, right):
    gray = np.array([.2126, .7152, .0722], dtype=np.float32)
    x, y = left @ gray, right @ gray
    mu, nu = gaussian(x), gaussian(y)
    xx, yy, xy = gaussian(x * x), gaussian(y * y), gaussian(x * y)
    c1, c2 = (255 * .01) ** 2, (255 * .03) ** 2
    scores = (2 * mu * nu + c1) * (2 * (xy - mu * nu) + c2) / (
        (mu * mu + nu * nu + c1) * (np.maximum(0, xx - mu * mu) + np.maximum(0, yy - nu * nu) + c2))
    return min(1.0, float(scores[5:-5, 5:-5].mean() if min(scores.shape) > 10 else scores.mean()))


def sample_points(project, points=8):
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
            delta = a.astype(np.float32) - b
            mse = float((delta**2).mean())
            score = {"frame": index, "time": round(index / fps, 6), "ssim": round(ssim(a, b), 6),
                     "psnr": round(10 * math.log10(255**2 / mse), 3) if mse else None,
                     "meanAbsDiff": round(float(np.abs(delta).mean()), 3)}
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
