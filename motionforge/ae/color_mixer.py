"""Bounded conversion of a Studio RGB cube into native AE Channel Mixer controls."""

from dataclasses import dataclass
from functools import lru_cache

import numpy as np

from motionforge.core.cut_color import SIZE


EFFECT = "ADBE CHANNEL MIXER"
IDENTITY = (100., 0., 0., 0., 0., 100., 0., 0., 0., 0., 100., 0.)
MAX_ERROR = 3.5  # 8-bit levels, before final output rounding


@dataclass(frozen=True)
class Matrix:
    values: tuple
    error: float


@lru_cache(maxsize=1)
def _inputs():
    rgb = np.indices((SIZE,) * 3, dtype=float)[::-1].reshape(3, -1).T * (255 / (SIZE - 1))
    return np.column_stack((rgb, np.full(len(rgb), 255.)))


@lru_cache(maxsize=64)
def fit(cube):
    """Fit unclipped colours, then bound the error across every interpolated cell."""
    if cube is None:
        return Matrix(IDENTITY, 0.)
    table = np.frombuffer(cube, np.uint8).reshape(-1, 3)
    x = _inputs()
    matrix, error = [], 0.
    for channel in table.T:
        good = (channel > 0) & (channel < 255)
        if good.sum() < 4:
            return None
        coeff, _, rank, _ = np.linalg.lstsq(x[good], channel[good], rcond=None)
        if rank != 4 or not np.isfinite(coeff).all() or np.abs(coeff).max() > 2:
            return None
        values = (100 * coeff).round(8)
        coeff = values / 100
        y = x @ coeff
        residual = np.abs(y.clip(0, 255) - channel).max()
        # Trilinear interpolation is a convex combination of the eight cell
        # corners. A linear map commutes with it, except at clipping thresholds.
        # For a ramp of width w straddling a threshold, the maximum gap to its
        # chord is a*b/(a+b) <= w/4, also bounded by the amount clipped. No cell
        # can straddle both thresholds given the Channel Mixer slider limits.
        width = np.abs(coeff[:3]).sum() * (255 / (SIZE - 1))
        gap = min(width / 4, max(0., -y.min(), y.max() - 255))
        error = max(error, float(residual + gap))
        if error > MAX_ERROR:
            return None
        matrix.extend(values.tolist())
    return Matrix(tuple(matrix), error)


def _tracks(layer, steps, fps):
    from py_aep.binary.composition_chunks import frame_grid, layer_timebase

    base, frame_ticks = frame_grid(fps)
    ticks = layer_timebase(base, layer.stretch / 100)
    for i in range(12):
        changes = []
        for frame, matrix in steps:
            value = matrix.values[i]
            if not changes or value != changes[-1][1]:
                # Stay on the intended side of a fractional frame boundary.
                time = (frame * frame_ticks * ticks // base) / ticks
                changes.append((time, value))
        yield f"{EFFECT}-{i+1:04d}", changes


def apply(layer, settings):
    from py_aep import KeyframeInterpolationType

    effect = layer.effects.add_property(EFFECT)
    effect.name = "MotionForge · 通道混合器"
    for key, changes in _tracks(layer, *settings):
        prop = effect.property(key)
        if len(changes) == 1:
            prop.value = changes[0][1]
        else:
            times, values = zip(*changes)
            prop.set_values_at_times(list(times), list(values))
            for frame in prop.keyframes:
                frame.out_interpolation_type = KeyframeInterpolationType.HOLD
    verify(layer, settings)


def verify(layer, settings):
    from py_aep import KeyframeInterpolationType

    effect = layer.effects.property(EFFECT)
    for key, changes in _tracks(layer, *settings):
        prop = effect.property(key)
        if len(changes) == 1:
            valid = abs(prop.value - changes[0][1]) <= 1e-6
        else:
            actual = prop.keyframes
            valid = len(actual) == len(changes) and all(
                abs(frame.time - t) <= 1e-4 and abs(frame.value - v) <= 1e-6
                and frame.out_interpolation_type == KeyframeInterpolationType.HOLD
                for frame, (t, v) in zip(actual, changes))
        if not valid:
            raise RuntimeError(f"AE 图层「{layer.name}」通道混合参数回读不一致。")
