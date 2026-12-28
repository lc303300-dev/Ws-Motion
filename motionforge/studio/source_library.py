"""Source roots and version-local media references. Paths never come from the browser."""

import base64
import hashlib
import io
import json
import math
import subprocess
import weakref
from collections import OrderedDict
from contextlib import closing
from functools import lru_cache
from pathlib import Path
from threading import BoundedSemaphore, Lock

import av
from PIL import Image
from motionforge.core.cadence import cadence_24, pts_24
from motionforge.core.media_video import VideoClip, stream_duration, video_clock
from motionforge.studio.media_cache import Metadata, file_stamp
from motionforge.studio.media_import import FORMATS

_video = FORMATS["video"] | {".mxf", ".mts"}
_images = FORMATS["image"] | {".tiff"}
_audio = FORMATS["audio"]
_decoders = BoundedSemaphore(2)
_source_indexes = OrderedDict()
_project_indexes = OrderedDict()
_index_lock = Lock()


def catalog(spec, project=None):
    from .source_bin import imported, read
    local = imported(spec, read(spec))
    try:
        entries = {**original_files(spec), **local}
    except FileNotFoundError:
        if not local and project is None:
            raise
        entries = local
    used = {}
    if project is None:
        return entries, used
    # Prefer the original camera source or existing import, including removed
    # entries. A version may reference the same source through several clips.
    paths = {(kind, path): key for key, (path, _, kind) in entries.items()}
    extensions = {"video": _video, "image": _images, "audio": _audio}
    seen = set()
    root = spec.parent.resolve()

    def visit(cid):
        if cid in seen:
            return
        seen.add(cid)
        for layer in project.compositions[cid].layers:
            if layer.type == "precomp":
                yield from visit(layer.compId)
            elif layer.type in ("video", "image"):
                yield layer.assetId

    references = dict.fromkeys(visit("main"))
    references.update(dict.fromkeys(track.assetId for track in project.audio.tracks))
    for asset_id in references:
        asset = project.assets[asset_id]
        kind = asset.type
        key = asset.sourceKey
        if key not in entries or entries[key][2] != kind:
            # Keep offline entries visible without granting access outside the project.
            path = root / asset.src
            if (kind, path) not in paths:
                path = path.resolve()
            if not path.is_relative_to(root) or path.suffix.lower() not in extensions[kind]:
                continue
            key = paths.get((kind, path))
            if key is None:
                relative = path.relative_to(root).as_posix()
                key = hashlib.sha256(("project/"+relative).encode("utf-8")).hexdigest()[:24]
                paths[kind, path] = key
                entries[key] = (path, relative, kind)
        used.setdefault(key, []).append(asset_id)
    # Thumbnail requests reuse this exact project snapshot. Keep only the
    # reachable keys, never a strong reference to a version or its undo stack.
    with _index_lock:
        _project_indexes[spec] = weakref.ref(project), {k: (entries[k], ids) for k, ids in used.items()}
        _project_indexes.move_to_end(spec)
        while len(_project_indexes) > 32:
            _project_indexes.popitem(last=False)
    return entries, used


def files(spec, project=None):
    return catalog(spec, project)[0]


def _original_root(spec):
    config = spec.parent.parent / "02-work" / "source-library.json"
    if not config.is_file():
        return None
    base = json.loads(config.read_text(encoding="utf-8"))["root"]
    if not isinstance(base, str) or not Path(base).is_absolute():
        raise ValueError("Expected absolute source directory")
    root = Path(base).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Source directory unavailable")
    return root


def _scan_sources(root, *, names_only=False):
    result = {}
    paths = root.rglob("*")
    for path in paths if names_only else sorted(paths):
        ext = path.suffix.lower()
        if ext not in _video and ext not in _images and ext not in _audio:
            continue
        if not names_only and (not path.is_file() or not path.resolve().is_relative_to(root)):
            continue
        rel = path.relative_to(root).as_posix()
        key = hashlib.sha256(str(path).encode("utf-8")).hexdigest()[:24]
        kind = "image" if ext in _images else "audio" if ext in _audio else "video"
        result[key] = (path, rel, kind)
    return result


