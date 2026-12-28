"""Shared easing functions. A key's easing belongs to its outgoing segment."""

import math
from bisect import bisect_right
from functools import lru_cache

from motionforge.schema.project import Keys


CSS = {"ease": (.25, .1, .25, 1), "ease-in": (.42, 0, 1, 1),
       "ease-out": (0, 0, .58, 1), "ease-in-out": (.42, 0, .58, 1)}


def cubic_coordinate(u, p1, p2):
    return u * (3 * (1 - u) ** 2 * p1 + u * (3 * (1 - u) * p2 + u))


@lru_cache(maxsize=4096)
def cubic_bezier(x, x1, y1, x2, y2):
    if x1 == y1 and x2 == y2:
        return x
    low, high = 0.0, 1.0
    for _ in range(24):
        mid = (low + high) * .5
        if cubic_coordinate(mid, x1, x2) < x:
            low = mid
        else:
            high = mid
    return cubic_coordinate((low + high) * .5, y1, y2)


@lru_cache(maxsize=256)
def ease_parts(name):
    if name in CSS:
        return "cubic", CSS[name]
    kind, sep, params = name.partition("(")
    return kind, tuple(float(item) for item in params[:-1].split(",")) if sep and params[:-1].strip() else ()


def ease_value(name, x):
    if x <= 0 or x >= 1:
        return min(1.0, max(0.0, x))
    kind, params = ease_parts(name)
    if kind == "hold":
        return 0.0
    if kind == "cubic":
        return cubic_bezier(x, *params)
    if kind == "elastic":
        amplitude, period = params or (1.0, .3)
        amplitude = max(1.0, amplitude)
        phase = period / (2 * math.pi) * math.asin(1 / amplitude)
        return amplitude * 2 ** (-10 * x) * math.sin((x - phase) * 2 * math.pi / period) + 1
    if kind == "bounce":
        a, b = 7.5625, 2.75
        for upper, shift, offset in ((1, 0, 0), (2, 1.5, .75), (2.5, 2.25, .9375), (b, 2.625, .984375)):
            if x < upper / b:
                return a * (x - shift / b) ** 2 + offset
    if kind == "loop":
        return x * (params[0] if params else 1) % 1
    return x


def value_at(value, t):
    if not isinstance(value, Keys):
        return value
    keys = value.k
    first, last = keys[0], keys[-1]
    if t > last.t and value.loop and first.t < last.t:
        period = last.t - first.t
        cycles = (t - first.t) / period
        fraction = cycles % 1
        t = last.t - period * fraction if value.loop == "pingpong" and int(cycles) % 2 else first.t + period * fraction
    if t <= first.t:
        return first.v
    if t >= last.t:
        return last.v
    hi = bisect_right(keys, t, key=lambda key: key.t)
    a, b = keys[hi - 1], keys[hi]
    x = ease_value(a.ease, (t - a.t) / (b.t - a.t))
    if isinstance(a.v, str):
        if x == 0:
            return a.v
        if x == 1:
            return b.v
        if a.v.startswith("#"):
            def channels(s):
                return bytes.fromhex(s[1:] + ("ff" if len(s) == 7 else ""))
            return "#" + bytes(max(0, min(255, round(p + (q - p) * x)))
                               for p, q in zip(channels(a.v), channels(b.v), strict=True)).hex()
        from motionforge.core.paths import morph
        return morph(a.v, b.v, x)
    if isinstance(a.v, tuple):
        return tuple(p + (q - p) * x for p, q in zip(a.v, b.v, strict=True))
    return a.v + (b.v - a.v) * x
