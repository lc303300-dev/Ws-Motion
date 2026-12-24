"""Composite a whole layer, including its masks and filters, against the stack below it."""
import threading
from contextlib import contextmanager
from functools import lru_cache

import cv2
import numpy as np
import skia

_scratch_local = threading.local()


def _blend_scratch(width, height):
    cache = getattr(_scratch_local, "blend", None)
    if cache is None:
        cache = {}
        _scratch_local.blend = cache
    key = (width, height)
    surface = cache.get(key)
    if surface is None:
        info = skia.ImageInfo.Make(width, height, skia.kBGRA_8888_ColorType, skia.kPremul_AlphaType)
        surface = skia.Surface.MakeRaster(info)
        if len(cache) >= 4:
            cache.clear()
        cache[key] = surface
    surface.getCanvas().clear(skia.ColorTRANSPARENT)
    return surface


_NATIVE = {
    "multiply": "Multiply", "screen": "Screen", "overlay": "Overlay", "darken": "Darken",
    "lighten": "Lighten", "color-dodge": "ColorDodge", "color-burn": "ColorBurn",
    "hard-light": "HardLight", "soft-light": "SoftLight", "difference": "Difference",
    "exclusion": "Exclusion", "hue": "Hue", "saturation": "Saturation", "color": "Color",
    "luminosity": "Luminosity", "stencil-alpha": "DstIn", "stencil-luma": "DstIn",
    "silhouette-alpha": "DstOut", "silhouette-luma": "DstOut",
}
# Skia's Plus adds both alphas. AE's additive colour modes use source-over coverage.
_CHANNELS = {
    "add": "b+s", "linear-dodge": "b+s", "linear-burn": "b+s-1",
    "linear-light": "b+2*s-1", "subtract": "b-s", "divide": "b/max(s,0.00001)",
    "pin-light": "max(2*s-1,min(b,2*s))",
    "vivid-light": "mix(1-(1-b)/max(2*s,0.00001),b/max(2-2*s,0.00001),step(0.5,s))",
    "hard-mix": "step(1-s,b)",
    "lighter-color": "sum(s)>sum(b) ? s : b", "darker-color": "sum(s)<sum(b) ? s : b",
    "classic-color-dodge": "b/max(1-s,0.00001)", "classic-color-burn": "1-(1-b)/max(s,0.00001)",
    "classic-difference": "abs(b-s)",
}


@lru_cache(maxsize=32)
def _shader(mode):
    header = """
        uniform shader foreground;
        uniform shader background;
        float sum(float3 c) { return c.r+c.g+c.b; }
        half4 main(float2 p) {
            float4 src = foreground.eval(p), dst = background.eval(p);
            float3 s = src.rgb / max(src.a, 0.00001);
            float3 b = dst.rgb / max(dst.a, 0.00001);
    """
    if mode in ("dissolve", "dancing-dissolve"):
        return skia.RuntimeEffect.MakeForShader("uniform float seed;" + header + """
            float noise = fract(52.982 * fract(dot(p, float2(0.06711, 0.005838)) + seed));
            return noise < src.a ? half4(s, 1) : half4(dst);
        }""")
    return skia.RuntimeEffect.MakeForShader(header + """
            float3 mixed = clamp(""" + _CHANNELS[mode] + """,0,1);
            float3 rgb = (1-src.a)*dst.rgb + (1-dst.a)*src.rgb + (src.a*dst.a)*mixed;
            return half4(rgb, src.a + dst.a*(1-src.a));
        }""")


_FAST_OPAQUE = frozenset({
    "add", "linear-dodge", "multiply", "darken", "lighten",
    "subtract", "linear-burn", "difference", "classic-difference",
})


