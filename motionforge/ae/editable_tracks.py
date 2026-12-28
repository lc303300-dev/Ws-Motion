"""Turn changes to layer contents into AE property keys, never movie frames."""

import math

from motionforge.ae.spec2ae import geometry, native_masks, rgba, track
from motionforge.core.animation import map_tracks, sample_content, tracks
from motionforge.core.easing import value_at
from motionforge.schema.project import Effect, Keys


def initial(layer):
    def first(obj, name, curve):
        if isinstance(obj, Effect) and name in {"color", "color2", "start", "end"}:
            return value_at(curve, layer.start)
        return curve

    return map_tracks(sample_content(layer, layer.start), first, ("effects",))


def set_loop_duration(record, duration):
    if isinstance(record, dict):
        if "k" in record and isinstance(record.get("loop"), list):
            record["duration"] = duration
        else:
            for item in record.values():
                set_loop_duration(item, duration)
    elif isinstance(record, list) and record and isinstance(record[0], dict):
        for item in record:
            set_loop_duration(item, duration)


def animated_content(entry, layer, fps, duration, text_record):
    def sampled(fn, *sources):
        curves = [v for v in sources if isinstance(v, Keys)]
        start = max(layer.start, min(v.k[0].t for v in curves))
        end = min(layer.out or duration, max(duration if v.loop else v.k[-1].t for v in curves))
        if end <= start:
            return {"v": fn(layer.start)}
        frames = {start * fps, end * fps}
        frames.update(range(math.ceil(start * fps), math.ceil(end * fps)))
        frames.update(key.t * fps for curve in curves for key in curve.k if start < key.t < end)
        result = []
        for frame in sorted(frames):
            if result and frame - result[-1][0] < 1e-6:
                continue
            value = fn(frame / fps)
            if len(result) >= 2 and result[-2][1] == result[-1][1] == value:
                result.pop()
            result.append([frame, value])
        return {"k": result}

    def paint(curve):
        return sampled(lambda t: rgba(value_at(curve, t)), curve)

    if layer.type == "solid" and isinstance(layer.fill, Keys):
        w, h = entry["size"]["v"]
        struct, flat = geometry(f"M0 0 H{w} V{h} H0 Z")
        entry.update(t="vsvg", items=[{"name": entry["label"], "struct": struct,
                                       "geom": {"v": flat}, "fr": 1, "fill": paint(layer.fill)}])
    if layer.type == "shape":
        item = entry["items"][0]
        if isinstance(layer.path, Keys):
            item["geometryKeys"] = sampled(lambda t: geometry(value_at(layer.path, t)), layer.path)
        if isinstance(layer.fill, Keys):
            item["fill"] = paint(layer.fill)
        if stroke := layer.stroke:
            if isinstance(stroke.color, Keys):
                item["stroke"] = paint(stroke.color)
            item["sw"] = track(stroke.width, fps)
            if dash := item.get("dash"):
                dash["offset"] = track(stroke.dashOffset, fps)
                if isinstance(stroke.dash, Keys):
                    dash["lengths"] = sampled(lambda t: value_at(stroke.dash, t), stroke.dash)
    if layer.type == "text":
        font_size, spacing, height = layer.fontSize, layer.letterSpacing, layer.lineHeight
        controls = {}
        if isinstance(font_size, Keys):
            controls["FontSize"] = track(font_size, fps)
        if isinstance(spacing, Keys) or isinstance(font_size, Keys):
            controls["Tracking"] = sampled(
                lambda t: [round(1000 * value_at(spacing, t) / max(.001, value_at(font_size, t)))], spacing, font_size)
        if isinstance(height, Keys) or isinstance(font_size, Keys):
            controls["Leading"] = sampled(
                lambda t: [value_at(height, t) * value_at(font_size, t)], height, font_size)
        if isinstance(layer.fill, Keys):
            controls["FillColor"] = paint(layer.fill)
            entry["doc0"]["alpha"] = 1
            entry["op"] = sampled(lambda t: [value_at(layer.transform.opacity, t) * rgba(value_at(layer.fill, t))[3]],
                                  layer.fill, layer.transform.opacity)
        if controls:
            entry["textControls"] = controls
        if layer.shimmer and layer.shimmer.enabled:
            curves = [v for name, v in tracks(layer.shimmer) if name != "progress"]
            if curves:
                def shine(t):
                    current = sample_content(layer, t)
                    current = current.model_copy(update={"shimmer": current.shimmer.model_copy(
                        update={"progress": value_at(layer.shimmer.progress, t)})})
                    spec = text_record(current)["shimmer"]
                    return [spec["w"], spec["angle"], *spec["peak"], spec["cx"]["v"][0], spec["cy"]["v"][0]]
                entry["shimmer"]["controls"] = sampled(shine, *curves, layer.shimmer.progress)
    if any(isinstance(mask.path, Keys) for mask in layer.masks):
        def masks(t):
            return native_masks([m.model_copy(update={"path": value_at(m.path, t)}) for m in layer.masks])
        entry["maskKeys"] = sampled(masks, *(m.path for m in layer.masks))
    ordered = sorted(layer.effects, key=lambda e: e.type not in {"tint", "ramp"})
    for effect, record in zip(ordered, entry["motionEffects"], strict=True):
        if isinstance(effect.color, Keys):
            record["colorTrack"] = paint(effect.color)
            record["opacity"] = sampled(lambda t: [value_at(effect.opacity, t) * rgba(value_at(effect.color, t))[3]],
                                        effect.color, effect.opacity)
        if effect.type == "ramp":
            if isinstance(effect.color2, Keys):
                record["colorTrack2"] = paint(effect.color2)
            for name in ("start", "end"):
                vector = getattr(effect, name)
                if isinstance(vector, Keys):
                    record[name + "Track"] = track(vector, fps, (1, 1), scalar=False)
