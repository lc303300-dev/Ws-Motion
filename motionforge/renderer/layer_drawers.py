"""Draw layer content in local coordinates."""

import math
from dataclasses import replace
from itertools import groupby

import skia

from motionforge.core.easing import ease_value, value_at
from motionforge.core.paths import skia_path, trimmed_path
from motionforge.core.text_shaper import blob_for, ink_bounds
from motionforge.renderer.fx import color


SAMPLING = (skia.SamplingOptions(skia.FilterMode.kLinear, skia.MipmapMode.kLinear)
            if hasattr(skia, "MipmapMode") else skia.SamplingOptions(skia.FilterMode.kLinear))
CAPS = {"butt": skia.Paint.kButt_Cap, "round": skia.Paint.kRound_Cap, "square": skia.Paint.kSquare_Cap}
JOINS = {"miter": skia.Paint.kMiter_Join, "round": skia.Paint.kRound_Join, "bevel": skia.Paint.kBevel_Join}


def draw_media(canvas, image, width, height, fit, *, sampling=SAMPLING, paint=None):
    iw, ih = image.width(), image.height()
    if width == iw and height == ih:
        if paint is None:
            canvas.drawImage(image, 0, 0)
        else:
            canvas.drawImage(image, 0, 0, sampling, paint)
        return
    dst = skia.Rect.MakeWH(width, height)
    src = skia.Rect.MakeWH(iw, ih)
    if fit == "cover":
        scale = max(width / iw, height / ih)
        crop_width, crop_height = width / scale, height / scale
        src = skia.Rect.MakeXYWH((iw - crop_width) / 2, (ih - crop_height) / 2, crop_width, crop_height)
    elif fit == "contain":
        scale = min(width / iw, height / ih)
        sw, sh = iw * scale, ih * scale
        dst = skia.Rect.MakeXYWH((width - sw) / 2, (height - sh) / 2, sw, sh)
    canvas.drawImageRect(image, src, dst, sampling, paint)


def draw_shape(canvas, layer, t):
    path = skia_path(layer.path, layer.fillRule)
    if layer.trim:
        start, end = (min(1, max(0, value_at(val, t) / 100)) for val in (layer.trim.start, layer.trim.end))
        path = trimmed_path(path, start, end, value_at(layer.trim.offset, t) / 360)
    if layer.fill:
        canvas.drawPath(path, skia.Paint(Color=color(layer.fill), AntiAlias=True))
    stroke = layer.stroke
    if stroke:
        paint = skia.Paint(Color=color(stroke.color), AntiAlias=True, Style=skia.Paint.kStroke_Style,
                           StrokeWidth=stroke.width, StrokeCap=CAPS[stroke.cap], StrokeJoin=JOINS[stroke.join])
        if stroke.dash:
            dashes = stroke.dash if len(stroke.dash) % 2 == 0 else stroke.dash * 2
            paint.setPathEffect(skia.DashPathEffect.Make(dashes, stroke.dashOffset))
        canvas.drawPath(path, paint)


def shimmer_shader(layer, layout, t):
    effect = layer.shimmer
    if not effect or not effect.enabled or effect.opacity <= 0:
        return None
    l, top, r, bottom = layout.bounds
    angle = math.radians(effect.angle)
    direction = math.cos(angle), math.sin(angle)
    projections = [x * direction[0] + y * direction[1] for x in (l, r) for y in (top, bottom)]
    start, end = min(projections), max(projections)
    progress = value_at(effect.progress, t)
    if progress <= 0 or progress >= 1:
        return None
    middle = start - effect.width / 2 + (end - start + effect.width) * progress
    ends = (middle - effect.width / 2, middle + effect.width / 2)
    fade = color(effect.color, 0)
    return skia.GradientShader.MakeLinear([skia.Point(a * direction[0], a * direction[1]) for a in ends],
                                           [fade, color(effect.color, effect.opacity), fade], [0, .5, 1])


def draw_text(canvas, layer, layout, t):
    if layout.blob is None:
        return
    canvas.scale(*layer.glyphScale)
    animator = layer.textAnimator
    shader = shimmer_shader(layer, layout, t)
    fill = color(layer.fill or "#FFFFFF")

    def draw(blob, opacity):
        paint = skia.Paint(Color=fill, AntiAlias=True)
        paint.setAlphaf(paint.getAlphaf() * opacity)
        canvas.drawTextBlob(blob, 0, 0, paint)
        if shader is not None:
            canvas.drawTextBlob(blob, 0, 0, skia.Paint(Shader=shader, Alphaf=opacity, AntiAlias=True))

    if animator is None or t >= layer.start + animator.start + animator.duration + animator.stagger * max(
            glyph.block for glyph in layout.glyphs):
        draw(layout.blob, 1.0)
        return
    for block, group in groupby(layout.glyphs, key=lambda glyph: glyph.block):
        since = t - layer.start - animator.start - block * animator.stagger
        remainder = 1 - ease_value(animator.ease, since / animator.duration)
        opacity = min(1, max(0, 1 - (1 - animator.initial.opacity / 100) * remainder))
        if opacity > 0:
            glyphs = [replace(glyph, x=glyph.x + animator.initial.x * remainder,
                              y=glyph.y + animator.initial.y * remainder) for glyph in group]
            initial = animator.initial
            if initial.rotation or initial.scale != (100, 100):
                left, _, right, _ = ink_bounds(glyphs)
                x, y = (left + right) / 2, glyphs[0].y
                canvas.save()
                canvas.translate(x, y)
                canvas.rotate(initial.rotation * remainder)
                canvas.scale(*(1 + (s / 100 - 1) * remainder for s in initial.scale))
                canvas.translate(-x, -y)
                draw(blob_for(glyphs), opacity)
                canvas.restore()
            else:
                draw(blob_for(glyphs), opacity)
