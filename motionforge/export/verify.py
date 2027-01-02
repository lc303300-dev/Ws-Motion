"""Full decode, timestamp, activity and still-window gates adapted from verify_mp4.py."""

import json
import os
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import av
import cv2
import numpy as np
from PIL import Image

from motionforge.core.encoding import fast_start, seek_interval
from motionforge.core.media_video import decode_video, stream_duration
from motionforge.core.timebase import frame_count
from motionforge.export import audio_delivery
from motionforge.export.movie_range import window_ranges


def probe(path: Path):
    result = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
                            capture_output=True, encoding="utf-8", errors="replace", check=True, timeout=60,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return json.loads(result.stdout)


def _stream_info(path, container):
    """Read the delivery fields from the decoder we already opened for the full check."""
    if not container.streams.video:
        raise ValueError(f"no video stream: {path}")
    stream = container.streams.video[0]
    sound = container.streams.audio[0] if container.streams.audio else None
    codec = stream.codec_context
    if (codec.name in {"h264", "vp9", "prores"} and codec.pix_fmt
            and (not sound or sound.name in {"aac", "opus", "pcm_s16le", "pcm_s24le", "pcm_s32le"})
            and codec.color_range in (0, 1, 2) and codec.colorspace in (1, 2)
            and codec.color_primaries in (1, 2) and codec.color_trc in (1, 2, 13)):
        sar = stream.sample_aspect_ratio
        video = dict(codec_name=codec.name, width=stream.width, height=stream.height, pix_fmt=codec.pix_fmt,
                     nb_frames=stream.frames, bit_rate=stream.bit_rate or 0,
                     sample_aspect_ratio=f"{sar.numerator}:{sar.denominator}" if sar else None,
                     color_range=(None, "tv", "pc")[codec.color_range],
                     color_space="bt709" if codec.colorspace == 1 else None,
                     color_primaries="bt709" if codec.color_primaries == 1 else None,
                     color_transfer={1: "bt709", 13: "iec61966-2-1"}.get(codec.color_trc))
        return video, dict(codec_name=sound.name) if sound else None
    # Preserve ffprobe's exact codec and color names for other inputs, including HDR.
    streams = probe(path)["streams"]
    video = next(s for s in streams if s["codec_type"] == "video")
    return video, next((s for s in streams if s["codec_type"] == "audio"), None)


def difference(a, b):
    """Per-pixel peak error on decoded RGB(A), without int16 frame copies."""
    delta = cv2.absdiff(a, b)
    peak = cv2.extractChannel(delta, 0)
    for channel in range(1, delta.shape[2]):
        cv2.max(peak, cv2.extractChannel(delta, channel), dst=peak)
    return peak


def still_difference(current, previous):
    """Return the largest error and count pixels with any channel above eight."""
    delta = cv2.absdiff(current, previous)
    peak = int(delta.max())
    if peak <= 8:
        return peak, 0
    channels = delta.shape[2]
    unchanged = cv2.inRange(delta, (0,) * channels, (8,) * channels)
    return peak, unchanged.size - cv2.countNonZero(unchanged)


def alpha_range(frame):
    """Measure decoded opacity (0–255), ignoring padded columns of the ProRes plane."""
    if not any(c.is_alpha for c in frame.format.components):
        return None
    if frame.format.name.startswith("yuva"):
        plane = frame.planes[3]
        bits = frame.format.components[-1].bits
        dtype = np.dtype("u1" if bits == 8 else ">u2" if frame.format.name.endswith("be") else "<u2")
        alpha = np.ndarray((frame.height, frame.width), dtype=dtype, buffer=plane,
                           strides=(plane.line_size, dtype.itemsize))
        scale = 255 / ((1 << bits) - 1)
    else:
        alpha = frame.to_ndarray(format="rgba")[:, :, 3]
        scale = 1
    return round(int(alpha.min()) * scale), round(int(alpha.max()) * scale)


