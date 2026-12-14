"""Affine transforms and frame-local composition state."""

import math
from dataclasses import dataclass

from motionforge.core.easing import value_at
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
    index = {layer.id: layer for layer in comp.layers}
    matrices = {}

    def frame_matrix(layer):
        if layer.id not in matrices:
            local = layer_matrix(layer, t)
            parent = frame_matrix(index[layer.parent])[0] if layer.parent is not None else IDENTITY
            matrices[layer.id] = (multiply(parent, local), parent)
        return matrices[layer.id]

    for layer in comp.layers:
        if layer.enabled and layer.start <= t < (layer.out if layer.out is not None else comp.duration):
            matrix, parent = frame_matrix(layer)
            opacity = min(1, max(0, value_at(layer.transform.opacity, t) / 100))
            x, y = value_at(layer.transform.x, t), value_at(layer.transform.y, t)
            yield LayerState(layer, matrix, opacity, point(parent, x, y), parent)
