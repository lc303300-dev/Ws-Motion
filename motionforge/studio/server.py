"""Loopback Studio Lite service and the binary Skia viewport protocol."""

import asyncio
import base64
import gc
import importlib
import json
import math
import os
import subprocess
import sys
import time
from collections import OrderedDict
from bisect import bisect_right
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path
from threading import Lock, RLock
from typing import Literal
from urllib.parse import quote, urlsplit
from uuid import uuid4

import cv2
import numpy as np
import skia
from motionforge.studio.build_id import LOADED, studio_signature
from motionforge.studio.runtime import TASKS, is_isolated_desktop
from motionforge.studio.http_policy import LocalOrigin, MediaResponse
from motionforge.studio.web_assets import WebAssets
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
if not hasattr(_media_video, "ProxyBudgetExceeded"):
    importlib.reload(_media_video)
generate_alpha_web_proxy = _media_video.generate_alpha_web_proxy
generate_proxy = _media_video.generate_proxy
needs_web_proxy = _media_video.needs_web_proxy
probe_video_metadata = _media_video.video_details
from motionforge.core.render_plan import active_layers, needs_sequential_decode
from motionforge.core.timebase import frame_count
from motionforge.io import file_version
from motionforge.export.delivery import next_output, publish_movie as publish_movie
from motionforge import versions as _versions
# Older long-lived Studio MCP hosts reload server.py before its dependencies.
if not hasattr(_versions.Library, "version_lists"):
    importlib.reload(_versions)
from motionforge.versions import (Library, create_version, delivery_for, regression_fixture_id, split_key,
                                  task_projects, version_key, version_name, versions)
from motionforge.knowledge import case_asset, search
from motionforge.renderer.skia_engine import Renderer
from motionforge.core.raster_cache import RasterCache
from motionforge.export.movie_range import MOVIE_OPTIONS, export_canvas
from motionforge.schema.project import Mask, read_spec, resolve_asset
from motionforge.studio.api_settings import APISettings, SettingsError
from motionforge.studio.covers import ProjectCovers
from motionforge.studio.project_references import VIDEO_TYPES, compatible_video, folder_for, local_references
from motionforge.studio.project_trash import ProjectTrash, TrashSelection
from motionforge.studio.media_import import import_name, place_import, probe_import
from motionforge.studio.movie_cache import MovieHistory
from motionforge.studio.movie_delivery import deliver_movie
from motionforge.studio.music_variants import MusicVariant, music_variants
from motionforge.studio.media_cache import Metadata, ProjectMedia, file_stamp, media_token
from motionforge.studio.export_catalog import (
    ExportTrash, export_options, inspect_movie, list_exports, movie_report, preview_movie,
)
from motionforge.studio.export_destination import destination, export_name, pick_folder
from motionforge.studio.state import Conflict, ProjectStore
from motionforge.studio import audio_window, codex_queue, editorial, review, review_images, review_rounds, review_thread, source_library


WEB = Path(__file__).resolve().parent / "web"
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
    "video": {"rendering": (0, .86), "remixing": (0, .90), "patching": (0, .76), "assembling": (.76, .90),
              "finalizing": (.86, .90), "verifying": (.90, .99)},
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
    if layer.transitionOut or (layer.shutter and layer.shutter.active):
        return True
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
                # Shapes with effects become sprites. A single bitmap cannot
                # represent their moving fill, even for a static blur.
                if obj is layer and name == "fill" and (
                        layer.type == "solid" or layer.type == "shape" and not layer.effects):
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
    finishing: bool = Field(default=False, strict=True)
    text: str = Field(min_length=1, max_length=4000)
    requestId: str | None = Field(default=None, pattern="^[a-f0-9]{32}$")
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


class Transaction(Revision):
    requestId: str | None = Field(default=None, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}$")
    intent: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


class Patch(Transaction):
    operations: list[dict] = Field(max_length=128)
    operation: Literal["edit", "apply", "restoreEdit"] = "edit"
    guardScope: list[str] | None = None
    guardDigest: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


class Export(Revision):
    # A newer client must never turn a requested excerpt into an entire movie
    # because this process did not yet know about one of its options.
    model_config = {"extra": "forbid"}
    outputName: str | None = Field(default=None, max_length=160)
    outputDirectory: str | None = None
    format: Literal["mp4", "mov", "webm", "aep", "ae", "jianying", "premiere", "bundle_full", "bundle_light"]
    neural: bool | None = None
    originalsOnly: bool = False
    includeMedia: bool = Field(default=True, strict=True)
    alphaOverrides: dict[str, dict[str, bool]] | None = None
    resolution: Literal["native", "720", "1080", "1440", "2160"] = "native"
    fps: float | None = Field(default=None, ge=1, le=240)
    bitrateMbps: float = Field(default=25, ge=1, le=200)
    firstFrame: int | None = Field(default=None, ge=0, strict=True)
    lastFrame: int | None = Field(default=None, ge=0, strict=True)
    mute: bool = Field(default=False, strict=True)
    bgmVariants: list[MusicVariant] | None = Field(default=None, min_length=1)
    resumeMiB: int = Field(default=0, ge=0, le=65536, strict=True, exclude_if=lambda mib: mib==0)
    hideText: bool = Field(default=False, strict=True)
    hiddenLayers: dict[str, list[str]] | None = None
    engine: Literal["direct", "legacy", "compat"] | None = None


def export_alpha_layers(project, overrides):
    """Apply temporary layer choices only to the delivery snapshot."""
    compositions = project.compositions.copy()
    for cid, changes in overrides.items():
        comp = compositions.get(cid)
        if comp is None or changes.keys() - {layer.id for layer in comp.layers}:
            raise HTTPException(409, "透明导出所选图层已变化，请刷新后再导出。")
        layers = [layer.model_copy(update={"excludeFromAlpha": changes[layer.id]}) if layer.id in changes else layer
                  for layer in comp.layers]
        compositions[cid] = comp.model_copy(update={"layers": layers})
    return project.model_copy(update={"compositions": compositions})


class OpenExport(BaseModel):
    relPath: str
    action: str = "folder"
    fileVersion: str | None = None


class ExportSelection(BaseModel):
    relPath: str
    mtime: float
    fileVersion: str | None = None

    def check(self, entry):
        if entry["mtime"] != self.mtime or self.fileVersion and entry["fileVersion"] != self.fileVersion:
            raise HTTPException(409, "导出文件已更新，请重新选择。")


class SeekCopy(ExportSelection):
    mode: Literal["index", "encode", "align", "mute"]


class RestoreExport(BaseModel):
    token: str = Field(pattern="^[a-f0-9]{32}$")


class NewVersion(Revision):
    name: str


class VersionTarget(BaseModel):
    versionId: str


class VersionComparison(Revision):
    versionId: str
    referenceFingerprint: str | None = None
    offset: int = Field(default=0, ge=0, strict=True)
    limit: int = Field(default=50, ge=1, le=100, strict=True)


class DeleteProject(BaseModel):
    projectId: str
    taskIds: list[str] | None = None


