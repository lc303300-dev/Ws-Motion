"""Probe media before registering an imported file in a Studio project."""

import math
import re
from pathlib import Path, PureWindowsPath

import av
import skia

from motionforge.core.cadence import cadence_24
from motionforge.core.media_video import decode_video, stream_duration
from motionforge.schema.project import Asset


FORMATS = {
    "image": {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"},
    "video": {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi"},
    "audio": {".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".aiff", ".aif"},
}


def import_name(filename: str) -> tuple[str, str]:
    name = PureWindowsPath(filename).name
    suffix = Path(name).suffix.lower()
    for kind, extensions in FORMATS.items():
        if suffix in extensions:
            stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", Path(name).stem).strip(" .")[:100] or "media"
            if PureWindowsPath(stem).is_reserved():
                stem = f"_{stem}"
            return stem + suffix, kind
    raise ValueError("请选择支持的图片、视频或音频文件。")


def probe_import(path: Path, kind: str, source: str) -> Asset:
    if kind == "image":
        # Skia defers decoding. It must own the encoded buffer until pixels are read.
        try:
            image = skia.Image.MakeFromEncoded(skia.Data.MakeWithCopy(path.read_bytes()))
            if image is None or image.toarray().size == 0:
                raise ValueError("无法解码这张图片。")
        except RuntimeError as error:
            raise ValueError("无法解码这张图片。") from error
        return Asset(type=kind, src=source)
    try:
        with av.open(str(path)) as container:
            streams = getattr(container.streams, kind)
            if not streams or (kind == "video" and streams[0].disposition & streams[0].disposition.attached_pic):
                raise ValueError("文件中没有匹配的媒体轨道。")
            stream = streams[0]
            frames = decode_video(container, stream) if kind == "video" else container.decode(stream)
            if next(frames, None) is None:
                raise ValueError("媒体文件没有可解码的帧。")
            frames.close()
            duration = stream_duration(container, stream)
            fps = float(stream.average_rate) if kind == "video" and stream.average_rate else None
            if kind == "video" and cadence_24(path, stream):
                fps, duration = 24.0, stream.frames / 24
            return Asset(type=kind, src=source, duration=duration if duration and duration > 0 else None, fps=fps)
    except av.FFmpegError as error:
        raise ValueError("无法解码此媒体文件。") from error


def place_import(document: dict, asset_id: str, asset: Asset, name: str, start: float) -> dict:
    end = float(document["meta"]["duration"])
    if not math.isfinite(start) or not 0 <= start < end:
        raise ValueError("请把播放头移到成片结束之前。")
    duration = min(asset.duration or end - start, end - start)
    if asset.type != "audio":
        layer = {"id": asset_id, "name": name, "type": asset.type, "assetId": asset_id,
                 "in": start, "out": start + duration, "fit": "contain"}
        return {"op": "add", "path": "/compositions/main/layers/-", "value": layer}
    track = {"id": asset_id, "group": "SFX", "assetId": asset_id, "comment": name,
             "start": start, "dur": duration}
    if "audio" not in document:
        return {"op": "add", "path": "/audio", "value": {"tracks": [track]}}
    if "tracks" not in document["audio"]:
        return {"op": "add", "path": "/audio/tracks", "value": [track]}
    return {"op": "add", "path": "/audio/tracks/-", "value": track}
