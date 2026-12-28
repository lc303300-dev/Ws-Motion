"""Small snapshots for export settings and listings, without loading media."""
import json
import os
import zipfile
from collections import OrderedDict
from contextlib import suppress
from functools import lru_cache
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException
from starlette.responses import Response
from .http_policy import MediaResponse

from motionforge.io import file_version, publish_new, regular_file
from motionforge.studio.media_cache import file_stamp
from motionforge.versions import delivery_for


def export_options(project):
    from motionforge.ae.handoff import needs_sidecar

    comps = {}
    for cid, comp in project.compositions.items():
        layers = []
        parents = {layer.parent for layer in comp.layers if layer.parent}
        for layer in comp.layers:
            row = {"id": layer.id, "type": layer.type}
            if cid == "main":
                row.update(start=layer.start, end=min(project.meta.duration, layer.out or comp.duration))
            if layer.name or layer.text:
                row["name"] = layer.name or layer.text[:100]
            if layer.compId:
                row["compId"] = layer.compId
            if layer.excludeFromAlpha:
                row["excludeFromAlpha"] = True
            if not layer.enabled:
                row["enabled"] = False
            if layer.aeFallback == "bake_png" and layer.type not in {"precomp", "null"} and layer.id not in parents:
                row["bake"] = True
            layers.append(row)
        comps[cid] = {"layers": layers}
    return {"meta": project.meta.model_dump(include={"title", "renderCanvas", "fps", "duration"}),
            "adjustments": [fx.model_dump() for fx in project.adjustments if fx.kind == "neural"],
            "audioTracks": sum(track.enabled and track.start < project.meta.duration for track in project.audio.tracks),
            "aeSidecar": needs_sidecar(project), "compositions": comps}


@lru_cache(maxsize=256)
def _zip_format(file, stamp):
    # The central directory can contain thousands of files. Inspect each
    # revision once and never decompress a movie to classify a delivery.
    try:
        with zipfile.ZipFile(file) as archive:
            names = archive.namelist()
            if "bundle-manifest.json" in names:
                entry = archive.getinfo("bundle-manifest.json")
                if entry.file_size > 16 * 1024**2:
                    return None
                data = json.loads(archive.read(entry).decode("utf-8"))
                if isinstance(data, dict) and data.get("format") == "motionforge-bundle":
                    return "bundle_light" if data.get("mode") == "light" else "bundle_full"
            if "relink.ps1" in names and any(n.endswith("/draft_content.json") for n in names):
                return "jianying"
    except (OSError, ValueError, RuntimeError, EOFError, zipfile.BadZipFile):
        return None
    return None


def list_exports(spec: Path):
    deliver = delivery_for(spec).resolve()
    entries = []

    def append(file, meta, fmt, **details):
        _, quality = movie_report(file, meta)
        if quality:
            details["quality"] = quality
        entries.append(dict(relPath=file.relative_to(deliver).as_posix(), path=str(file), name=file.name,
                            format=fmt, mtime=meta.st_mtime, size=meta.st_size, fileVersion=file_version(meta),
                            **details))

    def scan(directory, engine=None):
        try:
            with os.scandir(directory) as files:
                for item in files:
                    if item.name.startswith((".", "_")):
                        continue
                    try:
                        if not engine and item.is_dir(follow_symlinks=False):
                            folder = Path(item.path)
                            if folder.resolve() != folder:
                                continue
                            file = folder / (item.name + ".aep")
                            if file.is_file() and not file.is_symlink():
                                append(file, file.stat(), "aep")
                            continue
                        if not item.is_file(follow_symlinks=False):
                            continue
                        file = Path(item.path)
                        suffix = file.suffix.lower()
                        if suffix not in ({".aep"} if engine else {".zip", ".mp4", ".mov", ".webm", ".xml"}):
                            continue
                        # Win32 DirEntry.stat() reports zero for the file ID.
                        meta = file.stat(follow_symlinks=False)
                        if not regular_file(meta):
                            continue
                        if engine:
                            if suffix == ".aep":
                                append(file, meta, "aep", engine=engine)
                        elif suffix == ".zip":
                            fmt = _zip_format(file, (meta.st_ino, meta.st_size, meta.st_mtime_ns, meta.st_ctime_ns))
                            if fmt:
                                append(file, meta, fmt)
                        elif suffix in {".mp4", ".mov", ".webm", ".xml"}:
                            append(file, meta, "premiere" if suffix == ".xml" else suffix[1:])
                    except (OSError, RuntimeError):
                        continue
        except OSError:
            return

    if deliver.is_dir():
        scan(deliver)
        ae = deliver / "after-effects"
        if ae.is_dir() and ae.resolve() == ae:
            scan(ae, "legacy")
            try:
                with os.scandir(ae) as folders:
                    for item in folders:
                        engine = item.name.partition("(")[0]
                        if engine not in ("direct", "legacy") or not item.is_dir(follow_symlinks=False):
                            continue
                        folder = Path(item.path)
                        if folder.resolve() == folder:
                            scan(folder, engine)
            except OSError:
                pass
    entries.sort(key=lambda item: item["mtime"], reverse=True)
    return entries


