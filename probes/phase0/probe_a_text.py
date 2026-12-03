"""Exercise Chinese shaping, Skia raster transforms, and the wght axis."""

import argparse
import hashlib
import json
import os
from pathlib import Path
from statistics import median
from time import perf_counter

import numpy as np
import skia
import uharfbuzz as hb
from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont


TEXT = "长安中轴｜动效编排 MotionForge 0123"
SIZE = 58
RGBA = skia.ColorType.kRGBA_8888_ColorType
STRAIGHT = skia.AlphaType.kUnpremul_AlphaType
WGHT = int.from_bytes(b"wght", "big")


def shape(data, text, weight=None):
    face = hb.Face(data)
    font = hb.Font(face)
    hb.ot_font_set_funcs(font)
    if weight is not None:
        font.set_variations({"wght": weight})
    buffer = hb.Buffer()
    buffer.add_str(text)
    buffer.guess_segment_properties()
    hb.shape(font, buffer)
    scale = SIZE / face.upem
    cursor = 0
    glyphs, points = [], []
    for info, pos in zip(buffer.glyph_infos, buffer.glyph_positions, strict=True):
        glyphs.append(info.codepoint)
        points.append(skia.Point((cursor + pos.x_offset) * scale, -pos.y_offset * scale))
        cursor += pos.x_advance
    return glyphs, points, cursor * scale


def text_blob(shaped, face):
    font = skia.Font(face, SIZE)
    font.setSubpixel(True)
    builder = skia.TextBlobBuilder()
    builder.allocRunPos(font, shaped[0], shaped[1])
    return builder.make()


def rasterize(blob, matrix=None, surface=None):
    if surface is None:
        surface = skia.Surface(1920, 1080)
    canvas = surface.getCanvas()
    canvas.clear(skia.ColorTRANSPARENT)
    canvas.save()
    canvas.translate(80, 220)
    if matrix is not None:
        canvas.concat(matrix)
    canvas.drawTextBlob(blob, 0, 0, skia.Paint(Color=skia.ColorWHITE, AntiAlias=True))
    canvas.restore()
    return surface


def pixels(surface):
    return surface.makeImageSnapshot().toarray(colorType=RGBA, alphaType=STRAIGHT)


def verified_ink(surface):
    alpha = pixels(surface)[:, :, 3]
    y, x = np.nonzero(alpha)
    return int(alpha.sum()), [int(x.min()), int(y.min()), int(x.max()) + 1, int(y.max()) + 1]


