"""Loopback Studio Lite service and the binary Skia viewport protocol."""

import asyncio
import base64
import gc
import importlib
import io
import json
import math
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path
from threading import Lock, RLock
from typing import Literal
from urllib.parse import quote, urlsplit
from uuid import uuid4

import skia
from PIL import Image
from motionforge.studio.build_id import LOADED, studio_signature
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field, ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import FileResponse, Response
from starlette.staticfiles import StaticFiles

from motionforge.ae.runner import ae_export_supported, ensure_ae_idle, resolve_ae
from motionforge.core.animation import components, NATIVE, tracks
from motionforge.core.font_registry import FontRegistry
from motionforge.core import media_video as _media_video
if not hasattr(_media_video, "generate_alpha_web_proxy"):
    importlib.reload(_media_video)
generate_alpha_web_proxy = _media_video.generate_alpha_web_proxy
generate_proxy = _media_video.generate_proxy
needs_web_proxy = _media_video.needs_web_proxy
probe_video_metadata = _media_video.probe_video_metadata
from motionforge.core.render_plan import continuous_plate
from motionforge.export.ffmpeg_pipe import frame_count, render_project
from motionforge.export.verify import verify
from motionforge.io import atomic_json
from motionforge import versions as _versions
# Older long-lived Studio MCP hosts reload server.py before its dependencies.
if not hasattr(_versions, "regression_fixture_id"):
    importlib.reload(_versions)
from motionforge.versions import (Library, create_version, delivery_for, regression_fixture_id, split_key,
                                  task_projects, version_key, version_name, versions)
from motionforge.knowledge import case_asset, search
from motionforge.renderer.skia_engine import Renderer
from motionforge.schema.project import Canvas, Mask, read_spec, resolve_asset
from motionforge.studio.api_settings import APISettings, SettingsError
from motionforge.studio.covers import ProjectCovers
from motionforge.studio.project_references import VIDEO_TYPES, compatible_video, folder_for, local_references
from motionforge.studio.media_import import import_name, place_import, probe_import
from motionforge.studio.movie_cache import fingerprints, movie_key
from motionforge.studio.export_destination import destination, export_name, next_output, pick_folder
from motionforge.studio.state import Conflict, ProjectStore
from motionforge.studio import codex_queue, editorial, review, review_images, review_rounds, review_thread, source_library