def _remember_index(root, result):
    with _index_lock:
        _source_indexes[root] = result
        _source_indexes.move_to_end(root)
        while len(_source_indexes) > 4:
            _source_indexes.popitem(last=False)


def original_files(spec):
    """An explicit media-bin refresh always discovers additions and removals."""
    root = _original_root(spec)
    if not root:
        return {}
    result = _scan_sources(root)
    _remember_index(root, result.copy())
    return result


def _original_entry(spec, key):
    root = _original_root(spec)
    if root is None:
        return None
    with _index_lock:
        cached = _source_indexes.get(root)
        entry = cached.get(key) if cached else None
        if entry:
            _source_indexes.move_to_end(root)
    if entry is None:
        # Only the selected path is exposed. Avoid a separate stat and
        # final-path resolution for every unrelated camera file on first use.
        index = _scan_sources(root, names_only=True)
        _remember_index(root, index)
        entry = index.get(key)
    if entry:
        path = entry[0]
        # A stored path may now be a link or have been removed. Never cache
        # permission to read a file outside the currently selected source root.
        if path.is_file() and path.resolve(strict=True).is_relative_to(root):
            return entry
    return None


def find_video(spec, key):
    """Resolve one original, without rewalking the whole source library per cut."""
    from .source_bin import asset_path, media_kind, read
    name = read(spec)["imports"].get(key)
    if name is not None:
        return asset_path(spec, key, name) if media_kind(name) == "video" else None
    entry = _original_entry(spec, key)
    return entry[0] if entry and entry[2] == "video" else None


def lookup(spec, project, key):
    """Resolve one media request, rechecking its path and current permissions."""
    from .source_bin import asset_path, media_kind, read

    name = read(spec)["imports"].get(key)
    if name is not None:
        path = asset_path(spec, key, name)
        if not path.is_file():
            raise FileNotFoundError(name)
        return path, media_kind(name), True
    root = spec.parent.resolve()
    with _index_lock:
        index = _project_indexes.get(spec)
        current = index and index[0]() is project
        cached = index[1].get(key) if current else None
    if not current:
        entries, used = catalog(spec, project)
        cached = (entries[key], used[key]) if key in used else None
    if cached:
        (path, _, kind), ids = cached
        if path.is_relative_to(root) and path.resolve(strict=True) == path and any(
                (root / project.assets[asset_id].src).resolve() == path for asset_id in ids):
            return path, kind, True
    entry = _original_entry(spec, key)
    if not entry:
        raise KeyError(key)
    return entry[0], entry[2], bool(cached and entry[0].is_relative_to(root))


@lru_cache(maxsize=4096)
def metadata(path, kind, stamp):
    if kind == "image":
        return {}
    if kind == "video":
        _, duration, fps = video_clock(path)
    else:
        with av.open(str(path), options={"protocol_whitelist": "file"}) as media:
            duration = stream_duration(media, media.streams.audio[0])
            fps = 0
    if not duration or duration <= 0:
        raise ValueError("素材没有可用时长")
    return dict(duration=duration, fps=fps)


def inventory(spec, project=None, *, cache=None):
    return describe(project, *catalog(spec, project), cache)


def describe(project, entries, used, cache):
    rows, sources = [], {}
    for key, (path, rel, kind) in entries.items():
        row = dict(id=key, name=path.name, relative=rel, kind=kind)
        if key in used:
            row["assetIds"] = used[key]
            asset = project.assets[used[key][0]]
            if not asset.sourceKey or key != asset.sourceKey:
                row["src"] = asset.src
        try:
            info = file_stamp(path)
            row["stamp"] = "-".join(map(str, info))
            if kind != "image":
                sources[path] = kind, info
        except OSError:
            row["unavailable"] = True
        rows.append(row)
    if sources:
        probes = cache or Metadata()
        try:
            results = probes.read_sources(sources, metadata)
        finally:
            if cache is None:
                probes.close()
        for row in rows:
            if row["kind"] != "image":
                row.update(results.get(entries[row["id"]][0], {"unavailable": True}))
    return rows


