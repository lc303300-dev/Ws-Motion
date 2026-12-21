"""Compare time-coded samples from two local videos without scoring them."""
import argparse
import math
from pathlib import Path

import av
from PIL import Image, ImageDraw, ImageFont, ImageOps


def sample(container, seconds):
    """Read the frame on screen at the requested offset from the video start."""
    if not math.isfinite(seconds) or seconds < 0:
        raise ValueError("Choose finite non-negative times")
    stream = container.streams.video[0]
    base = stream.time_base
    start = stream.start_time or 0
    ticks = start + math.floor(seconds / float(base) + 1e-7)
    if stream.duration is not None and ticks >= start + stream.duration:
        raise ValueError(f"{seconds:g}s exceeds {container.name}")
    container.seek(ticks, stream=stream)
    chosen = None
    for frame in container.decode(stream):
        if frame.pts is None:
            continue
        if frame.pts > ticks:
            break
        chosen = frame
        if frame.pts == ticks:
            break
    else:
        if chosen is not None:
            duration = getattr(chosen, "duration", None)
            if not duration and stream.average_rate:
                duration = round(1 / (stream.average_rate * base))
            if ticks >= chosen.pts + (duration or 1):
                chosen = None
    if chosen is None:
        raise ValueError(f"No frame at {seconds:g}s in {container.name}")
    image = chosen.to_image()
    aspect = stream.sample_aspect_ratio
    if aspect and aspect != 1:
        image = image.resize((round(image.width * aspect), image.height))
    rotation = getattr(chosen, "rotation", 0)
    if rotation:
        image = image.rotate(rotation, expand=True)
    return image, float((chosen.pts - start) * base)


def compare(reference, current, pairs, offsets, width):
    height = round(width * 9 / 16)
    bar = max(24, width // 22)
    row = height + bar
    board = Image.new("RGB", (2 * width + 4, row * len(pairs) * len(offsets)), "#101415")
    draw = ImageDraw.Draw(board)
    font = ImageFont.load_default(size=round(bar * 0.6))
    y = 0
    with av.open(str(reference)) as left, av.open(str(current)) as right:
        for index, (a, b) in enumerate(pairs, 1):
            for offset in offsets:
                for x, label, source, time in (
                    (0, "REFERENCE", left, a + offset),
                    (width + 4, "CURRENT", right, b + offset),
                ):
                    image, actual = sample(source, time)
                    draw.text((x + 8, y + 2), f"{index:02d}   {label}    {actual:.3f}s",
                              font=font, fill="#f3e9d4")
                    fit = ImageOps.contain(image, (width, height), Image.Resampling.LANCZOS)
                    board.paste(fit, (x + (width - fit.width) // 2, y + bar + (height - fit.height) // 2))
                y += row
    return board


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path)
    parser.add_argument("current", type=Path)
    parser.add_argument("--pair", nargs=2, type=float, action="append", required=True,
                        metavar=("REF_SEC", "CURRENT_SEC"))
    parser.add_argument("--offsets", nargs="+", type=float, default=[0.0], help="seconds per pair")
    parser.add_argument("--width", type=int, default=800, help="width per column")
    parser.add_argument("-o", "--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.suffix.lower() not in {".jpg", ".jpeg", ".png"}:
        parser.error("Choose a new JPEG or PNG output")
    if args.width < 320 or not all(p.is_file() for p in (args.reference, args.current)):
        parser.error("Supply two local files and a column width of at least 320")
    try:
        board = compare(args.reference, args.current, args.pair, args.offsets, args.width)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("xb") as output:
            board.save(output, format="PNG" if args.output.suffix.lower() == ".png" else "JPEG",
                       quality=95, subsampling=0)
    except (ValueError, OSError, IndexError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