@lru_cache(maxsize=256)
def _read_report(movie, size, modified, version, stamp):
    """Cache only bounded public fields. Old reports can still be moved with their owner."""
    report = movie.with_suffix(".verify.json")
    if stamp[0] > 8 * 1024**2 or report.resolve() != report or not report.is_file():
        return None, None
    data = json.loads(report.read_text(encoding="utf-8-sig"))
    if not (isinstance(data.get("video"), dict) and isinstance(data.get("fullDecode"), dict)
            and Path(data["path"]) == movie):
        return None, None
    if "movieFile" not in data:
        return report, None
    record = data["movieFile"]
    if (record.get("size") != size or record.get("mtimeNs") != str(modified)
            or record.get("version", version) != version):
        return None, None
    video = data["video"]
    values = {k: video.get(k) for k in ("width", "height", "fps", "keyframes", "maxKeyframeGapSeconds")}
    values["frames"] = data["fullDecode"].get("frames")
    if (not isinstance(data.get("pass"), bool) or not isinstance(video.get("codec"), str)
            or any(type(v) not in (float, int) or not 0 <= v <= 1e12 for v in values.values())):
        return report, None
    if isinstance(data.get("seekCopy"), dict):
        values["technicalCopy"] = True
    if (movie.suffix.lower() == ".mp4" and video.get("shortGop") is True and video["codec"] == "h264"
            and (data.get("audio") or {}).get("codec") == "aac"):
        values["silentCopy"] = True
    if all(video.get(k) == "bt709" for k in ("colorSpace", "colorPrimaries", "colorTransfer")):
        values["bt709"] = True
    return report, {**values, "codec": video["codec"][:20], "pass": data["pass"],
                    "fastStart": video.get("fastStart") if type(video.get("fastStart")) is bool else None}


def movie_report(movie, meta=None):
    if movie.suffix.lower() in {".mp4", ".mov", ".webm"}:
        try:
            stamp = file_stamp(movie.with_suffix(".verify.json"))
            meta = meta or movie.stat()
            return _read_report(movie, meta.st_size, meta.st_mtime_ns, file_version(meta), stamp)
        except (AttributeError, KeyError, OSError, TypeError, ValueError, RecursionError, RuntimeError):
            pass
    return None, None


@lru_cache(maxsize=128)
def _index_summary(path, stamp):
    from motionforge.export.seek_copy import video_index
    return video_index(path)


def inspect_movie(path: Path):
    if path.suffix.lower() not in {".mp4", ".mov", ".webm"} or path.resolve() != path:
        raise HTTPException(422, "请选择导出视频")
    try:
        stamp = file_stamp(path)
        _, info = movie_report(path)
        if not info:
            info = _index_summary(path, stamp)
        elif path.suffix.lower() == ".mp4" and (not info["fastStart"] or info["maxKeyframeGapSeconds"] > .51):
            info = {**info, **_index_summary(path, stamp)}
        if stamp != file_stamp(path):
            raise HTTPException(409, "文件已更新，请重新选择")
        return info
    except (IndexError, ValueError, OSError, OverflowError, RuntimeError) as error:
        raise HTTPException(422, "无法读取该视频的文件头或索引。") from error


