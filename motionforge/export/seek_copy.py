"""Non-destructive, seekable or silent copies of existing SDR MP4 deliveries."""

import hashlib
import os
import re
import struct
import tempfile
import time
from pathlib import Path

import av

from motionforge.core.cadence import cadence_24
from motionforge.core.encoding import fast_start, mp4_options, seek_interval
from motionforge.export.archives import SourceFiles
from motionforge.export.delivery import publish_movie
from motionforge.export.process import run_checked


def _supported(media, video, *, check_grid=True):
    """Stay within the old delivery contract. Never silently drop tracks or change HDR."""
    codec = video.codec_context
    rate = video.average_rate
    audio = media.streams.audio
    return (len(media.streams) == 1 + len(audio) and len(audio) <= 1
            and codec.name == "h264" and codec.pix_fmt == "yuv420p"
            and codec.color_trc in (1, 2, 6, 13) and codec.color_primaries in (1, 2, 6)
            and codec.color_range in (0, 1) and codec.colorspace in (1, 2, 5, 6)
            and video.start_time == 0 and 0 < video.width <= 8192 and 0 < video.height <= 8192
            and not (video.width % 2 or video.height % 2)
            and rate and 1 <= rate <= 240 and video.time_base and video.duration
            and (not check_grid or ((rate * video.time_base).numerator == 1
                                    and video.duration * video.time_base * rate == video.frames))
            and all(track.codec_context.name == "aac" and track.start_time == 0 for track in audio))


def video_index(path):
    """Inspect the index, checking all PTS only for possible 3:2 cadence. No decode."""
    webm = path.suffix.lower() == ".webm"
    mp4 = path.suffix.lower() == ".mp4"
    with path.open("rb") as source, av.open(source, format="matroska" if webm else "mov") as media:
        if not media.streams.video:
            raise ValueError("文件不含视频轨道。")
        video = media.streams.video[0]
        fps = float(video.average_rate or video.guessed_rate or 0)
        result = {"codec": video.codec_context.name, "width": video.width, "height": video.height,
                  "fps": fps, "frames": video.frames or None}
        if video.codec_context.colorspace == video.codec_context.color_trc == video.codec_context.color_primaries == 1:
            result["bt709"] = True
        if mp4:
            result["fastStart"] = fast_start(path)
            if video.time_base and video.time_base.numerator == 1:
                result["timescale"] = video.time_base.denominator
        if not webm and video.duration and video.time_base:
            entries = video.index_entries
            # A sparse or absent index is not evidence of a single GOP.
            if 0 < len(entries) == video.frames <= 2_000_000:
                first = last = entries[0].timestamp
                gap = keys = 0
                for entry in entries:
                    if entry.is_keyframe and not entry.is_discard:
                        keys += 1
                        gap = max(gap, entry.timestamp - last)
                        last = entry.timestamp
                if keys:
                    gap = max(gap, first + video.duration - last) * video.time_base
                    result.update(keyframes=keys, maxKeyframeGapSeconds=round(float(gap), 6))
                    if mp4 and entries[0].is_keyframe:
                        if not _supported(media, video, check_grid=False):
                            return result
                        if cadence_24(path, video):
                            if gap * 24 > seek_interval(24):
                                result["seekCopy"] = "align"
                        elif _supported(media, video):
                            if gap * video.average_rate > seek_interval(fps):
                                result["seekCopy"] = "encode"
                            else:
                                if not result["fastStart"]:
                                    result["seekCopy"] = "index"
                                if media.streams.audio:
                                    result["silentCopy"] = True
    return result


def _signature(path, *, copy_video, cancel, skip_audio=False):
    """Require the exact frame grid, audio packet clock and original copied bytes."""
    audio_hash = hashlib.sha256()
    video_hash = hashlib.sha256() if copy_video else None
    with av.open(str(path), format="mov") as media:
        video = media.streams.video[0]
        if not _supported(media, video) or not 0 < video.frames <= 2_000_000:
            raise ValueError("视频含非常规轨道、色彩或时间基，未生成副本。")
        ticks = (video.average_rate * video.time_base).denominator
        seen = bytearray(video.frames)
        streams = (video,) if skip_audio else ()
        for i, packet in enumerate(media.demux(*streams)):
            if not (i % 64):
                cancel()
            if not packet.size:
                continue
            if packet.is_corrupt or packet.pts is None:
                raise ValueError("原始数据包损坏或缺少时间戳。")
            if packet.stream.type == "video":
                frame, offset = divmod(packet.pts, ticks)
                if offset or not 0 <= frame < len(seen) or seen[frame]:
                    raise ValueError("视频帧时间不连续，未生成副本。")
                seen[frame] = 1
                if video_hash is not None:
                    if packet.dts is None:
                        raise ValueError("原片缺少视频解码时间戳。")
                    video_hash.update(struct.pack("<qqqq", packet.pts, packet.dts, packet.duration or 0, packet.size))
                    video_hash.update(packet)
            else:
                audio_hash.update(struct.pack("<qqQ", packet.pts, packet.duration or 0, packet.size))
                audio_hash.update(packet)
        if 0 in seen:
            raise ValueError("视频有缺帧，未生成副本。")
        audio = [] if skip_audio else [
            (a.time_base, a.rate, a.channels, a.codec_context.extradata) for a in media.streams.audio]
        c = video.codec_context
        if video_hash is not None:
            video_hash.update(str(video.time_base).encode())
            video_hash.update(c.extradata or b"")
        return (video.frames, video.average_rate, video.width, video.height, video.sample_aspect_ratio or 1,
                c.color_primaries, c.color_trc, c.colorspace, c.color_range, audio, audio_hash.digest(),
                video_hash.digest() if video_hash is not None else None)


