"""CPU raster frames from a single validated project document."""

import math
from collections import OrderedDict
from contextlib import contextmanager
from itertools import groupby
from pathlib import Path

import skia

from motionforge.core.font_registry import FontRegistry
from motionforge.core.media_video import VideoClip, probe_video_size
from motionforge.core.paths import skia_path
from motionforge.core.text_shaper import TextShaper, blob_for, ink_bounds
from motionforge.core.timeline import evaluate
from motionforge.renderer.fx import color, image_filter, overlay
from motionforge.renderer.hit_test import hit_box
from motionforge.renderer.layer_drawers import SAMPLING, draw_media, draw_shape, draw_text
from motionforge.schema.project import Keys, Project, resolve_asset


RGBA = skia.kRGBA_8888_ColorType
BGRA = skia.kBGRA_8888_ColorType
PREMUL = skia.kPremul_AlphaType
STRAIGHT = skia.kUnpremul_AlphaType
DRAFT_SAMPLING = skia.SamplingOptions()


def matrix_to_skia(matrix):
    a, b, c, d, e, f = matrix
    return skia.Matrix.MakeAll(a, c, e, b, d, f, 0, 0, 1)


@contextmanager
def saved(canvas):
    canvas.save()
    try:
        yield
    finally:
        canvas.restore()


