"""Build the deterministic local assets for the golden acceptance project."""

import argparse
import math
import subprocess
import wave
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw


ROOT = Path(__file__).resolve().parents[1]


def photo(path):
    image = Image.new("RGB", (574, 372), "#f0ebe0")
    draw = ImageDraw.Draw(image)
    draw.rectangle((13, 13, 560, 321), fill="#172a3e")
    for index in range(28):
        x = 17 + index * 19
        tops = 105 + (index * 31 % 96)
        draw.rectangle((x, tops, x + 14, 319), fill=(34 + index % 4 * 11, 58 + index % 4 * 10, 80 + index % 2 * 14))
        for y in range(tops + 9, 312, 11):
            if (x + y) % 7 < 4:
                draw.rectangle((x + 3, y, x + 10, y + 2), fill="#80a9b4")
    draw.ellipse((400, 42, 474, 116), fill="#efa75b")
    draw.line([(20, 283), (176, 250), (310, 261), (550, 202)], fill="#edbf80", width=5)
    draw.line([(31, 347), (247, 347)], fill="#637080", width=3)
    draw.line([(260, 347), (323, 347)], fill="#a7aaad", width=3)
    image.save(path)


def background(path):
    width, height = 2112, 1188
    y, x = np.mgrid[0:height, 0:width].astype(np.float32)
    radial = np.maximum(0, 1 - np.hypot((x - 1320) / 1530, (y - 555) / 1000))
    rgb = np.dstack((12 + radial * 15, 21 + radial * 34, 32 + radial * 47)).astype(np.uint8)
    image = Image.fromarray(rgb)
    draw = ImageDraw.Draw(image)
    for step in range(-1280, width, 83):
        draw.line((step, 0, step + 1210, height), fill="#284155", width=2)
    for step in range(-1120, width, 133):
        draw.line((step, 0, step + 1690, height), fill="#1c3447", width=2)
        draw.line((step + 1230, 0, step, height), fill="#324b5d", width=1)
    draw.line([(0, 852), (566, 789), (1080, 694), (1540, 546), (2111, 457)], fill="#405d6e", width=4)
    draw.line([(0, 882), (556, 810), (1100, 713), (1550, 569), (2111, 470)], fill="#263f52", width=2)
    temporary = path.with_suffix(".png")
    image.save(temporary)
    try:
        result = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-loop", "1", "-framerate",
                                 "15", "-i", str(temporary), "-vf",
                                 "crop=1920:1080:x='floor(17*t)*2':y='floor(8*t)*2'", "-t", "4.6", "-c:v",
                                 "libx264", "-preset", "fast", "-crf", "17", "-threads", "4", "-pix_fmt", "yuv420p",
                                 "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", str(path)],
                                capture_output=True, encoding="utf-8", errors="replace")
        if result.returncode:
            raise RuntimeError(result.stderr)
    finally:
        temporary.unlink(missing_ok=True)


def write_wave(path, length, signal):
    rate = 48000
    t = np.arange(round(rate * length), dtype=np.float64) / rate
    data = (np.clip(signal(t), -1, 1) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as file:
        file.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        file.writeframes(data.tobytes())


def assets(directory):
    directory.mkdir(parents=True, exist_ok=True)
    photo(directory / "polaroid.png")
    background(directory / "map-plate.mp4")
    write_wave(directory / "bgm.wav", 6.0, lambda t: .12 * sum(np.sin(2 * math.pi * f * t) for f in (110, 164.81, 220))
               * (.6 + .4 * np.cos(2 * math.pi * .75 * t)))
    for name, frequency, length in (("paper", 280, .55), ("route", 460, .45), ("shimmer", 680, .72)):
        write_wave(directory / f"{name}.wav", length, lambda t: .22 * np.sin(2 * math.pi * (frequency * t + 90 * t**2))
                   * np.minimum(1, t * 65) * np.exp(-7 * t / length))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--assets", type=Path, default=ROOT / "tasks/golden/project/assets")
    assets(cli.parse_args().assets)