def _convert(source, pending, info, report, cancel):
    progress = pending.parent / "progress.txt"
    args = ["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-xerror", "-progress", progress,
            "-noautorotate", "-protocol_whitelist", "file", "-f", "mov", "-i", source,
            "-map", "0:v:0"]
    args += ["-an"] if info["seekCopy"] == "mute" else ["-map", "0:a?", "-c:a", "copy"]
    if info["seekCopy"] in ("index", "mute"):
        args += ["-c:v", "copy", "-movflags", "+faststart"]
        # MP4 remuxing otherwise scales up short clocks (e.g. 1/600 to
        # 1/19200). Keep the original PTS, DTS and durations byte-for-byte.
        if info.get("timescale"):
            args += ["-video_track_timescale", str(info["timescale"])]
    else:
        args += ["-fps_mode", "passthrough", "-c:v", "libx264", "-preset", "veryfast",
                 "-crf", "15", "-threads:v", str(min(12, os.cpu_count() or 4)),
                 "-pix_fmt", "yuv420p", "-x264-params", "open-gop=0:scenecut=0", *mp4_options(info["fps"])]

    def poll():
        cancel()
        try:
            with progress.open("rb") as f:
                f.seek(max(0, f.seek(0, os.SEEK_END) - 2048))
                frames = re.findall(rb"^frame=\s*(\d+)\s*$", f.read(), re.MULTILINE)
        except OSError:
            return
        if frames:
            report("rendering", int(frames[-1]), info["frames"])

    run_checked([*args, pending], poll, pending.parent)


def make_copy(source: Path, output=None, *, check_cancel=lambda: None, report=lambda *_: None,
              before_publish=lambda: None, expected=None):
    """The source is an existing deliverable, never the timeline currently open in Studio."""
    from motionforge.export.verify import verify

    start = time.monotonic()
    source = source.resolve(strict=True)
    silent = expected == "mute"
    suffix = "-无声.mp4" if silent else "-易拖动.mp4"
    target = (output or source.with_name(source.stem + suffix)).absolute()
    if source.suffix.lower() != ".mp4" or target.suffix.lower() != ".mp4":
        raise ValueError("只支持另存为 MP4。")
    files = SourceFiles([source])
    report("rendering")
    info = video_index(source)
    if silent:
        if not info.get("silentCopy"):
            raise ValueError("需要有音轨、关键帧间隔较短的恒定帧率 MP4，未生成无声副本。")
        info["seekCopy"] = "mute"
    mode = info.get("seekCopy")
    if mode == "align" and expected is None:
        raise ValueError("已确认 24 帧节奏。请用 --align-24 明确启用副本时间戳对齐，原片不变。")
    if not mode or (expected and expected != mode):
        raise ValueError("此视频无需转换、格式不适用或索引已变化，请重新查看视频信息。")
    copy_video = mode in ("index", "mute")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".studio-seek-") as tmp:
        pending = Path(tmp) / "copy.mp4"
        input_file = source
        if mode == "align":
            from motionforge.export.cadence import align_24
            input_file = align_24(source, Path(tmp) / "clock.mp4", check_cancel)
            info["fps"] = 24
        signature = _signature(input_file, copy_video=copy_video, cancel=check_cancel, skip_audio=silent)
        _convert(input_file, pending, info, report, check_cancel)
        report("finalizing")
        if _signature(pending, copy_video=copy_video, cancel=check_cancel) != signature:
            raise ValueError("副本的帧率、画幅、色彩标记或复制的音视频与原文件不符，未交付。")
        report("verifying")

        def progress(n, total):
            check_cancel()
            report("verifying", n, total)

        inspection = verify(pending, progress=progress, expect_silent=silent)
        inspection["seekCopy"] = {"source": source.name, "mode": mode, "audioCopied": not silent}
        files.verify(check_cancel)
        before_publish()
        path, warnings = publish_movie(pending, target, inspection)
    result = {"output": str(path), "mode": mode, "report": str(path.with_suffix(".verify.json")),
              "seconds": round(time.monotonic() - start, 3), "warnings": warnings}
    return result, inspection
