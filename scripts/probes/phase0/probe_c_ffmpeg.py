"""Pipe Skia frames to FFmpeg and compare decoded straight-alpha composites."""

import json
import subprocess
from pathlib import Path
from statistics import median
from time import perf_counter

import numpy as np
import skia
from PIL import Image


RGBA = skia.ColorType.kRGBA_8888_ColorType
PREMUL = skia.AlphaType.kPremul_AlphaType
STRAIGHT = skia.AlphaType.kUnpremul_AlphaType


def run(args):
    result = subprocess.run(args, capture_output=True, encoding="utf-8", errors="replace", timeout=60)
    if result.returncode:
        raise RuntimeError(result.stderr)
    return result.stdout


def rgba_info(width, height, alpha_type):
    return skia.ImageInfo.Make(width, height, RGBA, alpha_type)


def gradient(canvas, y, width, height, rgb, opaque):
    left_alpha = 255 if opaque else 0
    shader = skia.GradientShader.MakeLinear(
        [skia.Point(24, y), skia.Point(width - 24, y)],
        [skia.ColorSetARGB(left_alpha, *rgb), skia.ColorSetARGB(255, *rgb)],
    )
    canvas.drawRect(skia.Rect.MakeXYWH(24, y, width - 48, height), skia.Paint(Shader=shader))


def paint_frame(surface, width, height, index, transparent):
    canvas = surface.getCanvas()
    canvas.clear(skia.ColorTRANSPARENT if transparent else skia.ColorSetRGB(18, 24, 35))
    gradient(canvas, 40, width, height // 4, (240, 108, 46), not transparent)
    gradient(canvas, height // 2 + 15, width, height // 4, (56, 160, 242), not transparent)
    canvas.drawCircle(35 + index * 7, height - 25, 14, skia.Paint(Color=0xB0D4EF59, AntiAlias=True))


def encode(output, width, height, count, transparent, options):
    source_info = rgba_info(width, height, PREMUL)
    target_info = rgba_info(width, height, STRAIGHT)
    buffer = bytearray(width * height * 4)
    if transparent:
        surface = skia.Surface.MakeRaster(source_info)
    else:
        surface = skia.Surface.MakeRasterDirect(source_info, buffer, width * 4)
    args = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo", "-pixel_format", "rgba",
            "-video_size", f"{width}x{height}", "-framerate", "30", "-i", "pipe:0", "-an", *options,
            "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", str(output)]

    render_ms = []
    start = perf_counter()
    first_frame = b""
    with output.with_suffix(".log").open("w+", encoding="utf-8", errors="replace") as log:
        # Raw pixels use a binary pipe. FFmpeg's textual diagnostics go to the UTF-8 log.
        with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=log) as encoder:
            try:
                for i in range(count):
                    before = perf_counter()
                    paint_frame(surface, width, height, i, transparent)
                    if transparent and not surface.readPixels(target_info, buffer, width * 4):
                        raise RuntimeError("Skia straight-alpha readPixels failed")
                    render_ms.append((perf_counter() - before) * 1000)
                    if i == 0:
                        first_frame = bytes(buffer)
                    encoder.stdin.write(buffer)
                encoder.stdin.close()
                encoder.wait(timeout=60)
            except BrokenPipeError:
                encoder.wait(timeout=15)
            except (subprocess.TimeoutExpired, RuntimeError):
                encoder.kill()
                raise
            if encoder.returncode:
                log.seek(0)
                raise RuntimeError(log.read())
    return first_frame, perf_counter() - start, median(render_ms)


def inspect(output):
    return json.loads(run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames", "-show_entries",
                           "stream=codec_name,profile,pix_fmt,width,height,nb_read_frames,avg_frame_rate,bit_rate:"
                           "stream_tags=alpha_mode:format=bit_rate", "-of", "json", str(output)]))


def decode_first(path, width, height, forced_decoder=None):
    raw_path = path.with_suffix(".rgba")
    decoder = ["-c:v", forced_decoder] if forced_decoder else []
    run(["ffmpeg", "-v", "error", "-y", *decoder, "-i", str(path), "-frames:v", "1",
         "-pix_fmt", "rgba", "-f", "rawvideo", str(raw_path)])
    return np.frombuffer(raw_path.read_bytes(), dtype=np.uint8).reshape(height, width, 4)


def composite(pixels, background):
    f = pixels.astype(np.float32)
    alpha = f[:, :, 3:] / 255
    return np.rint(f[:, :, :3] * alpha + background * (1 - alpha)).astype(np.uint8)