def preview(path, time):
    """Short in-memory source proxies for 10-bit camera codecs unsupported by browsers."""
    if not math.isfinite(time) or time < 0:
        raise ValueError
    with _decoders:
        cmd = ["ffmpeg", "-nostdin", "-v", "error", "-protocol_whitelist", "file,pipe",
               "-ss", str(time), "-threads", "3", "-i", str(path), "-t", "8",
               "-map", "0:v:0", "-map", "0:a:0?", "-vf", "fps=25,scale=768:-2",
               "-c:v", "libx264", "-threads", "3", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
               "-c:a", "aac", "-ac", "2", "-g", "12", "-movflags", "frag_keyframe+empty_moov", "-f", "mp4", "pipe:1"]
        try:
            return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True,
                                  timeout=25, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        except subprocess.SubprocessError as error:
            raise ValueError("Preview unavailable") from error


@lru_cache(maxsize=96)
def timeline_strip(path, stamp, points, intra=False):
    """One local decoder per visible strip. Decode shared GOPs in order even on reverse clips."""
    frames = {}
    with _decoders, closing(VideoClip(path, random_access=True)) as clip:
        clip.stream.codec_context.thread_count = 1 if intra else 2
        for t in sorted(set(points)):
            picture = clip.picture(t, intra=intra)
            width = min(160, max(1, round(76 * picture.width / picture.height)))
            rgb = clip.converter.reformat(picture, width=width, height=76, format="rgb24" if clip.opaque else "rgba")
            image = rgb.to_image() if clip.opaque else Image.fromarray(rgb.to_ndarray())
            if picture.rotation:
                image = image.rotate(picture.rotation, expand=True)
            output = io.BytesIO()
            kind = "jpeg" if clip.opaque else "png"
            image.save(output, kind, quality=82)
            frames[t] = f"data:image/{kind};base64," + base64.b64encode(output.getvalue()).decode("ascii")
    return [frames[t] for t in points]


@lru_cache(maxsize=64)
def frame(path, kind, stamp, time, thumb):
    with _decoders:
        width = 288 if thumb else 1080
        if kind == "image":
            with Image.open(path) as image:
                image.thumbnail((width, width))
                rgb = image.convert("RGB")
        else:
            if kind != "video" or not math.isfinite(time) or time < 0:
                raise ValueError
            with av.open(str(path), options={"protocol_whitelist": "file"}) as media:
                stream = media.streams.video[0]
                stream.codec_context.thread_count = 2
                phase = cadence_24(path, stream)
                if phase:
                    time = pts_24(time, stream.frames, phase)
                target = (stream.start_time or 0) + math.floor(time / stream.time_base + 1e-6)
                media.seek(target, stream=stream)
                # A frame covers the interval starting at its PTS. Asking for
                # 1.999 seconds at 24 fps must not show the next cut at 2.0.
                picture = None
                for decoded in media.decode(stream):
                    if picture is not None and decoded.pts is not None and decoded.pts > target:
                        break
                    picture = decoded
                    if decoded.pts is None or decoded.pts >= target:
                        break
                if picture is None:
                    raise ValueError("No frame")
                scale = min(width / max(picture.width, picture.height), 1)
                rgb = picture.reformat(width=max(1, round(picture.width * scale)),
                                       height=max(1, round(picture.height * scale)), format="rgb24").to_image()
        output = io.BytesIO()
        rgb.save(output, "JPEG", quality=84 if thumb else 93)
        return output.getvalue()