def native_clone(face, weight):
    variation = skia.FontArguments.VariationPosition
    coordinates = variation.Coordinates([variation.Coordinate(WGHT, weight)])
    position = variation(coordinates)
    arguments = skia.FontArguments().setVariationDesignPosition(position)
    clone = face.makeClone(arguments)
    if clone is None:
        raise ValueError("Skia returned no cloned face")
    position_readback = {item.axis: item.value for item in clone.getVariationDesignPosition()}
    if position_readback.get(WGHT) != weight:
        raise ValueError(f"Skia wght readback: {position_readback}, expected {weight}")
    return clone


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--font", type=Path, default=Path(os.environ["WINDIR"]) / "Fonts/NotoSansSC-VF.ttf")
    args = parser.parse_args()
    output = Path(__file__).resolve().parent / "results" / "A"
    output.mkdir(parents=True, exist_ok=True)
    font_data = args.font.read_bytes()
    digest = hashlib.sha256(font_data).hexdigest()
    with TTFont(args.font) as font:
        cmap = font.getBestCmap()
        weight_axis = next(axis for axis in font["fvar"].axes if axis.axisTag == "wght")
        expected_weights = [weight_axis.minValue, weight_axis.maxValue]
        missing = sorted({char for char in TEXT if ord(char) not in cmap})

    face = skia.Typeface.MakeFromData(skia.Data.MakeWithCopy(font_data))
    shaped = shape(font_data, TEXT)
    if face is None or missing or 0 in shaped[0] or shaped[2] <= 0:
        raise RuntimeError(f"Chinese shaping failed. Missing characters: {missing}")
    blob = text_blob(shaped, face)
    matrix = skia.Matrix.MakeAll(1.28, 0.28, 0, -0.14, 0.80, 0, 0, 0, 1)
    points = matrix.mapPoints([skia.Point(100, 50)])[0]
    plain_ink, plain_bounds = verified_ink(rasterize(blob))
    affine = rasterize(blob, matrix)
    affine_ink, affine_bounds = verified_ink(affine)
    affine.makeImageSnapshot().save(str(output / "affine.png"), skia.kPNG)
    same_pixels = np.array_equal(pixels(affine), pixels(rasterize(blob, matrix)))

    render_ms, full_ms = [], []
    source_info = skia.ImageInfo.Make(1920, 1080, RGBA, skia.AlphaType.kPremul_AlphaType)
    target_info = skia.ImageInfo.Make(1920, 1080, RGBA, STRAIGHT)
    surface = skia.Surface.MakeRaster(source_info)
    buffer = bytearray(1920 * 1080 * 4)
    for index in range(110):
        start = perf_counter()
        rasterize(blob, matrix, surface)
        drawn = perf_counter()
        if not surface.readPixels(target_info, buffer, 1920 * 4):
            raise RuntimeError("Skia RGBA readPixels failed")
        end = perf_counter()
        if index >= 10:
            render_ms.append((drawn - start) * 1000)
            full_ms.append((end - start) * 1000)

    weight_tests = []
    native_error = None
    try:
        for weight in expected_weights:
            weighted_face = native_clone(face, weight)
            weighted_shape = shape(font_data, TEXT, weight)
            ink, _ = verified_ink(rasterize(text_blob(weighted_shape, weighted_face)))
            weight_tests.append({"wght": weight, "ink_alpha_sum": ink, "advance_px": weighted_shape[2]})
        if weight_tests[1]["ink_alpha_sum"] <= weight_tests[0]["ink_alpha_sum"] * 1.2:
            raise ValueError("Native clone readback succeeded but the expected raster weight change did not")
    except (AttributeError, RuntimeError, TypeError, ValueError) as error:
        native_error = str(error)
        weight_tests = []
        for weight in expected_weights:
            path = output / f"{digest}-{weight:g}.ttf"
            if not path.exists():
                with TTFont(args.font) as font:
                    instantiateVariableFont(font, {"wght": weight}, inplace=True).save(path)
            static_data = path.read_bytes()
            weighted_face = skia.Typeface.MakeFromData(skia.Data.MakeWithCopy(static_data))
            weighted_shape = shape(static_data, TEXT)
            ink, _ = verified_ink(rasterize(text_blob(weighted_shape, weighted_face)))
            weight_tests.append({"wght": weight, "ink_alpha_sum": ink, "advance_px": weighted_shape[2]})

    readback_matches = np.array_equal(np.frombuffer(buffer, np.uint8).reshape(1080, 1920, 4), pixels(affine))
    passed = (plain_bounds != affine_bounds and affine_ink > 0 and plain_ink > 0 and same_pixels and readback_matches
              and abs(points.x() - 142) < 0.001 and abs(points.y() - 26) < 0.001
              and weight_tests[1]["ink_alpha_sum"] > weight_tests[0]["ink_alpha_sum"] * 1.2)
    report = {"passed": passed, "font": str(args.font), "font_sha256": digest, "family": face.getFamilyName(),
              "text": TEXT, "glyphs": len(shaped[0]), "missing_characters": missing, "advance_px": shaped[2],
              "plain_bounds_px": plain_bounds, "affine_bounds_px": affine_bounds, "affine_point_px": list(points),
              "identical_repeat_rgba": same_pixels, "read_pixels_matches_snapshot": readback_matches,
              "draw_median_ms": median(render_ms),
              "draw_p95_ms": float(np.percentile(render_ms, 95)), "draw_and_rgba_median_ms": median(full_ms),
              "draw_and_rgba_p95_ms": float(np.percentile(full_ms, 95)),
              "vf_strategy": "native_clone" if native_error is None else "cached_static_instance",
              "native_error": native_error, "wght_tests": weight_tests}
    raw = json.dumps(report, ensure_ascii=False, indent=2)
    (output / "metrics.json").write_text(raw + "\n", encoding="utf-8")
    print(raw)
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
