"""Compile Illustrator artboards or saved pages.spec.json coordinates into projects."""

import hashlib
import re
import shutil
from pathlib import Path

from fontTools.ttLib import TTFont
from PIL import Image

from motionforge.core.canvas import render_canvas
from motionforge.core.defaults import DEFAULT_FPS, LONG_EDGE
from motionforge.importers.ai_extract.aicache import CACHE, fingerprint, open_artboards
from motionforge.importers.ai_extract.native_export import InkExtractor
from motionforge.importers.common import color, copy_font, image_pair, project_doc, save_project
from motionforge.importers.pdf2spec import extract_pdf
from motionforge.schema import read_spec


FONT_RULE = re.compile(r"""@font-face\s*\{[^}]*font-family:\s*['"]([^'"]+)['"][^}]*src:\s*url\(['"]?([^'")]+)""")


def font_mapping(page_dir):
    path = page_dir / "index.html"
    if not path.is_file():
        return {}
    markup = path.read_text(encoding="utf-8-sig")
    found = {}
    assets = (page_dir / "assets/fonts").resolve()
    for name, filename in FONT_RULE.findall(markup):
        candidate = (page_dir / filename).resolve()
        if candidate.is_relative_to(assets) and candidate.is_file():
            found[name] = candidate
    return found


def native_font(source):
    if source.suffix.lower() not in {".woff", ".woff2"}:
        return source
    key = hashlib.sha256(source.read_bytes()).hexdigest()[:24]
    directory = CACHE / "fonts"
    directory.mkdir(parents=True, exist_ok=True)
    paths = [directory / (key + suffix) for suffix in (".ttf", ".otf")]
    for path in paths:
        if path.is_file():
            return path
    with TTFont(source) as font:
        font.flavor = None
        path = paths[int(font.sfntVersion == "OTTO")]
        font.save(path)
    return path


def graphics(directory, root, canvas, assets):
    spec = directory / "gfx.json"
    if not spec.is_file():
        return None, []
    mapping = read_spec(spec)
    pure = (directory / mapping["bgPure"]).resolve()
    if not pure.is_relative_to(directory.resolve()) or not pure.is_file():
        return None, []
    underlay = root / "assets/background-graphics.png"
    with Image.open(pure) as image:
        image.convert("RGB").resize(canvas, Image.Resampling.LANCZOS).save(underlay)
    layers = []
    for i, item in enumerate(mapping.get("items", [])):
        source = (directory / item["file"]).resolve()
        if not source.is_relative_to(directory.resolve()) or not source.is_file():
            continue
        key = f"graphic-{i + 1:02d}"
        target = root / "assets" / f"{key}.png"
        with Image.open(source) as image:
            size = (max(1, round(item["w"])), max(1, round(item["h"])))
            image.convert("RGBA").resize(size, Image.Resampling.LANCZOS).save(target)
        assets[key] = {"type": "image", "src": target.relative_to(root).as_posix()}
        layers.append({"id": key, "name": item["id"], "group": "装饰图形", "type": "image", "assetId": key,
                       "width": item["w"], "height": item["h"], "fit": "stretch",
                       "transform": {"x": item["x"], "y": item["y"]}})
    return underlay, layers


def bounds_for(block, line, line_count):
    box = block.get("ink") or (block.get("mask") or {}).get("box")
    if line_count == 1 and box:
        return tuple(box)
    font_size = block.get("size_px", 40)
    x0, y = line["x"], line["baseline"]
    right = max((glyph.get("x", x0) for glyph in line.get("glyphs", [])), default=x0) + font_size * .85
    return max(0, x0 - 3), y - font_size * .94, right, y + font_size * .22


