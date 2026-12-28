"""Editable, static AE Curves for channel-separable Studio grades.

The project pins py-aep 0.21. Its Curves reader exposes the point-mode layout
but does not implement a setter. Keep the small serialization adapter here,
validate the stock effect first, then check the saved points and maps on disk.
"""

from dataclasses import dataclass
from functools import lru_cache
import struct

import numpy as np

from motionforge.core import cut_color


@dataclass(frozen=True)
class Curves:
    channels: tuple
    max_error: float


IDENTITY = ((0, 0), (255, 255)), bytes(range(256))
LEVELS = np.arange(256)
GRID = np.linspace(0, 255, cut_color.SIZE)
EFFECT = "ADBE CurvesCustom"


def _fit(low, high, pins):
    """Fit AE's natural spline to the 8-bit range allowed by the RGB cube."""
    from py_aep.models.properties.curves import _NaturalSpline

    middle = (low + high) * .5
    xs = {0, 255, *pins}
    if len(xs) > 16:
        xs = {0, 255}
    while len(xs) <= 16:
        points = tuple((int(x), round(float(middle[x]))) for x in sorted(xs))
        spline = _NaturalSpline(points)
        output = np.fromiter((spline(i) for i in range(256)), float, count=256).round().clip(0, 255)
        error = np.maximum(high - output, output - low)
        worst = int(error.argmax())
        if error[worst] <= 1.5:
            return (points, output.astype(np.uint8).tobytes()), float(error[worst])
        if worst in xs:
            break
        xs.add(worst)
    return None


@lru_cache(maxsize=64)
def plan(rgb, curves):
    """Reject cross-channel looks or curves that cannot fit the editable point limit.

    For each integer channel input the other channels' extrema are bounded
    by interpolating the extrema at the two adjacent cube planes. This checks
    highly saturated colors too, rather than fitting only the gray ramp.
    """
    table = np.frombuffer(rgb, np.uint8).reshape((cut_color.SIZE,) * 3 + (3,))
    bounds = []
    for channel in range(3):
        values = np.moveaxis(table[..., channel], 2 - channel, 0).reshape(cut_color.SIZE, -1)
        low, high = values.min(axis=1), values.max(axis=1)
        if (high - low).max() > 2:
            return None
        bounds.append((np.interp(LEVELS, GRID, low), np.interp(LEVELS, GRID, high)))
    common = all(np.array_equal(bounds[0], pair) for pair in bounds[1:])
    channels = [IDENTITY] * 5  # master, R, G, B, alpha
    error = 0.
    for i, (low, high) in enumerate(bounds[:1] if common else bounds):
        pins = {round(x * 255) for name, points in curves if name == "rgb" or name == "rgb"[i]
                for x, _ in points if 0 < x < 1}
        fitted = _fit(low, high, pins)
        if fitted is None:
            return None
        channel, delta = fitted
        channels[0 if common else i + 1] = channel
        error = max(error, delta)
    return Curves(tuple(channels), error)


def _payload(curves):
    # v1 point mode. Each channel holds sixteen signed x/y pairs, the number
    # of control points, and the selected point index (-1 for none).
    result = bytearray(struct.pack(">HH", 1, 1))
    for _, mapping in curves.channels:
        result.extend(mapping)
    for points, _ in curves.channels:
        record = b"".join(struct.pack(">hh", x, y) for x, y in points)
        result.extend(record.ljust(64, b"\0"))
        result.extend(struct.pack(">Ii", len(points), -1))
    return bytes(result)


def apply(layer, curves):
    from py_aep.binary.chunk import Chunk
    from py_aep.binary.property_chunks import CurvesArbpChunk

    effect = layer.effects.add_property(EFFECT)
    effect.name = "MotionForge · 调色曲线"
    prop = effect.property(EFFECT + "-0001")
    original, = prop._arbs.chunks
    definition = CurvesArbpChunk.from_arbp(original)
    if definition.version != 1 or definition.mode != 1 or len(definition.records) != 5:
        raise RuntimeError("AE 曲线格式不匹配。")
    prop._arbs.chunks[0] = Chunk(chunk_type="aRbp", data=_payload(curves))
    prop._curves = None
    verify(layer, curves)


def verify(layer, curves):
    value = layer.effects.property(EFFECT).property(EFFECT + "-0001").value
    actual = tuple((tuple(channel.points), bytes(channel.map)) for channel in value.channels.values())
    if not value.uses_points or actual != curves.channels:
        raise RuntimeError(f"AE 图层「{layer.name}」调色曲线回读不一致。")
