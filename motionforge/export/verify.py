"""Full decode, timestamp, activity and still-window gates adapted from verify_mp4.py."""

import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from subprocess import run

import av
import numpy as np
from PIL import Image

from motionforge.export.ffmpeg_pipe import frame_count


def probe(path: Path):
    result = run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
                 capture_output=True, encoding="utf-8", errors="replace", check=True)
    return json.loads(result.stdout)


def window_frames(window, fps, expected):
    start = round(window[0] * fps)
    end = min(expected - 1, round(window[1] * fps))
    if not 0 <= start < end:
        raise ValueError(f"verification window {window} covers fewer than two frames")
    return start, end


def difference(a, b):
    return np.abs(a.astype(np.int16) - b.astype(np.int16)).max(axis=2)


def verify(path: Path, project=None, *, still=None, motion=None, reference=None, reference_time=None, out_dir=None,
           ink_background=None, ink_boxes=None, progress=None):
    started = time.perf_counter()
    metadata = probe(path)
    video = next((stream for stream in metadata["streams"] if stream["codec_type"] == "video"), None)
    audio = next((stream for stream in metadata["streams"] if stream["codec_type"] == "audio"), None)
    if video is None:
        raise ValueError(f"no video stream: {path}")
    audio_pool = ThreadPoolExecutor(max_workers=1) if audio else None
    audio_future = (
        audio_pool.submit(
            run,
            ["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:a:0", "-f", "null", "-"],
            capture_output=True, encoding="utf-8", errors="replace",
        )
        if audio_pool else None
    )
    try:
        with av.open(str(path)) as container:
            stream = container.streams.video[0]
            stream.thread_type = "AUTO"
            stream.codec_context.thread_count = min(12, os.cpu_count() or 4)
            fps = project.meta.fps if project else float(stream.average_rate or stream.guessed_rate)
            expected = (frame_count(project.meta.duration, fps) if project else int(video.get("nb_frames") or
                        round(float(video.get("duration") or metadata["format"]["duration"]) * fps)))
            still = still if still is not None else (project.meta.stillWindows if project else [])
            motion = motion if motion is not None else (project.meta.motionWindows if project else [])
            still_ranges = [window_frames(window, fps, expected) for window in still]
            motion_ranges = [window_frames(window, fps, expected) for window in motion]
            checks = [{"frames": [a, b], "maxDiff": 0, "pxGt8": 0} for a, b in still_ranges]
            frames = set(n for a, b in motion_ranges for n in (a, b))
            comparison = min(expected - 1, round((reference_time if reference_time is not None else (expected - 1) / fps) * fps))
            if out_dir or reference:
                frames.update((0, comparison))
            sampled = {}
            prev = None
            count = 0
            timestamp_errors = 0
            start_time = None
            last_time = None
            decode_error = None
            try:
                for i, frame in enumerate(container.decode(stream)):
                    count += 1
                    timestamp = frame.time
                    if timestamp is not None:
                        start_time = timestamp if start_time is None else start_time
                        last_time = timestamp
                        if abs(timestamp - start_time - i / fps) > max(0.002, .15 / fps):
                            timestamp_errors += 1
                    else:
                        timestamp_errors += 1
                    active = [check for check in checks if check["frames"][0] <= i <= check["frames"][1]]
                    if active or i in frames:
                        current = frame.to_ndarray(format="rgb24")
                        if i in frames:
                            sampled[i] = current
                        if prev is not None and any(i > check["frames"][0] for check in active):
                            delta = difference(current, prev)
                            peak, changed = int(delta.max()), int((delta > 8).sum())
                            for check in active:
                                if i > check["frames"][0]:
                                    check["maxDiff"] = max(peak, check["maxDiff"])
                                    check["pxGt8"] = max(changed, check["pxGt8"])
                        prev = current if active else None
                    else:
                        prev = None
                    if progress:
                        progress(count, expected)
            except av.error.FFmpegError as error:
                decode_error = str(error)

        if audio:
            audio_duration = float(audio.get("duration") or metadata["format"]["duration"])
            audio_start = float(audio.get("start_time") or 0)
            audio_end = audio_start + audio_duration
            audio_decode = audio_future.result()
            audio_ok = audio_decode.returncode == 0 and not audio_decode.stderr.strip()
            audio_error = audio_decode.stderr.strip() or None
        else:
            audio_end, audio_error = None, None
            audio_ok = not (project and any(tr.enabled and tr.start < project.meta.duration for tr in project.audio.tracks))
    finally:
        if audio_pool is not None:
            audio_pool.shutdown(wait=False)
    video_end = (last_time + 1 / fps) if last_time is not None else 0.0
    duration_error = abs(video_end - audio_end) if audio_end is not None else 0.0
    for check in checks:
        check["pass"] = check["frames"][1] < count and check["maxDiff"] <= 30 and check["pxGt8"] <= 5
    activity = []
    for a, b in motion_ranges:
        delta = difference(sampled[a], sampled[b]) if a in sampled and b in sampled else None
        fraction = float((delta > 8).mean() * 100) if delta is not None else 0.0
        activity.append({"frames": [a, b], "meanDiff": float(delta.mean()) if delta is not None else None,
                         "pctGt8": fraction, "pass": fraction > .1})
    match = None
    if reference:
        if comparison not in sampled:
            raise ValueError(f"reference frame {comparison} is missing")
        with Image.open(reference) as image:
            wanted = np.asarray(image.convert("RGB"))
        actual = sampled[comparison]
        if actual.shape != wanted.shape:
            raise ValueError(f"reference image shape {wanted.shape} differs from output {actual.shape}")
        mean = float(np.abs(actual.astype(np.int16) - wanted.astype(np.int16)).mean())
        match = {"frame": comparison, "meanDiff": mean, "pass": mean <= 8}
        if ink_background and ink_boxes and project:
            from motionforge.importers.ink_verify import drift

            with Image.open(ink_background) as image:
                background = np.asarray(image.convert("RGB").resize((actual.shape[1], actual.shape[0]), Image.Resampling.LANCZOS))
            comp = project.compositions["main"]
            factor = min(actual.shape[1] / comp.width, actual.shape[0] / comp.height)
            offset = ((actual.shape[1] - comp.width * factor) / 2, (actual.shape[0] - comp.height * factor) / 2)
            alignment = drift(wanted, actual, background, ink_boxes, factor, offset)
            match.update({**alignment, "pass": match["pass"] and alignment["pass"]})
    if out_dir:
        out_dir.mkdir(parents=True, exist_ok=True)
        for index, pixels in sampled.items():
            Image.fromarray(pixels).save(out_dir / f"frame-{index:06d}.png")
    geometry_ok = not project or (video["width"] == project.meta.renderCanvas.width
                                  and video["height"] == project.meta.renderCanvas.height)
    passed = (decode_error is None and count == expected and not timestamp_errors and geometry_ok and audio_ok
              and duration_error < 1 / fps and all(row["pass"] for row in checks + activity)
              and (match is None or match["pass"]))
    return {"path": str(path.resolve()), "pass": passed,
            "video": {"codec": video["codec_name"], "width": video["width"], "height": video["height"],
                      "bitrateMbps": float(video.get("bit_rate", 0)) / 1e6, "fps": fps},
            "fullDecode": {"frames": count, "expected": expected, "timestampErrors": timestamp_errors,
                           "error": decode_error, "audioError": audio_error},
            "audio": {"codec": audio.get("codec_name") if audio else None, "durationDelta": duration_error},
            "antiJitter": checks, "motionAlive": activity, "reference": match,
            "verifySeconds": round(time.perf_counter() - started, 3)}