def has_console():
    if sys.platform != "win32":
        return bool(sys.stdout and getattr(sys.stdout, "isatty", lambda: False)())
    import ctypes

    return bool(ctypes.windll.kernel32.GetConsoleWindow())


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
        self.media = ProjectMedia(self.root)
        self.proxies = self.media.proxies
        self.media_generation = 0
        self.proxy_lock = Lock()
        self.bake_lock = Lock()
        self.bake_renderer = None
        self.bake_cache = OrderedDict()
        self.bake_bytes = 0
        self.verified_movies = MovieHistory()

    def refresh_media(self, *, force=False):
        project, _ = self.store.snapshot()
        self.media.refresh(project, force=force)
        if self.proxies.generation != self.media_generation:
            with self.store.lock:
                if self.store.project is not project or self.proxies.generation == self.media_generation:
                    return
                self.media_generation = self.proxies.generation
                self.store.revision += 1
            self.close_bake()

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
    from .timeline_delta import affected_layers
    from motionforge.core.cut_color import solid_cards, still_lane
    if (old_project.meta.model_dump(exclude={"title"}) != new_project.meta.model_dump(exclude={"title"})
            or old_project.fonts != new_project.fonts
            or old_project.adjustments != new_project.adjustments
            or new_project.adjustments and (still_lane(old_project) != still_lane(new_project)
                                            or solid_cards(old_project) != solid_cards(new_project))):
        return None
    old_main = old_project.compositions["main"]
    new_main = new_project.compositions["main"]
    if (old_main.width, old_main.height, old_main.duration) != (new_main.width, new_main.height, new_main.duration):
        return None
    duration = new_main.duration
    changed = tuple(affected_layers(old_project, new_project))
    intervals = [(layer.start, layer.out if layer.out is not None else duration) for layer in changed]
    if intervals:
        # Either source can change pixels on the opposite side of a cut. Include
        # the old window as well when an edit removes or shortens a transition.
        from motionforge.schema.temporal import transition_windows
        keys = {layer.id for layer in changed}
        fps = new_project.meta.fps
        intervals.extend((w.start / fps, w.end / fps) for project in (old_project, new_project)
                         for w in transition_windows(project) if w.left in keys or w.right in keys)
    intervals.sort()
    merged: list[tuple[float, float]] = []
    for start, end in intervals:
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def encode_preview(surface, quality, *, png=False):
    """Encode Skia's native BGRA rows without a full intermediate RGB raster."""
    if surface.imageInfo().isOpaque():
        pixels = skia.Pixmap()
        if surface.peekPixels(pixels) and pixels.colorType() == skia.kBGRA_8888_ColorType:
            if png:
                bgr = cv2.cvtColor(np.asarray(pixels), cv2.COLOR_BGRA2BGR)
                ok, encoded = cv2.imencode(".png", bgr, [cv2.IMWRITE_PNG_COMPRESSION, 1])
            else:
                ok, encoded = cv2.imencode(".jpg", np.asarray(pixels), [cv2.IMWRITE_JPEG_QUALITY, quality])
            if ok:
                return encoded.tobytes()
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
        self.ram_refs = {}
        self.ram_bytes = 0
        self.ram_pool = ThreadPoolExecutor(max_workers=RAM_WORKERS, thread_name_prefix="motionforge-ram")
        self.ram_workers = {}
        self._reset_images()

    def _reset_images(self):
        self.media_generation = getattr(self.proxies, "generation", 0)
        self.shared_images = {"lock": Lock(), "images": OrderedDict(), "scaled": RasterCache(128 * 1024**2),
                              "bytes": 0, "assets": None}

    def _source_identity(self, project, use_proxies):
        if self.media_generation != getattr(self.proxies, "generation", 0):
            self._reset_images()
        paths = {} if not use_proxies or not self.proxies else {
            name: proxy for name, asset in project.assets.items()
            if asset.type == "video" and (proxy := self.proxies.get(asset.src))
        }
        return paths, (self.media_generation, tuple(paths.items()))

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
            self._clear_ram()
            self.ram_project = None
            with self.shared_images["lock"]:
                self.shared_images["images"].clear()
                self.shared_images["scaled"].clear()
                self.shared_images["bytes"] = 0
                self.shared_images["assets"] = None
        self.ram_pool.shutdown(wait=False, cancel_futures=True)

    def _clear_ram(self):
        self.ram_frames.clear()
        self.ram_refs.clear()
        self.ram_bytes = 0

    def _drop_ram(self, index):
        _, binary = self.ram_frames.pop(index)
        self.ram_refs[id(binary)] -= 1
        if not self.ram_refs[id(binary)]:
            del self.ram_refs[id(binary)]
            self.ram_bytes -= len(binary)

    def _cache_ram(self, index, meta, binary):
        # Held frames share one immutable JPEG, so account for it just once.
        if index in self.ram_frames:
            self._drop_ram(index)
        self.ram_frames[index] = meta, binary
        refs = self.ram_refs.get(id(binary), 0)
        if not refs:
            self.ram_bytes += len(binary)
        self.ram_refs[id(binary)] = refs + 1
        while self.ram_bytes > RAM_CACHE_BYTES or len(self.ram_frames) > RAM_CACHE_FRAMES:
            self._drop_ram(next(iter(self.ram_frames)))

    def _sync_ram_cache(self, project, revision, identity):
        if self.ram_identity is None or self.ram_identity[1] != identity:
            self._clear_ram()
        elif self.ram_project is not project:
            intervals = changed_time_intervals(self.ram_project, project)
            if intervals is None:
                self._clear_ram()
            elif intervals:
                pad = 1.0 / project.meta.fps
                starts = [start - pad for start, _ in intervals]
                for idx in list(self.ram_frames):
                    t = idx / project.meta.fps
                    pos = bisect_right(starts, t) - 1
                    if pos >= 0 and t <= intervals[pos][1] + pad:
                        self._drop_ram(idx)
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
        return self.ram_batch(project, revision, index, index + 1, quality)[0]

    def ram_batch(self, project, revision, start: int, stop: int, quality: str) -> list[tuple[dict, bytes]]:
        size = project.meta.renderCanvas
        ratio, video_edge, jpeg_quality = RAM_QUALITIES[quality]
        scale = min(ratio, video_edge / max(size.width, size.height))
        fps = project.meta.fps
        comp = project.compositions["main"]

        with self.lock:
            if self.closed:
                raise RuntimeError("Viewport closed")
            proxy_paths, sources = self._source_identity(project, quality != "sharp")
            identity = quality, sources
            self._sync_ram_cache(project, revision, identity)
            hits = {}
            misses = []
            for idx in range(start, stop):
                if idx in self.ram_frames:
                    self.ram_frames.move_to_end(idx)
                    meta, binary = self.ram_frames[idx]
                    hits[idx] = ({**meta, "revision": revision, "serverMs": 0.0}, binary)
                else:
                    misses.append(idx)

        if misses:
            # Contiguous runs let a decoder and its held-frame cache do useful
            # work before the next seek. Avoid eight decoders opening the same clip.
            worker_count = min(RAM_WORKERS, math.ceil(len(misses) / 8))
            if worker_count > 1 and needs_sequential_decode(project, proxy_paths, misses[0] / fps, (misses[-1] + 1) / fps):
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
                    if self.closed:
                        raise RuntimeError("Viewport closed")
                    _, old_id, renderer = slot_entry
                    if renderer is None or old_id != identity:
                        if renderer is not None:
                            renderer.close()
                        renderer = Renderer(project, self.root, preview=True, proxy_paths=proxy_paths, streaming=True,
                                            playback_edge=video_edge, shared_images=self.shared_images)
                        slot_entry[1] = identity
                        slot_entry[2] = renderer
                    else:
                        renderer.replace_project(project)
                    last_key = None
                    w, h = renderer.size(scale)
                    for idx in indices:
                        if self.closed:
                            raise RuntimeError("Viewport closed")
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
                if self.ram_identity == (revision, identity) and self.ram_project is project:
                    for idx, meta, binary in results:
                        self._cache_ram(idx, meta, binary)
                for idx, meta, binary in results:
                    hits[idx] = (meta, binary)

        return [hits[idx] for idx in range(start, stop)]

    def frame(self, project, revision, t, scale, *, boxes=True, ram_index=None, ram_quality=None, max_edge=None,
              lossless=False):
        if ram_index is not None:
            return self.ram_frame(project, revision, ram_index, ram_quality or "quarter")
        with self.lock:
            if self.closed:
                raise RuntimeError("Viewport closed")
            return self._render_frame(project, revision, t, scale, boxes=boxes, max_edge=max_edge,
                                      lossless=lossless and scale == 1)

    def _render_frame(self, project, revision, t, scale, *, boxes=True, max_edge=None, lossless=False):
        start = time.perf_counter()
        orig_scale = scale
        if max_edge is not None:
            clamped_edge = min(4096, max(240, max_edge))
            rc = project.meta.renderCanvas
            scale = min(scale, clamped_edge / max(rc.width, rc.height))
        keep_proxies = not lossless and (orig_scale < 1 or (max_edge is not None and max_edge <= 960))
        proxy_paths, identity = self._source_identity(project, keep_proxies)
        # Temporary patches share a revision with the saved document. Only
        # the exact same validated snapshot may share pixels and hit boxes.
        if self.seek_project is not project:
            self.seek_frames.clear()
            self.seek_bytes = 0
            self.seek_project = project
        seek_key = revision, t, orig_scale, scale, boxes, identity, lossless
        if seek_key in self.seek_frames:
            self.seek_frames.move_to_end(seek_key)
            metadata, binary = self.seek_frames[seek_key]
            return {**metadata, "serverMs": round((time.perf_counter() - start) * 1000, 2)}, binary
        renderer_key = scale, lossless
        jpeg_quality = 92 if orig_scale == 1 else 85
        rc = project.meta.renderCanvas
        video_edge = max(240, round(max(rc.width, rc.height) * scale)) if scale < 1.0 and not lossless else None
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
        png = lossless or (bool(project.meta.transparent) and orig_scale == 1)
        binary = encode_preview(surface, jpeg_quality, png=png)
        w, h = surface.width(), surface.height()
        comp = project.compositions["main"]
        factor = min(w / comp.width, h / comp.height)
        metadata = {"type": "frame", "revision": revision, "t": t, "scale": scale, "width": w, "height": h,
                    "settled": orig_scale == 1,
                    "mime": "image/png" if png else "image/jpeg", "hitBoxes": bounds or [],
                    "designBox": [(w - comp.width * factor) / 2, (h - comp.height * factor) / 2, factor],
                    "serverMs": round((time.perf_counter() - start) * 1000, 2)}
        self.seek_frames[seek_key] = metadata, binary
        self.seek_bytes += len(binary)
        while self.seek_bytes > SEEK_CACHE_BYTES or len(self.seek_frames) > SEEK_CACHE_FRAMES:
            _, (_, removed) = self.seek_frames.popitem(last=False)
            self.seek_bytes -= len(removed)
        return metadata, binary