def _decode_audio(path, stop, delivery, cancel=None):
    """Check the decoded sample clock, including containers with no stream duration."""
    try:
        with av.open(str(path)) as container:
            stream = container.streams.audio[0]
            declared = float(stream.duration * stream.time_base) if stream.duration and stream.time_base else None
            meter = audio_delivery.AudioMeter(declared)
            samples = 0
            start = rate = None
            tolerance = max(.002, float(stream.time_base))
            for frame in container.decode(stream):
                if cancel:
                    cancel()
                if stop.is_set():
                    return None, "取消音频校验"
                if frame.is_corrupt or not frame.sample_rate:
                    return None, "音频帧损坏"
                if start is None:
                    start = frame.time or 0.0
                    rate = frame.sample_rate
                if rate != frame.sample_rate:
                    return None, "音频采样率中途变化"
                if frame.time is not None and abs(frame.time - start - samples / rate) > tolerance:
                    return None, "音频时间戳不连续"
                samples += frame.samples
                meter.feed(frame)
            if not samples:
                return None, "音轨没有可解码的采样"
            duration = samples / rate
            if declared:
                # MP4's final AAC packet can include encoder padding outside its edit list.
                padding = (stream.codec_context.frame_size or 0) / rate
                if not -tolerance <= duration - declared <= padding + tolerance:
                    return None, "音轨时长与实际采样不符"
                duration = declared
            delivery.update(meter.finish())
            return start + duration, None
    except (av.error.FFmpegError, OSError, ValueError, IndexError) as error:
        return None, str(error)


def refresh_audio_delivery(path, inspection, cancel):
    """Backfill a session cache once, without changing a published sidecar or re-rendering."""
    audio = inspection.setdefault("audio", {})
    if (audio.get("delivery") or {}).get("version") == audio_delivery.VERSION:
        return
    if audio.get("codec"):
        delivery = {}
        _, error = _decode_audio(path, Event(), delivery, cancel)
        if error:
            delivery = audio_delivery.report("failed", error=error)
    else:
        delivery = audio_delivery.report("noTrack")
    audio["delivery"] = delivery


