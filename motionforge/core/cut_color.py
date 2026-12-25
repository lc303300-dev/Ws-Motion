"""One RGB cube for both GPU scrubbing and the full-resolution renderer."""
from collections import OrderedDict
from functools import lru_cache
from threading import Lock

import cv2
import numpy as np
import skia
from PIL import Image, ImageFilter

from motionforge.schema.project import ClipGrade, resolve_asset

SIZE = 33


def original(root, asset):
    if not asset.sourceKey:
        return resolve_asset(root, asset.src)
    from motionforge.studio.source_library import files
    item = files(root / "spec.json").get(asset.sourceKey)
    if not item or item[2] != "video":
        raise ValueError(f"原片离线，请恢复源素材目录 {asset.sourceKey}")
    return item[0]


def cube_path(root, name):
    path = resolve_asset(root, name)
    if path.suffix.lower() != ".cube" or path.stat().st_size > 32_000_000:
        raise ValueError("需要 2–65 阶 .cube 文件")
    return path, path.stat().st_mtime_ns


@lru_cache(maxsize=12)
def read_cube(path, stamp):
    size = 0
    rows = []
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        parts = line.partition("#")[0].split()
        if not parts or parts[0] == "TITLE":
            continue
        if parts[0] == "LUT_3D_SIZE":
            size = int(parts[1])
            if not 2 <= size <= 65:
                raise ValueError("仅支持 2–65 阶 3D LUT")
        elif parts[0] in ("DOMAIN_MIN", "DOMAIN_MAX"):
            if list(map(float, parts[1:])) != [float(parts[0] == "DOMAIN_MAX")] * 3:
                raise ValueError("仅支持 0–1 LUT 输入范围")
        elif size and len(parts) == 3 and len(rows) < size**3:
            rows.append(tuple(map(float, parts)))
        else:
            raise ValueError(f"LUT 格式无效 {path.name}")
    if not size or len(rows) != size**3 or not np.isfinite(rows).all():
        raise ValueError(f"LUT 数据不完整 {path.name}")
    return np.asarray(rows, dtype=np.float32).reshape(size, size, size, 3)


def lookup(table, rgb):
    coords = rgb.clip(0, 1)[:, ::-1] * (len(table) - 1)
    low = np.minimum(coords.astype(int), len(table) - 2)
    fraction = coords - low
    out = np.zeros_like(rgb)
    for corner in np.ndindex(2, 2, 2):
        weight = np.where(corner, fraction, 1 - fraction).prod(axis=1)
        out += table[tuple((low + corner).T)] * weight[:, None]
    return out


@lru_cache(maxsize=64)
def build(input_key, values, look_key, amount, input_amount=1):
    rgb = np.indices((SIZE,)*3, dtype=np.float32)[::-1].reshape(3, -1).T / (SIZE-1)
    if input_key:
        rgb = rgb*(1-input_amount) + lookup(read_cube(*input_key), rgb)*input_amount
    exp, contrast, saturation, temp, tint, high, low = values
    rgb *= 2 ** exp
    rgb += np.array([temp*.0015+tint*.0005, -tint*.001, -temp*.0015+tint*.0005])
    y = np.sum(rgb * [.2126,.7152,.0722], axis=1, keepdims=True).clip(0, 1)
    rgb += (high*y*y + low*(1-y)**2)*.003
    rgb = (rgb-.5)*(1+contrast*.01)+.5
    y = np.sum(rgb * [.2126,.7152,.0722], axis=1, keepdims=True)
    rgb = y + (rgb-y)*(1+saturation*.01)
    if look_key:
        rgb = rgb*(1-amount) + lookup(read_cube(*look_key), rgb)*amount
    table = np.rint(rgb.clip(0, 1)*255).astype("uint8")
    return table.tobytes(), ImageFilter.Color3DLUT(SIZE, table.astype("f") / 255)


def effect(project, kind, t):
    return next((x for x in project.adjustments if x.kind == kind and x.enabled and x.amount
                 and x.start <= t < x.end), None)


def still_lane(project):
    return not (any(l.type in ("video", "precomp") for l in project.compositions["main"].layers)
                or any(a.sourceKey for a in project.assets.values()))


def recipe(project, root, layer, t, override=None):
    src = project.assets[layer.assetId].inputLut
    look = effect(project, "lut", t)
    if look and layer.type == "image" and not still_lane(project):
        look = None
    grade = override or layer.grade
    if grade and not grade.enabled:
        src, grade = None, None
    elif grade and grade.inputLut:
        src = grade.inputLut
    if not (src or grade or look):
        return None
    g = grade or ClipGrade()
    return build(cube_path(root, src) if src else None,
                 (g.exposure,g.contrast,g.saturation,g.temperature,g.tint,g.highlights,g.shadows),
                 cube_path(root, look.lut) if look else None, look.amount if look else 0, g.inputAmount)


_grade_lock = Lock()
_grade_cache: OrderedDict[tuple[int, int], skia.Image] = OrderedDict()


def grade_image(image, cube):
    if cube is None:
        return image
    key = (image.uniqueID(), id(cube))
    with _grade_lock:
        cached = _grade_cache.get(key)
        if cached is not None:
            _grade_cache.move_to_end(key)
            return cached
    if image.isOpaque():
        pm = skia.Pixmap()
        if image.peekPixels(pm) and pm.colorType() == skia.kBGRA_8888_ColorType:
            stride = pm.rowBytes() // 4
            src = np.frombuffer(pm, dtype=np.uint8).reshape(image.height(), stride, 4)[:, :image.width(), :]
        else:
            src = image.toarray(colorType=skia.kBGRA_8888_ColorType, alphaType=skia.kOpaque_AlphaType)
        rgb = cv2.cvtColor(src, cv2.COLOR_BGRA2RGB)
        out = Image.fromarray(rgb).filter(cube[1])
        bgra = cv2.cvtColor(np.asarray(out), cv2.COLOR_RGB2BGRA)
        result = skia.Image.fromarray(bgra, colorType=skia.kBGRA_8888_ColorType,
                                      alphaType=skia.kOpaque_AlphaType)
    else:
        rgba = Image.fromarray(image.toarray(
            colorType=skia.kRGBA_8888_ColorType, alphaType=skia.kUnpremul_AlphaType))
        out = rgba.filter(cube[1])
        bgra = cv2.cvtColor(np.asarray(out), cv2.COLOR_RGBA2BGRA)
        result = skia.Image.fromarray(bgra, colorType=skia.kBGRA_8888_ColorType,
                                      alphaType=skia.kUnpremul_AlphaType)
    with _grade_lock:
        _grade_cache[key] = result
        _grade_cache.move_to_end(key)
        while len(_grade_cache) > 8:
            _grade_cache.popitem(last=False)
    return result