def alpha_metrics(reference, decoded):
    height, width, _ = reference.shape
    edge = np.zeros((height, width), dtype=bool)
    edge[48:40 + height // 4 - 8, 32:width - 32] = True
    edge[height // 2 + 23:height // 2 + 7 + height // 4, 32:width - 32] = True
    edge &= (reference[:, :, 3] >= 32) & (reference[:, :, 3] <= 224)
    alpha_error = np.abs(decoded[:, :, 3].astype(np.int16) - reference[:, :, 3])
    xyz = {}
    for background in (0, 255):
        difference = composite(decoded, background).astype(np.int16) - composite(reference, background)
        xyz["black" if background == 0 else "white"] = int(np.abs(difference[edge]).max())
    x, y = width // 2, 55
    return {"edge_pixels": int(edge.sum()), "alpha_max_error": int(alpha_error.max()),
            "max_composited_rgb_error": xyz, "rgba_at_half_alpha": decoded[y, x].tolist(),
            "rgb_error_p95_on_edge": float(np.percentile(
                np.abs(decoded[:, :, :3].astype(np.int16) - reference[:, :, :3])[edge], 95))}


def main():
    output = Path(__file__).resolve().parent / "results" / "C"
    output.mkdir(parents=True, exist_ok=True)
    opaque_path = output / "opaque-25mbps.mp4"
    scale709 = "scale=out_color_matrix=bt709:out_range=tv,format="
    opaque_raw, opaque_seconds, opaque_frame_ms = encode(
        opaque_path, 1920, 1080, 60, False,
        ["-vf", scale709 + "yuv420p", "-c:v", "libx264", "-preset", "veryfast", "-threads:v", "4",
         "-b:v", "25M", "-minrate", "25M", "-maxrate", "25M", "-bufsize", "25M",
         "-x264-params", "nal-hrd=cbr:filler=1:vbv-init=1", "-movflags", "+faststart"],
    )
    opaque = inspect(opaque_path)
    opaque_stream = opaque["streams"][0]
    bitrate = int(opaque_stream["bit_rate"])
    # The center of a flat color band avoids codec subsampling at the boundaries.
    opaque_rgb = decode_first(opaque_path, 1920, 1080)[100, 960, :3].tolist()
    offset = (100 * 1920 + 960) * 4
    expected_rgb = list(opaque_raw[offset:offset + 3])
    passed = (opaque_stream["codec_name"] == "h264" and opaque_stream["width"] == 1920
              and opaque_stream["height"] == 1080 and opaque_stream["nb_read_frames"] == "60"
              and opaque_stream["avg_frame_rate"] == "30/1" and abs(bitrate / 25_000_000 - 1) <= 0.02
              and expected_rgb == [240, 108, 46]
              and max(abs(a - b) for a, b in zip(opaque_rgb, expected_rgb, strict=True)) <= 4)

    width, height = 640, 360
    cases = (("prores", output / "straight-alpha.mov", None,
              ["-vf", scale709 + "yuva444p10le", "-c:v", "prores_ks", "-profile:v", "4", "-alpha_bits", "16"]),
             ("vp9", output / "straight-alpha.webm", "libvpx-vp9",
              ["-vf", scale709 + "yuva420p", "-c:v", "libvpx-vp9", "-lossless", "1", "-b:v", "0",
               "-deadline", "good", "-cpu-used", "4", "-threads:v", "4"]))
    montage = Image.new("RGB", (3 * width, 2 * height))
    alpha_runs = {}
    for column, (name, path, decoder, options) in enumerate(cases, 1):
        raw, elapsed, render_ms = encode(path, width, height, 12, True, options)
        reference = np.frombuffer(raw, dtype=np.uint8).reshape(height, width, 4)
        decoded = decode_first(path, width, height, decoder)
        stream = inspect(path)["streams"][0]
        metrics = alpha_metrics(reference, decoded)
        expected_alpha_signal = (stream["pix_fmt"].startswith("yuva") if name == "prores"
                                 else stream.get("tags", {}).get("alpha_mode") == "1")
        passed &= (stream["codec_name"] == name and stream["nb_read_frames"] == "12"
                   and expected_alpha_signal and metrics["alpha_max_error"] <= 6
                   and max(metrics["max_composited_rgb_error"].values()) <= 8)
        alpha_runs[name] = {"stream": stream, "seconds": elapsed, "draw_and_read_median_ms": render_ms, **metrics}
        for row, background in enumerate((0, 255)):
            montage.paste(Image.fromarray(composite(reference, background)), (0, row * height))
            montage.paste(Image.fromarray(composite(decoded, background)), (column * width, row * height))

    premul_surface = skia.Surface.MakeRaster(rgba_info(width, height, PREMUL))
    paint_frame(premul_surface, width, height, 0, True)
    wrong = bytearray(width * height * 4)
    if not premul_surface.readPixels(rgba_info(width, height, PREMUL), wrong, width * 4):
        raise RuntimeError("Cannot read the premultiplied negative control")
    control = np.frombuffer(wrong, dtype=np.uint8).reshape(height, width, 4)
    negative = alpha_metrics(reference, control)
    passed &= negative["max_composited_rgb_error"]["black"] >= 35
    montage.save(output / "composites.png")

    report = {"passed": passed, "ffmpeg": run(["ffmpeg", "-version"]).splitlines()[0],
              "opaque": {**opaque, "seconds": opaque_seconds, "draw_median_ms": opaque_frame_ms,
                         "decoded_rgb": opaque_rgb, "source_rgb": expected_rgb},
              "alpha_runs": alpha_runs, "premul_as_straight_negative_control": negative}
    raw = json.dumps(report, ensure_ascii=False, indent=2)
    (output / "metrics.json").write_text(raw + "\n", encoding="utf-8")
    print(raw)
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
