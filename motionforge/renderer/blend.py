"""Composite a whole layer, including its masks and filters, against the stack below it."""
import threading
from contextlib import contextmanager
from functools import lru_cache

import cv2
import numpy as np
import skia

_scratch_local = threading.local()


@contextmanager
def _blend_scratch(width, height):
    """Borrow, never alias, a surface while drawing nested blended groups."""
    cache = getattr(_scratch_local, "blend", None)
    if cache is None:
        cache = {}
        _scratch_local.blend = cache
    key = (width, height)
    surface = cache.pop(key, None)
    if surface is None:
        info = skia.ImageInfo.Make(width, height, skia.kBGRA_8888_ColorType, skia.kPremul_AlphaType)
        surface = skia.Surface.MakeRaster(info)
    surface.getCanvas().clear(skia.ColorTRANSPARENT)
    yield surface
    # No surface in use is in the pool. Failed draws are discarded.
    if width * height * 4 <= 48 * 1024**2:
        cache[key] = surface
        while len(cache) > 4 or sum(w*h*4 for w, h in cache) > 48 * 1024**2:
            cache.pop(next(iter(cache)))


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


def at_base_layer(canvas):
    """SkCanvas.peekPixels always returns the base, including inside saveLayer."""
    top = canvas.accessTopLayerPixels()
    base = skia.Pixmap()
    if top is None or not canvas.peekPixels(base):
        return False
    # skia-python exposes the top buffer with width first. Compare addresses
    # only, never interpret its dimensions or use it for pixel operations.
    return np.asarray(top).ctypes.data == np.asarray(base).ctypes.data


@lru_cache(maxsize=64)
def _opacity_table(alpha):
    # Skia scales premultiplied bytes with the integer (alpha+1)/256.
    return ((np.arange(256, dtype=np.uint16) * (alpha + 1)) >> 8).astype(np.uint8)


def screen_plate(dst_arr, pixels, opacity):
    """Blend a disposable, full-canvas opaque plate without a second saveLayer."""
    if opacity < .999999:
        alpha = skia.Paint(Alphaf=opacity).getAlpha()
        cv2.LUT(pixels, _opacity_table(alpha), dst=pixels)
    _composite(dst_arr, pixels, "screen")


def _composite(dst_arr, src_arr, mode):
    # A masked highlight can cover just a few pixels of a large scratch
    # surface. Bound the actual premultiplied ink after masks and filters,
    # so blur tails are included and transparent pixels remain untouched.
    alpha = None
    if mode != "screen" and src_arr.shape[0] * src_arr.shape[1] >= 65536:
        alpha = cv2.extractChannel(src_arr, 3)
        x, y, w, h = cv2.boundingRect(alpha)
        if not w or not h:
            return
        dst_arr = dst_arr[y:y+h, x:x+w]
        src_arr = src_arr[y:y+h, x:x+w]
        alpha = alpha[y:y+h, x:x+w]
    if mode == "screen":
        # Overflow-free premultiplied Screen: dst + (src - dst*src/255)
        prod = cv2.multiply(dst_arr, src_arr, scale=1.0 / 255.0)
        cv2.subtract(src_arr, prod, dst=prod)
        cv2.add(dst_arr, prod, dst=dst_arr)
    else:
        src_a = cv2.cvtColor(alpha if alpha is not None else src_arr[:, :, 3], cv2.COLOR_GRAY2BGRA)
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


@contextmanager
def blend_canvas(target, mode, frame):
    count = target.getSaveCount()
    try:
        if mode == "normal":
            target.save()
            yield target
            return
        surface = target.getSurface()
        direct = (surface is not None
                  and (mode == "screen" or mode in _FAST_OPAQUE and surface.imageInfo().isOpaque())
                  and surface.imageInfo().colorType() == skia.kBGRA_8888_ColorType
                  and not target.isClipEmpty() and target.isClipRect() and at_base_layer(target))
        if not direct and mode in _NATIVE:
            paint = skia.Paint(BlendMode=getattr(skia.BlendMode, "k" + _NATIVE[mode]))
            if mode.endswith("-luma"):
                paint.setColorFilter(skia.LumaColorFilter.Make())
            # Stencils also affect destination pixels outside the content bounds.
            target.saveLayer(None, paint)
            yield target
            return
        w, h = surface.width(), surface.height()
        clip = target.getDeviceClipBounds()
        with _blend_scratch(w, h) as source:
            canvas = source.getCanvas()
            canvas.save()
            if direct:
                canvas.clipRect(skia.Rect.MakeLTRB(clip.left(), clip.top(), clip.right(), clip.bottom()))
            canvas.setMatrix(target.getTotalMatrix())
            yield canvas
            canvas.restoreToCount(1)
            if direct:
                # Detach any image snapshots before writing through a borrowed view.
                surface.notifyContentWillChange(skia.Surface.kRetain_ContentChangeMode)
                dst, src = skia.Pixmap(), skia.Pixmap()
                if not surface.peekPixels(dst) or not source.peekPixels(src):
                    raise RuntimeError("无法访问混合图层画布。")
                rows = slice(max(0, clip.top()), min(h, clip.bottom()))
                cols = slice(max(0, clip.left()), min(w, clip.right()))
                _composite(np.asarray(dst)[rows, cols], np.asarray(src)[rows, cols], mode)
                return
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