def preview_movie(entry, version, frame=None):
    """Serve an existing delivery, never an arbitrary path or a newly rendered timeline."""
    kinds = {".mp4": "video/mp4", ".webm": "video/webm", ".mov": "video/quicktime"}
    path = Path(entry["path"])
    kind = kinds.get(path.suffix.lower())
    if not kind or entry["format"] != path.suffix.lower()[1:]:
        raise HTTPException(422, "请选择导出视频。")
    headers = {"Cache-Control": "private, no-cache", "X-Content-Type-Options": "nosniff",
               "Cross-Origin-Resource-Policy": "same-origin"}
    try:
        info = path.stat(follow_symlinks=False)
        if (not regular_file(info) or path.resolve() != path or not version
                or entry["fileVersion"] != version or file_version(info) != version):
            raise HTTPException(409, "导出视频已变化，请刷新列表。")
        if frame is None:
            return MediaResponse(path, media_type=kind, headers=headers, stat_result=info)
        data = _preview_frame(path, frame)
        if file_version(path.stat(follow_symlinks=False)) != version:
            raise HTTPException(409, "导出视频已变化，请刷新列表。")
        return Response(data, media_type="image/png", headers=headers)
    except (OSError, ValueError, RuntimeError, OverflowError, IndexError) as error:
        raise HTTPException(422, "无法读取该视频，请刷新列表或使用系统播放器。") from error


def _preview_frame(path, frame):
    """Inspect alpha in ProRes or another codec the browser cannot play directly."""
    from contextlib import closing

    import cv2
    import numpy as np
    import skia

    from motionforge.core.media_video import VideoClip

    with closing(VideoClip(path, max_edge=1600, interactive=True, cpu_raster=True)) as clip:
        if frame < 0 or (clip.stream.frames and frame >= clip.stream.frames) or (
                clip.duration and frame / clip.rate >= clip.duration + 1 / clip.rate):
            raise HTTPException(416, "超出视频范围。")
        image = clip.at(frame / clip.rate)
        pixmap = skia.Pixmap()
        if not image.peekPixels(pixmap):
            raise ValueError("Cannot read decoded pixels")
        ok, data = cv2.imencode(".png", np.asarray(pixmap), [cv2.IMWRITE_PNG_COMPRESSION, 1])
        if not ok:
            raise ValueError("Cannot encode preview")
        return data.tobytes()


def _move_group(files):
    """Move known files on the same volume or restore their previous locations."""
    for src, dst, expected in files:
        if (src.resolve() != src or dst.resolve() != dst or not src.is_file() or file_stamp(src) != expected
                or dst.exists() or dst.is_symlink()):
            raise HTTPException(409, "导出文件已变化或存在同名文件，未覆盖任何文件。")
    moved = []
    try:
        for src, dst, stamp in files:
            publish_new(src, dst)
            moved.append((src, dst, stamp))
    except OSError:
        for src, dst, stamp in reversed(moved):
            if dst.resolve() == dst and not src.is_symlink() and file_stamp(dst) == stamp:
                publish_new(dst, src)
        raise


class ExportTrash:
    """Same-session undo. Only the server remembers destinations, scoped to a version."""
    def __init__(self):
        self.entries = OrderedDict()

    def latest(self, project):
        for token, (owner, files) in reversed(self.entries.items()):
            if owner == project:
                return {"token": token, "name": files[0][0].name}
        return None

    def move(self, folder, project, target, *, expected=None):
        token = uuid4().hex
        trash = folder / ".trash" / token
        if trash.resolve() != trash or target.resolve() != target or not target.is_relative_to(folder):
            raise HTTPException(403, "无法使用此项目的导出回收目录")
        report, _ = movie_report(target)
        files = [(path, trash / path.name, file_stamp(path)) for path in (target, report) if path]
        if expected and expected != file_version(target.stat()):
            raise HTTPException(409, "该导出文件已更新，请重新选择。")
        trash.mkdir(parents=True)
        try:
            _move_group(files)
        except BaseException:
            with suppress(OSError):
                trash.rmdir()
            raise
        self.entries[token] = project, files
        if len(self.entries) > 100:
            self.entries.popitem(last=False)
        return trash / target.name

    def restore(self, folder, project, token):
        stored = self.entries.get(token)
        if not stored or stored[0] != project:
            raise HTTPException(404, "撤销记录已过期，文件仍可在导出目录的 .trash 中查找。")
        files = stored[1]
        trash = folder / ".trash" / token
        if any(not src.is_relative_to(folder) or dst.parent != trash for src, dst, _ in files):
            raise HTTPException(409, "项目的导出目录已变化。")
        _move_group([(dst, src, stamp) for src, dst, stamp in files])
        self.entries.pop(token)
        with suppress(OSError):
            trash.rmdir()