def create_app(path: Path, *, tasks: Path = TASKS, shutdown=None, restart=None, port=8765):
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
    export_trash = ExportTrash()
    project_trash = ProjectTrash(tasks)
    selected_folders = set()
    job_lock = Lock()
    worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="motionforge-export")
    metadata_cache = Metadata()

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
        def notify_proxy(project_key, asset_id):
            with project_lock:
                listeners = tuple(proxy_listeners.get(project_key, ()))
            for callback in listeners:
                try:
                    callback(asset_id)
                except Exception:
                    pass

        async def build_one(project_key, item, asset_id, asset):
            success = False
            try:
                if item not in open_projects(active_only=True):
                    return
                source = resolve_asset(item.root, asset.src)
                result = await asyncio.to_thread(item.media.get_proxy, asset.src, source,
                                                 generate_proxy, generate_alpha_web_proxy)
                success = bool(result)
                if success:
                    notify_proxy(project_key, asset_id)
            except (OSError, ValueError, IndexError, RuntimeError, subprocess.SubprocessError):
                pass  # Preview derivatives are optional. Failed probes have a retry window.
            finally:
                item.media.finished(asset.src, success)

        while True:
            with project_lock:
                active_entries = [(key, opened[key]) for key in viewports if key in opened and key not in library.trashed]
            tasks_to_run = []
            for project_key, item in active_entries:
                await asyncio.to_thread(item.refresh_media)
                project, _ = item.store.snapshot()
                if len(tasks_to_run) >= 2:
                    continue
                for name, asset in item.media.candidates(project, 2 - len(tasks_to_run)):
                    tasks_to_run.append(build_one(project_key, item, name, asset))
            if tasks_to_run:
                await asyncio.gather(*tasks_to_run, return_exceptions=True)
            else:
                await asyncio.sleep(.4)

    bridge = None

    @asynccontextmanager
    async def lifespan(_):
        nonlocal bridge
        bridge = codex_queue.CodexQueue(studio_port=port)
        # Codex connects on the first conversation or queue operation.
        watcher = asyncio.create_task(watch_project())
        proxy_task = asyncio.create_task(prepare_proxies())
        if tasks == TASKS:
            from motionforge.wsdata.https import activate
            from motionforge.wsdata.outbox import resume
            activate(tasks.parent)
            asyncio.get_running_loop().run_in_executor(None, resume)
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
            await asyncio.to_thread(bridge.close)
            bridge = None
            metadata_cache.close()
            worker.shutdown(wait=False, cancel_futures=True)

    app = FastAPI(title="MotionForge Studio Lite", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "[::1]"])
    app.add_middleware(LocalOrigin)
    api_settings = APISettings()

    def project_header(store, project, current):
        from .local_apps import permission
        base, name = split_key(current)
        root = library.roots.get(base, base)
        title = library.title(root) if root in library.paths and root != "." else project.meta.title
        label = name or library.label(base)
        version = name or (label if root != base else None)
        return {"path": str(store.path), "projectId": current, "groupId": root, "projectTitle": title,
                "versionName": label, "outputName": export_name(title or project.meta.title, version=version),
                "outputDirectory": str(delivery_for(store.path).resolve()), "movieOptions": MOVIE_OPTIONS,
                "nativeReceipts": True, "lightJianying": True, "aeLegacyAllowed": bool(permission("ae")),
                "exports": export_history(store.path, current), "aeExportSupported": ae_export_supported()}

    def state(item, key):
        store = item.store
        item.refresh_media(force=True)
        with store.lock:
            doc, project, revision, can_undo, can_redo, external_error = store.state()
            digest = store.digest()
        query = f"?project={quote(key, safe='')}" if key is not None else ""
        tokens, sizes = item.media.describe(project, metadata_cache, probe_video_metadata)
        metadata = {}
        for name, asset in project.assets.items():
            url = quote(name, safe="") + query
            if token := tokens.get(asset.src):
                url += ("&" if query else "?") + "v=" + token
            entry = {"url": "/media/" + url, **asset.model_dump()}
            if asset.type == "video":
                entry["proxyUrl"] = "/media-proxy/" + url
                size, duration, fps, cadence = sizes.get(asset.src, (None, None, None, 0))
                if cadence:
                    entry["cadence24"] = cadence
                if asset.duration is None or cadence:
                    entry["duration"] = duration
                if asset.fps is None or cadence:
                    entry["fps"] = fps
                if size is not None:
                    entry["width"], entry["height"] = size
            elif asset.type == "audio" and token:
                if window := audio_window.describe(item.root, asset.src, token):
                    entry["audioWindow"] = window
            metadata[name] = entry
        current = initial_id if key is None else key
        return {**project_header(store, project, current),
                "gradeProject": grade_project(store.path, current),
                "gradeCurves": True,
                "gradePrecomps": True,
                "precisionReason": "逐帧属性" if any(map(needs_precision_preview, active_layers(project))) else "",
                "spec": doc, "revision": revision, "canUndo": can_undo, "canRedo": can_redo,
                "fingerprint": digest, "mediaRevision": item.media_generation,
                "fontWarnings": FontRegistry(project, item.root).warnings(), "assets": metadata, "externalError": external_error,
                "previewQualities": {mode: {"scale": ratio, "maxEdge": edge}
                                     for mode, (ratio, edge, _) in RAM_QUALITIES.items()}}

    def default_output_name(project_key, project):
        base, version = split_key(project_key)
        catalog = library
        root = catalog.roots.get(base, base)
        title = catalog.title(root) if root in catalog.paths and root != "." else project.meta.title
        if not version and root != base:
            version = catalog.label(base)
        return export_name(title or project.meta.title, version=version)

    def stage(job_id, **values):
        with job_lock:
            jobs[job_id].update(values)

    def enqueue_export(key, item, kind, sources, revision=None, fingerprint=None, **options):
        job_id = uuid4().hex
        with project_lock, job_lock:
            if key in library.trashed or opened.get(key) is not item:
                raise HTTPException(410, "此版本已删除或重新打开，请刷新后再导出。")
            job = {"status": "queued", "format": kind, "revision": revision, "jobId": job_id,
                   "sourceFingerprint": fingerprint, "progress": 0, "projectId": key}
            resume = options.pop("resume_mib", 0)
            if resume:
                job["resumeMiB"] = resume
            if options.get("copy_source"):
                job["copyMode"] = options["copy_mode"]
                job["sourceFile"] = options["copy_source"].name
                if any(j["projectId"] == key and j.get("sourceFile") == job["sourceFile"]
                       and j["status"] not in EXPORT_FINISHED for j in jobs.values()):
                    raise HTTPException(409, "该视频正在另存，请勿重复提交。")
            jobs[job_id] = job
            finished = [k for k, value in jobs.items() if value["status"] in EXPORT_FINISHED]
            for past in finished[:-40]:
                jobs.pop(past)
        worker.submit(export_job, job_id, item, kind, sources, **options)
        return {"jobId": job_id}

    def export_job(job_id, item, kind, sources, *, project=None, engine=None, bitrate=None,
                   folder=None, name=None, originals_only=False, include_media=True, bundle_snapshot=None,
                   copy_source=None, copy_mode=None, frame_range=None, variants=None):
        phases = EXPORT_PHASES["direct" if engine == "compat" else engine or "video"]

        def check_cancel():
            with job_lock:
                if jobs[job_id]["status"] == "cancelling":
                    raise ExportCancelled()

        def begin_publish():
            sources.verify(check_cancel)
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
            sources.verify(check_cancel)
            if copy_source:
                from motionforge.export.seek_copy import make_copy
                result, inspection = make_copy(copy_source, expected=copy_mode, check_cancel=check_cancel,
                                                report=report, before_publish=begin_publish)
                stage(job_id, status="done", progress=1, render=result, verification=inspection,
                      warning=" · ".join(result["warnings"]) or None)
                return
            if kind == "premiere":
                from motionforge.export.premiere import export_xml
                target = next_output(folder, name or "Premiere", ".xml")
                result = export_xml(item.store.path, project, target, check_cancel, begin_publish,
                                    originals_only=originals_only)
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
                    snapshot=bundle_snapshot,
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
                result = export_zip(item.store.path, project, report, check_cancel, begin_publish, target=target,
                                    originals_only=originals_only, include_media=include_media)
                stage(job_id, status="done", progress=1, render=result, verification={"pass": True, "kind": "draft"})
                return
            if kind == "aep" and engine != "direct":
                from motionforge.ae.handoff import needs_sidecar
                if needs_sidecar(project):
                    raise ValueError("当前调色或 AI 效果需随原片交接，请使用“可编辑分层”导出。")
            if kind == "aep" and name:
                folder = next_output(folder, name, "")
            if kind == "aep" and engine in {"direct", "compat"}:
                from motionforge.ae.direct import export_direct

                result = export_direct(project, item.root, progress=report, before_publish=begin_publish,
                                       editable=engine == "direct", exclusive=bool(name),
                                       filename=folder.name + ".aep" if name else "project.aep",
                                       delivery=delivery_for(item.store.path), output_dir=folder if name else None)
                stage(job_id, status="done", progress=1, render=result,
                      verification={"pass": True, "kind": "structure"})
                return
            if kind == "aep":
                from motionforge.ae.runner import build_project
                from .local_apps import require_enabled
                require_enabled("ae")

                result = build_project(item.store.path, inspect=True, project_override=project,
                                       progress=report, check_cancel=check_cancel, before_publish=begin_publish,
                                       output_dir=folder if name else None, exclusive=bool(name))
                result["engine"] = "legacy"
                inspection = result["verification"]
                warning = None
                if not inspection["pass"]:
                    warning = inspection.get("error", "AE 与 Studio 对帧发现差异。")
                stage(job_id, status="done", progress=1, render=result, verification=inspection, warning=warning)
                return
            stage(job_id, **deliver_movie(item, project, job, folder, name, bitrate, frame_range,
                                          report, check_cancel, begin_publish, variants=variants))
        except Exception as error:
            with job_lock:
                job = jobs[job_id]
                if isinstance(error, ExportCancelled) or job["status"] == "cancelling":
                    job.update(status="cancelled", phase="cancelled", measuring=False)
                else:
                    job.update(status="failed", error=str(error))

    ui = WebAssets(WEB)

    @app.get("/_studio/{version}/{name:path}")
    async def static_asset(version: str, name: str):
        return ui.asset(version, name)

    @app.get("/")
    def index(mode: str = "", review: str = ""):
        return ui.page("story.html" if mode == "story" and review != "1" else "index.html", cut=mode=="cut")

    @app.get("/projects")
    def projects_page():
        return ui.page("projects.html")

    @app.get("/settings")
    def settings_page():
        return ui.page("settings.html")

    @app.get("/export")
    def export_page():
        return ui.page("export.html")

    @app.get("/api/settings")
    def read_api_settings():
        return api_settings.read(studio=True)

    @app.get("/api/settings/cli/{name}/models")
    @app.put("/api/settings/cli/{name}/models")
    async def cli_model_settings(name: str, request: Request):
        import subprocess
        from .local_apps import cli_models
        model = None
        if request.method == "PUT":
            if request.headers.get("X-Studio-Action") != "select-" + name:
                raise HTTPException(403, "请从本机设置页操作")
            try:
                data = await request.json()
            except ValueError:
                raise HTTPException(400, "无效的模型选择。") from None
            if not isinstance(data, dict) or not isinstance(data.get("model"), str):
                raise HTTPException(400, "无效的模型选择。")
            model = data["model"]
        try:
            return await run_in_threadpool(cli_models, name, model)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        except (OSError, subprocess.SubprocessError):
            raise HTTPException(503, "无法读取或保存模型，请重试。") from None

    @app.get("/api/settings/apps")
    def app_switches():
        from motionforge.studio.local_apps import app_permissions
        return app_permissions()

    @app.post("/api/settings/apps/{name}/{action}")
    def control_local_app(name: str, action: str, request: Request):
        from motionforge.studio.local_apps import APP_ACTIONS, check_app

        if action not in APP_ACTIONS.get(name, ()):
            raise HTTPException(404, "未知的本机应用操作")
        target = "live" if name == "ableton" else name
        if request.headers.get("X-Studio-Action") != f"{action}-{target}":
            raise HTTPException(403, "请从本机设置页操作")
        result = check_app(name, start=action == "start", action=action)
        if name == "codex" and action == "disable" and result.get("enabled") is False:
            app.state.image_batches.disable()
        return result

    @app.post("/api/settings/apps/{name}")
    def check_local_app(name: str):
        from motionforge.studio.local_apps import APP_ACTIONS, check_app

        if name not in APP_ACTIONS:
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
        return ui.page("references.html")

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

    def standard_task(catalog, key):
        # The freshly collected path is already resolved and excludes fixtures.
        return (key != "." and not Path(key).name.startswith("_")
                and catalog.paths[key] == tasks / key / "project" / "spec.json")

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
                            "canDelete": all(standard_task(catalog, key) for key in members)})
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

    @app.get("/api/projects/trash")
    def recycled_projects():
        with project_lock:
            return {"projects": project_trash.entries()}

    @app.post("/api/projects/restore")
    def restore_project(body: TrashSelection):
        nonlocal initial, initial_id
        with project_lock:
            members = project_trash.restore(body)
            catalog = refresh_library()
            if initial_id not in opened and catalog.groups:
                initial_id = next(iter(catalog.groups))
                initial = workspace(initial_id)
            return {"restored": members, "initial": initial_id}

    @app.post("/api/projects/purge")
    def purge_project(body: TrashSelection):
        with project_lock:
            project_trash.purge(body)
        return {"purged": body.taskIds}

    @app.post("/api/projects/trash")
    def recycle_project(body: DeleteProject):
        with project_lock:
            return remove_project(body, recycle=True)

    @app.post("/api/projects/delete")
    def delete_project(body: DeleteProject):
        # Keep permanent deletion explicit for older clients. The library
        # uses the separate reversible endpoint, including on older servers.
        with project_lock:
            return remove_project(body, recycle=False)

    def remove_project(body, *, recycle):
        nonlocal initial, initial_id
        catalog = refresh_library()
        if body.projectId not in catalog.paths:
            if body.projectId == initial_id and initial.store.path.is_file():
                raise HTTPException(403, "不能删除系统或受保护目录")
            raise HTTPException(404, "找不到要删除的项目")
        members = sorted(catalog.groups.get(body.projectId, ()))
        if not members or members != (sorted(body.taskIds) if body.taskIds is not None else [body.projectId]):
            raise HTTPException(409, "项目目录列表已变化，请刷新项目面板后重新确认")
        if not all(standard_task(catalog, key) and deletable_task_dir(catalog.paths[key]) == tasks / key
                   for key in members):
            raise HTTPException(403, "不能删除系统或受保护目录")
        with job_lock:
            if any(split_key(job["projectId"])[0] in members and job["status"] not in EXPORT_FINISHED
                   for job in jobs.values()):
                raise HTTPException(409, "该项目正在导出中，请等待导出完成后再删除")
        title = catalog.title(body.projectId) or body.projectId
        keys = [key for key in opened if split_key(key)[0] in members]
        for key in keys:
            opened[key].close_bake()
            for viewport in viewports.get(key, ()):
                viewport.close()
        gc.collect()
        selection = project_trash.put(title, members)
        for key in keys:
            opened.pop(key, None)
            viewports.pop(key, None)
        remaining = refresh_library().groups
        if split_key(initial_id)[0] in members and remaining:
            initial_id = next(iter(remaining))
            initial = workspace(initial_id)
        result = {"deleted": body.projectId, "nextProjectId": initial_id if remaining else None}
        if recycle:
            result["token"] = selection.token
        else:
            project_trash.purge(selection)
        return result

    @app.get("/api/project")
    def get_project(project: str | None = None, brief: bool = False, ifFingerprint: str | None = None,
                    scope: Literal["header", "timeline"] | None = None):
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
        if scope is not None:
            # Browser-free actions need revision checks, not a media catalog,
            # delivery scan or font probes. Read a single coherent snapshot.
            store = item.store
            with store.lock:
                doc, _, revision, can_undo, can_redo, error = store.state()
                result = {"projectId": initial_id if project is None else project, "path": str(store.path),
                          "revision": revision, "fingerprint": store.digest(), "canUndo": can_undo,
                          "canRedo": can_redo, "externalError": error, "movieOptions": MOVIE_OPTIONS,
                          "nativeReceipts": True, "lightJianying": True}
                if scope == "timeline":
                    result["spec"] = doc
                    result["batchGuard"] = True
                    result["previewQualities"] = {mode: {"scale": ratio, "maxEdge": edge}
                                                  for mode, (ratio, edge, _) in RAM_QUALITIES.items()}
                return result
        return state(item, project)

    # CLI/MCP health checks reload this module in long-lived hosts. Bind the
    # grading request models only when a new server actually creates routes.
    from . import cut_api
    cut_api.install(app, workspace, RAM_QUALITIES)

    from . import source_bin
    source_bin.install(app, workspace, metadata_cache)

    @app.get("/api/sources")
    def get_sources(project: str | None = None):
        item = workspace(project)
        try:
            return source_library.inventory(item.store.path, item.store.snapshot()[0], cache=metadata_cache)
        except (ValueError, OSError, TypeError, KeyError) as error:
            raise HTTPException(422, "素材目录不可用，请检查本机路径") from error

    @app.get("/api/sources/{key}")
    def source_frame(key: str, project: str | None = None, t: float = 0, thumb: bool = False, play: bool = False,
                     raw: bool = False):
        item = workspace(project)
        try:
            path, kind, allow_raw = source_library.lookup(item.store.path, item.store.snapshot()[0], key)
            if raw and kind == "video" and allow_raw:
                if needs_web_proxy(path):
                    with item.proxy_lock:
                        cache = item.root / ".cache/proxy"
                        try:
                            path = generate_proxy(path, cache) or generate_alpha_web_proxy(path, cache) or path
                        except _media_video.ProxyBudgetExceeded:
                            pass  # Keep the original available if storage is low.
                return FileResponse(path)
            if kind == "audio":
                return FileResponse(path)
            if play and kind == "video":
                return Response(source_library.preview(path, t), media_type="video/mp4")
            data = source_library.frame(path, kind, source_library.file_stamp(path), t, thumb)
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

    @app.post("/api/finishing")
    def finishing_action(request: Request, project: str, body: dict):
        from . import finishing
        local_review(request)
        if request.headers.get("X-Studio-Action") != "finishing":
            raise HTTPException(403, "请从本机 MCP 工作区操作")
        action = body.get("action", "list")
        if action not in ("list", "history", "result", "package", "bind", "unlink", "shot", "returns"):
            raise HTTPException(403, "此操作需要已授权的 Agent 核对")
        if project == ".":
            raise HTTPException(403, "请指定已登记的项目版本")
        store = workspace(project).store
        try:
            with store.lock:
                store._check(None)
                document, revision = store.document, store.revision
            result = finishing.request(store.path, body, project_id=project, live_spec=document)
            if action in ("package", "shot", "returns"):
                # Inspect media outside the editor lock. Discard stale observations.
                with store.lock:
                    store._check(revision)
            return result
        except Conflict as error:
            raise HTTPException(409, str(error)) from error
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        except OSError as error:
            raise HTTPException(503, "关联记录不可用，请查原请求状态") from error

    from . import agent_connection, story_api
    agent_connection.install(app, workspace, tasks, local_review, lambda: bridge)
    story_api.install(app, workspace, tasks, initial_id, local_review, lambda: bridge, lambda: library)

    @app.get("/api/motion/message")
    def motion_destination(project: str):
        workspace(project)
        return {"destination": review_thread.tag(review_thread.bound_thread(tasks, project)),
                "cutContext": True, "requestReceipts": True}

    @app.get("/api/motion/receipt/{token}")
    def motion_receipt(token: str, project: str):
        path = review.review_path(workspace(project).store.path, tasks, project)
        sheet = review.read_sheet(path, project)
        item = next((r for r in sheet.rounds if r.id == token), None)
        if not item or item.thread != review_thread.tag(review_thread.bound_thread(tasks, project)):
            raise HTTPException(404, "回执已失效或对话已变更。")
        return {"received": item.acknowledged, "state": item.state,
                **({"deliveryUncertain": True} if item.deliveryUncertain else {})}

    @app.post("/api/motion/message")
    def motion_message(request: Request, project: str, body: MotionMessage):
        local_review(request)
        path, item = review_rounds.reserve(workspace(project).store, tasks, project, body, motion=True)
        return review_rounds.queue_receipt(path, project, item, tasks, bridge)

    @app.post("/api/review/send")
    def send_review(request: Request, project: str, body: review_rounds.Submission, background: BackgroundTasks):
        local_review(request)
        path, item = review_rounds.reserve(workspace(project).store, tasks, project, body, bridge=bridge)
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
        current, deleted = catalog.version_lists(base)
        return {"versions": current, "deleted": deleted, "canCreate": True}

    @app.post("/api/versions/compare")
    def compare_version(body: VersionComparison, project: str | None = None):
        from motionforge.schema import Project
        from .review import fingerprint
        from .timeline_delta import compare

        with project_lock:
            key = initial_id if project is None else project
            store = workspace(key).store
            base, _ = split_key(key)
            if base == "." or base not in library.paths:
                raise HTTPException(404, "找不到项目")
            entries = {v["id"]: v for v in library.entries(base)}
            if key not in entries or body.versionId not in entries:
                raise HTTPException(404, "版本不在当前项目的可用列表中。")
            if key == body.versionId:
                raise HTTPException(422, "请选择另一个版本进行对比。")
            reference = Path(entries[body.versionId]["path"])
        # Only inspect the other version's document. Opening a whole second
        # workspace would retain decoders, media watchers and an undo history.
        try:
            if reference.resolve(strict=True) != reference:
                raise ValueError("版本路径已变化")
            raw = read_spec(reference)
            before = Project.model_validate(raw)
            stamp = fingerprint(raw)
        except (ValueError, OSError) as error:
            raise HTTPException(409, "无法读取对比版本，请刷新版本列表。") from error
        store.reload()
        with store.lock:
            after, revision = store.snapshot()
            digest = store.digest()
            if (store.external_error or body.revision is not None and body.revision != revision
                    or body.fingerprint is not None and body.fingerprint != digest
                    or body.referenceFingerprint is not None and body.referenceFingerprint != stamp):
                raise HTTPException(409, "工程版本已有变化，请刷新后重新对比。")

        def header(item, doc, token):
            return {"id": item["id"], "name": item["name"], "fingerprint": token,
                    "fps": doc.meta.fps, "duration": doc.meta.duration}

        return {"revision": revision, "fingerprint": digest,
                "before": header(entries[body.versionId], before, stamp),
                "after": header(entries[key], after, digest),
                **compare(before, after, offset=body.offset, limit=body.limit)}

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
                item.store.edit(patch.operations, context.revision, request_id=patch.requestId,
                                intent=patch.intent or review.fingerprint(patch.model_dump()), operation="extend")
                receipt = item.store.last_receipt if patch.requestId else None
            return {**state(item, project), **({"receipt": receipt} if receipt else {})}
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
                if body.requestId and (not body.fingerprint or body.revision is None):
                    raise Conflict("记录请求需要当前 revision、fingerprint")
                item.store.edit(body.operations, body.revision, request_id=body.requestId,
                                intent=body.intent or review.fingerprint(body.model_dump()), operation=body.operation,
                                guard=(body.guardScope, body.guardDigest) if body.guardDigest or body.guardScope else None)
                receipt = item.store.last_receipt if body.requestId else None
            return {**state(item, project), **({"receipt": receipt} if receipt else {})}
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
                request_id = getattr(body, "requestId", None)
                if request_id and (not body.fingerprint or body.revision is None
                                   or not (item.store.undo if backwards else item.store.redo)):
                    raise Conflict("需要当前 revision、fingerprint 及可恢复的历史")
                item.store.restore(backwards=backwards, revision=body.revision, request_id=request_id,
                                   intent=getattr(body, "intent", None))
                receipt = item.store.last_receipt if request_id else None
            return {**state(item, project), **({"receipt": receipt} if receipt else {})}
        except Conflict as error:
            raise HTTPException(409, str(error)) from error
        except ValueError as error:
            raise HTTPException(422, str(error)) from error

    @app.post("/api/undo")
    def undo(body: Transaction, project: str | None = None):
        return history(body, True, project)

    @app.post("/api/redo")
    def redo(body: Transaction, project: str | None = None):
        return history(body, False, project)

    @app.get("/api/exports/options")
    def get_export_options(project: str | None = None):
        current = initial_id if project is None else project
        store = workspace(project).store
        store.reload()
        with store.lock:
            _, snapshot, revision, _, _, error = store.state()
            digest = store.digest()
        with job_lock:
            undo = export_trash.latest(current)
        return {**project_header(store, snapshot, current), "spec": export_options(snapshot),
                "revision": revision, "fingerprint": digest, "externalError": error, "undoDelete": undo}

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
            raw, document, revision, *_ = item.store.state()
            source_fingerprint = item.store.digest()
        if ((body.revision is not None and body.revision != revision)
                or (body.fingerprint is not None and body.fingerprint != source_fingerprint)):
            raise HTTPException(409, "工程内容已变化，请刷新后再导出。")
        kind = "aep" if body.format == "ae" else body.format
        if body.bgmVariants and (kind != "mp4" or body.mute):
            raise HTTPException(422, "配乐方案仅适用于 MP4，不能同时勾选静音。")
        if kind not in ("mp4", "mov", "webm") and (body.firstFrame is not None or body.lastFrame is not None
                                                 or body.mute or body.hideText or body.hiddenLayers or body.resumeMiB):
            raise HTTPException(422, "按帧选段、隐藏图层和静音仅适用于视频导出。")
        try:
            folder = destination(item.store.path, body.outputDirectory, selected_folders, tasks)
            name = export_name(body.outputName, kind) if body.outputName is not None else default_output_name(project, document)
        except (ValueError, OSError) as error:
            raise HTTPException(422, str(error)) from error
        if kind in ("bundle_full", "bundle_light"):
            if body.fps is not None or body.resolution != "native":
                raise HTTPException(422, "工程包跟随项目画布和帧率")
        if not body.includeMedia and kind != "jianying":
            raise HTTPException(422, "不含原片的剪映包仅适用于剪映格式")
        if body.originalsOnly and kind not in ("jianying", "premiere"):
            raise HTTPException(422, "未增强原片交接仅适用于剪映和 Pr 工程")
        if kind in ("jianying", "premiere"):
            if body.fps is not None or body.resolution != "native":
                raise HTTPException(422, "剪映和 Pr 工程跟随项目画布和帧率")
            if body.neural or (not body.originalsOnly and any(
                    f.kind == "neural" and f.enabled for f in document.adjustments)):
                raise HTTPException(422, "请关闭 DLSS，或明确选择仅本次交接未增强原片")
        if body.alphaOverrides:
            if kind not in ("mov", "webm"):
                raise HTTPException(422, "隐藏底图仅适用于透明 MOV 和 WebM。")
            document = export_alpha_layers(document, body.alphaOverrides)
        if body.neural is not None and kind in ("mp4", "mov", "webm"):
            document = document.model_copy(deep=True)
            for fx in document.adjustments:
                if fx.kind == "neural":
                    fx.enabled = body.neural
        engine = None
        if kind == "aep":
            engine = body.engine or "direct"
        from motionforge.export import movie_range
        timeline_meta = document.meta
        try:
            document = export_canvas(document, body.resolution, body.fps)
        except ValidationError as error:
            raise HTTPException(422, "此画幅超出所选分辨率的输出尺寸范围。") from error
        try:
            frame_range = movie_range.resolve_range(timeline_meta, body.firstFrame, body.lastFrame, fps=document.meta.fps)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        if body.mute:
            document = movie_range.mute(document)
        if body.hideText or body.hiddenLayers:
            try:
                document = movie_range.hide_layers(document, body.hiddenLayers, text=body.hideText)
            except ValueError as error:
                raise HTTPException(409, str(error)) from error
        if engine == "legacy":
            from .local_apps import permission
            if not permission("ae"):
                raise HTTPException(403, "本机 AE 未授权，可使用离线分层 AEP")
            try:
                resolve_ae()
                ensure_ae_idle()
            except FileNotFoundError as error:
                raise HTTPException(422, str(error)) from None
            except RuntimeError as error:
                raise HTTPException(409 if ae_export_supported() else 422, str(error)) from None
            except subprocess.SubprocessError as error:
                raise HTTPException(503, f"无法检查本机 AE 进程：{error}") from None
        from motionforge.export.bundle import bundle_specs, submission_files
        bundle_snapshot = None
        try:
            if kind in ("bundle_full", "bundle_light"):
                bundle_snapshot = bundle_specs(
                    item.store.path, current=raw,
                    all_versions=(kind == "bundle_full" and item.store.path.name == "spec.json"))
            sources = submission_files(item.store.path, (s[2] for s in bundle_snapshot) if bundle_snapshot else [raw])
        except (OSError, ValueError) as error:
            raise HTTPException(409, f"读取工程版本或素材失败：{error}") from error
        variants = None
        if body.bgmVariants:
            try:
                variants = music_variants(document, item.root, sources, name, body.bgmVariants, frame_range)
            except (ValueError, OSError) as error:
                raise HTTPException(422, str(error)) from error
            name, document = variants[0]
        return enqueue_export(project, item, kind, sources, revision, source_fingerprint, project=document,
                              engine=engine, bitrate=body.bitrateMbps, folder=folder, name=name,
                              originals_only=body.originalsOnly, include_media=body.includeMedia,
                              bundle_snapshot=bundle_snapshot, frame_range=frame_range, variants=variants,
                              resume_mib=body.resumeMiB)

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
            _, quality = movie_report(file, stat)
            entries.append(dict(relPath="@job/" + job["jobId"], path=raw, name=file.name,
                                format=job["format"], external=True, mtime=stat.st_mtime, size=stat.st_size,
                                fileVersion=file_version(stat), quality=quality))
        return sorted(entries, key=lambda e: e["mtime"], reverse=True)

    @app.get("/api/exports")
    def exports_list(project: str | None = None):
        return {"exports": export_history(workspace(project).store.path, initial_id if project is None else project)}

    def export_entry(project, relative):
        entry = next((e for e in exports_list(project)["exports"] if e["relPath"] == relative), None)
        if not entry:
            raise HTTPException(404, "导出记录不存在")
        return entry

    @app.get("/api/exports/media")
    def export_media(relPath: str, fileVersion: str, project: str | None = None, frame: int | None = None):
        return preview_movie(export_entry(project, relPath), fileVersion, frame)

    @app.post("/api/exports/inspect")
    def inspect_export(body: ExportSelection, project: str | None = None):
        entry = export_entry(project, body.relPath)
        body.check(entry)
        return inspect_movie(Path(entry["path"]))

    @app.post("/api/exports/seek-copy")
    def seek_copy(body: SeekCopy, project: str | None = None):
        from motionforge.export.archives import SourceFiles

        key = initial_id if project is None else project
        item = workspace(key)
        # Only offer in-project deliveries. External job paths are read-only.
        entry = next((e for e in list_exports(item.store.path)
                      if e["format"] == "mp4" and e["relPath"] == body.relPath), None)
        if not entry:
            raise HTTPException(404, "找不到该导出视频。")
        source = Path(entry["path"])
        try:
            sources = SourceFiles([source])
            body.check(entry)
            if source.resolve() != source or file_version(sources.files[source]) != entry["fileVersion"]:
                raise HTTPException(409, "视频已更新，请重新选择。")
            index = inspect_movie(source)
            supported = index.get("silentCopy") if body.mode == "mute" else index.get("seekCopy") == body.mode
            if not supported:
                raise HTTPException(409, "视频信息已变化或不适用，请重新查看。")
        except OSError:
            raise HTTPException(409, "无法读取导出视频。") from None
        return enqueue_export(key, item, "mp4", sources, copy_source=source, copy_mode=body.mode)

    @app.post("/api/exports/delete")
    def delete_export(body: ExportSelection, project: str | None = None):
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
            body.check(current)
            try:
                destination = export_trash.move(deliver, project_key, target, expected=current["fileVersion"])
                undo = export_trash.latest(project_key)
            except OSError as error:
                raise HTTPException(409, "无法删除导出文件，请关闭正在使用该文件的程序后重试") from error
            for job_id, job in list(jobs.items()):
                render = job.get("render") or {}
                if job["projectId"] == project_key and str(target) in (render.get("aep"), render.get("output")):
                    jobs.pop(job_id)
        return {"exports": export_history(spec, project_key), "trashPath": str(destination), "undoDelete": undo}

    @app.post("/api/exports/restore")
    def restore_export(body: RestoreExport, project: str | None = None):
        spec = workspace(project).store.path
        key = initial_id if project is None else project
        with job_lock:
            if any(job["projectId"] == key and job["status"] not in EXPORT_FINISHED for job in jobs.values()):
                raise HTTPException(409, "正在导出，请等待导出完成后再撤销。")
            try:
                export_trash.restore(delivery_for(spec).resolve(), key, body.token)
                undo = export_trash.latest(key)
            except OSError as error:
                raise HTTPException(409, "无法还原，请确认文件和原目录可用。") from error
        return {"exports": export_history(spec, key), "undoDelete": undo}

    @app.post("/api/exports/open")
    def open_export_item(body: OpenExport, project: str | None = None):
        entry = next((e for e in exports_list(project)["exports"] if e["relPath"] == body.relPath), None)
        if not entry:
            raise HTTPException(404, "导出记录不存在")
        target = Path(entry["path"])
        try:
            if (body.fileVersion and body.fileVersion != entry["fileVersion"] or target.resolve() != target
                    or file_version(target.stat()) != entry["fileVersion"]):
                raise HTTPException(409, "导出文件已更新，请重新选择。")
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

    @app.get("/api/timeline-strip/{asset_id:path}")
    def timeline_strip(asset_id: str, times: str, v: str, project: str | None = None):
        item = workspace(project)
        document, _ = item.store.snapshot()
        asset = document.assets.get(asset_id)
        if asset is None or asset.type != "video":
            raise HTTPException(404, "Unknown video")
        try:
            if len(times) > 384 or times.count(",") >= 12:
                raise ValueError
            points = tuple(map(float, times.split(",")))
            if not all(0 <= t <= 604800 for t in points):
                raise ValueError
            source = resolve_asset(item.root, asset.src)
            stamp = file_stamp(source)
            if media_token(asset.src, stamp) != v:
                raise HTTPException(409, "Video changed")
            path = item.media.ready_proxy(asset.src, stamp) or source
            frames = source_library.timeline_strip(path, file_stamp(path), points, path != source)
            if file_stamp(source) != stamp:
                raise HTTPException(409, "Video changed")
            return {"frames": frames}
        except (OSError, ValueError, IndexError, TypeError, ArithmeticError) as error:
            raise HTTPException(422, "Thumbnails unavailable") from error

    @app.get("/api/audio-window/{asset_id:path}")
    def audio_block(asset_id: str, block: int, v: str, project: str | None = None):
        item = workspace(project)
        document, _ = item.store.snapshot()
        asset = document.assets.get(asset_id)
        if asset is None or asset.type != "audio":
            raise HTTPException(404, "Unknown audio")
        try:
            data = audio_window.read(item.root, asset.src, v, block)
            return Response(data, media_type="audio/wav")
        except (OSError, ValueError, ArithmeticError) as error:
            raise HTTPException(422, "Audio segment unavailable") from error

    @app.get("/api/synced-audio/{track_id:path}")
    def synced_audio(track_id: str, block: int, v: str, fingerprint: str, project: str | None = None):
        item = workspace(project)
        with item.store.lock:
            if item.store.digest() != fingerprint:
                raise HTTPException(409, "Timeline changed")
            document, _ = item.store.snapshot()
        try:
            data = audio_window.synchronized(document, item.root, track_id, v, block)
            return Response(data, media_type="audio/wav")
        except (OSError, ValueError, ArithmeticError) as error:
            raise HTTPException(422, "Audio segment unavailable") from error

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
            return editorial.waveform(path, stat.st_mtime_ns, stat.st_size, stat.st_ino)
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
            return MediaResponse(resolve_asset(item.root, asset.src))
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
        try:
            source = resolve_asset(item.root, asset.src)
        except (OSError, ValueError) as error:
            raise HTTPException(404, "Asset unavailable") from error
        if asset.type == "video":
            try:
                proxy = item.media.get_proxy(asset.src, source, generate_proxy, generate_alpha_web_proxy,
                                             on_demand=needs_web_proxy)
                if proxy:
                    kind = "video/webm" if proxy.suffix.lower() == ".webm" else "video/mp4"
                    return MediaResponse(proxy, media_type=kind, headers=ready_headers)
            except (OSError, ValueError, IndexError, subprocess.SubprocessError):
                pass
        return MediaResponse(source, headers=source_headers)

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
                     revision: int | None = None, project: str | None = None, at: float | None = None):
        item = workspace(project)
        doc, current_rev = item.store.snapshot()
        if revision is not None and current_rev != revision:
            raise HTTPException(409, "图层已更新，请使用当前工程修订。")
        clamped_scale = round(min(1.5, max(0.25, scale)), 2)
        if at is not None:
            active = doc.compositions["main"].layers
            if (comp != "main" or not any(l.id == layer and l.type == "image" for l in active)
                    or (at != 0 and not any(fx.kind == "lut" and fx.enabled and fx.amount
                                            and at in (fx.start, fx.end) for fx in doc.adjustments))):
                raise HTTPException(422, "图片预览时间必须是项目起点或已启用的调色边界。")
        key = ("sprite", current_rev, comp, layer, clamped_scale, at)
        with item.bake_lock:
            cached = item.bake_cache.get(key)
            if cached is not None:
                item.bake_cache.move_to_end(key)
                (png_bytes, headers), _ = cached
                return Response(content=png_bytes, media_type="image/png", headers=headers)
            renderer = _get_bake_renderer(item, doc)
            try:
                png_bytes, (left, top, right, bottom) = renderer.bake_layer_sprite(
                    comp, layer, scale=clamped_scale, at=at, fast_png=True)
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
        if revision is not None and current_rev != revision:
            raise HTTPException(409, "文本已更新，请使用当前工程修订。")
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
                    # A loopback send can finish without yielding to the reader.
                    await asyncio.sleep(0)
                    await send_frame({**meta, "quality": quality}, binary, request_id, True)
                ranges = await asyncio.to_thread(viewport.ram_ranges)
                response = {"type": "ram_done", "requestId": request_id, "frames": stop - start,
                            "revision": revision, "quality": quality, "ranges": ranges}
            except (ValueError, OSError, RuntimeError, OverflowError, TypeError, AttributeError) as error:
                response = {"type": "error", "requestId": request_id, "detail": str(error)}
            await send_message(response)

        # Keep reading during a blocking playback render. Otherwise closing a
        # tab leaves queued RAM jobs rendering and writing to a dead transport.
        commands = asyncio.Queue(maxsize=8)

        async def receive_commands():
            while True:
                await commands.put(await ws.receive_json())

        async def serve_commands():
            nonlocal observed_revision, precache
            while not viewport.closed:
                try:
                    async with asyncio.timeout(.10):
                        command = await commands.get()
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
                                                         min(last, max(0.0, t)), scale, max_edge=max_edge,
                                                         lossless=kind == "seek" and command.get("lossless") is True)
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
                        start = max(0, frame_count(float(command.get("tStart", 0)), fps))
                        stop = min(total, frame_count(float(command.get("tEnd", project.meta.duration)), fps))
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
        try:
            async with asyncio.TaskGroup() as group:
                reader = group.create_task(receive_commands())
                await serve_commands()
                reader.cancel()
        except* (WebSocketDisconnect, json.JSONDecodeError):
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
            # Keep the revision and undo stack after navigation, but release
            # this version's decoded images and glyph atlases with its last tab.
            with project_lock:
                idle = project_key not in viewports
            if idle:
                await asyncio.to_thread(item.close_bake)

    from motionforge.studio.three import install_three
    install_three(app, workspace, ui)
    from motionforge.studio.neural import install_neural
    install_neural(app, workspace)
    from motionforge.studio.grade import grade_project, install_grade
    install_grade(app, workspace, ui, lambda: library)
    app.mount("/static", StaticFiles(directory=WEB), name="static")
    return app