def verify(path: Path, project=None, *, still=None, motion=None, reference=None, reference_time=None, out_dir=None,
           ink_background=None, ink_boxes=None, progress=None, frame_range=None, expect_silent=False):
    started = time.perf_counter()
    check_alpha = path.suffix.lower() in {".mov", ".webm"}
    alpha_min, alpha_max, alpha_frames, transparent_frames = 255, 0, 0, 0
    audio_pool = None
    stop = Event()
    try:
        with av.open(str(path)) as container:
            video, audio = _stream_info(path, container)
            if audio:
                delivery = {}
                audio_pool = ThreadPoolExecutor(max_workers=1)
                audio_future = audio_pool.submit(_decode_audio, path, stop, delivery)
            stream = container.streams.video[0]
            stream.thread_type = "AUTO"
            stream.codec_context.thread_count = min(12, os.cpu_count() or 4)
            fps = project.meta.fps if project else float(stream.average_rate or stream.guessed_rate)
            total = (frame_count(project.meta.duration, fps) if project else int(video.get("nb_frames") or
                     round(stream_duration(container, stream) * fps)))
            first, until = frame_range or (0, total)
            if frame_range and not (project and 0 <= first < until <= total):
                raise ValueError("Cannot check this frame range against the timeline")
            expected = until - first
            still = still if still is not None else (project.meta.stillWindows if project else [])
            motion = motion if motion is not None else (project.meta.motionWindows if project else [])
            still_ranges = list(window_ranges(still, fps, total, frame_range))
            motion_ranges = list(window_ranges(motion, fps, total, frame_range))
            checks = [{"frames": [a, b], "maxDiff": 0, "pxGt8": 0} for a, b in still_ranges]
            frames = set(n for a, b in motion_ranges for n in (a, b))
            comparison = min(expected - 1, round((reference_time if reference_time is not None else (expected - 1) / fps) * fps))
            if out_dir or reference:
                frames.update((0, comparison))
            sampled = {}
            prev = None
            count = 0
            keyframes = max_gap = last_key = 0
            first_key = False
            timestamp_errors = 0
            start_time = None
            last_time = None
            decode_error = None
            try:
                for i, frame in enumerate(decode_video(container, stream)):
                    count += 1
                    if frame.is_corrupt:
                        decode_error = f"第 {i} 帧损坏"
                    if frame.key_frame:
                        if not i:
                            first_key = True
                        keyframes += 1
                        max_gap = max(max_gap, i - last_key)
                        last_key = i
                    bounds = alpha_range(frame) if check_alpha else None
                    if bounds is not None:
                        lo, hi = bounds
                        alpha_min, alpha_max = min(lo, alpha_min), max(hi, alpha_max)
                        alpha_frames += 1
                        transparent_frames += int(lo < 255)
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
                        current = frame.to_ndarray(format="rgba" if bounds is not None else "rgb24")
                        if i in frames:
                            sampled[i] = current
                        if prev is not None and any(i > check["frames"][0] for check in active):
                            peak, changed = still_difference(current, prev)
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
            audio_end, audio_error = audio_future.result()
            audio_ok = audio_error is None
            if not audio_ok:
                delivery = audio_delivery.report("failed", error=audio_error)
        else:
            delivery = audio_delivery.report("noTrack")
            audio_end, audio_error = None, None
            audio_ok = expect_silent or not (project and any(tr.enabled and tr.start < until / fps and tr.start + tr.dur > first / fps
                                            for tr in project.audio.tracks))
    finally:
        if audio_pool is not None:
            stop.set()
            audio_pool.shutdown(wait=True)
    max_gap = max(max_gap, count - last_key)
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
        actual = sampled[comparison][:, :, :3]
        if actual.shape != wanted.shape:
            raise ValueError(f"reference image shape {wanted.shape} differs from output {actual.shape}")
        mean = float(cv2.absdiff(actual, wanted).mean())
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
    problems = []
    if decode_error:
        problems.append("视频解码失败")
    if count != expected or not count:
        problems.append(f"视频帧数不符（实际 {count}，预期 {expected}）")
    if timestamp_errors:
        problems.append(f"{timestamp_errors} 帧时间戳异常")
    if not geometry_ok:
        problems.append(f"尺寸不符（实际 {video['width']}×{video['height']}）")
    if not audio_ok:
        problems.append(f"音频解码失败（{audio_error}）" if audio else "缺少音轨")
    if expect_silent and audio:
        problems.append("静音交付包含音轨")
    if duration_error >= 1 / fps:
        problems.append(f"音画时长相差 {duration_error:.3f} 秒")
    playable = not problems
    for label, group in (("静帧波动", checks), ("画面缺少运动", activity)):
        for row in group:
            if not row["pass"]:
                start, end = row["frames"]
                problems.append(f"{label}（{start/fps:.2f}–{end/fps:.2f} 秒）")
    if match is not None and not match["pass"]:
        problems.append(f"参考图对帧差异过大（第 {comparison} 帧）")
    alpha = None
    if check_alpha:
        alpha = {"channel": alpha_frames == count and count > 0, "framesWithTransparency": transparent_frames,
                 "min": alpha_min if alpha_frames else None, "max": alpha_max if alpha_frames else None}
    return {"path": str(path.resolve()), "pass": not problems, "playable": playable, "issues": problems, "alpha": alpha,
            **({"timeline": {"firstFrame": first, "lastFrame": until-1, "fps": fps,
                             "start": first/fps, "end": until/fps}} if frame_range else {}),
            "video": {"codec": video["codec_name"], "width": video["width"], "height": video["height"],
                      "colorSpace": video.get("color_space"), "colorPrimaries": video.get("color_primaries"),
                      "colorTransfer": video.get("color_transfer"), "colorRange": video.get("color_range"),
                      "sampleAspectRatio": video.get("sample_aspect_ratio"),
                      "pixelFormat": video.get("pix_fmt"), "shortGop": first_key and max_gap <= seek_interval(fps),
                      "fastStart": fast_start(path) if path.suffix.lower() == ".mp4" else None,
                      "keyframes": keyframes, "maxKeyframeGapFrames": max_gap,
                      "maxKeyframeGapSeconds": round(max_gap / fps, 6),
                      "bitrateMbps": float(video.get("bit_rate", 0)) / 1e6, "fps": fps},
            "fullDecode": {"frames": count, "expected": expected, "timestampErrors": timestamp_errors,
                           "error": decode_error, "audioError": audio_error},
            "audio": {"codec": audio.get("codec_name") if audio else None, "durationDelta": duration_error,
                      "delivery": delivery},
            "antiJitter": checks, "motionAlive": activity, "reference": match,
            "verifySeconds": round(time.perf_counter() - started, 3)}