WEB = Path(__file__).resolve().parent / "web"
TASKS = WEB.parents[2] / "tasks"
RAM_CHUNK_FRAMES = 32
RAM_CACHE_BYTES = 256 * 1024 * 1024
RAM_CACHE_FRAMES = 4096
SEEK_CACHE_BYTES = 48 * 1024**2
SEEK_CACHE_FRAMES = 96
RAM_WORKERS = min(8, max(2, (os.cpu_count() or 4) // 2))
BAKE_CACHE_BYTES = 64 * 1024 * 1024
BAKE_CACHE_ITEMS = 512
RAM_QUALITIES = {"eighth": (.125, 240, 70), "quarter": (.25, 480, 75), "half": (.5, 960, 82),
                 "sharp": (1.0, 1440, 90)}
EXPORT_PHASES = {
    "video": {"rendering": (0, .86), "finalizing": (.86, .90), "verifying": (.90, .99)},
    "direct": {"packaging": (0, .65), "writing-aep": (.65, .95), "checking-aep": (.95, .99)},
    "legacy": {"packaging": (0, .18), "building": (.18, .73), "sampling-ae": (.73, .92), "comparing": (.92, .99)},
}
EXPORT_FINISHED = {"done", "failed", "cancelled"}


class ExportCancelled(Exception):
    """Exit a Studio export at a cancellation checkpoint."""


def needs_precision_preview(layer):
    """Keep export sampling independent of the browser's live drawing support."""
    if not layer.enabled:
        return False
    has_animated_effect = any(e.tracks for e in layer.effects)
    for obj in components(layer):
        for name, _ in tracks(obj):
            if name in NATIVE.get(type(obj), ()):
                continue
            if not has_animated_effect and (
                not layer.effects
                or (layer.type in ("image", "solid") and all(e.type in ("tint", "ramp") for e in layer.effects))
                or (layer.type in ("image", "shape", "text") and not layer.trim
                    and not layer.textAnimator and not layer.shimmer)
            ):
                # The player also checks the SVG commands before enabling playback.
                if isinstance(obj, Mask) and name == "path":
                    continue
                if obj is layer and name == "fill" and layer.type in ("shape", "solid"):
                    continue
            return True
    return False


def export_job_snapshot(job, now):
    result = {key: value for key, value in job.items() if not key.startswith("_")}
    progress = job["progress"]
    start, updated = job.get("_started"), job.get("_advanced")
    eta = None
    if (job["status"] == "rendering" and job.get("measuring") and progress >= .04
            and start is not None and updated is not None and updated - start >= 1 and now - updated <= 8):
        eta = max(1, math.ceil((updated - start) / progress * (1 - progress) - (now - updated)))
    return {**result, "etaSeconds": eta}


class Revision(BaseModel):
    revision: int | None = None
    fingerprint: str | None = None


class CutContext(BaseModel):
    source: str = Field(default="", max_length=2048)
    selected: list[str] = Field(default_factory=list, max_length=500)


class MotionMessage(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    destination: str
    fingerprint: str
    seconds: float = Field(ge=0, allow_inf_nan=False)
    kind: Literal["layer", "audio", "canvas"]
    clipId: str | None = None
    cut: CutContext | None = None


class SelectionContext(BaseModel):
    sessionId: str
    seq: int
    key: str
    revision: int
    fingerprint: str
    dryRun: bool
    previewId: str | None = None


class Patch(Revision):
    operations: list[dict] = Field(max_length=128)


class Export(Revision):
    outputName: str | None = Field(default=None, max_length=160)
    outputDirectory: str | None = None
    format: Literal["mp4", "mov", "aep", "ae", "jianying", "premiere", "bundle_full", "bundle_light"]
    neural: bool | None = None
    resolution: Literal["native", "720", "1080", "1440", "2160"] = "native"
    fps: float | None = Field(default=None, ge=1, le=240)
    bitrateMbps: float = Field(default=25, ge=1, le=200)
    engine: Literal["direct", "legacy"] | None = None


def export_canvas(project, resolution, fps=None):
    """Override output sampling only on the export snapshot, keeping timeline times in seconds."""
    changes = {}
    if fps is not None:
        changes["fps"] = {23.976: 24000/1001, 29.97: 30000/1001, 59.94: 60000/1001}.get(fps, fps)
    if resolution != "native":
        base = project.meta.designCanvas
        scale = int(resolution) / min(base.width, base.height)
        changes["renderCanvas"] = Canvas(width=max(2, round(base.width * scale / 2) * 2),
                                         height=max(2, round(base.height * scale / 2) * 2))
    if not changes:
        return project
    return project.model_copy(update={"meta": project.meta.model_copy(update=changes)})


class OpenExport(BaseModel):
    relPath: str
    action: str = "folder"


class DeleteExport(BaseModel):
    relPath: str
    mtime: float


class NewVersion(Revision):
    name: str


class VersionTarget(BaseModel):
    versionId: str


class DeleteProject(BaseModel):
    projectId: str
    taskIds: list[str] | None = None


def publish_movie(pending: Path, target: Path, inspection: dict):
    """Publish on the same volume. Windows viewers can deny replacement of an open file."""
    warnings = []
    try:
        os.replace(pending, target)
    except PermissionError:
        if not target.exists():
            raise
        alternate = target.with_name(f"{target.stem}-{uuid4().hex[:8]}{target.suffix}")
        os.replace(pending, alternate)
        target = alternate
        warnings.append(f"原文件被占用或不可替换，已另存为 {target.name}")
    inspection["path"] = str(target)
    try:
        atomic_json(target.with_suffix(".verify.json"), inspection)
    except PermissionError:
        warnings.append("视频已保存，质检报告无写入权限")
    return target, warnings


def list_exports(spec: Path):
    deliver = delivery_for(spec).resolve()
    if not deliver.is_dir():
        return []
    entries = []
    for file in deliver.iterdir():
        if not file.is_file() or file.name.startswith((".", "_")):
            continue
        suffix = file.suffix.lower()
        draft = suffix == ".zip" and file.name.startswith("剪映工程-")
        bundle_fmt = None
        if suffix == ".zip" and not draft:
            import zipfile
            try:
                with zipfile.ZipFile(file) as archive:
                    names = archive.namelist()
                    if "bundle-manifest.json" in names:
                        manifest = json.loads(archive.read("bundle-manifest.json").decode("utf-8"))
                        if manifest.get("format") == "motionforge-bundle":
                            bundle_fmt = "bundle_light" if manifest.get("mode") == "light" else "bundle_full"
                    if not bundle_fmt:
                        draft = "relink.ps1" in names and any(
                            n.endswith("/draft_content.json") for n in names)
            except (OSError, ValueError, zipfile.BadZipFile):
                continue
        if suffix not in {".mp4", ".mov", ".xml"} and not draft and not bundle_fmt:
            continue
        try:
            stat = file.stat()
        except FileNotFoundError:
            continue
        entries.append({
            "relPath": file.relative_to(deliver).as_posix(),
            "path": str(file),
            "name": file.name,
            "format": bundle_fmt or ("jianying" if draft else "premiere" if suffix == ".xml" else suffix.lstrip(".")),
            "mtime": stat.st_mtime,
            "size": stat.st_size,
        })
    for directory, engine in (("after-effects/direct", "direct"), ("after-effects", "legacy")):
        ae_dir = deliver / directory
        if not ae_dir.is_dir():
            continue
        for file in ae_dir.iterdir():
            if not file.is_file() or file.name.startswith((".", "_")) or file.suffix.lower() != ".aep":
                continue
            try:
                stat = file.stat()
            except FileNotFoundError:
                continue
            entries.append({
                "relPath": file.relative_to(deliver).as_posix(),
                "path": str(file),
                "name": file.name,
                "format": "aep",
                "engine": engine,
                "mtime": stat.st_mtime,
                "size": stat.st_size,
            })
    for folder in deliver.iterdir():
        if folder.name.startswith(".") or not folder.is_dir() or folder.resolve() != folder:
            continue
        file = folder / (folder.name + ".aep")
        if file.is_file():
            stat = file.stat()
            entries.append(dict(relPath=file.relative_to(deliver).as_posix(), path=str(file),
                                name=file.name, format="aep", mtime=stat.st_mtime, size=stat.st_size))
    entries.sort(key=lambda item: item["mtime"], reverse=True)
    return entries


def has_console():
    if sys.platform != "win32":
        return bool(sys.stdout and getattr(sys.stdout, "isatty", lambda: False)())
    import ctypes

    return bool(ctypes.windll.kernel32.GetConsoleWindow())


def is_isolated_desktop():
    if sys.platform != "win32":
        return False
    import ctypes

    class _StartupInfo(ctypes.Structure):
        _fields_ = [
            ("cb", ctypes.c_uint32), ("lpReserved", ctypes.c_wchar_p),
            ("lpDesktop", ctypes.c_wchar_p), ("lpTitle", ctypes.c_wchar_p),
            ("dwX", ctypes.c_uint32), ("dwY", ctypes.c_uint32),
            ("dwXSize", ctypes.c_uint32), ("dwYSize", ctypes.c_uint32),
            ("dwXCountChars", ctypes.c_uint32), ("dwYCountChars", ctypes.c_uint32),
            ("dwFillAttribute", ctypes.c_uint32), ("dwFlags", ctypes.c_uint32),
            ("wShowWindow", ctypes.c_uint16), ("cbReserved2", ctypes.c_uint16),
            ("lpReserved2", ctypes.c_void_p), ("hStdInput", ctypes.c_void_p),
            ("hStdOutput", ctypes.c_void_p), ("hStdError", ctypes.c_void_p),
        ]

    info = _StartupInfo()
    info.cb = ctypes.sizeof(info)
    ctypes.windll.kernel32.GetStartupInfoW(ctypes.byref(info))
    return bool(info.lpDesktop and info.lpDesktop.lower().startswith("exebox-"))


def is_foreground_terminal():
    return (
        all(stream is not None and stream.isatty() for stream in (sys.stdin, sys.stdout, sys.stderr))
        and not is_isolated_desktop()
    )


def open_local_target(target: Path, action: str):
    if action not in {"file", "folder"}:
        raise ValueError("Unsupported open action")
    if action == "folder":
        folder = target.parent if target.is_file() or not target.exists() else target
        if not folder.is_dir():
            raise FileNotFoundError("Export folder does not exist")
        if sys.platform == "win32":
            if target.is_file():
                subprocess.Popen(f'explorer.exe /select,"{target}"')
            else:
                os.startfile(str(folder))
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", str(target)] if target.is_file() else ["open", str(folder)])
        else:
            subprocess.Popen(["xdg-open", str(folder)])
        return str(folder)
    if not target.is_file():
        raise FileNotFoundError("Export file does not exist")
    if sys.platform == "win32":
        os.startfile(str(target))
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(target)])
    else:
        subprocess.Popen(["xdg-open", str(target)])
    return str(target)


class StudioProject:
    def __init__(self, path):
        self.store = ProjectStore(path)
        self.root = self.store.path.parent
        self.proxies = {}
        self.web_proxies = {}
        self.proxy_lock = Lock()
        self.attempted_proxies = set()
        self.bake_lock = Lock()
        self.bake_renderer = None
        self.bake_cache = OrderedDict()
        self.bake_bytes = 0
        self.video_metadata = {}
        self.verified_movies = {}

    def close_bake(self):
        with self.bake_lock:
            if self.bake_renderer is not None:
                self.bake_renderer.close()
                self.bake_renderer = None
            self.bake_cache.clear()
            self.bake_bytes = 0


def changed_time_intervals(old_project, new_project) -> list[tuple[float, float]] | None:
    if old_project is None:
        return None
    if (old_project.meta.model_dump(exclude={"title"}) != new_project.meta.model_dump(exclude={"title"})
            or old_project.fonts != new_project.fonts
            or old_project.assets != new_project.assets):
        return None
    old_extra = {k: v for k, v in old_project.compositions.items() if k != "main"}
    new_extra = {k: v for k, v in new_project.compositions.items() if k != "main"}
    if old_extra != new_extra:
        return None
    old_main = old_project.compositions["main"]
    new_main = new_project.compositions["main"]
    if (old_main.width, old_main.height, old_main.duration) != (new_main.width, new_main.height, new_main.duration):
        return None
    old_by_id = {layer.id: (idx, layer) for idx, layer in enumerate(old_main.layers)}
    new_by_id = {layer.id: (idx, layer) for idx, layer in enumerate(new_main.layers)}
    affected = {lid for lid in old_by_id.keys() | new_by_id.keys() if old_by_id.get(lid) != new_by_id.get(lid)}
    if not affected:
        return []
    children = {}
    for comp in (old_main, new_main):
        for layer in comp.layers:
            if layer.parent is not None:
                children.setdefault(layer.parent, set()).add(layer.id)
    queue = list(affected)
    while queue:
        parent_id = queue.pop()
        for child_id in children.get(parent_id, ()):
            if child_id not in affected:
                affected.add(child_id)
                queue.append(child_id)
    duration = new_main.duration
    intervals = []
    for lid in affected:
        for mapping in (old_by_id, new_by_id):
            entry = mapping.get(lid)
            if entry is not None:
                layer = entry[1]
                intervals.append((layer.start, layer.out if layer.out is not None else duration))
    intervals.sort()
    merged: list[tuple[float, float]] = []
    for start, end in intervals:
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def encode_preview(surface, quality, *, png=False):
    """Compress opaque native Skia rows with Pillow's SIMD JPEG codec."""
    if not png and surface.imageInfo().isOpaque():
        pixels = skia.Pixmap()
        if surface.peekPixels(pixels) and pixels.colorType() == skia.kBGRA_8888_ColorType:
            image = Image.frombytes("RGB", (surface.width(), surface.height()), pixels.addr(),
                                    "raw", "BGRX", pixels.rowBytes(), 1)
            stream = io.BytesIO()
            image.save(stream, format="JPEG", quality=quality, subsampling=2)
            return stream.getvalue()
    encoded = surface.makeImageSnapshot().encodeToData(skia.kPNG if png else skia.kJPEG, quality)
    if encoded is None:
        raise RuntimeError("Skia preview compression failed")
    return bytes(encoded)


class Viewport:
    def __init__(self, root, proxies):
        self.root = root
        self.proxies = proxies
        self.lock = Lock()
        self.closed = False
        self.renderers = OrderedDict()
        self.seek_project = None
        self.seek_frames = OrderedDict()
        self.seek_bytes = 0
        self.ram_identity = None
        self.ram_project = None
        self.ram_frames = OrderedDict()
        self.ram_bytes = 0
        self.ram_pool = ThreadPoolExecutor(max_workers=RAM_WORKERS, thread_name_prefix="motionforge-ram")
        self.ram_workers = {}
        self.shared_images = {"lock": Lock(), "images": OrderedDict(), "scaled": OrderedDict(), "bytes": 0, "assets": None}

    def close(self):
        with self.lock:
            self.closed = True
            for _, renderer in self.renderers.values():
                renderer.close()
            self.renderers.clear()
            self.seek_project = None
            self.seek_frames.clear()
            self.seek_bytes = 0
            for worker_lock, _, worker_renderer in self.ram_workers.values():
                with worker_lock:
                    if worker_renderer is not None:
                        worker_renderer.close()
            self.ram_workers.clear()
            self.ram_frames.clear()
            self.ram_bytes = 0
            self.ram_project = None
            with self.shared_images["lock"]:
                self.shared_images["images"].clear()
                self.shared_images["scaled"].clear()
                self.shared_images["bytes"] = 0
                self.shared_images["assets"] = None
        self.ram_pool.shutdown(wait=False, cancel_futures=True)

    def _sync_ram_cache(self, project, revision, identity):
        if self.ram_identity is None or self.ram_identity[1] != identity:
            self.ram_frames.clear()
            self.ram_bytes = 0
        elif self.ram_identity[0] != revision:
            intervals = changed_time_intervals(self.ram_project, project)
            if intervals is None:
                self.ram_frames.clear()
                self.ram_bytes = 0
            else:
                pad = 1.0 / project.meta.fps
                for idx in list(self.ram_frames):
                    t = idx / project.meta.fps
                    if any(a - pad <= t <= b + pad for a, b in intervals):
                        _, removed = self.ram_frames.pop(idx)
                        self.ram_bytes -= len(removed)
                for idx, (meta, binary) in list(self.ram_frames.items()):
                    self.ram_frames[idx] = ({**meta, "revision": revision}, binary)
        self.ram_identity = (revision, identity)
        self.ram_project = project

    def ram_ranges(self):
        with self.lock:
            ranges = []
            for index in sorted(self.ram_frames):
                if ranges and ranges[-1][1] == index:
                    ranges[-1][1] += 1
                else:
                    ranges.append([index, index + 1])
            return ranges

    def ram_frame(self, project, revision, index, quality="quarter"):
        size = project.meta.renderCanvas
        ratio, edge, _ = RAM_QUALITIES[quality]
        scale = min(ratio, edge / max(size.width, size.height))
        t = index / project.meta.fps
        return self.frame(project, revision, t, scale, boxes=False, ram_index=index, ram_quality=quality)

    def ram_batch(self, project, revision, start: int, stop: int, quality: str) -> list[tuple[dict, bytes]]:
        size = project.meta.renderCanvas
        ratio, video_edge, jpeg_quality = RAM_QUALITIES[quality]
        scale = min(ratio, video_edge / max(size.width, size.height))
        proxy_paths = {} if quality == "sharp" else {
            name: self.proxies[asset.src] for name, asset in project.assets.items()
            if asset.type == "video" and self.proxies.get(asset.src)
        }
        identity = quality, tuple(proxy_paths.items())
        fps = project.meta.fps
        comp = project.compositions["main"]

        with self.lock:
            if self.closed:
                raise RuntimeError("Viewport closed")
            self._sync_ram_cache(project, revision, identity)
            hits = {}
            misses = []
            for idx in range(start, stop):
                if idx in self.ram_frames:
                    self.ram_frames.move_to_end(idx)
                    meta, binary = self.ram_frames[idx]
                    hits[idx] = ({**meta, "serverMs": 0.0}, binary)
                else:
                    misses.append(idx)

        if misses:
            # Contiguous runs let a decoder and its held-frame cache do useful
            # work before the next seek. Avoid eight decoders opening the same clip.
            worker_count = min(RAM_WORKERS, math.ceil(len(misses) / 8))
            if quality == "sharp" and continuous_plate(project):
                worker_count = 1
            chunk_size = math.ceil(len(misses) / worker_count)
            chunks = [misses[i * chunk_size:(i + 1) * chunk_size] for i in range(worker_count)]

            def render_chunk(slot, indices):
                with self.lock:
                    if self.closed:
                        raise RuntimeError("Viewport closed")
                    slot_entry = self.ram_workers.get(slot)
                    if slot_entry is None:
                        slot_entry = [Lock(), None, None]
                        self.ram_workers[slot] = slot_entry
                rendered = []
                with slot_entry[0]:
                    _, old_id, renderer = slot_entry
                    if renderer is None or old_id != identity:
                        if renderer is not None:
                            renderer.close()
                        renderer = Renderer(project, self.root, preview=True, proxy_paths=proxy_paths,
                                            playback_edge=video_edge, shared_images=self.shared_images)
                        slot_entry[1] = identity
                        slot_entry[2] = renderer
                    else:
                        renderer.replace_project(project)
                    last_key = None
                    w, h = renderer.size(scale)
                    for idx in indices:
                        t0 = time.perf_counter()
                        t = idx / fps
                        key = renderer.frame_key(t)
                        if key is None or key != last_key:
                            surface, _ = renderer.render(t, scale=scale, collect_boxes=False)
                            encoded = encode_preview(surface, jpeg_quality)
                        last_key = key
                        factor = min(w / comp.width, h / comp.height)
                        meta = {
                            "type": "frame", "revision": revision, "t": t, "scale": scale, "width": w, "height": h,
                            "mime": "image/jpeg", "hitBoxes": [],
                            "designBox": [(w - comp.width * factor) / 2, (h - comp.height * factor) / 2, factor],
                            "frameIndex": idx,
                            "serverMs": round((time.perf_counter() - t0) * 1000, 2),
                        }
                        rendered.append((idx, meta, encoded))
                return rendered

            futures = [self.ram_pool.submit(render_chunk, slot, indices) for slot, indices in enumerate(chunks) if indices]
            results = [item for future in futures for item in future.result()]
            with self.lock:
                if self.closed:
                    raise RuntimeError("Viewport closed")
                if self.ram_identity == (revision, identity):
                    for idx, meta, binary in results:
                        if idx in self.ram_frames:
                            _, old_bin = self.ram_frames.pop(idx)
                            self.ram_bytes -= len(old_bin)
                        self.ram_frames[idx] = (meta, binary)
                        self.ram_bytes += len(binary)
                    while self.ram_bytes > RAM_CACHE_BYTES or len(self.ram_frames) > RAM_CACHE_FRAMES:
                        _, (_, removed) = self.ram_frames.popitem(last=False)
                        self.ram_bytes -= len(removed)
                for idx, meta, binary in results:
                    hits[idx] = (meta, binary)

        return [hits[idx] for idx in range(start, stop)]

    def frame(self, project, revision, t, scale, *, boxes=True, ram_index=None, ram_quality=None, max_edge=None):
        with self.lock:
            if self.closed:
                raise RuntimeError("Viewport closed")
            return self._render_frame(project, revision, t, scale, boxes=boxes,
                                      ram_index=ram_index, ram_quality=ram_quality, max_edge=max_edge)

    def _render_frame(self, project, revision, t, scale, *, boxes=True, ram_index=None, ram_quality=None,
                      max_edge=None):
        start = time.perf_counter()
        orig_scale = scale
        if ram_index is None and max_edge is not None:
            clamped_edge = min(4096, max(240, max_edge))
            rc = project.meta.renderCanvas
            scale = min(scale, clamped_edge / max(rc.width, rc.height))
        keep_proxies = orig_scale < 1 or (max_edge is not None and max_edge <= 960)
        proxy_paths = {} if (not keep_proxies or ram_quality == "sharp") else {
            name: self.proxies[asset.src] for name, asset in project.assets.items()
            if asset.type == "video" and self.proxies.get(asset.src)
        }
        identity = ram_quality, tuple(proxy_paths.items())
        if ram_index is not None:
            self._sync_ram_cache(project, revision, identity)
            if ram_index in self.ram_frames:
                self.ram_frames.move_to_end(ram_index)
                metadata, binary = self.ram_frames[ram_index]
                return {**metadata, "serverMs": round((time.perf_counter() - start) * 1000, 2)}, binary
        else:
            # Temporary patches share a revision with the saved document. Only
            # the exact same validated snapshot may share pixels and hit boxes.
            if self.seek_project is not project:
                self.seek_frames.clear()
                self.seek_bytes = 0
                self.seek_project = project
            seek_key = revision, t, orig_scale, scale, boxes, identity
            if seek_key in self.seek_frames:
                self.seek_frames.move_to_end(seek_key)
                metadata, binary = self.seek_frames[seek_key]
                return {**metadata, "serverMs": round((time.perf_counter() - start) * 1000, 2)}, binary
        renderer_key = "ram" if ram_index is not None else scale
        if ram_quality:
            _, video_edge, jpeg_quality = RAM_QUALITIES[ram_quality]
        else:
            jpeg_quality = 92 if orig_scale == 1 else 85
            if scale < 1.0:
                rc = project.meta.renderCanvas
                video_edge = max(240, round(max(rc.width, rc.height) * scale))
            else:
                video_edge = None
        old_identity, renderer = self.renderers.get(renderer_key, (None, None))
        if renderer is None or old_identity != identity:
            if renderer is not None:
                renderer.close()
            renderer = Renderer(project, self.root, preview=True, proxy_paths=proxy_paths,
                                playback_edge=video_edge, shared_images=self.shared_images)
            self.renderers[renderer_key] = identity, renderer
            if len(self.renderers) > 3:
                _, (_, evicted) = self.renderers.popitem(last=False)
                evicted.close()
        else:
            self.renderers.move_to_end(renderer_key)
            renderer.replace_project(project)
        surface, bounds = renderer.render(t, scale=scale, collect_boxes=boxes)
        png = bool(project.meta.transparent) and orig_scale == 1 and ram_quality is None
        binary = encode_preview(surface, jpeg_quality, png=png)
        w, h = surface.width(), surface.height()
        comp = project.compositions["main"]
        factor = min(w / comp.width, h / comp.height)
        metadata = {"type": "frame", "revision": revision, "t": t, "scale": scale, "width": w, "height": h,
                    "settled": orig_scale == 1 and ram_quality is None,
                    "mime": "image/png" if png else "image/jpeg", "hitBoxes": bounds or [],
                    "designBox": [(w - comp.width * factor) / 2, (h - comp.height * factor) / 2, factor],
                    "serverMs": round((time.perf_counter() - start) * 1000, 2)}
        if ram_index is not None:
            metadata["frameIndex"] = ram_index
            self.ram_frames[ram_index] = metadata, binary
            self.ram_bytes += len(binary)
            while self.ram_bytes > RAM_CACHE_BYTES or len(self.ram_frames) > RAM_CACHE_FRAMES:
                _, (_, removed) = self.ram_frames.popitem(last=False)
                self.ram_bytes -= len(removed)
        else:
            self.seek_frames[seek_key] = metadata, binary
            self.seek_bytes += len(binary)
            while self.seek_bytes > SEEK_CACHE_BYTES or len(self.seek_frames) > SEEK_CACHE_FRAMES:
                _, (_, removed) = self.seek_frames.popitem(last=False)
                self.seek_bytes -= len(removed)
        return metadata, binary


def _retry_readonly_unlink(func, path, exc_info):
    """Retry only ordinary, unshared Windows files in the confirmed deletion."""
    error = exc_info[1]
    if os.name != "nt" or func is not os.unlink or getattr(error, "winerror", None) != 5:
        raise error
    info = os.lstat(path)
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            or info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or not info.st_file_attributes & stat.FILE_ATTRIBUTE_READONLY):
        raise error
    os.chmod(path, stat.S_IWRITE)
    try:
        func(path)
    except OSError:
        os.chmod(path, info.st_mode)
        raise


