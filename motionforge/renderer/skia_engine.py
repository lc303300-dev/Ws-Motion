"""CPU raster frames from a single validated project document."""

import math
from collections import OrderedDict
from contextlib import contextmanager
from itertools import groupby
from pathlib import Path

import skia
from PIL import Image

from motionforge.core.animation import animation_end, needs_sampling, sample_content, source_time, tracks
from motionforge.core.render_plan import blended_comps, static_layer_count
from motionforge.core.font_registry import FontRegistry
from motionforge.core.media_video import VideoClip, probe_video_size
from motionforge.core import cut_color
from motionforge.core.paths import skia_path
from motionforge.core.text_shaper import TextShaper, blob_for, ink_bounds
from motionforge.core.timeline import Timeline, evaluate
from motionforge.renderer.blend import at_base_layer, blend_canvas
from motionforge.renderer.fx import color, image_filter, overlay, sample_effect
from motionforge.renderer.hit_test import hit_box
from motionforge.renderer.layer_drawers import SAMPLING, draw_media, draw_shape, draw_text
from motionforge.renderer.temporal import TemporalPlan, matrix_to_skia
from motionforge.core.raster_cache import RasterCache
from motionforge.schema.project import Project, resolve_asset
from motionforge.schema.temporal import has_temporal


RGBA = skia.kRGBA_8888_ColorType
BGRA = skia.kBGRA_8888_ColorType
PREMUL = skia.kPremul_AlphaType
STRAIGHT = skia.kUnpremul_AlphaType
DRAFT_SAMPLING = skia.SamplingOptions()


@contextmanager
def saved(canvas):
    canvas.save()
    try:
        yield
    finally:
        canvas.restore()


