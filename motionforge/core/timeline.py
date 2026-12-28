"""Affine transforms and frame-local composition state."""

import math
from bisect import bisect_right
from dataclasses import dataclass

from motionforge.core.easing import value_at
from motionforge.core.timebase import CUT_EPSILON
from motionforge.schema.project import Composition, Layer, Matrix


IDENTITY: Matrix = (1, 0, 0, 1, 0, 0)


def multiply(left: Matrix, right: Matrix) -> Matrix:
    a, b, c, d, e, f = left
    g, h, i, j, k, m = right
    return (a * g + c * h, b * g + d * h, a * i + c * j, b * i + d * j,
            a * k + c * m + e, b * k + d * m + f)


def point(matrix: Matrix, x: float, y: float) -> tuple[float, float]:
    a, b, c, d, e, f = matrix
    return a * x + c * y + e, b * x + d * y + f


def layer_matrix(layer: Layer, t: float) -> Matrix:
    transform = layer.transform
    x, y = value_at(transform.x, t), value_at(transform.y, t)
    ax, ay = value_at(transform.anchor, t)
    sx, sy = (component / 100 for component in value_at(transform.scale, t))
    theta = math.radians(value_at(transform.rotation, t))
    skew = math.tan(math.radians(value_at(transform.skew, t)))
    co, si = math.cos(theta), math.sin(theta)
    linear = (co * sx, si * sx, (co * skew - si) * sy, (si * skew + co) * sy, x, y)
    return multiply(multiply(linear, (1, 0, 0, 1, -ax, -ay)), layer.baseMatrix or IDENTITY)


@dataclass(frozen=True, slots=True)
class LayerState:
    layer: Layer
    matrix: Matrix
    opacity: float
    anchor: tuple[float, float]
    parent_matrix: Matrix


def evaluate(comp: Composition, t: float):
    return _evaluate(comp.layers, comp.duration, t, {layer.id: layer for layer in comp.layers})


class Timeline:
    """Index a renderer's immutable composition, including disabled transform parents."""

    def __init__(self, comp: Composition):
        self.comp = comp
        self.index = {layer.id: layer for layer in comp.layers}
        self.times, self.windows = [], []
        self.last_time = None
        self.last_states = ()
        if len(comp.layers) > 16:
            self._index_cuts()

    def _index_cuts(self):
        comp = self.comp
        changes = {}
        for i, layer in enumerate(comp.layers):
            end = layer.out if layer.out is not None else comp.duration
            if layer.enabled and layer.start < end:
                changes.setdefault(layer.start, []).append((i, True))
                changes.setdefault(end, []).append((i, False))
        active = set()
        budget = max(1024, 8 * len(comp.layers))
        for t in sorted(changes):
            for i, on in changes[t]:
                if on:
                    active.add(i)
                else:
                    active.remove(i)
            budget -= len(active)
            if budget < 0:
                # Dense staggered animation would require quadratic storage.
                self.times.clear()
                self.windows.clear()
                return
            self.times.append(t)
            self.windows.append(tuple(comp.layers[i] for i in sorted(active)))

    def at(self, t: float) -> tuple[LayerState, ...]:
        if self.last_time != t:
            layers = self.comp.layers
            if self.times:
                pos = bisect_right(self.times, t + CUT_EPSILON) - 1
                layers = self.windows[pos] if pos >= 0 else ()
            self.last_states = tuple(_evaluate(layers, self.comp.duration, t, self.index))
            self.last_time = t
        return self.last_states


def _evaluate(layers, duration, t, index):
    matrices = {}

    def frame_matrix(layer):
        if layer.id not in matrices:
            local = layer_matrix(layer, t)
            parent = frame_matrix(index[layer.parent])[0] if layer.parent is not None else IDENTITY
            matrices[layer.id] = (multiply(parent, local), parent)
        return matrices[layer.id]

    sample = t + CUT_EPSILON
    for layer in layers:
        if layer.enabled and layer.start <= sample < (layer.out if layer.out is not None else duration):
            matrix, parent = frame_matrix(layer)
            opacity = min(1, max(0, value_at(layer.transform.opacity, t) / 100))
            x, y = value_at(layer.transform.x, t), value_at(layer.transform.y, t)
            yield LayerState(layer, matrix, opacity, point(parent, x, y), parent)