def import_page(page, source, directory, gfx_dir, output, *, duration, fps, animate, long_edge=LONG_EDGE,
                width=None):
    num = int(page["page"])
    frame = page["frame"]
    canvas = int(frame["canvas_w"]), int(frame["canvas_h"])
    render = render_canvas(canvas[0], canvas[1], long_edge=long_edge, width_override=width)
    root = output / f"p{num:02d}"
    page_dir = directory / f"p{num:02d}"
    if not page_dir.is_dir():
        page_dir = directory
    reference, background = image_pair(page_dir / "full.png", page_dir / "assets/bg.png", render, root)
    ink = InkExtractor(reference, background)
    local_fonts = font_mapping(page_dir)
    fonts, assets = {}, {"background": {"type": "image", "src": "assets/background.png"}}
    rendered_background, sprites = graphics(gfx_dir / f"p{num:02d}", root, canvas, assets)
    if rendered_background:
        assets["background"]["src"] = rendered_background.relative_to(root).as_posix()
    # Layer boxes stay in artboard coordinates; the plate behind them is plotted at render size.
    layers = [{"id": "background", "name": "画板底图", "type": "image", "assetId": "background",
               "width": canvas[0], "height": canvas[1], "fit": "stretch"}, *sprites]
    boxes = []
    for block_index, block in enumerate(page.get("blocks", [])):
        lines = [row for row in block.get("lines", []) if row.get("text", "").strip()]
        for line_index, line in enumerate(lines):
            glyphs = line.get("glyphs", [])
            primary = glyphs[0] if glyphs else {}
            family = primary.get("font", block.get("font", "Noto Sans SC"))
            font_size = primary.get("size_px", block.get("size_px", 40))
            sx, sy = primary.get("hscale", 1) or 1, primary.get("vscale", 1) or 1
            if family not in fonts:
                fallback = ["Noto Serif SC", "SimSun"] if "Serif" in family else ["Noto Sans SC", "Microsoft YaHei"]
                fonts[family] = {"family": family, "aePostScriptName": family, "fallbacks": fallback}
                if family in local_fonts:
                    fonts[family]["subsetFile"] = copy_font(native_font(local_fonts[family]), root)
            text = line["text"]
            positioned = {"text": text, "x": line["x"] / sx, "baseline": line["baseline"] / sy}
            if len(glyphs) == len(text) and all("x" in item for item in glyphs):
                positioned["glyphX"] = [item["x"] / sx for item in glyphs]
            key = f"text-{block_index + 1:02d}-{line_index + 1:02d}"
            fill = (block.get("fill") or {}).get("rgb") or [255, 255, 255]
            layer = {"id": key, "type": "text", "name": text[:42], "group": "文案", "text": text, "fontId": family,
                     "fontSize": font_size, "fontWeight": block.get("weight", 400), "fill": color(fill),
                     "glyphScale": [sx, sy], "positionedText": [positioned]}
            bounds = bounds_for(block, line, len(lines))
            patch = ink.crop(bounds, root / "assets" / f"{key}-ink.png", (render[0] / canvas[0], render[1] / canvas[1]),
                             pad=4)
            if patch:
                ink_id = key + "-ink"
                assets[ink_id] = {"type": "image", "src": f"assets/{ink_id}.png"}
                layer["sourceInk"] = {"assetId": ink_id, **patch}
                boxes.append(bounds)
            if animate:
                start = min(duration * .2, .16 + block_index * .09 + line_index * .11)
                end = min(duration * .6, start + .42)
                layer["in"] = start
                layer["transform"] = {"y": {"k": [{"t": start, "v": 12, "ease": "ease-out"}, {"t": end, "v": 0}]},
                                      "opacity": {"k": [{"t": start, "v": 0}, {"t": end, "v": 100}]}}
            layers.append(layer)
    project = project_doc(f"{source.stem} · {num:02d}", canvas, render, fps, duration, layers, assets, fonts)
    if animate and len(layers) > 1 and duration > 1:
        project["meta"]["motionWindows"] = [[0, min(1.2, duration * .7)]]
    return save_project(root, project, {"source": str(source), "page": num, "inkBoxes": boxes,
                                         "reference": "reference.png", "background": background.relative_to(root).as_posix()})


def extract_ai(source, output, *, pages_spec=None, pages=None, fps=DEFAULT_FPS, duration=6, render_width=None, animate=False,
               long_edge=LONG_EDGE):
    if source.suffix.lower() == ".json":
        pages_spec = source
    if pages_spec is None:
        return extract_pdf(source, output, pages=pages, duration=duration, fps=fps, render_width=render_width,
                           long_edge=long_edge)
    supplied = read_spec(pages_spec)
    if isinstance(supplied.get("pages"), list):
        records = supplied["pages"]
    elif "frame" in supplied and "page" in supplied:
        records = [supplied]
    else:
        raise ValueError("pages.spec.json contains no artboard coordinates")
    if not records:
        raise ValueError("pages.spec.json is empty")
    real_source = source
    if source.suffix.lower() == ".ai":
        with open_artboards(source) as document:
            if any(not 1 <= int(row["page"]) <= len(document) for row in records):
                raise ValueError("saved artboard numbering does not match the Illustrator source")
        digest = fingerprint(source)
        if any(row.get("sha256") and row["sha256"].lower() != digest for row in records):
            declared = supplied.get("source")
            if declared and Path(declared).resolve() != source.resolve():
                raise ValueError("saved page coordinates refer to a different Illustrator source")
    directory = pages_spec.resolve().parent
    gfx = (directory if len(records) > 1 else directory.parent).parent / "gfx"
    selected = [row for row in records if pages is None or int(row["page"]) in pages]
    if not selected or pages and len(selected) != len(set(pages)):
        raise ValueError("one or more requested Illustrator pages are missing")
    return [import_page(row, real_source, directory, gfx, output, duration=duration, fps=fps, animate=animate,
                        long_edge=long_edge, width=render_width)
            for row in selected]
