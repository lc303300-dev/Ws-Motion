"""Compare sequential decode and verified random access to a Seedance clip and its proxies."""

import argparse
import json
import math
import random
import subprocess
from pathlib import Path
from statistics import median
from time import perf_counter

import av


def reencode(source, output, video_filter, gop, quality):
    start = perf_counter()
    result = subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(source), "-map", "0:v:0",
         "-an", "-vf", video_filter, "-fps_mode", "passthrough", "-c:v", "libx264", "-preset", "fast",
         "-crf", str(quality), "-g", str(gop), "-sc_threshold", "0", "-bf", "0" if gop == 1 else "2",
         "-pix_fmt", "yuv420p", str(output)],
        capture_output=True, encoding="utf-8", errors="replace", timeout=90,
    )
    if result.returncode:
        raise RuntimeError(result.stderr)
    return perf_counter() - start


def sequential(path, convert):
    with av.open(str(path)) as video:
        stream = video.streams.video[0]
        stream.thread_type = "AUTO"
        stream.codec_context.thread_count = 4
        frame_pts, key_indexes = [], []
        start = perf_counter()
        for frame in video.decode(stream):
            if convert:
                frame.to_ndarray(format="rgba")
            if frame.key_frame:
                key_indexes.append(len(frame_pts))
            frame_pts.append(frame.pts)
        elapsed = perf_counter() - start
        if not frame_pts or any(pts is None for pts in frame_pts):
            raise RuntimeError(f"Missing frame timestamps: {path}")
        return {"width": stream.width, "height": stream.height, "codec": stream.codec_context.name,
                "time_base": float(stream.time_base), "frame_pts": frame_pts,
                "keyframe_indexes": key_indexes, "fps": len(frame_pts) / elapsed}


def random_seeks(path, expected_pts, indexes):
    durations = []
    with av.open(str(path)) as video:
        stream = video.streams.video[0]
        stream.thread_type = "SLICE"
        stream.codec_context.thread_count = 4
        for index in [*indexes[:4], *indexes]:
            target = expected_pts[index]
            start = perf_counter()
            video.seek(target, stream=stream, backward=True, any_frame=False)
            chosen = next((frame for frame in video.decode(stream) if frame.pts >= target), None)
            if chosen is None or chosen.pts != target:
                raise RuntimeError(f"Random seek missed frame {index} (PTS {target}) in {path}")
            chosen.to_ndarray(format="rgba")
            durations.append((perf_counter() - start) * 1000)
    durations = durations[4:]
    p95 = sorted(durations)[math.ceil(0.95 * len(durations)) - 1]
    return {"samples": len(durations), "median_ms": median(durations), "p95_ms": p95,
            "max_ms": max(durations), "exact_pts": len(durations)}


def compare(path, indexes):
    sequential(path, convert=False)
    decoded = sequential(path, convert=False)
    rgba = sequential(path, convert=True)
    seeks = random_seeks(path, decoded["frame_pts"], indexes)
    return {**decoded, "path": str(path), "size_bytes": path.stat().st_size,
            "rgba_fps": rgba["fps"], "random_seek_rgba": seeks}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Original generated Seedance clip (read only)")
    args = parser.parse_args()
    source = args.source.resolve(strict=True)
    output = Path(__file__).resolve().parent / "results" / "B"
    output.mkdir(parents=True, exist_ok=True)

    full_hd = output / "seedance-derived-full-hd.mp4"
    full_hd_filter = "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1"
    full_hd_s = reencode(source, full_hd, full_hd_filter, gop=120, quality=17)
    native_proxy = output / "proxy-native-960.mp4"
    full_hd_proxy = output / "proxy-full-hd-960.mp4"
    proxy_filter = "scale=-2:960:flags=bicubic,setsar=1"
    native_proxy_s = reencode(source, native_proxy, proxy_filter, gop=1, quality=20)
    full_hd_proxy_s = reencode(full_hd, full_hd_proxy, proxy_filter, gop=1, quality=20)

    initial = sequential(source, convert=False)
    indexes = list(range(len(initial["frame_pts"])))
    random.Random(304).shuffle(indexes)
    indexes = indexes[:120]
    measurements = {}
    for key, path in (("native", source), ("native_proxy", native_proxy), ("full_hd_derived", full_hd),
                      ("full_hd_proxy", full_hd_proxy)):
        measurements[key] = compare(path, indexes)

    timeline = [pts * initial["time_base"] for pts in initial["frame_pts"]]
    passed = True
    for key, result in measurements.items():
        timestamps = [pts * result["time_base"] for pts in result.pop("frame_pts")]
        result["frame_count"] = len(timestamps)
        result["max_timeline_delta_ms"] = 1000 * max((abs(a - b) for a, b in zip(timeline, timestamps)), default=0)
        passed &= len(timeline) == len(timestamps) and result["max_timeline_delta_ms"] <= 1
        if key.endswith("proxy"):
            passed &= (len(result["keyframe_indexes"]) == len(timestamps)
                       and result["random_seek_rgba"]["max_ms"] < 25)
        result["keyframe_count"] = len(result["keyframe_indexes"])
        if key.endswith("proxy"):
            result.pop("keyframe_indexes")

    report = {"passed": passed, "pyav_version": av.__version__, "measurements": measurements,
              "full_hd_derivation_seconds": full_hd_s, "native_proxy_seconds": native_proxy_s,
              "full_hd_proxy_seconds": full_hd_proxy_s,
              "seek_scope": "Warm local file; seek + exact PTS decode + RGBA; no LRU, Skia, JPEG or WebSocket"}
    raw = json.dumps(report, ensure_ascii=False, indent=2)
    (output / "metrics.json").write_text(raw + "\n", encoding="utf-8")
    print(raw)
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
