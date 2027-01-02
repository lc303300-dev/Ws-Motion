"""Local, deterministic temporal sampling on the normal Skia composition path."""
from bisect import bisect_right
from collections import Counter
from dataclasses import replace
from itertools import groupby

import cv2
import numpy as np
import skia

from motionforge.core.animation import tracks
from motionforge.core.easing import value_at
from motionforge.core.timebase import CUT_EPSILON
from motionforge.core.timeline import IDENTITY, LayerState, layer_matrix, multiply
from motionforge.renderer.hit_test import hit_box
from motionforge.schema.temporal import check_decoded_handle, transition_windows


# Two linear RGBA F32 buffers and one output tile. Memory is independent of
# sample count and capped below 10 MiB even for a full-frame move.
_TILE_PIXELS = 256 * 1024
_LINEAR = skia.ColorSpace.MakeSRGBLinear()
_SRGB = skia.ColorSpace.MakeSRGB()


def matrix_to_skia(matrix):
    a, b, c, d, e, f = matrix
    return skia.Matrix.MakeAll(a, c, e, b, d, f, 0, 0, 1)


def _coverage(target, samples, prepared):
    clip = target.getDeviceClipBounds()
    outer = target.getTotalMatrix()
    area = skia.Rect.MakeEmpty()
    for _, states in samples:
        for state in states:
            layer, bounds, _ = prepared[state.layer.id]
            if layer.textAnimator:
                return clip  # Individual glyph pivots can fall outside the layout.
            rect = skia.Rect.MakeLTRB(*bounds)
            if layer.stroke:
                margin = 2 * layer.stroke.width  # miter limit
                rect.outset(margin, margin)
            device = skia.Matrix.Concat(outer, matrix_to_skia(state.matrix))
            area.join(device.mapRect(rect))
    area.outset(2, 2)
    rect = area.roundOut()
    return rect if rect.intersect(clip) else None


