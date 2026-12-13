"""Portable 2D layer filters and clipped fill overlays."""

import math

import skia

from motionforge.core.easing import value_at


def sample_effect(effect, t):
    fields = {name: value_at(track, t) for name, track in effect.tracks.items()}
    # Elastic/cubic overshoot can take a valid key outside the filter's domain.
    for name, minimum in (("blur", 0), ("radius", 0), ("saturation", -1)):
        if name in fields:
            fields[name] = max(minimum, fields[name])
    if "opacity" in fields:
        fields["opacity"] = min(1, max(0, fields["opacity"]))
    return effect.model_copy(update=fields)


def color(value, opacity=1.0):
    packed = bytes.fromhex(value[1:])
    r, g, b = packed[:3]
    alpha = packed[3] if len(packed) == 4 else 255
    return skia.ColorSetARGB(round(min(1, max(0, opacity)) * alpha), r, g, b)


def hue_saturation(hue, saturation):
    # Rotate the chroma components in YIQ, keeping luma fixed.
    import numpy as np

    rgb_yiq = np.asarray([[.299, .587, .114], [.596, -.275, -.321], [.212, -.523, .311]])
    angle = math.radians(hue)
    c, s = math.cos(angle) * (1 + saturation), math.sin(angle) * (1 + saturation)
    matrix = np.linalg.solve(rgb_yiq, np.asarray([[1, 0, 0], [0, c, -s], [0, s, c]]) @ rgb_yiq)
    return skia.ColorFilters.Matrix([*[item for row in matrix for item in (*row, 0, 0)], 0, 0, 0, 1, 0])


def image_filter(effects):
    image = None
    for effect in effects:
        radius = effect.radius if effect.radius is not None else effect.blur
        sigma = radius / 2
        if effect.type == "blur" and sigma:
            image = skia.ImageFilters.Blur(sigma, sigma, skia.TileMode.kDecal, image)
        elif effect.type in {"drop_shadow", "shadow", "glow"} and effect.opacity:
            angle = math.radians(effect.angle)
            distance = 0 if effect.type == "glow" else effect.distance
            image = skia.ImageFilters.DropShadow(math.cos(angle) * distance, math.sin(angle) * distance,
                                                  sigma, sigma, color(effect.color, effect.opacity), image)
        elif effect.type == "hue_saturation":
            image = skia.ImageFilters.ColorFilter(hue_saturation(effect.hue, effect.saturation), image)
    return image


def overlay(canvas, effect):
    if effect.type == "tint":
        canvas.drawPaint(skia.Paint(Color=color(effect.color, effect.opacity), BlendMode=skia.BlendMode.kSrcATop))
    elif effect.type == "ramp":
        shader = skia.GradientShader.MakeLinear([skia.Point(*effect.start), skia.Point(*effect.end)],
                                                [color(effect.color, effect.opacity), color(effect.color2, effect.opacity)])
        if shader is not None:
            canvas.drawPaint(skia.Paint(Shader=shader, BlendMode=skia.BlendMode.kSrcATop))