@contextmanager
def blend_canvas(target, mode, frame):
    count = target.getSaveCount()
    try:
        if mode == "normal":
            target.save()
            yield target
        elif mode == "screen" or mode in _FAST_OPAQUE:
            surface = target.getSurface()
            is_screen = mode == "screen"
            can_fast = (
                surface is not None
                and (is_screen or surface.imageInfo().isOpaque())
                and not target.isClipEmpty()
                and target.isClipRect()
            )
            if can_fast:
                dst_pm = skia.Pixmap()
                if surface.peekPixels(dst_pm) and dst_pm.colorType() == skia.kBGRA_8888_ColorType:
                    w, h = surface.width(), surface.height()
                    clip = target.getDeviceClipBounds()
                    x0 = max(0, clip.left())
                    y0 = max(0, clip.top())
                    x1 = min(w, clip.right())
                    y1 = min(h, clip.bottom())
                    source = _blend_scratch(w, h)
                    canvas = source.getCanvas()
                    canvas.save()
                    canvas.clipRect(skia.Rect.MakeLTRB(x0, y0, x1, y1))
                    canvas.setMatrix(target.getTotalMatrix())
                    try:
                        yield canvas
                    finally:
                        canvas.restore()
                    src_pm = skia.Pixmap()
                    if source.peekPixels(src_pm) and src_pm.colorType() == skia.kBGRA_8888_ColorType:
                        if x1 > x0 and y1 > y0:
                            dst_stride = dst_pm.rowBytes() // 4
                            src_stride = src_pm.rowBytes() // 4
                            dst_arr = np.frombuffer(dst_pm, dtype=np.uint8).reshape(h, dst_stride, 4)[y0:y1, x0:x1]
                            src_arr = np.frombuffer(src_pm, dtype=np.uint8).reshape(h, src_stride, 4)[y0:y1, x0:x1]
                            if is_screen:
                                # Overflow-free premultiplied Screen: dst + (src - dst*src/255)
                                prod = cv2.multiply(dst_arr, src_arr, scale=1.0 / 255.0)
                                cv2.add(dst_arr, cv2.subtract(src_arr, prod), dst=dst_arr)
                            else:
                                src_a = cv2.cvtColor(src_arr[:, :, 3], cv2.COLOR_GRAY2BGRA)
                                prod = cv2.multiply(dst_arr, src_a, scale=1.0 / 255.0)
                                inv_dst = cv2.subtract(dst_arr, prod)
                                if mode in ("add", "linear-dodge"):
                                    sat = cv2.add(dst_arr, src_arr)
                                    cap = cv2.add(inv_dst, src_a)
                                    cv2.min(sat, cap, dst=dst_arr)
                                elif mode == "multiply":
                                    cv2.add(inv_dst, cv2.multiply(dst_arr, src_arr, scale=1.0 / 255.0), dst=dst_arr)
                                elif mode == "darken":
                                    cv2.min(dst_arr, cv2.add(inv_dst, src_arr), dst=dst_arr)
                                elif mode == "lighten":
                                    cv2.max(dst_arr, cv2.add(inv_dst, src_arr), dst=dst_arr)
                                elif mode == "subtract":
                                    cv2.max(cv2.subtract(dst_arr, src_arr), inv_dst, dst=dst_arr)
                                elif mode == "linear-burn":
                                    cv2.max(cv2.subtract(dst_arr, cv2.subtract(src_a, src_arr)), inv_dst, dst=dst_arr)
                                elif mode in ("difference", "classic-difference"):
                                    cv2.add(inv_dst, cv2.absdiff(prod, src_arr), dst=dst_arr)
                                # COLOR_GRAY2BGRA sets channel 3 to 255, and destination is opaque.
                                dst_arr[:, :, 3] = 255
                        return
            if mode in _NATIVE:
                paint = skia.Paint(BlendMode=getattr(skia.BlendMode, "k" + _NATIVE[mode]))
                target.saveLayer(None, paint)
                yield target
            else:
                surface = target.getSurface()
                source = skia.Surface(surface.width(), surface.height())
                canvas = source.getCanvas()
                canvas.setMatrix(target.getTotalMatrix())
                yield canvas
                builder = skia.RuntimeShaderBuilder(_shader(mode))
                builder.setChild("background", surface.makeImageSnapshot().makeShader())
                builder.setChild("foreground", source.makeImageSnapshot().makeShader())
                target.save()
                target.resetMatrix()
                target.drawPaint(skia.Paint(Shader=builder.makeShader(), BlendMode=skia.BlendMode.kSrc))
        elif mode in _NATIVE:
            paint = skia.Paint(BlendMode=getattr(skia.BlendMode, "k" + _NATIVE[mode]))
            if mode.endswith("-luma"):
                paint.setColorFilter(skia.LumaColorFilter.Make())
            # Save before applying the source transform and clip. Stencils also
            # affect destination pixels outside the layer's own content bounds.
            target.saveLayer(None, paint)
            yield target
        else:
            surface = target.getSurface()
            source = skia.Surface(surface.width(), surface.height())
            canvas = source.getCanvas()
            canvas.setMatrix(target.getTotalMatrix())
            yield canvas
            builder = skia.RuntimeShaderBuilder(_shader(mode))
            builder.setChild("background", surface.makeImageSnapshot().makeShader())
            builder.setChild("foreground", source.makeImageSnapshot().makeShader())
            if mode.endswith("dissolve"):
                builder.setUniform("seed", frame * .618034 if mode == "dancing-dissolve" else 0.0)
            target.save()
            target.resetMatrix()
            target.drawPaint(skia.Paint(Shader=builder.makeShader(), BlendMode=skia.BlendMode.kSrc))
    finally:
        target.restoreToCount(count)