def _mix(target, samples, prepared, paint):
    """Accumulate coverage and colour together, then composite the held backdrop once."""
    rect = _coverage(target, samples, prepared)
    if not rect or rect.isEmpty():
        return
    width, x = rect.width(), rect.left()
    budget = max(1, _TILE_PIXELS // width)
    # Skia clips antialiased paths against the raster edges. Keep that clip
    # outside the output rows of each interior strip, including rotated masks.
    pad = min(8, (budget - 1) // 2) if rect.height() > budget else 0
    rows = min(rect.height(), budget - 2 * pad)
    scratch = np.empty((rows + 2 * pad, width, 4), np.float32)
    total = np.empty((rows, width, 4), np.float32)
    pixels = np.empty((rows, width, 4), np.uint8)
    for y in range(rect.top(), rect.bottom(), rows):
        height = min(rows, rect.bottom() - y)
        first, last = max(rect.top(), y - pad), min(rect.bottom(), y + height + pad)
        linear = skia.ImageInfo.Make(width, height, skia.kRGBA_F32_ColorType, skia.kPremul_AlphaType, _LINEAR)
        srgb = skia.ImageInfo.Make(width, height, skia.kBGRA_8888_ColorType, skia.kPremul_AlphaType, _SRGB)
        raster = skia.Surface.MakeRasterDirect(linear.makeWH(width, last - first), scratch, scratch.strides[0])
        canvas = raster.getCanvas()
        canvas.translate(-x, -first)
        canvas.concat(target.getTotalMatrix())
        tile = total[:height]
        tile.fill(0)
        for weight, states in samples:
            canvas.clear(skia.ColorTRANSPARENT)
            paint(canvas, states)
            cv2.addWeighted(scratch[y-first:y-first+height], weight, tile, 1, 0, dst=tile)
        if not target.readPixels(linear, scratch, scratch.strides[0], x, y):
            raise RuntimeError("无法读取快门或转场的背景画面")
        background = scratch[:height]
        background *= 1 - tile[:, :, 3:4]
        tile += background
        source = skia.Pixmap(linear, tile, tile.strides[0])
        if (not source.readPixels(srgb, pixels, pixels.strides[0])
                or not target.writePixels(srgb, pixels, pixels.strides[0], x, y)):
            raise RuntimeError("无法写入快门或转场画面")


def _wipe(target, kind, progress, left, right, paint):
    """Complementary integer pixel masks avoid seams and double-compositing alpha."""
    size = target.getBaseLayerSize()
    w, h = size.width(), size.height()
    horizontal = kind in {"wipe-left", "wipe-right"}
    reverse = kind in {"wipe-left", "wipe-up"}
    split = round((1 - progress if reverse else progress) * (w if horizontal else h))
    x, y = (split, 0) if horizontal else (0, split)
    a = skia.Rect.MakeWH(split if horizontal else w, h if horizontal else split)
    b = skia.Rect.MakeLTRB(x, y, w, h)
    matrix = target.getTotalMatrix()
    for rect, state in zip((a, b), (left, right) if reverse else (right, left)):
        target.save()
        try:
            target.resetMatrix()
            target.clipRect(rect, False)
            target.setMatrix(matrix)
            paint(target, (state,))
        finally:
            target.restore()


class TemporalPlan:
    def __init__(self, project):
        main = project.compositions["main"]
        self.layers = {layer.id: layer for layer in main.layers}
        self.shutters = {l.id: l.shutter for l in main.layers if l.enabled and l.shutter and l.shutter.active}
        self.limit, self.fps = main.duration, project.meta.fps
        self.windows = transition_windows(project)
        self.starts = [window.start for window in self.windows]
        self.motion = {}
        for key in self.shutters:
            self._motion_span(self.layers[key])
        # Clip to edit boundaries, without resampling any source or visibility clock.
        cuts = {0, self.limit}
        for layer in main.layers:
            if layer.enabled and (layer.type in {"solid", "video", "image"} or layer.id in self.shutters):
                cuts.update((layer.start, layer.out or self.limit))
        self.cuts = sorted(cuts)

    def _motion_span(self, layer):
        """Bound movement in world coordinates, including disabled transform parents."""
        if layer.id not in self.motion:
            start, end = (self._motion_span(self.layers[layer.parent]) if layer.parent is not None
                          else (float("inf"), -float("inf")))
            for name, curve in tracks(layer.transform):
                if name != "opacity" and len(curve.k) > 1:
                    start = min(start, curve.k[0].t)
                    end = max(end, self.limit if curve.loop else curve.k[-1].t)
            self.motion[layer.id] = start, end
        return self.motion[layer.id]

    def moving_at(self, key, t):
        if key not in self.shutters:
            return False
        a, b = self.motion[key]
        return a - 1 / self.fps < t < b + 1 / self.fps

    def settled_after(self, moment):
        if self.shutters:
            moment += 1 / self.fps
        if self.windows:
            moment = max(moment, self.windows[-1].end / self.fps)
        return moment

    def transition(self, t):
        # Render both endpoints through the ordinary single-source path verbatim.
        if self.windows:
            index = bisect_right(self.starts, t * self.fps) - 1
            if index >= 0:
                window = self.windows[index]
                if window.start / self.fps + CUT_EPSILON < t < (window.end - 1) / self.fps - CUT_EPSILON:
                    return window

    def check_clip(self, layer, clip, t):
        window = self.transition(t)
        if window and layer.id in (window.left, window.right):
            check_decoded_handle(layer, window, self.fps, self.limit, clip.duration)

    def _matrices(self, states, t):
        cache = {}

        def world(layer):
            if layer.id not in cache:
                local = layer_matrix(layer, t)
                cache[layer.id] = (multiply(world(self.layers[layer.parent]), local)
                                   if layer.parent is not None else local)
            return cache[layer.id]

        return tuple(world(state.layer) for state in states)

    def _exposure(self, states, t, shutter):
        if not any(state.opacity > 0 and self.moving_at(state.layer.id, t) for state in states):
            return None
        i = bisect_right(self.cuts, t + CUT_EPSILON)
        if not 0 < i < len(self.cuts):
            return None
        centre = t + shutter.phase / (360 * self.fps)
        half = shutter.angle / (720 * self.fps)
        a, b = max(self.cuts[i - 1], centre - half), min(self.cuts[i], centre + half)
        if b <= a:
            return None
        step = (b - a) / shutter.samples
        poses = Counter(self._matrices(states, a + (j + .5) * step) for j in range(shutter.samples))
        if len(poses) == 1 and next(iter(poses)) == tuple(state.matrix for state in states):
            return None
        return [(count / shutter.samples, tuple(replace(s, matrix=m) for s, m in zip(states, pose)))
                for pose, count in poses.items()]

    def _pair(self, window, visible, t):
        def state(key):
            if visible.layer.id == key:
                return visible
            layer = self.layers[key]
            opacity = min(1, max(0, value_at(layer.transform.opacity, t) / 100))
            return LayerState(layer, layer_matrix(layer, t), opacity, (0, 0), IDENTITY)

        return state(window.left), state(window.right)

    def draw(self, renderer, target, comp, t, boxes, instance, skip):
        window = self.transition(t)
        skipped = {layer.id for layer in comp.layers[:skip]}
        active = (s for s in renderer._states("main", comp, t)
                  if s.layer.type != "null" and s.layer.id not in skipped)

        def mode(state):
            if window and state.layer.id in (window.left, window.right):
                return window
            return self.shutters.get(state.layer.id)

        for effect, batch in groupby(active, mode):
            visible = tuple(batch)
            states = visible
            samples = None
            if effect is not None:
                if effect is window:
                    left, right = states = self._pair(window, visible[0], t)
                    p = (t * self.fps - window.start) / (window.end - window.start - 1)
                    samples = [(1 - p, (left,)), (p, (right,))]
                else:
                    samples = self._exposure(states, t, effect)
            if samples is None:
                renderer._composition(target, "main", comp, t, boxes, instance, states=visible)
                continue

            # Hold decoded video, graded images, text and masks at nominal t.
            prepared = {s.layer.id: renderer._prepare_layer(s.layer, comp, t, instance) for s in states}
            if boxes is not None:
                boxes.extend(hit_box(s, prepared[s.layer.id][1], "main") for s in visible)

            def paint(canvas, sample):
                renderer._composition(canvas, "main", comp, t, None, instance, states=sample, prepared=prepared)

            if effect is window and window.kind != "dissolve":
                _wipe(target, window.kind, p, left, right, paint)
            else:
                _mix(target, samples, prepared, paint)
