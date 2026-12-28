"""Editable source clocks for native video and precomposition layers."""

import math

from py_aep.binary.composition_chunks import frame_grid, layer_timebase

from motionforge.ae.native import apply_track
from motionforge.core.timebase import CUT_EPSILON, frame_count


def layer_span(layer, entry, fps):
    """Keep both half-open cuts on the intended side of AE's frame samples."""
    comp, step = frame_grid(fps)
    ticks = layer_timebase(comp, layer.stretch / 100)

    def cut(frame, *, out=False):
        # Slow motion has its own tick grid. Rounding 20/24 s to the
        # nearest 1/32767 s can put the out point *after* frame 20.
        first = frame_count(frame / fps, fps)
        previous = (first - 1) * step * ticks // comp
        latest = first * step * ticks // comp
        # A stretched layer's relative duration can land between ticks even
        # when its composition out point is integral. Leave a one-tick margin
        # for AE's second rounding step, only on non-exact speed ratios.
        if out and abs(layer.stretch * entry.get("rate", 1) - 100) > 1e-8 and layer.stretch != 100:
            latest -= 1
        nearest = round(frame * step * ticks / comp)
        return max(previous + 1, min(latest, nearest)) / ticks

    layer.in_point = cut(entry["inF"])
    layer.out_point = cut(entry["outF"], out=True)


def _safe_stretch(entry, fps, source_fps, first, media_start, stretch):
    """Use the simple stretch control only if AE rounding keeps the same frames."""
    if not .01 <= stretch <= 99:
        return False
    fixed = math.floor(stretch * 65536 + .5) / 65536
    if abs(stretch - fixed) < 1e-13:
        return True
    if (entry["t"] != "video" or not source_fps or media_start
            or first != round(first) or fps != round(fps)):
        return False
    # A short, frame-aligned cut may never reach a source boundary where
    # 16.16 rounding matters. Check each sample, excluding the out point.
    count = frame_count((entry["outF"] - first) / fps, fps)
    if count > 4096:
        return False
    tick = 1 / layer_timebase(frame_grid(fps)[0], fixed)
    for i in range(1, count):
        seconds = i / fps
        source = seconds / stretch * source_fps
        drift = (abs(seconds / stretch - seconds / fixed) + tick / fixed) * source_fps
        if abs(source - round(source)) <= drift:
            return False
    return True


def source_timing(layer, entry, fps, duration, source_fps=None):
    rate = entry.get("rate", 1)
    media_start = entry.get("mediaStart", 0.0) + entry.get("reverseTrim", 0) * rate
    first = entry.get("startF", entry["inF"])
    length = (entry["outF"] - first) / fps
    # AE evaluates stretch as fixed-point. E.g. 1.5x is rounded up to
    # 0.66667, selecting the preceding frame at exact source boundaries.
    stretch = 1 / rate if rate > 0 else 0
    hold = (duration and (entry["t"] == "video" or media_start or rate != 1)
            and media_start + length * rate > duration + 1e-6)
    if (not (entry.get("timeRemap") or entry.get("loop") or media_start < 0 or hold)
            and _safe_stretch(entry, fps, source_fps, first, media_start, stretch)):
        if rate != 1:
            # In/out points are stored in layer time. Use the very same
            # quantized factor that AE applies when mapping them back.
            stretch = math.floor(stretch * 65536 + .5) / 65536
            layer.stretch = 100 * stretch
        # Do not round the layer start past the desired source frame.
        ticks = layer_timebase(frame_grid(fps)[0], stretch)
        seconds = first / fps - media_start * stretch
        layer.start_time = math.floor(seconds * ticks + 1e-7) / ticks
        return
    _remap(layer, entry, fps, duration, source_fps)


def _remap(layer, entry, fps, source_duration, source_fps=None):
    rate = entry.get("rate", 1)
    src_fps = source_fps or fps
    end_t = max(0.0, (source_duration or 0.0) - 1.0 / src_fps)
    layer.start_time = 0
    layer.time_remap_enabled = True
    prop = layer.property("ADBE Time Remapping")
    prop.remove_all_keys()
    loop = entry.get("loop") and source_duration
    prefix = "var m = value;\n"
    if remap := entry.get("timeRemap"):
        if loop:
            # Time Remap clamps values to the duration before running the
            # expression. Keep the unwrapped, editable curve on a slider.
            prop.set_value_at_time(0, 0)
            prefix = 'var m = value + effect("MotionForge Source Seconds")(1);\n'
            apply_track(_slider(layer, "MotionForge Source Seconds"), remap, fps)
        else:
            apply_track(prop, remap, fps)
    else:
        start = entry["inF"]
        media = entry.get("mediaStart", 0.0)
        if rate < 0 and not media:
            media = end_t
        media += entry.get("reverseTrim", 0) * rate
        # Place keys on composition frames and keep fractional trims in their
        # values. The out point is exclusive and can be past the source end.
        first = frame_count(start / fps, fps)
        last = max(first, frame_count(entry["outF"] / fps, fps) - 1) if rate else first
        if loop:
            prop.set_value_at_time(first / fps, (media + (first - start) * rate / fps) % source_duration)
            _slider(layer, "MotionForge Loop Rate").value = rate
            prefix = 'var m = value + (time - key(1).time) * effect("MotionForge Loop Rate")(1);\n'
        else:
            frames = {first, last}
            # A key on each side of a hold avoids slowing down the entire clip.
            if rate:
                for limit in (0, end_t):
                    boundary = start + (limit - media) * fps / rate
                    if first < boundary < last:
                        frames.update((math.floor(boundary), math.ceil(boundary)))
            for frame in sorted(frames):
                value = media + (frame - start) * rate / fps
                if source_duration:
                    value = min(end_t, value)
                prop.set_value_at_time(frame / fps, max(0.0, value))
    if source_duration:
        clock = (f"Math.max(0, m - Math.floor((m + {CUT_EPSILON}) / {source_duration}) * {source_duration})"
                 if loop else f"Math.max(0, Math.min(m, {end_t}))")
        if entry["t"] == "comp":
            ticks = frame_grid(src_fps)[0]
            clock = f"Math.ceil(({clock}) * {ticks} - 1e-7) / {ticks}"
            if loop:
                clock = f"Math.min({source_duration} - 1/{ticks}, {clock})"
        prop.expression = prefix + clock + ";"


def _slider(layer, name):
    effect = layer.effects.add_property("ADBE Slider Control")
    effect.name = name
    return effect.property("ADBE Slider Control-0001")