class Renderer:
    def __init__(self, project: Project, root: Path, *, proxy_paths=None, preview=False, playback_edge=None):
        self.project = project
        self.root = root
        self.registry = FontRegistry(project, root)
        self.shaper = TextShaper(self.registry)
        self.proxy_paths = proxy_paths or {}
        self.preview = preview
        self.playback = playback_edge is not None
        self.playback_edge = playback_edge
        self.videos = {}
        self.source_video_sizes = {}
        self.images = {}
        self.scaled_images = OrderedDict()
        self._current_target_edge = None
        self.filtered_images = {}
        self.filters = {}
        self.buffers = {}
        self.static_prefix = {}
        self.playback_plates = OrderedDict()
        self.tail_start = self._still_tail()
        self.tail_frames = {}

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        for clip in self.videos.values():
            clip.close()
        self.videos.clear()

    def replace_project(self, project):
        if self.project is project:
            return
        if self.project.assets != project.assets:
            self.close()
            self.images.clear()
            self.scaled_images.clear()
            self.filtered_images.clear()
        if self.project.meta.renderCanvas != project.meta.renderCanvas:
            self.buffers.clear()
        fonts_changed = self.project.fonts != project.fonts
        self.project = project
        if fonts_changed:
            self.registry = FontRegistry(project, self.root)
            self.shaper = TextShaper(self.registry)
        self.filters.clear()
        self.static_prefix.clear()
        self.playback_plates.clear()
        self.tail_start = self._still_tail()
        self.tail_frames.clear()

    def size(self, scale=1.0):
        size = self.project.meta.renderCanvas
        return max(1, round(size.width * scale)), max(1, round(size.height * scale))

    def surface(self, scale, alpha):
        width, height = self.size(scale)
        key = width, height, alpha
        if key not in self.buffers:
            # Draw in BGRA, Skia's native SwiftShader/CPU format on Windows. An
            # RGBA_8888 raster makes every drawImage pay a per-pixel channel swap:
            # measured 202ms per full-frame plate vs 11ms in BGRA. Read back stays
            # BGRA too (1.3ms vs 92ms for a converted RGBA readback); the caller
            # swaps channels once only when it actually needs RGBA.
            info = skia.ImageInfo.Make(width, height, BGRA, PREMUL if alpha else skia.kOpaque_AlphaType)
            surface = skia.Surface.MakeRaster(info)
            output_info = skia.ImageInfo.Make(width, height, BGRA,
                                              skia.kUnpremul_AlphaType if alpha else skia.kOpaque_AlphaType)
            if surface is None:
                raise ValueError(f"could not allocate {width}×{height} raster surface")
            self.buffers[key] = surface, None, output_info
        return self.buffers[key]

    def render(self, t, *, scale=1.0, alpha=None, collect_boxes=False, composition="main"):
        if alpha is None:
            alpha = self.project.meta.transparent
        comp = self.project.compositions[composition]
        surface, _, _ = self.surface(scale, alpha)
        width, height = surface.width(), surface.height()
        canvas = surface.getCanvas()
        boxes = [] if collect_boxes else None
        factor = min(width / comp.width, height / comp.height)
        skip = 0
        clear = skia.ColorTRANSPARENT if alpha else color(self.project.meta.backgroundColor[:7])
        if not self.preview and not alpha and boxes is None and t < comp.duration:
            key = composition, width, height
            prefix, plated = self.static_prefix.get(key, (None, None))
            if prefix is None:
                prefix = self._static_layers(comp)
                if prefix >= 2:
                    canvas.clear(clear)
                    with saved(canvas):
                        canvas.translate((width - comp.width * factor) / 2, (height - comp.height * factor) / 2)
                        canvas.scale(factor, factor)
                        prefix_comp = comp.model_copy(update={"layers": comp.layers[:prefix]})
                        self._composition(canvas, composition, prefix_comp, 0, None, (composition,))
                    # Snapshot the settled base as an image; blitting an image is far
                    # cheaper than refilling the frame from a raw byte buffer.
                    plated = surface.makeImageSnapshot()
                self.static_prefix[key] = prefix, plated
            if plated is not None:
                canvas.clear(clear)
                canvas.drawImage(plated, 0, 0)
                skip = prefix
        if not skip:
            canvas.clear(clear)
        if skip == len(comp.layers):
            return surface, boxes
        prev_edge = self._current_target_edge
        self._current_target_edge = max(width, height)
        try:
            # Keep design units undistorted when an output uses a different aspect ratio.
            with saved(canvas):
                canvas.translate((width - comp.width * factor) / 2, (height - comp.height * factor) / 2)
                canvas.scale(factor, factor)
                if self.playback and boxes is None:
                    self._playback_composition(canvas, composition, comp, t, width, height)
                else:
                    self._composition(canvas, composition, comp, t, boxes, (composition,), skip=skip)
            return surface, boxes
        finally:
            self._current_target_edge = prev_edge

    @staticmethod
    def _static_layers(comp):
        parents = set()
        for index, layer in enumerate(comp.layers):
            xf = layer.transform
            if (layer.type in {"video", "precomp"} or layer.textAnimator is not None or layer.shimmer is not None
                    or layer.trim is not None or layer.start != 0 or (layer.out or comp.duration) < comp.duration
                    or layer.parent is not None and layer.parent not in parents
                    or any(isinstance(k, Keys) for k in (xf.x, xf.y, xf.scale, xf.rotation, xf.opacity, xf.skew))):
                return index
            parents.add(layer.id)
        return len(comp.layers)

    def rgba(self, t, *, alpha=False, scale=1.0):
        if alpha and self.opaque_plate_covers(t, scale):
            # Premultiplied and straight RGBA coincide when the bottom layer covers every pixel opaquely.
            alpha = False
        tail = self.tail_start is not None and self.tail_start <= t < self.project.compositions["main"].duration
        key = scale, alpha
        if tail and key in self.tail_frames:
            return self.tail_frames[key]
        if tail:
            # Always render the window's own start frame. Rendering each t in the
            # hold gives visually identical but not bit-identical pixels, and with
            # the export split across processes every block would anchor on its own
            # first frame - which shows up as a jump at each block boundary.
            t = self.tail_start
        surface, _ = self.render(t, scale=scale, alpha=alpha)
        _, _, output_info = self.surface(scale, alpha)
        width, height = surface.width(), surface.height()
        row_bytes = width * 4
        buffer = bytearray(row_bytes * height)
        # BGRA readback is near-free (1.3ms vs 92ms for a channel-converted RGBA
        # readback), so copy raw and swap channels here in one pass.
        if not surface.readPixels(output_info, buffer, row_bytes):
            raise RuntimeError("failed to read BGRA from Skia")
        pixels = self._bgra_to_rgba(buffer)
        if tail:
            self.tail_frames[key] = pixels
        return pixels

    @staticmethod
    def _bgra_to_rgba(buffer):
        """Return RGBA bytes with the alpha channel unchanged."""
        import numpy as np

        array = np.frombuffer(buffer, dtype=np.uint8).reshape(-1, 4)
        out = np.empty_like(array)
        out[:, 0] = array[:, 2]
        out[:, 1] = array[:, 1]
        out[:, 2] = array[:, 0]
        out[:, 3] = array[:, 3]
        return bytearray(out.tobytes())

    def _still_tail(self):
        """Time from which the frame no longer changes, or None if it never settles.

        `meta.stillWindows` is the project's explicit declaration of its closing
        hold, so trust it first. Re-rendering frames that are visually identical
        reintroduces sub-pixel AA noise (~800 px off by >8 per frame), which made
        the delivery fail its own anti-jitter check.
        """
        comp = self.project.compositions["main"]
        if self.preview:
            return None
        closing_holds = [start for start, end in self.project.meta.stillWindows if end >= comp.duration]
        if closing_holds:
            return min(closing_holds)
        time = 0.0
        for layer in comp.layers:
            if layer.type in {"video", "precomp"}:
                end = layer.out if layer.out is not None else comp.duration
                if end >= comp.duration - 1e-6:
                    return None
            if layer.textAnimator or layer.shimmer or layer.trim:
                if (layer.out if layer.out is not None else comp.duration) >= comp.duration - 1e-6:
                    return None
            xf = layer.transform
            time = max(time, layer.start)
            if layer.out is not None and layer.out < comp.duration:
                time = max(time, layer.out)
            for field in (xf.x, xf.y, xf.scale, xf.rotation, xf.opacity, xf.skew):
                if isinstance(field, Keys):
                    if field.loop:
                        return None
                    time = max(time, field.k[-1].t)
        return min(time, comp.duration)

    def opaque_plate_covers(self, t, scale):
        comp = self.project.compositions["main"]
        width, height = self.size(scale)
        if width * comp.height != height * comp.width:
            return False
        state = next((state for state in evaluate(comp, t) if state.layer.type != "null"), None)
        if state is None or state.opacity != 1 or state.matrix != (1, 0, 0, 1, 0, 0):
            return False
        layer = state.layer
        if (layer.type == "video" and layer.fit in {None, "cover", "stretch"}
                and (layer.width is None or layer.width == comp.width)
                and (layer.height is None or layer.height == comp.height)
                and not layer.masks and not layer.effects):
            return self.clip(layer, ("main", layer.id)).opaque
        return False

    def image(self, asset_id):
        if asset_id not in self.images:
            path = resolve_asset(self.root, self.project.assets[asset_id].src)
            image = skia.Image.MakeFromEncoded(skia.Data.MakeWithCopy(path.read_bytes()))
            if image is None:
                raise ValueError(f"cannot decode image asset: {path}")
            self.images[asset_id] = image.makeRasterImage()
        return self.images[asset_id]

    def preview_image(self, asset_id: str, target_edge: int | None = None) -> tuple[skia.Image, tuple[int, int]]:
        full = self.image(asset_id)
        original = (full.width(), full.height())
        if self.preview and target_edge:
            orig_max = max(original)
            cap = min(orig_max, max(512, target_edge if self.playback else target_edge * 2))
            cap = math.ceil(cap / 64) * 64
            if orig_max > cap * 1.25:
                key = (asset_id, cap)
                scaled = self.scaled_images.get(key)
                if scaled is None:
                    ratio = cap / orig_max
                    sw = max(1, round(original[0] * ratio))
                    sh = max(1, round(original[1] * ratio))
                    surface = skia.Surface(sw, sh)
                    canvas = surface.getCanvas()
                    canvas.clear(skia.ColorTRANSPARENT)
                    canvas.drawImageRect(full, skia.Rect.MakeWH(*original), skia.Rect.MakeWH(sw, sh), SAMPLING)
                    scaled = surface.makeImageSnapshot()
                    self.scaled_images[key] = scaled
                    if len(self.scaled_images) > 256:
                        self.scaled_images.popitem(last=False)
                else:
                    self.scaled_images.move_to_end(key)
                return scaled, original
        return full, original

    def clip(self, layer, layer_path):
        if layer_path not in self.videos:
            source = self.proxy_paths.get(layer.assetId) or resolve_asset(self.root, self.project.assets[layer.assetId].src)
            is_proxy = layer.assetId in self.proxy_paths
            cache_size = 0 if self.playback else (120 if is_proxy else (8 if self.preview else 0))
            self.videos[layer_path] = VideoClip(source, random_access=is_proxy or self.playback, cache_size=cache_size,
                                                max_edge=self.playback_edge)
        return self.videos[layer_path]

    def _playback_composition(self, canvas, cid, comp, t, width, height):
        def settled_image(state):
            layer = state.layer
            if layer.type != "image" or layer.parent is not None or layer.effects or layer.masks:
                return False
            xf = layer.transform
            return not any(isinstance(value, Keys) and len(value.k) > 1 and (
                value.k[0].t < t < value.k[-1].t or value.loop and t > value.k[-1].t
            ) for value in (xf.x, xf.y, xf.scale, xf.rotation, xf.opacity, xf.skew))

        # Bake adjacent settled image layers into a transparent preview-sized plate.
        states = (state for state in evaluate(comp, t) if state.opacity > 0 and state.layer.type != "null")
        for settled, group in groupby(states, key=settled_image):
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
                image = self.playback_plates[key] = plate.makeImageSnapshot()
                if len(self.playback_plates) > 12:
                    self.playback_plates.popitem(last=False)
            else:
                self.playback_plates.move_to_end(key)
            with saved(canvas):
                canvas.resetMatrix()
                canvas.drawImage(image, 0, 0)

    def _composition(self, canvas, cid, comp, t, boxes, instance, *, skip=0, states=None):
        skipped = {layer.id for layer in comp.layers[:skip]}
        for state in evaluate(comp, t) if states is None else states:
            layer = state.layer
            if layer.type == "null" or layer.id in skipped:
                continue
            if self.playback and boxes is None and state.opacity <= 0:
                continue
            bounds, content = self._content(layer, comp, t, (*instance, layer.id))
            if boxes is not None:
                boxes.append(hit_box(state, bounds, cid))
            if state.opacity <= 0:
                continue
            with saved(canvas):
                canvas.concat(matrix_to_skia(state.matrix))
                for mask in layer.masks:
                    operation = skia.ClipOp.kDifference if mask.inverted else skia.ClipOp.kIntersect
                    canvas.clipPath(skia_path(mask.path), operation, True)
                effects = layer.effects
                has_fill = any(effect.type in {"tint", "ramp"} for effect in effects)
                if id(layer) not in self.filters:
                    self.filters[id(layer)] = image_filter(effects)
                image_effect = self.filters[id(layer)]
                if layer.type == "image" and image_effect is not None and not layer.masks:
                    canvas.drawImage(*self._filtered_image(layer, bounds, content, image_effect),
                                     paint=skia.Paint(Alphaf=state.opacity))
                    continue
                layered = state.opacity < 0.999999 or image_effect is not None or has_fill
                layer_bounds = None if layer.collapse else skia.Rect.MakeLTRB(*bounds)
                if layer.type == "text" and layer.textAnimator:
                    offset = layer.textAnimator.initial
                    layer_bounds.outset(abs(offset.x) * layer.glyphScale[0] + 2,
                                        abs(offset.y) * layer.glyphScale[1] + 2)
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

    def _filtered_image(self, layer, bounds, content, image_effect):
        """Reuse the layer-local filtered image as its outer transform animates."""
        key = (layer.assetId, bounds, layer.fit, tuple(effect.model_dump_json() for effect in layer.effects))
        if key not in self.filtered_images:
            margin = 2 + math.ceil(sum(2 * (effect.radius if effect.radius is not None else effect.blur)
                                       + abs(effect.distance) for effect in layer.effects))
            l, t, r, b = bounds
            left, top = math.floor(l - margin), math.floor(t - margin)
            surface = skia.Surface(math.ceil(r + margin) - left, math.ceil(b + margin) - top)
            canvas = surface.getCanvas()
            canvas.clear(skia.ColorTRANSPARENT)
            canvas.translate(-left, -top)
            paint = skia.Paint()
            paint.setImageFilter(image_effect)
            canvas.saveLayer(skia.Rect.MakeLTRB(*bounds), paint)
            content(canvas)
            for effect in layer.effects:
                overlay(canvas, effect)
            canvas.restore()
            self.filtered_images[key] = surface.makeImageSnapshot(), left, top
        return self.filtered_images[key]

    def _content(self, layer, comp, t, layer_path):
        kind = layer.type
        if kind == "solid":
            width, height = layer.width or comp.width, layer.height or comp.height
            paint = skia.Paint(Color=color(layer.fill or "#FFFFFF"))
            return (0, 0, width, height), lambda canvas: canvas.drawRect(skia.Rect.MakeWH(width, height), paint)
        if kind in {"image", "video"}:
            fit = layer.fit or ("cover" if kind == "video" else "native")
            if kind == "image":
                image, original = self.preview_image(layer.assetId, self._current_target_edge)
            else:
                clip = self.clip(layer, layer_path)
                local_time = max(0, layer.mediaStart + (t - layer.start) * layer.playbackRate)
                if clip.duration:
                    if layer.loop:
                        local_time %= clip.duration
                    else:
                        local_time = min(local_time, max(0, clip.duration - 1 / clip.rate))
                image = clip.at(local_time)
                original = (image.width(), image.height())
                if layer.assetId in self.proxy_paths:
                    if layer.assetId not in self.source_video_sizes:
                        source_path = resolve_asset(self.root, self.project.assets[layer.assetId].src)
                        design = self.project.meta.designCanvas
                        self.source_video_sizes[layer.assetId] = probe_video_size(source_path) or (design.width, design.height)
                    original = self.source_video_sizes[layer.assetId]
                elif self.playback:
                    original = clip.frame_size
            width = layer.width or (original[0] if fit == "native" else comp.width)
            height = layer.height or (original[1] if fit == "native" else comp.height)
            draft_video = kind == "video" and self.playback and self.playback_edge <= 960
            sampling = DRAFT_SAMPLING if draft_video else SAMPLING
            return (0, 0, width, height), lambda canvas: draw_media(canvas, image, width, height, fit, sampling=sampling)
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
        local_time = max(0, layer.mediaStart + (t - layer.start) * layer.playbackRate)
        if layer.loop:
            local_time %= sub.duration

        def draw(canvas):
            if not layer.collapse:
                canvas.clipRect(skia.Rect.MakeWH(sub.width, sub.height), True)
            if local_time < sub.duration:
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

    def bake_layer_sprite(self, composition: str, layer_id: str, *, scale: float = 1.0,
                          apply_masks: bool = False, fast_png: bool = False) -> tuple[bytes, tuple[float, float, float, float]]:
        comp = self.project.compositions[composition]
        layer = next((item for item in comp.layers if item.id == layer_id), None)
        if layer is None:
            raise KeyError(layer_id)
        if layer.type == "text" and not (layer.sourceInk and layer.source_positions and not layer.textAnimator and not layer.shimmer):
            layout = self.shaper.layout(layer)
            sx_g, sy_g = layer.glyphScale
            l, top, r, bottom = layout.bounds
            bounds = (l * sx_g, top * sy_g, r * sx_g, bottom * sy_g)
            base_layer = layer.model_copy(update={"shimmer": None, "textAnimator": None}) if (layer.shimmer or layer.textAnimator) else layer
            content = lambda canvas: draw_text(canvas, base_layer, layout, layer.start)
        else:
            bounds, content = self._content(layer, comp, layer.start, (composition, layer.id))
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
        self._draw_with_effects(canvas, layer, bounds, content)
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

    def bake_text_blocks(self, composition: str, layer_id: str, *, scale: float = 1.0) -> tuple[bytes, dict]:
        comp = self.project.compositions[composition]
        layer = next((item for item in comp.layers if item.id == layer_id), None)
        if layer is None:
            raise KeyError(layer_id)
        if layer.type != "text":
            raise ValueError(f"{layer_id} is not a text layer")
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
                "block": block_id, "x": dx0, "y": dy0, "w": dx1 - dx0, "h": dy1 - dy0,
                "sx": ax, "sy": ay, "sw": pw, "sh": ph,
            })
        encoded = surface.makeImageSnapshot().encodeToData(skia.kPNG, 90)
        if encoded is None:
            raise RuntimeError("Skia text block bake failed")
        max_block = max((item["block"] for item in blocks_meta), default=0)
        return bytes(encoded), {"bounds": scaled_bounds, "maxBlock": max_block, "scale": scale, "blocks": blocks_meta}
