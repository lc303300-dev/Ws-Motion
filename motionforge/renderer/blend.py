"""Composite a whole layer, including its masks and filters, against the stack below it."""
from contextlib import contextmanager
from functools import lru_cache

import skia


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


@contextmanager
def blend_canvas(target, mode, frame):
    count = target.getSaveCount()
    try:
        if mode == "normal":
            target.save()
            yield target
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