def create_app(path: Path, *, tasks: Path = TASKS, shutdown=None, restart=None):
    tasks = tasks.resolve()
    if regression_fixture_id(path, tasks):
        raise ValueError("仓库验收样例仅供回归测试，不能在 Studio 中打开。")
    signature = LOADED
    initial = StudioProject(path)
    suffix = version_name(initial.store.path)
    main = initial.store.path.with_name("spec.json") if suffix else initial.store.path
    library = Library(tasks, task_projects(tasks))
    covers = ProjectCovers()
    base_id = next((key for key, value in library.paths.items() if value == main), ".")
    initial_id = version_key(base_id, suffix) if base_id != "." else "."
    if initial_id in library.trashed:
        initial_id = library.roots[base_id]
        initial = StudioProject(library.paths[initial_id])
    opened = {initial_id: initial}
    viewports = {}
    proxy_listeners = {}
    project_lock = RLock()
    jobs = {}
    selected_folders = set()
    job_lock = Lock()
    worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="motionforge-export")

    def refresh_library():
        nonlocal library
        with project_lock:
            paths = task_projects(tasks)
            if initial_id == "." and initial.store.path.is_file():
                paths.setdefault(initial_id, initial.store.path)
            library = Library(tasks, paths)
            return library

    def workspace(key):
        key = initial_id if key is None else key
        with project_lock:
            if key in library.trashed:
                raise HTTPException(410, "该版本已删除，可在项目的「已删除」中恢复。")
            if key not in opened:
                base, name = split_key(key)
                path = library.paths.get(base)
                if path is None or not path.is_file() or path.resolve() != path:
                    path = refresh_library().paths.get(base)
                if path and key != base:
                    path = dict(versions(path)).get(name) if name else None
                if path is None:
                    raise HTTPException(404, "找不到项目")
                try:
                    opened[key] = StudioProject(path)
                except (OSError, ValueError) as error:
                    raise HTTPException(422, f"无法打开项目：{error}") from error
            return opened[key]

    def open_projects(*, active_only=False):
        with project_lock:
            if active_only:
                return tuple(opened[key] for key in viewports if key in opened and key not in library.trashed)
            return tuple(opened.values())

    async def watch_project():
        while True:
            for item in open_projects(active_only=True):
                await asyncio.to_thread(item.store.reload)
            await asyncio.sleep(.18)

    async def prepare_proxies():
        semaphore = asyncio.Semaphore(2)

        def notify_proxy(project_key, asset_id):
            with project_lock:
                listeners = tuple(proxy_listeners.get(project_key, ()))
            for callback in listeners:
                try:
                    callback(asset_id)
                except Exception:
                    pass

        async def build_one(project_key, item, asset_id, asset, source):
            async with semaphore:
                if item not in open_projects(active_only=True):
                    return
                try:
                    proxy = await asyncio.to_thread(generate_proxy, source, item.root / ".cache/proxy")
                    if proxy is not None:
                        item.proxies[asset.src] = proxy
                        notify_proxy(project_key, asset_id)
                    else:
                        web_proxy = await asyncio.to_thread(generate_alpha_web_proxy, source, item.root / ".cache/proxy")
                        if web_proxy is not None:
                            item.web_proxies[asset.src] = web_proxy
                            notify_proxy(project_key, asset_id)
                except (OSError, ValueError, RuntimeError):
                    return
                except Exception as error:
                    # A failed preview derivative never prevents native-source playback.
                    print(f"MotionForge preview proxy: {error}")

        while True:
            with project_lock:
                active_entries = [(key, opened[key]) for key in viewports if key in opened and key not in library.trashed]
            tasks_to_run = []
            for project_key, item in active_entries:
                project, _ = item.store.snapshot()
                for asset_id, asset in project.assets.items():
                    if asset.sourceKey:
                        try:
                            item.proxies[asset.src] = resolve_asset(item.root, asset.src)
                        except (ValueError, OSError):
                            item.proxies.pop(asset.src, None)
                        continue
                    if asset.type != "video":
                        continue
                    try:
                        source = resolve_asset(item.root, asset.src)
                        fingerprint = asset.src, source.stat().st_mtime_ns
                        if fingerprint in item.attempted_proxies:
                            continue
                        item.attempted_proxies.add(fingerprint)
                        tasks_to_run.append(build_one(project_key, item, asset_id, asset, source))
                    except (OSError, ValueError, RuntimeError):
                        continue
            if tasks_to_run:
                await asyncio.gather(*tasks_to_run, return_exceptions=True)
            await asyncio.sleep(.4)

    bridge = None

    @asynccontextmanager
    async def lifespan(_):
        nonlocal bridge
        bridge = codex_queue.CodexQueue()
        warmup = asyncio.create_task(asyncio.to_thread(bridge.warm))
        watcher = asyncio.create_task(watch_project())
        proxy_task = asyncio.create_task(prepare_proxies())
        try:
            yield
        finally:
            watcher.cancel()
            proxy_task.cancel()
            await asyncio.gather(watcher, proxy_task, return_exceptions=True)
            await asyncio.to_thread(app.state.image_batches.close)
            for item in open_projects():
                item.close_bake()
            from . import cut_live
            cut_live.close()
            await asyncio.gather(warmup, return_exceptions=True)
            await asyncio.to_thread(bridge.close)
            bridge = None
            worker.shutdown(wait=False, cancel_futures=True)

    app = FastAPI(title="MotionForge Studio Lite", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "[::1]"])
    api_settings = APISettings()

    def state(item, key):
        store = item.store
        with store.lock:
            doc, project, revision, can_undo, can_redo, external_error = store.state()
            digest = store.digest()
        query = f"?project={quote(key, safe='')}" if key is not None else ""
        metadata = {}
        for name, asset in project.assets.items():
            entry = {"url": f"/media/{quote(name, safe='')}{query}", **asset.model_dump()}
            if asset.type == "video":
                entry["proxyUrl"] = f"/media-proxy/{quote(name, safe='')}{query}"
                if asset.src not in item.video_metadata:
                    try:
                        item.video_metadata[asset.src] = probe_video_metadata(resolve_asset(item.root, asset.src))
                    except Exception:
                        item.video_metadata[asset.src] = (None, None)
                size, duration = item.video_metadata[asset.src]
                if asset.duration is None:
                    entry["duration"] = duration
                if size is not None:
                    entry["width"], entry["height"] = size
            metadata[name] = entry
        current = initial_id if key is None else key
        base, name = split_key(current)
        catalog = library
        root = catalog.roots.get(base, base)
        title = catalog.title(root) if root in catalog.paths and root != "." else project.meta.title
        return {"path": str(store.path), "projectId": current, "groupId": root, "projectTitle": title,
                "versionName": name or catalog.label(base),
                "gradeProject": grade_project(store.path, current),
                "gradeCurves": True,
                "precisionReason": "逐帧属性" if any(needs_precision_preview(layer)
                    for comp in project.compositions.values() for layer in comp.layers) else "",
                "spec": doc, "revision": revision, "canUndo": can_undo, "canRedo": can_redo,
                "fingerprint": digest,
                "fontWarnings": FontRegistry(project, item.root).warnings(), "assets": metadata, "externalError": external_error,
                "outputName": default_output_name(current, project),
                "outputDirectory": str(delivery_for(store.path).resolve()),
                "exports": export_history(store.path, current),
                "aeExportSupported": ae_export_supported(),
                "previewQualities": {mode: {"scale": ratio, "maxEdge": edge}
                                     for mode, (ratio, edge, _) in RAM_QUALITIES.items()}}

    def default_output_name(project_key, project):
        base, _ = split_key(project_key)
        catalog = library
        root = catalog.roots.get(base, base)
        title = catalog.title(root) if root in catalog.paths and root != "." else project.meta.title
        return export_name(title or project.meta.title)

    def stage(job_id, **values):
        with job_lock:
            jobs[job_id].update(values)

    def export_job(job_id, item, project, kind, engine, bitrate, folder, name):
        phases = EXPORT_PHASES[engine or "video"]

        def check_cancel():
            with job_lock:
                if jobs[job_id]["status"] == "cancelling":
                    raise ExportCancelled()

        def begin_publish():
            with job_lock:
                job = jobs[job_id]
                if job["status"] == "cancelling":
                    raise ExportCancelled()
                job.update(status="publishing", phase="publishing", measuring=False)

        def report(phase, completed=None, total=None):
            low, high = phases[phase]
            measured = completed is not None and bool(total) and completed < total
            value = low if completed is None else low + (high - low) * min(1, completed / max(1, total))
            with job_lock:
                job = jobs[job_id]
                if job["status"] == "cancelling":
                    raise ExportCancelled()
                previous = job["progress"]
                if value > previous:
                    job["_advanced"] = time.monotonic()
                job.update(phase=phase, progress=max(previous, value), measuring=measured,
                           completed=completed, total=total)

        try:
            with job_lock:
                job = jobs.get(job_id)
                if job is None or job["status"] == "cancelled":
                    return
                job.update(status="rendering", _started=time.monotonic())
            if kind == "premiere":
                from motionforge.export.premiere import export_xml
                target = next_output(folder, name or "Premiere", ".xml")
                result = export_xml(item.store.path, project, target, check_cancel, begin_publish)
                stage(job_id, status="done", progress=1, render=result, verification={"pass": True, "kind": "xml"})
                return
            if kind in ("bundle_full", "bundle_light"):
                from motionforge.export.bundle import pack_bundle
                bundle_mode = "full" if kind == "bundle_full" else "light"
                suffix_label = "全量工程包" if bundle_mode == "full" else "轻量工程包"
                base_name = name or f"{default_output_name(item.store.path.parent.name, project)}-{suffix_label}"
                target = next_output(folder, base_name, ".zip")
                result = pack_bundle(
                    item.store.path,
                    target,
                    mode=bundle_mode,
                    all_versions=(bundle_mode == "full" and item.store.path.name == "spec.json"),
                    progress=report,
                    check_cancel=check_cancel,
                    before_publish=begin_publish,
                )
                stage(job_id, status="done", progress=1, render=result,
                      verification={"pass": True, "kind": "bundle"},
                      warning=" · ".join(result["warnings"]) or None)
                return
            if kind == "jianying":
                from motionforge.export.jianying_zip import export_zip
                target = next_output(folder, name, ".zip") if name else None
                result = export_zip(item.store.path, project, report, check_cancel, begin_publish, target=target)
                stage(job_id, status="done", progress=1, render=result, verification={"pass": True, "kind": "draft"})
                return
            if kind == "aep" and (project.adjustments or any(a.sourceKey or a.inputLut for a in project.assets.values())
                                  or any(l.grade for l in project.compositions["main"].layers)):
                raise ValueError("原片剪辑台的调色和 AI 需先输出逐镜成片，不能直接向 AE 交付代理。")
            if kind == "aep" and name:
                folder = next_output(folder, name, "")
                folder.mkdir(parents=True, exist_ok=False)
            if kind == "aep" and engine == "direct":
                from motionforge.ae.direct import export_direct

                result = export_direct(project, item.root, progress=report, before_publish=begin_publish,
                                       delivery=delivery_for(item.store.path), output_dir=folder if name else None)
                if name:
                    result["aep"] = str(Path(result["aep"]).rename(folder / (folder.name + ".aep")))
                stage(job_id, status="done", progress=1, render=result,
                      verification={"pass": True, "kind": "structure"})
                return
            if kind == "aep":
                from motionforge.ae.runner import build_project

                result = build_project(item.store.path, inspect=True, project_override=project,
                                       progress=report, check_cancel=check_cancel, before_publish=begin_publish,
                                       output_dir=folder if name else None)
                if name:
                    result["aep"] = str(Path(result["aep"]).rename(folder / (folder.name + ".aep")))
                result["engine"] = "legacy"
                inspection = result["verification"]
                warning = None
                if not inspection["pass"]:
                    warning = inspection.get("error", "AE 与 Studio 对帧发现差异。")
                stage(job_id, status="done", progress=1, render=result, verification=inspection, warning=warning)
                return
            else:
                path = next_output(folder, name, "." + kind) if name else folder / f"studio.{kind}"
                path.parent.mkdir(parents=True, exist_ok=True)
                started = time.monotonic()
                key = movie_key(project, item.root, bitrate, check_cancel)
                cached = item.verified_movies.get(kind)
                if cached and key is not None and cached[0] == key:
                    cached_path = Path(cached[2]["output"])
                    name_match = (
                        cached_path.parent.resolve() == folder.resolve()
                        and cached_path.suffix == "." + kind
                        and (cached_path.stem == name or cached_path.stem.startswith(f"{name}("))
                    ) if name else cached_path == path
                    cached_files = (cached_path, cached_path.with_suffix(".verify.json"))
                    if name_match and fingerprints(cached_files, check_cancel) == cached[1]:
                        begin_publish()
                        result = {**cached[2], "reused": True, "seconds": round(time.monotonic() - started, 3)}
                        stage(job_id, status="done", progress=1, render=result, verification=cached[3],
                              warning="工程、素材和成片均未变化，已复用上次通过质检的文件。")
                        return
                with tempfile.TemporaryDirectory(prefix=".studio-export-", dir=path.parent) as directory:
                    pending = Path(directory) / path.name
                    report("rendering")
                    result = render_project(project, item.root, pending, bitrate_mbps=bitrate, check_cancel=check_cancel,
                                            progress=lambda n, total: report("rendering", n, total) if n < total
                                            else report("finalizing"))
                    report("verifying")
                    inspection = verify(pending, project, progress=lambda n, total: report("verifying", n, total))
                    if key is not None and inspection["pass"] and key != movie_key(project, item.root, bitrate, check_cancel):
                        key = None
                    from .story_trace import capture
                    inspection["storyOrigin"] = capture(project, job["projectId"], job["revision"],
                                                        job["sourceFingerprint"], pending, inspection, check_cancel)
                    begin_publish()
                    if name:
                        path = next_output(folder, name, "." + kind)
                    path, warnings = publish_movie(pending, path, inspection)
                    if kind == "mov":
                        alpha = inspection["alpha"]
                        if not alpha["channel"]:
                            warnings.append("未检测到 Alpha 通道")
                        elif not alpha["framesWithTransparency"]:
                            warnings.append("所有帧均不透明，请在底图属性中勾选「透明导出时隐藏此层」")
                        elif not alpha["max"]:
                            warnings.append("所有帧均完全透明，请检查可见图层")
                    result["output"] = str(path)
                    if key is not None and inspection["pass"] and not warnings:
                        files = (path, path.with_suffix(".verify.json"))
                        outputs = fingerprints(files, check_cancel)
                        if outputs is not None:
                            item.verified_movies[kind] = key, outputs, result, inspection
            stage(job_id, status="done" if inspection["pass"] else "failed", progress=1,
                  render=result, verification=inspection, warning=" · ".join(warnings) or None)
        except Exception as error:
            with job_lock:
                job = jobs[job_id]
                if isinstance(error, ExportCancelled) or job["status"] == "cancelling":
                    job.update(status="cancelled", phase="cancelled", measuring=False)
                else:
                    job.update(status="failed", error=str(error))

    @app.middleware("http")
    async def local_origin(request: Request, next_handler):
        origin = request.headers.get("origin")
        if request.method == "POST" and origin and urlsplit(origin).netloc != request.headers.get("host"):
            from starlette.responses import JSONResponse

            return JSONResponse({"detail": "Use the local Studio origin"}, status_code=403)
        response = await next_handler(request)
        if request.url.path.startswith("/api/") or request.url.path == "/":
            response.headers["Cache-Control"] = "no-store"
        elif request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-cache"
        return response

    @app.get("/")
    def index(mode: str = "", review: str = ""):
        return FileResponse(WEB / ("story.html" if mode == "story" and review != "1" else "index.html"))

    @app.get("/projects")
    def projects_page():
        return FileResponse(WEB / "projects.html", headers={"Cache-Control": "no-store"})

    @app.get("/settings")
    def settings_page():
        return FileResponse(WEB / "settings.html", headers={"Cache-Control": "no-store"})

    @app.get("/export")
    def export_page():
        return FileResponse(WEB / "export.html", headers={"Cache-Control": "no-store"})

    @app.get("/api/settings")
    def read_api_settings():
        return api_settings.read(studio=True)

    @app.post("/api/settings/apps/{name}/{action}")
    def control_local_app(name: str, action: str, request: Request):
        from motionforge.studio.local_apps import check_app

        switch = ("enable", "disable")
        actions = {"blender": switch, "ableton": (*switch, "start"), "wsmj": (*switch, "start")}
        if action not in actions.get(name, ()):
            raise HTTPException(404, "未知的本机应用操作")
        target = "live" if name == "ableton" else name
        if request.headers.get("X-Studio-Action") != f"{action}-{target}":
            raise HTTPException(403, "请从本机设置页操作")
        return check_app(name, start=action == "start", action=action)

    @app.post("/api/settings/apps/{name}")
    def check_local_app(name: str):
        from motionforge.studio.local_apps import check_app

        if name not in ("blender", "ableton", "wsmj"):
            raise HTTPException(404, "未知的本机应用")
        return check_app(name)

    @app.post("/api/settings")
    async def update_api_settings(request: Request):
        try:
            data = await request.json()
        except ValueError:
            raise HTTPException(400, "无效的 API 设置请求。") from None
        if isinstance(data, dict) and str(data.get("action", "")).strip().startswith("dreamina_"):
            if (request.headers.get("X-Studio-Action") != "dreamina-account"
                    or request.headers.get("Origin") != str(request.base_url).rstrip("/")):
                raise HTTPException(403, "请从本机设置页管理即梦账号。")
        try:
            return await run_in_threadpool(api_settings.execute, data, studio=True)
        except SettingsError as error:
            raise HTTPException(400, str(error)) from None

    @app.get("/api/health")
    def health():
        return {"service": "motionforge-studio", "pid": os.getpid(), "signature": signature, "diskSignature": studio_signature(),
                "tasksRoot": str(tasks), "initialSpec": str(initial.store.path), "isolatedDesktop": is_isolated_desktop(),
                "hasConsole": has_console(), "foreground": is_foreground_terminal(), "canRestart": restart is not None,
                "pythonExecutable": sys.executable,
                "aeExportSupported": ae_export_supported()}

    @app.post("/api/shutdown")
    def stop_server():
        if shutdown is not None:
            shutdown()
        return {"stopping": shutdown is not None, "pid": os.getpid()}

    @app.post("/api/restart")
    def restart_server():
        if restart is not None:
            restart()
        return {"restarting": restart is not None, "pid": os.getpid()}

    @app.get("/references")
    def references_page():
        return FileResponse(WEB / "references.html", headers={"Cache-Control": "no-store"})

    @app.get("/api/references")
    def references(q: str = "", limit: int = 8, project: str | None = None):
        try:
            matches = search(q, limit, dynamic=True) if q.strip() else []
            local = []
            if project is not None:
                root = workspace(project).root
                base, _ = split_key(project)
                catalog = library
                main = catalog.roots.get(base, base)
                sources = [(project, root)]
                if main != base:
                    sources.append((main, catalog.paths[main].parent))
                local = local_references(sources)
            return {"matches": matches, "projectReferences": local}
        except ValueError as error:
            raise HTTPException(422, str(error)) from error

    @app.get("/project-reference/{name}")
    def project_reference(name: str, project: str, compatible: bool = False):
        root = workspace(project).root
        folder = folder_for(root)
        path = folder / name
        kind = VIDEO_TYPES.get(path.suffix.lower())
        if (path.parent != folder or path.resolve() != path or not path.is_file() or kind is None):
            raise HTTPException(404, "Project reference not found")
        if compatible:
            try:
                path = compatible_video(path, root)
                kind = "video/mp4"
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                raise HTTPException(422, "无法生成参考视频的兼容预览") from error
        return FileResponse(path, media_type=kind)

    @app.get("/reference-assets/{case}/{name:path}")
    def reference_asset(case: str, name: str):
        path = case_asset(case, name)
        if path is None or path.suffix.lower() not in {".html", ".css", ".js", ".png", ".jpg", ".jpeg",
                                                       ".webp", ".gif", ".svg", ".json", ".md", ".woff2"}:
            raise HTTPException(404, "Reference asset not found")
        policy = ("sandbox allow-scripts; default-src 'none'; script-src 'self' 'unsafe-inline'; "
                  "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self' data:; "
                  "frame-src 'self'; media-src 'self' blob:; base-uri 'none'; form-action 'none'")
        return FileResponse(path, headers={"Content-Security-Policy": policy, "Referrer-Policy": "no-referrer",
                                           "X-Content-Type-Options": "nosniff"})

    def deletable_task_dir(path):
        directory = (path.parent.parent if path.parent.name == "project" else path.parent).resolve()
        if regression_fixture_id(directory, tasks):
            return None
        if directory.is_relative_to(tasks) and directory != tasks and not directory.name.startswith("_"):
            return directory
        return None

    def safe_task(catalog, key):
        return key != "." and deletable_task_dir(catalog.paths[key]) == tasks / key and (
            catalog.paths[key] == tasks / key / "project" / "spec.json")

    @app.get("/api/projects")
    def list_projects():
        catalog = refresh_library()
        entries = []
        for root, members in catalog.groups.items():
            path = catalog.paths[root]
            name = path.parent.parent.name if path.parent.name == "project" else path.parent.name
            entries.append({"id": root, "title": catalog.title(root) or name, "folder": name,
                            "versions": catalog.entries(root),
                            "archived": all(key.startswith("_archive/") for key in members),
                            "taskIds": sorted(members),
                            "canDelete": all(safe_task(catalog, key) for key in members)})
        return {"initial": initial_id, "projects": entries}

    @app.get("/api/projects/cover")
    def project_cover(project: str):
        # Resolve only catalogued versions. Opening a card must not create a
        # StudioProject or start any of the editor's proxy generation work.
        base, name = split_key(project)
        with project_lock:
            path = library.paths.get(base)
            if path and project != base:
                path = dict(versions(path)).get(name) if name else None
            if not path or project in library.trashed or not path.is_file() or path.resolve() != path:
                raise HTTPException(404, "找不到项目版本")
        try:
            data = covers.get(path)
        except (OSError, ValueError, RuntimeError, KeyError, IndexError):
            data = None
        if not data:
            return Response(status_code=204, headers={"Cache-Control": "no-store"})
        return Response(data, media_type="image/jpeg")

    @app.post("/api/projects/delete")
    def delete_project(body: DeleteProject):
        nonlocal initial, initial_id
        catalog = refresh_library()
        if body.projectId not in catalog.paths:
            if body.projectId == initial_id and initial.store.path.is_file():
                raise HTTPException(403, "不能删除系统或受保护目录")
            raise HTTPException(404, "找不到要删除的项目")
        members = sorted(catalog.groups.get(body.projectId, ()))
        if not members or members != (sorted(body.taskIds) if body.taskIds is not None else [body.projectId]):
            raise HTTPException(409, "项目目录列表已变化，请刷新项目面板后重新确认")
        if not all(safe_task(catalog, key) for key in members):
            raise HTTPException(403, "不能删除系统或受保护目录")
        with job_lock:
            if any(split_key(job["projectId"])[0] in members and job["status"] not in EXPORT_FINISHED
                   for job in jobs.values()):
                raise HTTPException(409, "该项目正在导出中，请等待导出完成后再删除")
        with project_lock:
            keys = [key for key in opened if split_key(key)[0] in members]
            removed = [opened.pop(key) for key in keys]
            active_viewports = [v for key in keys for v in viewports.pop(key, ())]
        for item in removed:
            item.close_bake()
        for viewport in active_viewports:
            viewport.close()
        gc.collect()
        # Move all confirmed directories out of the catalog before removing any files.
        staging = tasks / ("_deleting-" + uuid4().hex)
        moved = []
        try:
            staging.mkdir()
            for key in members:
                source = tasks / key
                target = staging / key
                target.parent.mkdir(parents=True, exist_ok=True)
                source.rename(target)
                moved.append((source, target))
        except OSError as error:
            failed = []
            for source, target in reversed(moved):
                try:
                    target.rename(source)
                except OSError:
                    failed.append(str(target))
            if failed:
                raise HTTPException(409, "无法还原目录，请检查 " + "、".join(failed)) from error
            # Only remove empty staging directories after a successful rollback.
            for directory, _, _ in os.walk(staging, topdown=False):
                try:
                    os.rmdir(directory)
                except OSError:
                    pass
            raise HTTPException(409, f"无法移动项目目录，未删除文件：{error}") from error
        remaining = refresh_library().groups
        if split_key(initial_id)[0] in members and remaining:
            initial_id = next(iter(remaining))
            initial = workspace(initial_id)
        last_error = None
        for _ in range(6):
            try:
                shutil.rmtree(staging, onerror=_retry_readonly_unlink)
                last_error = None
                break
            except OSError as error:
                last_error = error
                time.sleep(0.1)
                gc.collect()
        if last_error is not None:
            raise HTTPException(409, f"项目已移出面板，部分文件未清理：{staging}（{last_error}）") from last_error
        return {"deleted": body.projectId, "nextProjectId": initial_id if remaining else None}

    @app.get("/api/project")
    def get_project(project: str | None = None, brief: bool = False, ifFingerprint: str | None = None):
        item = workspace(project)
        item.store.reload()
        if ifFingerprint is not None:
            store = item.store
            with store.lock:
                if not store.external_error and store.digest() == ifFingerprint:
                    return {"unchanged": True, "projectId": initial_id if project is None else project,
                            "path": str(store.path), "revision": store.revision, "fingerprint": ifFingerprint}
        if brief:
            # Readiness probes need identity and load errors, not media metadata or a spec.
            store = item.store
            with store.lock:
                return {"projectId": initial_id if project is None else project, "path": str(store.path),
                        "revision": store.revision, "externalError": store.external_error}
        return state(item, project)

    # CLI/MCP health checks reload this module in long-lived hosts. Bind the
    # grading request models only when a new server actually creates routes.
    from . import cut_api
    cut_api.install(app, workspace, RAM_QUALITIES)

    from . import source_bin
    source_bin.install(app, workspace)

    @app.get("/api/sources")
    def get_sources(project: str | None = None):
        item = workspace(project)
        try:
            return source_library.inventory(item.store.path, item.store.snapshot()[0])
        except (ValueError, OSError, TypeError, KeyError) as error:
            raise HTTPException(422, "素材目录不可用，请检查本机路径") from error

    @app.get("/api/sources/{key}")
    def source_frame(key: str, project: str | None = None, t: float = 0, thumb: bool = False, play: bool = False,
                     raw: bool = False):
        item = workspace(project)
        try:
            entries, used = source_library.catalog(item.store.path, item.store.snapshot()[0])
            path, _, kind = entries[key]
            if raw and kind == "video" and (key in source_bin.read(item.store.path)["imports"]
                                            or key in used and path.is_relative_to(item.root)):
                if needs_web_proxy(path):
                    with item.proxy_lock:
                        cache = item.root / ".cache/proxy"
                        path = generate_proxy(path, cache) or generate_alpha_web_proxy(path, cache) or path
                return FileResponse(path)
            if kind == "audio":
                return FileResponse(path)
            if play and kind == "video":
                return Response(source_library.preview(path, t), media_type="video/mp4")
            data = source_library.frame(path, kind, path.stat().st_mtime_ns, t, thumb)
            return Response(data, media_type="image/jpeg")
        except (ValueError, OSError, TypeError, KeyError, IndexError, OverflowError) as error:
            raise HTTPException(404, "素材帧不可用") from error

    @app.get("/api/editorial")
    def get_editorial(project: str | None = None):
        store = workspace(project).store
        store.reload()
        return editorial.evidence(store)

    @app.get("/api/review")
    def get_review(project: str):
        result = review.review(workspace(project).store, tasks, project)
        progress = app.state.image_batches.progress(project)
        if progress:
            result["imageProgress"] = progress
        return result

    @app.post("/api/review")
    def change_review(body: review.Change, project: str):
        return review.review(workspace(project).store, tasks, project, body)

    def local_review(request):
        if (not request.client or request.client.host not in ("127.0.0.1", "::1")
                or request.url.hostname not in ("localhost", "127.0.0.1", "::1")
                or request.headers.get("origin") != str(request.base_url).rstrip("/")
                or request.headers.get("sec-fetch-site") != "same-origin"):
            raise HTTPException(403, "请在本机 Studio 页面操作。")

    from . import story_api
    story_api.install(app, workspace, tasks, initial_id, local_review, lambda: bridge, lambda: library)

    @app.get("/api/motion/message")
    def motion_destination(project: str):
        workspace(project)
        return {"destination": review_thread.tag(review_thread.bound_thread(tasks, project)), "cutContext": True}

    @app.get("/api/motion/receipt/{token}")
    def motion_receipt(token: str, project: str):
        path = review.review_path(workspace(project).store.path, tasks, project)
        sheet = review.read_sheet(path, project)
        item = next((r for r in sheet.rounds if r.id == token), None)
        if not item or item.thread != review_thread.tag(review_thread.bound_thread(tasks, project)):
            raise HTTPException(404, "回执已失效或对话已变更。")
        return {"received": item.acknowledged, "state": item.state}

    @app.post("/api/motion/message")
    def motion_message(request: Request, project: str, body: MotionMessage):
        local_review(request)
        path, item = review_rounds.reserve(workspace(project).store, tasks, project, body, motion=True)
        result = review_rounds.deliver(path, project, item, tasks, bridge)
        if result.state == "failed":
            raise HTTPException(503, result.reply)
        return {"queued": True, "receipt": item.id}

    @app.post("/api/review/send")
    def send_review(request: Request, project: str, body: review_rounds.Submission, background: BackgroundTasks):
        local_review(request)
        path, item = review_rounds.reserve(workspace(project).store, tasks, project, body)
        background.add_task(review_rounds.deliver, path, project, item, tasks, bridge)
        return {"id": item.id}

    @app.post("/api/review/wechat")
    def paste_wechat(request: Request, project: str):
        local_review(request)
        review.review_path(workspace(project).store.path, tasks, project)
        return review_images.wechat_clipboard()

    @app.post("/api/review/clipboard")
    def clipboard_images(project: str, images: list[str]):
        review.review_path(workspace(project).store.path, tasks, project)
        return review_images.clipboard_files(tasks, images)

    @app.get("/api/review/video/{ticket}")
    def preview_chat_video(ticket: str):
        path = review_images.ticket_source(ticket, review_images.VIDEO_TYPES)
        return FileResponse(path, media_type="video/webm" if path.suffix.lower() == ".webm" else "video/mp4",
                            headers={"X-Content-Type-Options": "nosniff", "Cross-Origin-Resource-Policy": "same-origin"})

    @app.post("/api/review/videos")
    def copy_chat_videos(project: str, tickets: list[str]):
        review.review_path(workspace(project).store.path, tasks, project)
        return review_images.clipboard_attachments(tasks, tickets, review_images.VIDEO_TYPES)

    @app.get("/api/review/document/{ticket}")
    def preview_chat_document(ticket: str, page: int = 1):
        from motionforge.studio.review_documents import preview
        return preview(review_images.ticket_source(ticket, review_images.DOCUMENT_TYPES), page)

    @app.post("/api/review/documents")
    def copy_chat_documents(project: str, tickets: list[str]):
        review.review_path(workspace(project).store.path, tasks, project)
        return review_images.clipboard_attachments(tasks, tickets, review_images.DOCUMENT_TYPES)

    @app.get("/api/review/image")
    def review_image(project: str, name: str):
        sheet = review.review_path(workspace(project).store.path, tasks, project)
        path = review_images.attachment(sheet, name)
        data = review.read_sheet(sheet, project)
        if not path.is_file() or not (any(name in n.images for n in data.notes)
                                     or any(name in n.images for r in data.rounds for n in r.notes)):
            raise HTTPException(404, "审阅图片不存在。")
        return FileResponse(path, headers={"X-Content-Type-Options": "nosniff"})

    @app.get("/api/review/media")
    def review_media(project: str, name: str, page: int = 1):
        sheet = review.review_path(workspace(project).store.path, tasks, project)
        path = review_images.media_path(sheet, name)
        data = review.read_sheet(sheet, project)
        notes = data.notes + [n for r in data.rounds for n in r.notes]
        if not path.is_file() or not any(name in n.videos + n.documents for n in notes):
            raise HTTPException(404, "附件不存在。")
        if path.suffix in review_images.DOCUMENT_TYPES:
            from motionforge.studio.review_documents import preview
            return preview(path, page)
        return FileResponse(path, headers={"X-Content-Type-Options": "nosniff"})

    @app.get("/api/versions")
    def list_versions(project: str | None = None):
        key = initial_id if project is None else project
        base, _ = split_key(key)
        if base == ".":
            return {"versions": [], "canCreate": False}
        workspace(key)
        catalog = library
        if base not in catalog.paths:
            raise HTTPException(404, "找不到项目")
        return {"versions": catalog.entries(base), "deleted": catalog.entries(base, deleted=True), "canCreate": True}

    def change_version_status(body, project, *, deleted):
        nonlocal initial, initial_id
        with project_lock:
            key = initial_id if project is None else project
            base, _ = split_key(key)
            if base == "." or base not in library.paths:
                raise HTTPException(404, "找不到项目")
            root = library.roots[base]
            target = body.versionId
            if target == root:
                raise HTTPException(403, "主版本不能删除。")
            if not any(entry["id"] == target for entry in library.entries(base, deleted=not deleted)):
                raise HTTPException(404, "当前列表中找不到此版本，请刷新后重试。")
            if deleted and target in (key, initial_id):
                fallback = workspace(root)
            with job_lock:
                if any(job["projectId"] == target and job["status"] not in EXPORT_FINISHED for job in jobs.values()):
                    raise HTTPException(409, "此版本正在导出，请等待导出完成。")
                try:
                    library.set_deleted(target, deleted)
                except (OSError, ValueError) as error:
                    raise HTTPException(409, f"无法更新版本状态：{error}") from error
                if deleted and target == initial_id:
                    initial, initial_id = fallback, root
            return {"id": target, "nextProjectId": root if deleted and key == target else key}

    @app.post("/api/versions/delete")
    def delete_version(body: VersionTarget, project: str | None = None):
        return change_version_status(body, project, deleted=True)

    @app.post("/api/versions/restore")
    def restore_version(body: VersionTarget, project: str | None = None):
        return change_version_status(body, project, deleted=False)

    @app.post("/api/versions")
    def new_version(body: NewVersion, project: str | None = None):
        key = initial_id if project is None else project
        base, _ = split_key(key)
        if base == ".":
            raise HTTPException(403, "请先打开任务目录中的工程。")
        item = workspace(key)
        try:
            with item.store.lock:
                item.store._check(body.revision)
                if body.fingerprint is not None and body.fingerprint != review.fingerprint(item.store.document):
                    raise Conflict("document changed")
                library.check_name(base, body.name)
                create_version(item.store.path, body.name, document=item.store.document)
        except (Conflict, FileExistsError) as error:
            raise HTTPException(409, str(error)) from error
        except (OSError, ValueError) as error:
            raise HTTPException(422, str(error)) from error
        return {"id": version_key(base, body.name), "name": body.name}

    from .sessions import install
    guard_selection = install(app, workspace)

    @app.post("/api/agent/patch")
    async def selected_patch(project: str, context: SelectionContext, patch: Patch):
        item = workspace(project)
        result = await guard_selection(project, context.model_dump(), patch.operations)
        if result:
            return result

        def commit():
            with item.store.lock:
                item.store._check(context.revision)
                if review.fingerprint(item.store.document) != context.fingerprint:
                    raise Conflict("document changed")
                item.store.edit(patch.operations, context.revision)
            return state(item, project)
        try:
            return await asyncio.to_thread(commit)
        except Conflict as error:
            raise HTTPException(409, str(error)) from error
        except ValueError as error:
            raise HTTPException(422, str(error)) from error

    @app.post("/api/spec/patch")
    def edit(body: Patch, project: str | None = None):
        item = workspace(project)
        try:
            with item.store.lock:
                if body.fingerprint is not None:
                    item.store._check(body.revision)
                    if item.store.digest() != body.fingerprint:
                        raise Conflict("document changed")
                item.store.edit(body.operations, body.revision)
            return state(item, project)
        except Conflict as error:
            raise HTTPException(409, str(error)) from error
        except (ValidationError, ValueError) as error:
            raise HTTPException(422, str(error)) from error

    @app.post("/api/assets/import")
    async def import_asset(request: Request, filename: str, revision: int,
                           project: str | None = None, start: float | None = None,
                           compact: bool = False, fingerprint: str = ""):
        item = workspace(project)
        if compact:
            local_review(request)
            if start is not None:
                raise HTTPException(422, "资料导入不能改变剪辑。")
        if request.headers.get("content-type") != "application/octet-stream":
            raise HTTPException(415, "请选择本地媒体文件上传。")
        try:
            name, kind = import_name(filename)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        asset_id = f"media-{uuid4().hex}"
        directory = (item.root / "assets" / "imports" / asset_id).resolve()
        if not directory.is_relative_to(item.root.resolve()):
            raise HTTPException(422, "素材导入目录必须位于项目内。")
        size, committed = 0, False
        path = directory / name
        directory.mkdir(parents=True)
        try:
            with path.open("xb") as output:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > 1024 ** 3:
                        raise HTTPException(413, "单个素材最多支持 1 GB。")
                    await run_in_threadpool(output.write, chunk)
            source = path.relative_to(item.root.resolve()).as_posix()
            asset = await run_in_threadpool(probe_import, path, kind, source)
            with item.store.lock:
                target = f"/assets/{asset_id}" if "assets" in item.store.document else "/assets"
                value = asset.model_dump(exclude_none=True)
                if target == "/assets":
                    value = {asset_id: value}
                operations = [{"op": "add", "path": target, "value": value}]
                if start is not None:
                    operations.append(place_import(item.store.document, asset_id, asset, name, start))
                if compact:
                    item.store._check(revision)
                    if not fingerprint or item.store.digest()!=fingerprint:
                        raise Conflict("工程版本变化")
                item.store.edit(operations, revision)
                committed = True
                if compact:
                    return dict(importedAssetId=asset_id,revision=item.store.revision,
                                fingerprint=item.store.digest(),kind=kind,label=name)
            result = {**state(item, project), "importedAssetId": asset_id}
            if start is not None:
                result["importedClip"] = {"id": asset_id, "audio": kind == "audio"}
            return result
        except Conflict as error:
            raise HTTPException(409, str(error)) from error
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        finally:
            if not committed:
                path.unlink(missing_ok=True)
                directory.rmdir()

    def history(body, backwards, project):
        item = workspace(project)
        try:
            with item.store.lock:
                if body.fingerprint is not None:
                    item.store._check(body.revision)
                    if item.store.digest() != body.fingerprint:
                        raise Conflict("document changed")
                item.store.restore(backwards=backwards, revision=body.revision)
            return state(item, project)
        except Conflict as error:
            raise HTTPException(409, str(error)) from error

    @app.post("/api/undo")
    def undo(body: Revision, project: str | None = None):
        return history(body, True, project)

    @app.post("/api/redo")
    def redo(body: Revision, project: str | None = None):
        return history(body, False, project)

    @app.post("/api/exports/pick-folder")
    def select_export_folder(project: str | None = None):
        base = delivery_for(workspace(project).store.path).resolve()
        try:
            chosen = pick_folder(next(p for p in (base, *base.parents) if p.is_dir()))
        except (ValueError, OSError) as error:
            raise HTTPException(422, str(error)) from error
        if not chosen:
            return {"directory": None}
        folder = Path(chosen).resolve()
        selected_folders.add(folder)
        return {"directory": str(folder)}

    @app.post("/api/export")
    def export(body: Export, project: str | None = None):
        project = initial_id if project is None else project
        item = workspace(project)
        item.store.reload()
        if item.store.external_error:
            raise HTTPException(409, "工程文件异常，请刷新后再导出。")
        with item.store.lock:
            document, revision = item.store.snapshot()
            source_fingerprint = item.store.digest()
        if body.revision is not None and body.revision != revision:
            raise HTTPException(409, "Refresh before exporting an older project revision.")
        kind = "aep" if body.format == "ae" else body.format
        try:
            folder = destination(item.store.path, body.outputDirectory, selected_folders, tasks)
            name = export_name(body.outputName, kind) if body.outputName is not None else default_output_name(project, document)
        except (ValueError, OSError) as error:
            raise HTTPException(422, str(error)) from error
        if kind in ("bundle_full", "bundle_light"):
            if body.fps is not None or body.resolution != "native":
                raise HTTPException(422, "工程包跟随项目画布和帧率")
        if kind in ("jianying", "premiere"):
            if body.fps is not None or body.resolution != "native":
                raise HTTPException(422, "剪映和 Pr 工程跟随项目画布和帧率")
            if body.neural or any(f.kind=="neural" and f.enabled for f in document.adjustments):
                raise HTTPException(422, "请先在时间线上关闭 DLSS，再导出剪映或 Pr 工程")
        if body.neural is not None and kind not in ("aep", "bundle_full", "bundle_light"):
            document = document.model_copy(deep=True)
            for fx in document.adjustments:
                if fx.kind == "neural":
                    fx.enabled = body.neural
        engine = None
        if kind == "aep":
            engine = body.engine or ("legacy" if body.format == "ae" else "direct")
        try:
            document = export_canvas(document, body.resolution, body.fps)
        except ValidationError as error:
            raise HTTPException(422, "此画幅超出所选分辨率的输出尺寸范围。") from error
        if engine == "legacy":
            try:
                resolve_ae()
                ensure_ae_idle()
            except FileNotFoundError as error:
                raise HTTPException(422, str(error)) from None
            except RuntimeError as error:
                raise HTTPException(409 if ae_export_supported() else 422, str(error)) from None
            except subprocess.SubprocessError as error:
                raise HTTPException(503, f"无法检查本机 AE 进程：{error}") from None
        job_id = uuid4().hex
        with job_lock:
            if project in library.trashed:
                raise HTTPException(410, "此版本已删除。")
            jobs[job_id] = {"status": "queued", "format": kind, "revision": revision, "jobId": job_id,
                            "sourceFingerprint": source_fingerprint,
                            "progress": 0, "projectId": initial_id if project is None else project}
            finished = [key for key, value in jobs.items() if value["status"] in EXPORT_FINISHED]
            for key in finished[:-40]:
                jobs.pop(key)
        worker.submit(export_job, job_id, item, document, kind, engine, body.bitrateMbps, folder, name)
        return {"jobId": job_id}

    @app.get("/api/export/latest")
    def latest_export(project: str | None = None):
        key = initial_id if project is None else project
        with job_lock:
            recent = [job for job in reversed(jobs.values()) if job["projectId"] == key]
            job = next((job for job in recent if job["status"] not in EXPORT_FINISHED), recent[0] if recent else None)
            return {"job": export_job_snapshot(job, time.monotonic()) if job else None}

    @app.get("/api/export/{job_id}")
    def export_status(job_id: str, project: str | None = None):
        key = initial_id if project is None else project
        with job_lock:
            if job_id not in jobs or jobs[job_id]["projectId"] != key:
                raise HTTPException(404, "Export job not found")
            return export_job_snapshot(jobs[job_id], time.monotonic())

    @app.post("/api/export/{job_id}/cancel")
    def cancel_export(job_id: str, project: str | None = None):
        key = initial_id if project is None else project
        with job_lock:
            job = jobs.get(job_id)
            if job is None or job["projectId"] != key:
                raise HTTPException(404, "Export job not found")
            if job["status"] == "queued":
                job.update(status="cancelled", phase="cancelled", measuring=False)
            elif job["status"] == "rendering":
                job.update(status="cancelling", phase="cancelling", measuring=False)
            return export_job_snapshot(job, time.monotonic())

    def export_history(spec, key):
        entries = list_exports(spec)
        known = {entry["path"] for entry in entries}
        with job_lock:
            recent = list(jobs.values())
        for job in recent:
            if job["projectId"] != key:
                continue
            render = job.get("render") or {}
            raw = render.get("aep") or render.get("output")
            if not raw or raw in known:
                continue
            file = Path(raw)
            try:
                if not file.is_file() or file.resolve() != file:
                    continue
                stat = file.stat()
            except OSError:
                continue
            known.add(raw)
            entries.append(dict(relPath="@job/" + job["jobId"], path=raw, name=file.name,
                                format=job["format"], external=True, mtime=stat.st_mtime, size=stat.st_size))
        return sorted(entries, key=lambda e: e["mtime"], reverse=True)

    @app.get("/api/exports")
    def exports_list(project: str | None = None):
        return {"exports": export_history(workspace(project).store.path, initial_id if project is None else project)}

    @app.post("/api/exports/delete")
    def delete_export(body: DeleteExport, project: str | None = None):
        spec = workspace(project).store.path
        deliver = delivery_for(spec).resolve()
        project_key = initial_id if project is None else project
        with job_lock:
            if any(job["projectId"] == project_key and job["status"] not in EXPORT_FINISHED
                   for job in jobs.values()):
                raise HTTPException(409, "该项目正在导出，请等导出完成后再删除文件")
            current = next((entry for entry in list_exports(spec) if entry["relPath"] == body.relPath), None)
            if current is None:
                raise HTTPException(404, "找不到该导出文件")
            target = Path(current["path"])
            if target.resolve() != target:
                raise HTTPException(403, "不能删除链接指向的文件")
            if current["mtime"] != body.mtime:
                raise HTTPException(409, "该导出文件已更新，请关闭弹窗后重新选择")
            trash = deliver / ".trash" / uuid4().hex
            if trash.resolve() != trash:
                raise HTTPException(403, "无法使用此项目的导出回收目录")
            try:
                trash.mkdir(parents=True)
                destination = trash / target.name
                target.rename(destination)
            except OSError as error:
                raise HTTPException(409, "无法删除导出文件，请关闭正在使用该文件的程序后重试") from error
            for job_id, job in list(jobs.items()):
                render = job.get("render") or {}
                if job["projectId"] == project_key and str(target) in (render.get("aep"), render.get("output")):
                    jobs.pop(job_id)
        return {"exports": export_history(spec, project_key), "trashPath": str(destination)}

    @app.post("/api/exports/open")
    def open_export_item(body: OpenExport, project: str | None = None):
        deliver = delivery_for(workspace(project).store.path).resolve()
        target = (deliver / body.relPath).resolve()
        if body.relPath.startswith("@job/"):
            entry = next((e for e in exports_list(project)["exports"] if e["relPath"] == body.relPath), None)
            if not entry:
                raise HTTPException(404, "导出记录不存在")
            target = Path(entry["path"])
        elif not target.is_relative_to(deliver):
            raise HTTPException(403, "Invalid export path")
        try:
            opened_path = open_local_target(target, body.action)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        except FileNotFoundError as error:
            raise HTTPException(404, str(error)) from error
        return {"opened": opened_path, "isolatedDesktop": is_isolated_desktop()}

    @app.post("/api/export/{job_id}/open-folder")
    def open_export_folder(job_id: str, project: str | None = None):
        key = initial_id if project is None else project
        with job_lock:
            job = jobs.get(job_id)
            if job is None or job["projectId"] != key:
                raise HTTPException(404, "Export job not found")
            render = job.get("render") or {}
        raw = render.get("aep") or render.get("output")
        if not raw:
            raise HTTPException(404, "Export output path not available")
        try:
            opened_path = open_local_target(Path(raw).resolve(), "folder")
        except FileNotFoundError as error:
            raise HTTPException(404, str(error)) from error
        return {"opened": opened_path, "isolatedDesktop": is_isolated_desktop()}

    @app.get("/api/waveform/{asset_id:path}")
    def waveform(asset_id: str, project: str | None = None):
        item = workspace(project)
        document, _ = item.store.snapshot()
        asset = document.assets.get(asset_id)
        if asset is None or asset.type != "audio":
            raise HTTPException(404, "Unknown audio")
        try:
            path = resolve_asset(item.root, asset.src)
            stat = path.stat()
            return editorial.waveform(path, stat.st_mtime_ns, stat.st_size)
        except (OSError, ValueError, IndexError, TypeError, ArithmeticError) as error:
            raise HTTPException(422, "Waveform unavailable") from error

    @app.get("/media/{asset_id:path}")
    def media(asset_id: str, project: str | None = None):
        item = workspace(project)
        document, _ = item.store.snapshot()
        asset = document.assets.get(asset_id)
        if asset is None:
            raise HTTPException(404, "Unknown asset")
        try:
            return FileResponse(resolve_asset(item.root, asset.src))
        except (OSError, ValueError) as error:
            raise HTTPException(404, "Asset unavailable") from error

    @app.get("/media-proxy/{asset_id:path}")
    def media_proxy(asset_id: str, project: str | None = None):
        item = workspace(project)
        document, _ = item.store.snapshot()
        asset = document.assets.get(asset_id)
        if asset is None:
            raise HTTPException(404, "Unknown asset")
        ready_headers = {"Cache-Control": "private, max-age=300", "X-Proxy-State": "ready"}
        source_headers = {"Cache-Control": "no-store", "X-Proxy-State": "source"}
        if asset.type == "video":
            proxy_path = item.proxies.get(asset.src)
            if proxy_path is not None and proxy_path.is_file():
                return FileResponse(proxy_path, media_type="video/mp4", headers=ready_headers)
            web_proxy = item.web_proxies.get(asset.src)
            if web_proxy is not None and web_proxy.is_file():
                return FileResponse(web_proxy, media_type="video/webm", headers=ready_headers)
        try:
            source = resolve_asset(item.root, asset.src)
        except (OSError, ValueError) as error:
            raise HTTPException(404, "Asset unavailable") from error
        if asset.type == "video" and needs_web_proxy(source):
            try:
                with item.proxy_lock:
                    proxy_path = item.proxies.get(asset.src)
                    if proxy_path is not None and proxy_path.is_file():
                        return FileResponse(proxy_path, media_type="video/mp4", headers=ready_headers)
                    web_proxy = item.web_proxies.get(asset.src)
                    if web_proxy is not None and web_proxy.is_file():
                        return FileResponse(web_proxy, media_type="video/webm", headers=ready_headers)
                    proxy_dir = item.root / ".cache/proxy"
                    proxy = generate_proxy(source, proxy_dir)
                    if proxy is not None:
                        item.proxies[asset.src] = proxy
                        return FileResponse(proxy, media_type="video/mp4", headers=ready_headers)
                    web_proxy = generate_alpha_web_proxy(source, proxy_dir)
                    if web_proxy is not None:
                        item.web_proxies[asset.src] = web_proxy
                        return FileResponse(web_proxy, media_type="video/webm", headers=ready_headers)
            except (OSError, ValueError, subprocess.SubprocessError):
                pass
        return FileResponse(source, headers=source_headers)

    def _cache_bake(item, key, payload, byte_len):
        if key in item.bake_cache:
            _, old_size = item.bake_cache.pop(key)
            item.bake_bytes -= old_size
        item.bake_cache[key] = (payload, byte_len)
        item.bake_bytes += byte_len
        while item.bake_bytes > BAKE_CACHE_BYTES or len(item.bake_cache) > BAKE_CACHE_ITEMS:
            _, (_, removed_size) = item.bake_cache.popitem(last=False)
            item.bake_bytes -= removed_size

    def _get_bake_renderer(item, doc):
        if item.bake_renderer is None:
            item.bake_renderer = Renderer(doc, item.root, preview=True)
        else:
            item.bake_renderer.replace_project(doc)
        return item.bake_renderer

    @app.get("/api/preview/bake")
    def preview_bake(layer: str, comp: str = "main", scale: float = 1.0,
                     revision: int | None = None, project: str | None = None):
        item = workspace(project)
        doc, current_rev = item.store.snapshot()
        clamped_scale = round(min(1.5, max(0.25, scale)), 2)
        key = ("sprite", current_rev, comp, layer, clamped_scale)
        with item.bake_lock:
            cached = item.bake_cache.get(key)
            if cached is not None:
                item.bake_cache.move_to_end(key)
                (png_bytes, headers), _ = cached
                return Response(content=png_bytes, media_type="image/png", headers=headers)
            renderer = _get_bake_renderer(item, doc)
            try:
                png_bytes, (left, top, right, bottom) = renderer.bake_layer_sprite(comp, layer, scale=clamped_scale, fast_png=True)
            except KeyError:
                raise HTTPException(404, f"Unknown layer or composition: {comp}/{layer}") from None
            except (ValueError, RuntimeError) as error:
                raise HTTPException(422, str(error)) from error
            headers = {
                "X-Bake-Left": str(left),
                "X-Bake-Top": str(top),
                "X-Bake-Right": str(right),
                "X-Bake-Bottom": str(bottom),
                "Cache-Control": "private, max-age=300",
            }
            _cache_bake(item, key, (png_bytes, headers), len(png_bytes))
            return Response(content=png_bytes, media_type="image/png", headers=headers)

    @app.get("/api/preview/bake-blocks")
    def preview_bake_blocks(layer: str, comp: str = "main", scale: float = 1.0,
                            revision: int | None = None, project: str | None = None):
        item = workspace(project)
        doc, current_rev = item.store.snapshot()
        clamped_scale = round(min(1.5, max(0.25, scale)), 2)
        key = ("blocks", current_rev, comp, layer, clamped_scale)
        with item.bake_lock:
            cached = item.bake_cache.get(key)
            if cached is not None:
                item.bake_cache.move_to_end(key)
                payload, _ = cached
                return payload
            renderer = _get_bake_renderer(item, doc)
            try:
                png_bytes, meta = renderer.bake_text_blocks(comp, layer, scale=clamped_scale, fast_png=True)
            except KeyError:
                raise HTTPException(404, f"Unknown layer or composition: {comp}/{layer}") from None
            except (ValueError, RuntimeError) as error:
                raise HTTPException(422, str(error)) from error
            payload = {**meta, "atlasDataUrl": "data:image/png;base64," + base64.b64encode(png_bytes).decode("ascii")}
            _cache_bake(item, key, payload, len(png_bytes))
            return payload

    @app.websocket("/ws/viewport")
    async def websocket(ws: WebSocket):
        origin = ws.headers.get("origin")
        if origin and urlsplit(origin).netloc != ws.headers.get("host"):
            await ws.close(code=1008)
            return
        try:
            project_key = ws.query_params.get("project")
            project_key = initial_id if project_key is None else project_key
            item = workspace(project_key)
        except HTTPException:
            await ws.close(code=1008)
            return
        await ws.accept()
        store = item.store
        viewport = Viewport(item.root, item.proxies)
        loop = asyncio.get_running_loop()
        send_lock = asyncio.Lock()
        precache = None

        async def send_message(message):
            async with send_lock:
                await ws.send_json(message)

        def on_proxy_ready(asset_id):
            async def push():
                try:
                    await send_message({"type": "proxy_ready", "assetId": asset_id})
                except Exception:
                    pass
            if not viewport.closed:
                loop.call_soon_threadsafe(lambda: asyncio.create_task(push()))

        with project_lock:
            viewports.setdefault(project_key, set()).add(viewport)
            proxy_listeners.setdefault(project_key, set()).add(on_proxy_ready)
        _, observed_revision = store.snapshot()

        async def send_frame(meta, binary, request_id, ram):
            # An interactive seek can overtake prefetch, but its header and
            # pixels must stay together on the shared WebSocket.
            async with send_lock:
                await ws.send_json({**meta, "requestId": request_id, "ram": ram})
                await ws.send_bytes(binary)

        async def send_batch(project, revision, start, stop, quality, request_id):
            try:
                frames = await asyncio.to_thread(viewport.ram_batch, project, revision, start, stop, quality)
                for meta, binary in frames:
                    await send_frame({**meta, "quality": quality}, binary, request_id, True)
                ranges = await asyncio.to_thread(viewport.ram_ranges)
                response = {"type": "ram_done", "requestId": request_id, "frames": stop - start,
                            "revision": revision, "quality": quality, "ranges": ranges}
            except (ValueError, OSError, RuntimeError, OverflowError, TypeError, AttributeError) as error:
                response = {"type": "error", "requestId": request_id, "detail": str(error)}
            await send_message(response)

        try:
            while not viewport.closed:
                try:
                    command = await asyncio.wait_for(ws.receive_json(), timeout=.10)
                except TimeoutError:
                    if viewport.closed:
                        break
                    _, revision = store.snapshot()
                    if revision != observed_revision:
                        await send_message({"type": "reload", "revision": revision})
                        observed_revision = revision
                    continue
                try:
                    kind = command.get("cmd")
                    project, revision = store.snapshot()
                    previous = command.get("revision")
                    if previous is None or previous == revision:
                        observed_revision = revision
                    else:
                        await send_message({"type": "reload", "revision": revision})
                        observed_revision = revision
                    fps = project.meta.fps
                    total = frame_count(project.meta.duration, fps)
                    last = (total - 1) / fps
                    scale = float(command.get("scale", .5))
                    if scale not in (.5, 1.0):
                        raise ValueError("preview scale must be 0.5 or 1.0")
                    if kind in {"seek", "preview_patch"}:
                        t = float(command.get("t", 0))
                        if not math.isfinite(t):
                            raise ValueError("preview time must be finite")
                        raw_edge = command.get("maxEdge")
                        max_edge = None
                        if raw_edge is not None:
                            edge_val = float(raw_edge)
                            if not math.isfinite(edge_val) or edge_val <= 0:
                                raise ValueError("maxEdge must be finite and positive")
                            max_edge = int(round(edge_val))
                        if kind == "preview_patch":
                            project, revision = store.temporary(command.get("operations", []), previous)
                        result = await asyncio.to_thread(viewport.frame, project, revision,
                                                         min(last, max(0.0, t)), scale, max_edge=max_edge)
                        await send_frame(*result, command.get("requestId"), False)
                    elif kind == "ram_preview":
                        # Only one prefetch at a time. Blocking playback requests
                        # keep the existing order and reuse its cached frames.
                        if precache is not None:
                            await precache
                            precache = None
                        chunked = "frameStart" in command or "frameEnd" in command
                        quality = command.get("quality", "quarter")
                        if chunked:
                            if previous is not None and previous != revision:
                                continue
                            if quality not in RAM_QUALITIES:
                                raise ValueError("Unsupported RAM preview quality")
                            start, stop = command.get("frameStart"), command.get("frameEnd")
                            if (type(start) is not int or type(stop) is not int or not 0 <= start < stop <= total
                                    or stop - start > RAM_CHUNK_FRAMES):
                                raise ValueError(f"RAM preview requires up to {RAM_CHUNK_FRAMES} consecutive project frames")
                            batch = send_batch(project, revision, start, stop, quality, command.get("requestId"))
                            if command.get("precache") is True:
                                precache = asyncio.create_task(batch)
                            else:
                                await batch
                            continue
                        start = max(0, round(float(command.get("tStart", 0)) * fps))
                        stop = min(total, math.ceil(float(command.get("tEnd", last)) * fps))
                        if not 0 <= start < stop or (stop - start) / fps > 20:
                            raise ValueError("RAM preview requires a 0–20 second segment inside the project")
                        for i in range(start, stop):
                            result = await asyncio.to_thread(viewport.frame, project, revision, i / fps, .5, boxes=False)
                            await send_frame(*result, command.get("requestId"), True)
                        message = {"type": "ram_done", "requestId": command.get("requestId"), "frames": stop - start}
                        await send_message(message)
                    else:
                        raise ValueError(f"Unsupported viewport command: {kind}")
                except (ValueError, OSError, RuntimeError, OverflowError, TypeError, AttributeError) as error:
                    await send_message({"type": "error", "requestId": command.get("requestId") if isinstance(command, dict)
                                        else None, "detail": str(error)})
        except (WebSocketDisconnect, json.JSONDecodeError):
            pass
        finally:
            if precache is not None:
                precache.cancel()
                await asyncio.gather(precache, return_exceptions=True)
            with project_lock:
                peers = viewports.get(project_key)
                if peers is not None:
                    peers.discard(viewport)
                    if not peers:
                        viewports.pop(project_key, None)
                listeners = proxy_listeners.get(project_key)
                if listeners is not None:
                    listeners.discard(on_proxy_ready)
                    if not listeners:
                        proxy_listeners.pop(project_key, None)
            await asyncio.to_thread(viewport.close)

    from motionforge.studio.three import install_three
    install_three(app, workspace)
    from motionforge.studio.neural import install_neural
    install_neural(app, workspace)
    from motionforge.studio.grade import grade_project, install_grade
    install_grade(app, workspace, WEB, lambda: library)
    app.mount("/static", StaticFiles(directory=WEB), name="static")
    return app