class Renderer:
    def __init__(self, project: Project, root: Path, *, proxy_paths=None, preview=False, playback_edge=None,
                 shared_images=None, streaming=False):
        self.project = project
        self.root = root
        self.registry = FontRegistry(project, root)
        self.shaper = TextShaper(self.registry)
        self.proxy_paths = proxy_paths or {}
        self.preview = preview
        self.playback = playback_edge is not None
        self.playback_edge = playback_edge
        self.shared_images = shared_images
        self.videos = OrderedDict()
        # Camera decoders can pin hundreds of MiB each. Forward-only workers
        # release a shot after the cut. Seeking retains one neighboring shot.
        self.idle_video_limit = 0 if streaming else (1 if preview else 6)
        self.grade_lookup = cut_color.StreamLookup() if streaming else None
        self.enhanced = {}
        self._enhanced_still = (None, None)
        self.monitor_stills = {}
        self.ungraded_precomp = None
        self._reset_timeline()
        self.source_video_sizes = {}
        self.images = OrderedDict()
        self.image_bytes = 0
        self.image_clips = {}
        self.active_images = set()
        self.active_clips = set()
        self.scaled_images = RasterCache(128 * 1024**2)
        self._current_target_edge = None
        self.filtered_images = RasterCache(128 * 1024**2)
        self.solid_tiles = RasterCache(40 * 1024**2)
        self.effect_keys = {}
        self.filters = {}
        self.buffers = {}
        self.static_prefix = {}
        self.playback_plates = RasterCache(64 * 1024**2, max_items=12)
        self.tail_start = self._still_tail()
        self.tail_frames = {}
        self.last_bgra_key = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        for clip in self.videos.values():
            clip.close()
        self.videos.clear()
        self.grade_lookup = None

    def _retire_videos(self):
        limit = len(self.active_clips) + self.idle_video_limit
        if len(self.videos) > limit:
            for key in tuple(self.videos):
                if key not in self.active_clips:
                    self.videos.pop(key).close()
                    if len(self.videos) <= limit:
                        break

    def _refresh_lut_targets(self):
        has_lut = any(a.kind == "lut" and a.enabled and a.amount for a in self.project.adjustments)
        self.still_lut = has_lut and cut_color.still_lane(self.project)
        self.lut_cards = cut_color.solid_cards(self.project) if has_lut else set()

    def _reset_timeline(self):
        self.timelines = {}
        comp = self.project.compositions["main"]
        self.temporal = TemporalPlan(self.project) if has_temporal(self.project) else None
        self.has_video = any(l.enabled and l.type == "video" for l in comp.layers)
        self.direct_frames = self.has_video and static_layer_count(comp) == 0
        self.blended = blended_comps(self.project)
        self.normal_blends = "main" not in self.blended
        self.sample_ids = {id(l) for c in self.project.compositions.values() for l in c.layers if needs_sampling(l)}
        self._refresh_lut_targets()

    def _states(self, cid, comp, t):
        if comp is not self.project.compositions[cid]:
            return evaluate(comp, t)  # temporary static-prefix composition
        if cid not in self.timelines:
            self.timelines[cid] = Timeline(comp)
        return self.timelines[cid].at(t)

    def _bottom(self, comp, t):
        if not self.has_video:
            return None
        for state in self._states("main", comp, t):
            if state.layer.type != "null":
                return state

    def replace_project(self, project):
        if self.project is project:
            return
        if self.project.assets != project.assets:
            self.close()
            self.images.clear()
            self.image_bytes = 0
            self.image_clips.clear()
            self.source_video_sizes.clear()
            self.scaled_images.clear()
            self.filtered_images.clear()
            if self.shared_images is not None:
                with self.shared_images["lock"]:
                    if self.shared_images["assets"] != project.assets:
                        self.shared_images["images"].clear()
                        self.shared_images["scaled"].clear()
                        self.shared_images["bytes"] = 0
                        self.shared_images["assets"] = project.assets
        if self.project.meta.renderCanvas != project.meta.renderCanvas:
            self.buffers.clear()
        fonts_changed = self.project.fonts != project.fonts
        self.project = project
        self._reset_timeline()
        if fonts_changed:
            self.registry = FontRegistry(project, self.root)
            self.shaper = TextShaper(self.registry)
        self.filters.clear()
        self.effect_keys.clear()
        self.shaper.layouts.clear()
        self.static_prefix.clear()
        self.playback_plates.clear()
        self.tail_start = self._still_tail()
        self.tail_frames.clear()
        self.last_bgra_key = None

    def size(self, scale=1.0):
        size = self.project.meta.renderCanvas
        return max(1, round(size.width * scale)), max(1, round(size.height * scale))

    def surface(self, scale, alpha, premul=False):
        width, height = self.size(scale)
        want_premul = bool(alpha and premul)
        key = width, height, alpha, want_premul
        if key not in self.buffers:
            # Draw in BGRA, Skia's native SwiftShader/CPU format on Windows. An
            # RGBA_8888 raster makes every drawImage pay a per-pixel channel swap:
            # measured 202ms per full-frame plate vs 11ms in BGRA. Read back stays
            # BGRA too (1.3ms vs 92ms for a converted RGBA readback); the caller
            # swaps channels once only when it actually needs RGBA.
            info = skia.ImageInfo.Make(width, height, BGRA, PREMUL if alpha else skia.kOpaque_AlphaType)
            surface = skia.Surface.MakeRaster(info)
            out_alpha = (PREMUL if want_premul else skia.kUnpremul_AlphaType) if alpha else skia.kOpaque_AlphaType
            output_info = skia.ImageInfo.Make(width, height, BGRA, out_alpha)
            if surface is None:
                raise ValueError(f"could not allocate {width}×{height} raster surface")
            self.buffers[key] = surface, None, output_info
        return self.buffers[key]

    def render(self, t, *, scale=1.0, alpha=None, collect_boxes=False, composition="main"):
        if alpha is None:
            alpha = self.project.meta.transparent
        surface, _, _ = self.surface(scale, alpha)
        return self._draw_frame(surface, t, alpha, collect_boxes, composition)

    def _draw_frame(self, surface, t, alpha, collect_boxes, composition):
        self.last_bgra_key = None
        self.active_images.clear()
        self.active_clips.clear()
        comp = self.project.compositions[composition]
        width, height = surface.width(), surface.height()
        canvas = surface.getCanvas()
        boxes = [] if collect_boxes else None
        factor = min(width / comp.width, height / comp.height)
        skip = 0
        clear = skia.ColorTRANSPARENT if alpha else color(self.project.meta.backgroundColor[:7])
        dynamic_stills = self.still_lut or self.enhanced or self.monitor_stills
        if not self.playback and not alpha and not dynamic_stills and not self.lut_cards and 0 <= t < comp.duration:
            key = composition, width, height
            prefix, plated, prefix_boxes = self.static_prefix.get(key, (None, None, None))
            if prefix is None:
                prefix = static_layer_count(comp)
                if prefix:
                    prefix_boxes = []
                    canvas.clear(clear)
                    with saved(canvas):
                        canvas.translate((width - comp.width * factor) / 2, (height - comp.height * factor) / 2)
                        canvas.scale(factor, factor)
                        prefix_comp = comp.model_copy(update={"layers": comp.layers[:prefix]})
                        previous_edge = self._current_target_edge
                        self._current_target_edge = max(width, height)
                        try:
                            self._composition(canvas, composition, prefix_comp, 0, prefix_boxes, (composition,))
                        finally:
                            self._current_target_edge = previous_edge
                    # Snapshot the settled base as an image; blitting an image is far
                    # cheaper than refilling the frame from a raw byte buffer.
                    plated = surface.makeImageSnapshot()
                self.static_prefix[key] = prefix, plated, prefix_boxes
            elif plated is not None:
                canvas.drawImage(plated, 0, 0)
            if plated is not None:
                if boxes is not None:
                    boxes.extend(prefix_boxes)
                skip = prefix
        if not skip and not (composition == "main" and self._video_covers(comp, t, width, height)):
            canvas.clear(clear)
        if skip == len(comp.layers):
            self._retire_videos()
            return surface, boxes
        prev_edge = self._current_target_edge
        self._current_target_edge = max(width, height)
        try:
            # Keep design units undistorted when an output uses a different aspect ratio.
            with saved(canvas):
                canvas.translate((width - comp.width * factor) / 2, (height - comp.height * factor) / 2)
                canvas.scale(factor, factor)
                if self.playback and boxes is None and not dynamic_stills and not self.temporal:
                    self._playback_composition(canvas, composition, comp, t, width, height)
                else:
                    self._composition(canvas, composition, comp, t, boxes, (composition,), skip=skip)
            return surface, boxes
        finally:
            self._current_target_edge = prev_edge
            self._retire_videos()

    def rgba(self, t, *, alpha=False, scale=1.0):
        return self._pixels(t, alpha, scale, None)

    def write_bgra(self, t, destination, *, alpha=False, premul=False):
        """Read BGRA directly into a caller-owned FFmpeg frame slot."""
        width, height = self.size()
        if len(destination) != width * height * 4:
            raise ValueError("Expected one tightly packed BGRA frame")
        # A full-rate video changes on virtually every output frame. Render it
        # straight into the pipe slot rather than caching and reading it back.
        # Never create a static-prefix snapshot from a borrowed slot. For
        # transparent movies FFmpeg handles unpremultiplication at the pipe.
        comp = self.project.compositions["main"]
        direct = premul if alpha else self.direct_frames
        bottom = self._bottom(comp, t) if direct else None
        first = bottom.layer if bottom is not None else None
        rate = 0
        if (first and first.type == "video" and first.playbackRate == 1 and not first.timeRemap
                and first.id not in self.monitor_stills and first.id not in self.enhanced):
            rate = self.project.assets[first.assetId].fps or self.clip(first, ("main", first.id)).rate
        if rate >= self.project.meta.fps:
            info = skia.ImageInfo.Make(width, height, BGRA, PREMUL if alpha else skia.kOpaque_AlphaType)
            surface = skia.Surface.MakeRasterDirect(info, destination, width * 4)
            if surface is not None:
                self._draw_frame(surface, t, alpha, False, "main")
                return
        self._pixels(t, alpha, 1.0, destination, premul=premul)

    def _pixels(self, t, alpha, scale, destination, premul=False):
        if alpha and self.opaque_plate_covers(t, scale):
            # Premultiplied and straight RGBA coincide when the bottom layer covers every pixel opaquely.
            alpha = False
        want_premul = bool(alpha and premul)
        tail = self.tail_start is not None and self.tail_start <= t < self.project.compositions["main"].duration
        key = scale, alpha, want_premul, destination is None
        if tail and key in self.tail_frames:
            if destination is not None:
                memoryview(destination)[:] = self.tail_frames[key]
                return
            return self.tail_frames[key]
        if tail:
            # Always render the first known static time. Rendering each t in the
            # hold gives visually identical but not bit-identical pixels, and with
            # the export split across processes every block would anchor on its own
            # first frame - which shows up as a jump at each block boundary.
            t = self.tail_start
        # A lower-rate plate can span several output frames. Only skip drawing
        # when all visible layers and actual decoded source frames agree.
        signature = self.frame_key(t) if destination is not None and not tail else None
        cache_key = (scale, alpha, want_premul, signature)
        surface, _, output_info = self.surface(scale, alpha, want_premul)
        # The raster is already owned by this renderer. Re-read it on a hold
        # instead of allocating another full copy on every advancing frame.
        if signature is None or self.last_bgra_key != cache_key:
            self._draw_frame(surface, t, alpha, False, "main")
        width, height = surface.width(), surface.height()
        row_bytes = width * 4
        buffer = bytearray(row_bytes * height) if destination is None else destination
        if not surface.readPixels(output_info, buffer, row_bytes):
            raise RuntimeError("failed to read BGRA from Skia")
        if destination is not None:
            if signature is not None:
                self.last_bgra_key = cache_key
            if tail:
                self.tail_frames[key] = bytes(buffer)
            return
        pixels = self._bgra_to_rgba(buffer)
        if tail:
            self.tail_frames[key] = pixels
        return pixels

    @staticmethod
    def _bgra_to_rgba(buffer):
        """Return RGBA bytes with the alpha channel unchanged."""
        import cv2
        import numpy as np

        result = bytearray(len(buffer))
        source = np.frombuffer(buffer, np.uint8).reshape(1, -1, 4)
        dest = np.frombuffer(result, np.uint8).reshape(source.shape)
        cv2.cvtColor(source, cv2.COLOR_BGRA2RGBA, dst=dest)
        return result

    def _still_tail(self):
        """Verification windows must never change the rendered frames."""
        if self.preview or self.still_lut or self.lut_cards:
            return None
        comp = self.project.compositions["main"]
        time = 0.0
        for layer in comp.layers:
            end = animation_end(layer)
            if layer.blend == "dancing-dissolve" or end is None:
                if layer.out is None or layer.out >= comp.duration:
                    return None
            else:
                time = max(time, end)
            if layer.out is not None and layer.out < comp.duration:
                time = max(time, layer.out)
        if self.temporal:
            time = self.temporal.settled_after(time)
        return min(time, comp.duration)

    def _video_covers(self, comp, t, width, height):
        """Skip a full-frame clear only if the first draw overwrites every pixel."""
        if not comp.layers or width * comp.height != height * comp.width:
            return False
        state = self._bottom(comp, t)
        if state is None:
            return False
        layer = state.layer
        if self.temporal and (layer.id in self.temporal.shutters or self.temporal.transition(t)):
            return False
        if (layer.type != "video" or layer.blend != "normal" or layer.masks or layer.effects
                or layer.fit == "native" or (layer.width or comp.width) != comp.width
                or (layer.height or comp.height) != comp.height):
            return False
        if state.opacity != 1 or state.matrix != (1, 0, 0, 1, 0, 0):
            return False
        if layer.id in self.monitor_stills or layer.id in self.enhanced:
            return False
        clip = self.clip(layer, ("main", layer.id))
        image = clip.at(source_time(layer, t, clip.duration, clip.rate))
        return image.isOpaque() and (layer.fit != "contain" or image.width() * height == image.height() * width)

    def opaque_plate_covers(self, t, scale):
        comp = self.project.compositions["main"]
        if not self.normal_blends:
            return False
        return self._video_covers(comp, t, *self.size(scale))

    def image(self, asset_id):
        self.active_images.add(asset_id)
        shared = self.shared_images
        if shared is not None:
            with shared["lock"]:
                if shared["assets"] != self.project.assets:
                    shared["images"].clear()
                    shared["scaled"].clear()
                    shared["bytes"] = 0
                    shared["assets"] = self.project.assets
                cached = shared["images"].get(asset_id)
                if cached is not None:
                    shared["images"].move_to_end(asset_id)
                    return cached
            path = resolve_asset(self.root, self.project.assets[asset_id].src)
            decoded = skia.Image.MakeFromEncoded(skia.Data.MakeWithCopy(path.read_bytes()))
            if decoded is None:
                raise ValueError(f"cannot decode image asset: {path}")
            raster = decoded.makeRasterImage()
            img_size = raster.width() * raster.height() * 4
            with shared["lock"]:
                if shared["assets"] != self.project.assets:
                    shared["images"].clear()
                    shared["scaled"].clear()
                    shared["bytes"] = 0
                    shared["assets"] = self.project.assets
                if asset_id not in shared["images"]:
                    shared["images"][asset_id] = raster
                    shared["bytes"] += img_size
                    while shared["bytes"] > 256 * 1024**2 and len(shared["images"]) > 1:
                        _, old = shared["images"].popitem(last=False)
                        shared["bytes"] -= old.width() * old.height() * 4
                return shared["images"][asset_id]
        if asset_id not in self.images:
            path = resolve_asset(self.root, self.project.assets[asset_id].src)
            image = skia.Image.MakeFromEncoded(skia.Data.MakeWithCopy(path.read_bytes()))
            if image is None:
                raise ValueError(f"cannot decode image asset: {path}")
            self.images[asset_id] = image.makeRasterImage()
            self.image_bytes += image.width() * image.height() * 4
            # Don't evict the current shot's own working set, even if a large
            # collage alone exceeds the budget. That would re-decode it every frame.
            while self.image_bytes > 256 * 1024**2 and next(iter(self.images)) not in self.active_images:
                _, old = self.images.popitem(last=False)
                self.image_bytes -= old.width() * old.height() * 4
        else:
            self.images.move_to_end(asset_id)
        return self.images[asset_id]

    def preview_image(self, asset_id: str, target_edge: int | None = None) -> tuple[skia.Image, tuple[int, int]]:
        shared = self.shared_images
        cap = key = None
        if self.preview and target_edge:
            cap = max(512, target_edge if self.playback else target_edge * 2)
            cap = math.ceil(cap / 64) * 64
            key = (asset_id, cap)
            if shared is not None:
                with shared["lock"]:
                    cached = shared["scaled"].get(key) if shared["assets"] == self.project.assets else None
            else:
                cached = self.scaled_images.get(key)
            if cached is not None:
                return cached
        full = self.image(asset_id)
        original = (full.width(), full.height())
        if self.preview and target_edge:
            orig_max = max(original)
            if orig_max > cap * 1.25:
                ratio = cap / orig_max
                sw = max(1, round(original[0] * ratio))
                sh = max(1, round(original[1] * ratio))
                surface = skia.Surface(sw, sh)
                canvas = surface.getCanvas()
                canvas.clear(skia.ColorTRANSPARENT)
                canvas.drawImageRect(full, skia.Rect.MakeWH(*original), skia.Rect.MakeWH(sw, sh), SAMPLING)
                result = surface.makeImageSnapshot(), original
                if shared is not None:
                    with shared["lock"]:
                        if shared["assets"] == self.project.assets:
                            shared["scaled"].put(key, *result)
                else:
                    self.scaled_images.put(key, *result)
                return result
        return full, original

    def clip(self, layer, layer_path, prepared=None):
        # A patch can replace a layer's asset without changing its stable ID
        # or the asset table. Decoders must follow the new source.
        layer_path = layer_path, layer.assetId, prepared
        self.active_clips.add(layer_path)
        if layer_path not in self.videos:
            asset = self.project.assets[layer.assetId]
            source = prepared or self.proxy_paths.get(layer.assetId) or cut_color.original(self.root, asset)
            is_proxy = layer.assetId in self.proxy_paths
            cache_size = 0 if self.playback else (120 if is_proxy else (8 if self.preview else 0))
            self.videos[layer_path] = VideoClip(source, random_access=is_proxy or self.playback, cache_size=cache_size,
                                                max_edge=self.playback_edge, cpu_raster=True,
                                                interactive=self.preview and not is_proxy)
        else:
            self.videos.move_to_end(layer_path)
        while len(self.videos) > 6 and next(iter(self.videos)) not in self.active_clips:
            _, clip = self.videos.popitem(last=False)
            clip.close()
        return self.videos[layer_path]

    @staticmethod
    def _track_static_at(track, t):
        keys = track.k
        if len(keys) <= 1 or t <= keys[0].t:
            return True
        if not track.loop and t >= keys[-1].t:
            return True
        if track.loop:
            return False
        for i in range(len(keys) - 1):
            a, b = keys[i], keys[i + 1]
            if a.t <= t <= b.t:
                return a.v == b.v and a.ease not in ("elastic", "bounce")
        return True

    @classmethod
    def _settled_image(cls, layer, t):
        if (layer.type != "image" or layer.parent is not None or layer.masks
                or layer.blend != "normal" or any(e.tracks for e in layer.effects)):
            return False
        return all(cls._track_static_at(value, t) for _, value in tracks(layer.transform))

    def frame_key(self, t):
        """Conservative equality key for consecutive box-free renders of one snapshot."""
        if self.project.adjustments or self.enhanced or self.monitor_stills:
            return None
        if self.temporal and self.temporal.transition(t):
            return None
        self.active_clips.clear()
        key = []
        for state in self._states("main", self.project.compositions["main"], t):
            layer = state.layer
            if layer.type == "null" or state.opacity <= 0 and not layer.blend.startswith("stencil-"):
                continue
            if (self.temporal and self.temporal.moving_at(layer.id, t)
                    or layer.type == "precomp" or layer.blend == "dancing-dissolve" or layer.textAnimator
                    or layer.shimmer or layer.trim or id(layer) in self.sample_ids
                    or any(effect.tracks for effect in layer.effects)):
                return None
            source = None
            if layer.type == "video":
                clip = self.clip(layer, ("main", layer.id))
                source = clip.at(source_time(layer, t, clip.duration, clip.rate)).uniqueID()
            key.append((layer.id, state.matrix, state.opacity, source, self.playback and self._settled_image(layer, t)))
        return key

    def _playback_composition(self, canvas, cid, comp, t, width, height):
        # Bake adjacent settled image layers into a transparent preview-sized plate.
        states = (state for state in self._states(cid, comp, t) if state.layer.type != "null"
                  and (state.opacity > 0 or state.layer.blend.startswith("stencil-")))
        for settled, group in groupby(states, key=lambda state: self._settled_image(state.layer, t)):
            layers = list(group)
            if not settled or len(layers) < 2:
                self._composition(canvas, cid, comp, t, None, (cid,), states=layers)
                continue
            key = cid, width, height, tuple((state.layer.id, state.matrix, state.opacity) for state in layers)
            image = self.playback_plates.get(key)
            if image is None:
                plate = skia.Surface(width, height)
                target = plate.getCanvas()
                target.clear(skia.ColorTRANSPARENT)
                target.setMatrix(canvas.getTotalMatrix())
                self._composition(target, cid, comp, t, None, (cid,), states=layers)
                image = self.playback_plates.put(key, plate.makeImageSnapshot())
            with saved(canvas):
                canvas.resetMatrix()
                canvas.drawImage(image, 0, 0)

    def _prepare_layer(self, layer, comp, t, instance):
        if id(layer) in self.sample_ids:
            layer = sample_content(layer, t)
        bounds, content = self._content(layer, comp, t, (*instance, layer.id))
        return layer, bounds, content

    def _composition(self, target, cid, comp, t, boxes, instance, *, skip=0, states=None, prepared=None):
        if self.temporal and states is None and cid == "main" and comp is self.project.compositions["main"]:
            self.temporal.draw(self, target, comp, t, boxes, instance, skip)
            return
        skipped = {layer.id for layer in comp.layers[:skip]}
        for state in self._states(cid, comp, t) if states is None else states:
            layer = state.layer
            if layer.type == "null" or layer.id in skipped:
                continue
            invisible = state.opacity <= 0 and not layer.blend.startswith("stencil-")
            if boxes is None and invisible:
                continue
            cache_id = id(layer)
            layer, bounds, content = (prepared[layer.id] if prepared is not None else
                                      self._prepare_layer(layer, comp, t, instance))
            if boxes is not None:
                boxes.append(hit_box(state, bounds, cid))
            if invisible:
                continue
            effects = layer.effects
            animated = any(e.tracks for e in effects)
            has_fill = any(effect.type in {"tint", "ramp"} for effect in effects)
            if animated:
                effects = [sample_effect(e, t) for e in effects]
                image_effect = image_filter(effects)
            else:
                if cache_id not in self.filters:
                    self.filters[cache_id] = image_filter(effects)
                image_effect = self.filters[cache_id]
            if (layer.blend == "normal" and image_effect is None and not has_fill
                    and layer.type in {"image", "video", "solid"}):
                with saved(target):
                    target.concat(matrix_to_skia(state.matrix))
                    if layer.type == "image" and not layer.masks:
                        self._clip_sparse_image(target, layer, bounds)
                    for mask in layer.masks:
                        operation = skia.ClipOp.kDifference if mask.inverted else skia.ClipOp.kIntersect
                        target.clipPath(skia_path(mask.path), operation, True)
                    if layer.type == "solid":
                        content(target, state.opacity)
                    else:
                        media_paint = skia.Paint(Alphaf=state.opacity) if state.opacity < 0.999999 else None
                        content(target, media_paint)
                continue
            if (layer.type == "video" and layer.blend == "screen" and not layer.masks
                    and image_effect is None and not has_fill):
                with saved(target):
                    target.concat(matrix_to_skia(state.matrix))
                    if content(target, screen=state.opacity):
                        continue
            with blend_canvas(target, layer.blend, int(t * self.project.meta.fps)) as canvas:
                canvas.concat(matrix_to_skia(state.matrix))
                if layer.type == "image" and layer.blend == "normal" and not layer.effects and not layer.masks:
                    self._clip_sparse_image(canvas, layer, bounds)
                for mask in layer.masks:
                    operation = skia.ClipOp.kDifference if mask.inverted else skia.ClipOp.kIntersect
                    canvas.clipPath(skia_path(mask.path), operation, True)
                if (not animated and layer.type == "image" and image_effect is not None
                        and not layer.masks and layer.id not in self.enhanced
                        and layer.id not in self.monitor_stills and not self.still_lut and not layer.grade):
                    img, left, top, right, bottom = self._filtered_image(layer, bounds, content, image_effect)
                    paint = skia.Paint(Alphaf=state.opacity)
                    if img.width() == right - left and img.height() == bottom - top:
                        canvas.drawImage(img, left, top, paint=paint)
                    else:
                        canvas.drawImageRect(
                            img,
                            skia.Rect.MakeWH(img.width(), img.height()),
                            skia.Rect.MakeLTRB(left, top, right, bottom),
                            SAMPLING,
                            paint,
                        )
                    continue
                layered = state.opacity < 0.999999 or image_effect is not None or has_fill
                layer_bounds = None if layer.collapse else skia.Rect.MakeLTRB(*bounds)
                if layer.type == "text" and layer.textAnimator and layer_bounds is not None:
                    offset = layer.textAnimator.initial
                    layer_bounds.outset(abs(offset.x) * layer.glyphScale[0] + 2,
                                        abs(offset.y) * layer.glyphScale[1] + 2)
                    if offset.rotation or offset.scale != (100, 100):
                        layer_bounds = None
                if layered:
                    paint = skia.Paint(Alphaf=state.opacity)
                    if image_effect is not None:
                        paint.setImageFilter(image_effect)
                    canvas.saveLayer(layer_bounds, paint)
                if has_fill and image_effect is not None:
                    canvas.saveLayer(layer_bounds, None)
                content(canvas)
                if has_fill:
                    for effect in effects:
                        overlay(canvas, effect)
                    if image_effect is not None:
                        canvas.restore()
                if layered:
                    canvas.restore()

    def _clip_sparse_image(self, canvas, layer, bounds):
        """Restrict large transparent plates without changing fit, sampling or hit boxes."""
        image, _ = self.preview_image(layer.assetId, self._current_target_edge)
        iw, ih = image.width(), image.height()
        if iw * ih < 1_000_000 or image.isOpaque():
            return
        _, _, w, h = bounds
        matrix = canvas.getTotalMatrix()
        if (w * ih != h * iw or not matrix.isScaleTranslate()
                or min(abs(matrix.getScaleX()) * w / iw, abs(matrix.getScaleY()) * h / ih) < .25):
            return
        key = layer.assetId, iw, ih
        if key not in self.image_clips:
            rect = None
            pm = skia.Pixmap()
            if image.colorType() in (BGRA, RGBA) and image.peekPixels(pm):
                # Both formats store alpha last. Pillow reads the alpha extent
                # from the borrowed rows while the Skia image is still alive.
                pixels = Image.frombuffer("RGBA", (iw, ih), pm.addr(), "raw", "RGBA", pm.rowBytes(), 1)
                l, top, r, bottom = pixels.getbbox() or (0, 0, 0, 0)
                if (r - l) * (bottom - top) < .7 * iw * ih:
                    # Leave room for the bilinear and mipmap sampling footprint.
                    rect = max(0, l - 16), max(0, top - 16), min(iw, r + 16), min(ih, bottom + 16)
            self.image_clips[key] = rect
        rect = self.image_clips[key]
        if rect is not None:
            l, top, r, bottom = rect
            canvas.clipRect(skia.Rect.MakeLTRB(l * w / iw, top * h / ih, r * w / iw, bottom * h / ih))

    def _filtered_image(self, layer, bounds, content, image_effect):
        """Reuse the layer-local filtered image as its outer transform animates."""
        cache_id = id(layer)
        eff_sig = self.effect_keys.get(cache_id)
        if eff_sig is None:
            eff_sig = tuple(effect.model_dump_json() for effect in layer.effects)
            self.effect_keys[cache_id] = eff_sig
        filt_scale = 1.0
        if self.preview and self._current_target_edge:
            rc = self.project.meta.renderCanvas
            raw_scale = min(1.0, self._current_target_edge / max(rc.width, rc.height))
            for step in (0.25, 0.5, 0.75, 1.0):
                if raw_scale <= step + 1e-6:
                    filt_scale = step
                    break
        key = (layer.assetId, bounds, layer.fit, eff_sig, filt_scale)
        cached = self.filtered_images.get(key)
        if cached is None:
            margin = 2 + math.ceil(sum(2 * (effect.radius if effect.radius is not None else effect.blur)
                                       + abs(effect.distance) for effect in layer.effects))
            l, t, r, b = bounds
            left, top = math.floor(l - margin), math.floor(t - margin)
            right, bottom = math.ceil(r + margin), math.ceil(b + margin)
            pw = max(1, math.ceil((right - left) * filt_scale))
            ph = max(1, math.ceil((bottom - top) * filt_scale))
            surface = skia.Surface(pw, ph)
            canvas = surface.getCanvas()
            canvas.clear(skia.ColorTRANSPARENT)
            if filt_scale != 1.0:
                canvas.scale(pw / max(1e-6, right - left), ph / max(1e-6, bottom - top))
            canvas.translate(-left, -top)
            paint = skia.Paint()
            paint.setImageFilter(image_effect)
            canvas.saveLayer(skia.Rect.MakeLTRB(*bounds), paint)
            content(canvas)
            for effect in layer.effects:
                overlay(canvas, effect)
            canvas.restore()
            cached = self.filtered_images.put(key, surface.makeImageSnapshot(), left, top, right, bottom)
        return cached

    def _solid(self, canvas, width, height, argb):
        """Use Skia's native image blitter for axis-aligned translucent fills."""
        rect = skia.Rect.MakeWH(width, height)
        if 0 < skia.ColorGetA(argb) < 255:
            matrix = canvas.getTotalMatrix()
            if matrix.rectStaysRect() and canvas.isClipRect():
                # Non-antialiased drawRect rounds in device coordinates. Clip
                # before allocating so oversized/off-screen layers stay cheap.
                bounds = matrix.mapRect(rect).round()
                if not bounds.intersect(canvas.getDeviceClipBounds()):
                    return
                w, h = bounds.width(), bounds.height()
                if 0 < w * h * 4 <= self.solid_tiles.max_bytes:
                    key = w, h, argb
                    tile = self.solid_tiles.get(key)
                    if tile is None:
                        surface = skia.Surface(w, h)
                        surface.getCanvas().clear(argb)
                        tile = self.solid_tiles.put(key, surface.makeImageSnapshot())
                    with saved(canvas):
                        canvas.resetMatrix()
                        canvas.drawImage(tile, bounds.left(), bounds.top())
                    return
        canvas.drawRect(rect, skia.Paint(Color=argb))

    def _content(self, layer, comp, t, layer_path):
        kind = layer.type
        if kind == "solid":
            width, height = layer.width or comp.width, layer.height or comp.height
            fill = layer.fill or "#FFFFFF"
            if layer.id in self.lut_cards and layer_path == ("main", layer.id):
                fill = cut_color.grade_fill(fill, cut_color.card_recipe(self.project, self.root, t))
            def draw_solid(canvas, opacity=1.0):
                self._solid(canvas, width, height, color(fill, opacity))
            return (0, 0, width, height), draw_solid
        if kind in {"image", "video"}:
            fit = layer.fit or ("cover" if kind == "video" else "native")
            if kind == "image":
                image, original = self.preview_image(layer.assetId, self._current_target_edge)
                if layer_path[0] == "main" and len(layer_path) == 2:
                    path = next((p for a,b,p in self.enhanced.get(layer.id, ()) if a <= t < b), None)
                    if layer.id in self.monitor_stills:
                        image = self.monitor_stills[layer.id]
                    elif path is not None:
                        if self._enhanced_still[0] != path:
                            data = skia.Data.MakeWithCopy(path.read_bytes())
                            self._enhanced_still = (path, skia.Image.MakeFromEncoded(data).makeRasterImage())
                        image = self._enhanced_still[1]
                    elif self.still_lut or layer.grade:
                        image = cut_color.grade_image(image, cut_color.recipe(self.project, self.root, layer, t))
            else:
                main = comp is self.project.compositions["main"]
                segment = next(((a, path) for a, b, path in self.enhanced.get(layer.id, ())
                                if main and a <= t < b), None)
                if main and layer.id in self.monitor_stills:
                    image = self.monitor_stills[layer.id]
                elif segment:
                    start, path = segment
                    clip = self.clip(layer, (*layer_path,start), path)
                    image = clip.at(t-start)
                else:
                    clip = self.clip(layer, layer_path)
                    if main and self.temporal:
                        self.temporal.check_clip(layer, clip, t)
                    image = clip.at(source_time(layer, t, clip.duration, clip.rate))
                    if main:
                        image = cut_color.grade_image(image, cut_color.recipe(self.project, self.root, layer, t),
                                                      cpu_raster=True, lookup=self.grade_lookup)
                original = (image.width(), image.height())
                # Cover/contain/stretch sizes are defined by the layer box. Only
                # an unboxed native layer needs dimensions from the full original.
                if fit == "native" and (not layer.width or not layer.height) and layer.assetId in self.proxy_paths:
                    if layer.assetId not in self.source_video_sizes:
                        source_path = resolve_asset(self.root, self.project.assets[layer.assetId].src)
                        design = self.project.meta.designCanvas
                        self.source_video_sizes[layer.assetId] = probe_video_size(source_path) or (design.width, design.height)
                    original = self.source_video_sizes[layer.assetId]
                elif self.playback and not (main and layer.id in self.monitor_stills):
                    original = clip.frame_size
            width = layer.width or (original[0] if fit == "native" else comp.width)
            height = layer.height or (original[1] if fit == "native" else comp.height)
            draft_video = kind == "video" and self.playback and self.playback_edge <= 960
            sampling = DRAFT_SAMPLING if draft_video else SAMPLING
            return (0, 0, width, height), lambda canvas, paint=None, screen=None: draw_media(
                canvas, image, width, height, fit, sampling=sampling, paint=paint, video=kind == "video", screen=screen)
        if kind == "shape":
            rect = skia_path(layer.path, layer.fillRule).computeTightBounds()
            spread = layer.stroke.width / 2 if layer.stroke else 0
            bounds = rect.left() - spread, rect.top() - spread, rect.right() + spread, rect.bottom() + spread
            return bounds, lambda canvas: draw_shape(canvas, layer, t)
        if kind == "text":
            if layer.sourceInk and layer.source_positions and not layer.textAnimator and not layer.shimmer:
                ink = layer.sourceInk
                image, _ = self.preview_image(ink.assetId, self._current_target_edge)

                def draw_ink(canvas):
                    canvas.translate(ink.x, ink.y)
                    draw_media(canvas, image, ink.width, ink.height, "native")

                return (ink.x, ink.y, ink.x + ink.width, ink.y + ink.height), draw_ink
            layout = self.shaper.layout(layer)
            sx, sy = layer.glyphScale
            l, top, r, bottom = layout.bounds
            return (l * sx, top * sy, r * sx, bottom * sy), lambda canvas: draw_text(canvas, layer, layout, t)
        sub = self.project.compositions[layer.compId]
        local_time = source_time(layer, t, sub.duration, self.project.meta.fps)
        cube = None
        if layer.grade and layer_path == ("main", layer.id) and layer.id != self.ungraded_precomp:
            cube = cut_color.recipe(self.project, self.root, layer, t)

        def draw(canvas):
            if not layer.collapse:
                canvas.clipRect(skia.Rect.MakeWH(sub.width, sub.height), True)
            if local_time < sub.duration:
                if cube is None and layer.compId in self.blended and not layer.collapse:
                    # A precomp has its own backdrop; a stencil must not punch through its parent.
                    plate = skia.Surface(sub.width, sub.height)
                    self._composition(plate.getCanvas(), layer.compId, sub, local_time, None, layer_path)
                    canvas.drawImage(plate.makeImageSnapshot(), 0, 0, SAMPLING)
                elif cube is not None or (layer.compId in self.blended and not at_base_layer(canvas)):
                    # Inside saveLayer the surface snapshot is the parent, not
                    # the group's backdrop. Grade just this instance in device
                    # coordinates, then apply outer masks, opacity and effects once.
                    size = canvas.getBaseLayerSize()
                    plate = skia.Surface(size.width(), size.height())
                    plate.getCanvas().setMatrix(canvas.getTotalMatrix())
                    self._composition(plate.getCanvas(), layer.compId, sub, local_time, None, layer_path)
                    with saved(canvas):
                        canvas.resetMatrix()
                        canvas.drawImage(cut_color.grade_image(plate.makeImageSnapshot(), cube), 0, 0)
                else:
                    self._composition(canvas, layer.compId, sub, local_time, None, layer_path)

        return (0, 0, sub.width, sub.height), draw

    def _draw_with_effects(self, canvas, layer, bounds, content):
        effects = layer.effects
        has_fill = any(effect.type in {"tint", "ramp"} for effect in effects)
        if id(layer) not in self.filters:
            self.filters[id(layer)] = image_filter(effects)
        image_effect = self.filters[id(layer)]
        if image_effect is None and not has_fill:
            content(canvas)
            return
        layer_bounds = None if layer.collapse else skia.Rect.MakeLTRB(*bounds)
        if image_effect is not None:
            paint = skia.Paint()
            paint.setImageFilter(image_effect)
            canvas.saveLayer(layer_bounds, paint)
        elif has_fill:
            canvas.saveLayer(layer_bounds, None)
        if has_fill and image_effect is not None:
            canvas.saveLayer(layer_bounds, None)
        content(canvas)
        if has_fill:
            for effect in effects:
                overlay(canvas, effect)
            if image_effect is not None:
                canvas.restore()
        canvas.restore()

    def bake_layer_sprite(self, composition: str, layer_id: str, *, scale: float = 1.0, at: float | None = None,
                          apply_masks: bool = False, fast_png: bool = False) -> tuple[bytes, tuple[float, float, float, float]]:
        comp = self.project.compositions[composition]
        layer = next((item for item in comp.layers if item.id == layer_id), None)
        if layer is None:
            raise KeyError(layer_id)
        if needs_sampling(layer, content_only=True) or any(e.tracks for e in layer.effects):
            raise ValueError("Animated content requires per-frame Skia rendering")
        moment = layer.start if at is None else at
        if layer.type == "text" and not (layer.sourceInk and layer.source_positions and not layer.textAnimator and not layer.shimmer):
            layout = self.shaper.layout(layer)
            sx_g, sy_g = layer.glyphScale
            l, top, r, bottom = layout.bounds
            bounds = (l * sx_g, top * sy_g, r * sx_g, bottom * sy_g)
            base_layer = layer.model_copy(update={"shimmer": None, "textAnimator": None}) if (layer.shimmer or layer.textAnimator) else layer
            content = lambda canvas: draw_text(canvas, base_layer, layout, moment)
        else:
            bounds, content = self._content(layer, comp, moment, (composition, layer.id))
        margin = (2 + math.ceil(sum(2 * (e.radius if e.radius is not None else e.blur) + abs(e.distance)
                                    for e in layer.effects))) if layer.effects else 2
        l, t, r, b = bounds
        if apply_masks and layer.masks and not layer.effects:
            for mask in layer.masks:
                if not mask.inverted:
                    mb = skia_path(mask.path).computeTightBounds()
                    if not mb.isEmpty():
                        l = max(l, mb.left())
                        t = max(t, mb.top())
                        r = min(r, mb.right())
                        b = min(b, mb.bottom())
            r = max(l + 1.0, r)
            b = max(t + 1.0, b)
        left = math.floor(l - margin)
        top = math.floor(t - margin)
        right = max(left + 1, math.ceil(r + margin))
        bottom = max(top + 1, math.ceil(b + margin))
        pw = max(1, min(4096, math.ceil((right - left) * scale)))
        ph = max(1, min(4096, math.ceil((bottom - top) * scale)))
        sx = pw / max(1e-6, right - left)
        sy = ph / max(1e-6, bottom - top)
        surface = skia.Surface(pw, ph)
        canvas = surface.getCanvas()
        canvas.clear(skia.ColorTRANSPARENT)
        canvas.scale(sx, sy)
        canvas.translate(-left, -top)
        if apply_masks and layer.masks:
            for mask in layer.masks:
                operation = skia.ClipOp.kDifference if mask.inverted else skia.ClipOp.kIntersect
                canvas.clipPath(skia_path(mask.path), operation, True)
        prev_edge = self._current_target_edge
        if self.preview:
            rc = self.project.meta.renderCanvas
            self._current_target_edge = max(1, math.ceil(max(rc.width, rc.height) * scale))
        try:
            self._draw_with_effects(canvas, layer, bounds, content)
        finally:
            self._current_target_edge = prev_edge
        if fast_png:
            buf = bytearray(pw * ph * 4)
            info = skia.ImageInfo.Make(pw, ph, RGBA, STRAIGHT)
            if surface.readPixels(info, buf, pw * 4):
                import io
                from PIL import Image

                bio = io.BytesIO()
                Image.frombuffer("RGBA", (pw, ph), buf, "raw", "RGBA", 0, 1).save(bio, format="PNG", compress_level=1)
                return bio.getvalue(), (float(left), float(top), float(right), float(bottom))
        encoded = surface.makeImageSnapshot().encodeToData(skia.kPNG, 90)
        if encoded is None:
            raise RuntimeError("Skia sprite bake failed")
        return bytes(encoded), (float(left), float(top), float(right), float(bottom))

    def bake_text_blocks(self, composition: str, layer_id: str, *, scale: float = 1.0,
                         fast_png: bool = False) -> tuple[bytes, dict]:
        comp = self.project.compositions[composition]
        layer = next((item for item in comp.layers if item.id == layer_id), None)
        if layer is None:
            raise KeyError(layer_id)
        if layer.type != "text":
            raise ValueError(f"{layer_id} is not a text layer")
        if needs_sampling(layer) or any(e.tracks for e in layer.effects):
            raise ValueError("Animated content requires per-frame Skia rendering")
        layout = self.shaper.layout(layer)
        gx, gy = layer.glyphScale
        l, top, r, bottom = layout.bounds
        scaled_bounds = [l * gx, top * gy, r * gx, bottom * gy]
        grouped: dict[int, list] = {}
        for glyph in layout.glyphs:
            grouped.setdefault(glyph.block, []).append(glyph)
        if not grouped:
            surface = skia.Surface(1, 1)
            surface.getCanvas().clear(skia.ColorTRANSPARENT)
            encoded = surface.makeImageSnapshot().encodeToData(skia.kPNG, 90)
            return bytes(encoded), {"bounds": scaled_bounds, "maxBlock": 0, "scale": scale, "blocks": []}
        margin = (2 + math.ceil(sum(2 * (e.radius if e.radius is not None else e.blur) + abs(e.distance)
                                    for e in layer.effects))) if layer.effects else 2
        entries = []
        max_atlas_w = 4096
        gutter = 2
        cur_x, cur_y, row_h = 0, 0, 0
        atlas_w = 1
        for block_id, glyphs in grouped.items():
            blob = blob_for(glyphs)
            if blob is None:
                continue
            bl, bt, br, bb = ink_bounds(glyphs)
            s_bounds = (bl * gx, bt * gy, br * gx, bb * gy)
            dx0 = math.floor(s_bounds[0] - margin)
            dy0 = math.floor(s_bounds[1] - margin)
            dx1 = max(dx0 + 1, math.ceil(s_bounds[2] + margin))
            dy1 = max(dy0 + 1, math.ceil(s_bounds[3] + margin))
            pw = max(1, min(max_atlas_w, math.ceil((dx1 - dx0) * scale)))
            ph = max(1, min(max_atlas_w, math.ceil((dy1 - dy0) * scale)))
            if cur_x > 0 and cur_x + pw > max_atlas_w:
                cur_x = 0
                cur_y += row_h + gutter
                row_h = 0
            entries.append((block_id, blob, s_bounds, dx0, dy0, dx1, dy1, cur_x, cur_y, pw, ph))
            atlas_w = max(atlas_w, cur_x + pw)
            cur_x += pw + gutter
            row_h = max(row_h, ph)
        atlas_h = max(1, cur_y + row_h)
        surface = skia.Surface(atlas_w, atlas_h)
        canvas = surface.getCanvas()
        canvas.clear(skia.ColorTRANSPARENT)
        fill = color(layer.fill or "#FFFFFF")
        blocks_meta = []
        for block_id, blob, s_bounds, dx0, dy0, dx1, dy1, ax, ay, pw, ph in entries:
            sx = pw / max(1e-6, dx1 - dx0)
            sy = ph / max(1e-6, dy1 - dy0)
            with saved(canvas):
                canvas.clipRect(skia.Rect.MakeXYWH(ax, ay, pw, ph), False)
                canvas.translate(ax, ay)
                canvas.scale(sx, sy)
                canvas.translate(-dx0, -dy0)

                def draw_block(c, b=blob):
                    with saved(c):
                        c.scale(gx, gy)
                        c.drawTextBlob(b, 0, 0, skia.Paint(Color=fill, AntiAlias=True))

                self._draw_with_effects(canvas, layer, s_bounds, draw_block)
            blocks_meta.append({
                "pivot": [(s_bounds[0] + s_bounds[2]) / 2, grouped[block_id][0].y * gy],
                "block": block_id, "x": dx0, "y": dy0, "w": dx1 - dx0, "h": dy1 - dy0,
                "sx": ax, "sy": ay, "sw": pw, "sh": ph,
            })
        if fast_png:
            buf = bytearray(atlas_w * atlas_h * 4)
            info = skia.ImageInfo.Make(atlas_w, atlas_h, RGBA, STRAIGHT)
            if surface.readPixels(info, buf, atlas_w * 4):
                import io
                from PIL import Image

                bio = io.BytesIO()
                Image.frombuffer("RGBA", (atlas_w, atlas_h), buf, "raw", "RGBA", 0, 1).save(bio, format="PNG", compress_level=1)
                max_block = max((item["block"] for item in blocks_meta), default=0)
                return bio.getvalue(), {"bounds": scaled_bounds, "maxBlock": max_block, "scale": scale, "blocks": blocks_meta}
        encoded = surface.makeImageSnapshot().encodeToData(skia.kPNG, 90)
        if encoded is None:
            raise RuntimeError("Skia text block bake failed")
        max_block = max((item["block"] for item in blocks_meta), default=0)
        return bytes(encoded), {"bounds": scaled_bounds, "maxBlock": max_block, "scale": scale, "blocks": blocks_meta}
