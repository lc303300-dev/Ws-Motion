"""Track discovery, retiming and sampling shared by Skia and AE."""
from typing import get_args

from motionforge.core.easing import value_at
from motionforge.core.timebase import CUT_EPSILON
from motionforge.schema.project import Effect, Keys, Layer, Mask, Shimmer, Stroke, Transform, Trim


def _track_type(annotation):
    return (isinstance(annotation, type) and issubclass(annotation, Keys)
            or any(_track_type(t) for t in get_args(annotation)))


FIELDS = {cls: tuple(k for k, f in cls.model_fields.items() if _track_type(f.annotation))
          for cls in (Layer, Transform, Trim, Effect, Stroke, Mask, Shimmer)}
CHILDREN = ("transform", "trim", "stroke", "shimmer", "masks", "effects")
NATIVE = {Layer: {"timeRemap"}, Transform: set(FIELDS[Transform]) - {"anchor"},
          Trim: set(FIELDS[Trim]), Shimmer: {"progress"},
          Effect: {"opacity", "angle", "distance", "blur", "radius", "hue", "saturation"}}


def tracks(obj):
    for name in FIELDS[type(obj)]:
        value = getattr(obj, name)
        if isinstance(value, Keys):
            yield name, value


def components(layer):
    yield layer
    for name in CHILDREN:
        child = getattr(layer, name)
        if isinstance(child, list):
            yield from child
        elif child is not None:
            yield child


def curves(layer):
    for obj in components(layer):
        for _, curve in tracks(obj):
            yield curve


def needs_sampling(layer, *, content_only=False):
    return any(name not in NATIVE.get(type(obj), ()) for obj in components(layer)
               if not content_only or obj is not layer.transform
               for name, _ in tracks(obj))


def map_tracks(layer, fn, fields=CHILDREN):
    def updated(obj):
        updates = {k: fn(obj, k, v) for k, v in tracks(obj)}
        return obj.model_copy(update=updates) if updates else obj

    changes = {}
    for name in fields:
        child = getattr(layer, name)
        if isinstance(child, list):
            items = [updated(item) for item in child]
            if any(a is not b for a, b in zip(items, child)):
                changes[name] = items
        elif child is not None:
            result = updated(child)
            if result is not child:
                changes[name] = result
    result = updated(layer)
    return result.model_copy(update=changes) if changes else result


def sample_content(layer, t):
    def sample(obj, name, track):
        if name in NATIVE.get(type(obj), ()):
            return track
        value = value_at(track, t)
        if name in ("width", "fontSize", "lineHeight"):
            return max(0.001, value)
        if name == "opacity":
            return max(0, min(1, value))
        if name == "dash":
            return [max(0.001, x) for x in value]
        return value

    result = map_tracks(layer, sample, ("masks", "stroke", "shimmer"))
    if isinstance(layer.fill, Keys) and layer.sourceInk:
        result = result.model_copy(update={"sourceInk": None})
    return result


def animation_end(layer):
    """None means time-dependent content without a provable last change."""
    if layer.type in {"video", "precomp"} or layer.textAnimator:
        return None
    end = layer.start
    for obj in components(layer):
        for _, curve in tracks(obj):
            if curve.loop:
                return None
            end = max(end, curve.k[-1].t)
    return end


def source_time(layer, t, duration, rate):
    start = layer.mediaStart
    if layer.playbackRate < 0 and not start and duration:
        start = max(0, duration - 1 / rate)
    seconds = (value_at(layer.timeRemap, t) if layer.timeRemap else
               start + (t - layer.start + layer.reverseTrim) * layer.playbackRate)
    if duration and layer.loop:
        local = seconds % duration
        return 0.0 if duration - local <= CUT_EPSILON else local
    if duration and (layer.type == "video" or layer.timeRemap or layer.mediaStart or layer.playbackRate != 1):
        seconds = min(seconds, duration - 1 / rate)
    return max(0, seconds)
