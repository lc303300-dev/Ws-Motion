"""Build a text-editable MotionForge project from a PDF page and its native trace."""

import re
from pathlib import Path

import pymupdf
from fontTools.ttLib import TTFont

from motionforge.core.canvas import render_canvas
from motionforge.core.defaults import DEFAULT_FPS, LONG_EDGE
from motionforge.importers.ai_extract.aicache import open_artboards
from motionforge.importers.ai_extract.bgrender import export_plates
from motionforge.importers.ai_extract.native_export import InkExtractor
from motionforge.importers.common import color, copy_font, project_doc, save_project
from motionforge.importers.pdf2assets import clean_family, parse_tounicode, repair_ttf, unit_to_pixels
from motionforge.io import atomic_json


def font_candidates(document, page, directory):
    records = {}
    directory.mkdir(parents=True, exist_ok=True)
    for xref, ext, _, base, *_ in page.get_fonts():
        family = base.split("+")[-1]
        name = re.sub(r"[^A-Za-z0-9_.-]", "-", clean_family(base)) or f"font-{xref}"
        if ext not in {"ttf", "otf"}:
            continue
        _, extension, _, binary = document.extract_font(xref)
        if not binary or extension not in {"ttf", "otf"}:
            continue
        raw = directory / f"{xref}-{name}.{extension}"
        raw.write_bytes(binary)
        repaired = raw
        mapping = document.xref_get_key(xref, "ToUnicode")
        if mapping and mapping[0] == "xref":
            try:
                pairs = parse_tounicode(document.xref_stream(int(mapping[1].split()[0])).decode("latin-1", "ignore"))
                if pairs:
                    tempfile = directory / f"{xref}-{name}-unicode.{extension}"
                    repair_ttf(str(raw), pairs, name, out_path=str(tempfile))
                    repaired = tempfile
            except (OSError, ValueError, KeyError, TypeError):
                repaired = raw
        try:
            with TTFont(repaired, lazy=True) as font:
                if not font.getBestCmap():
                    continue
        except (OSError, ValueError, KeyError):
            continue
        records[family.casefold()] = repaired
        records[name.casefold()] = repaired
    return records


def css_matrix(image):
    raw = image["transform"]
    return {"xref": image.get("xref", 0), "pixel": [image["width"], image["height"]], "unit": list(raw),
            "css": list(unit_to_pixels(raw, image["width"], image["height"])), "bbox": list(image["bbox"])}


def export_page(document, index, root, *, duration=6.0, fps=DEFAULT_FPS, render_width=None, long_edge=LONG_EDGE):
    page = document[index]
    width, height = round(page.rect.width), round(page.rect.height)
    # The artboard keeps its own pixels; the plate is plotted even at the standard long edge.
    width_out, height_out = render_canvas(width, height, long_edge=long_edge, width_override=render_width)
    assets_dir = root / "assets"
    references_dir = root / "source"
    reference, background = export_plates(document, index, (width_out, height_out), references_dir)
    assets_dir.mkdir(parents=True, exist_ok=True)
    (assets_dir / "background.png").write_bytes(background.read_bytes())
    ink = InkExtractor(reference, background)
    fonts = {}
    assets = {"background": {"type": "image", "src": "assets/background.png"}}
    layers = [{"id": "background", "name": "PDF 图文底图", "type": "image", "assetId": "background",
               "width": width, "height": height, "fit": "stretch"}]
    matrix_records = [css_matrix(item) for item in page.get_image_info(xrefs=True)]
    runs = []
    boxes = []
    embedded = font_candidates(document, page, references_dir / "fonts")
    rotation = page.rotation_matrix
    for i, run in enumerate(page.get_texttrace()):
        if run["type"] not in {0, 1} or not run["chars"]:
            continue
        font_name = run["font"].split("+")[-1]
        characters = []
        for cid, gid, origin, bounds in run["chars"]:
            x, y = pymupdf.Point(origin) * rotation
            char = chr(cid) if 0 <= cid <= 0x10FFFF and not 0xD800 <= cid < 0xE000 else "\ufffd"
            characters.append({"ch": char, "x": x, "y": y, "gid": gid})
        line = "".join(item["ch"] for item in characters)
        if not line.strip():
            continue
        bounds = tuple(pymupdf.Rect(run["bbox"]) * rotation)
        color_value = color([component * 255 for component in run["color"]], run.get("opacity", 1))
        record = {"font": font_name, "size": run["size"], "bounds": bounds, "color": run["color"],
                  "type": run["type"], "chars": characters, "direction": run["dir"]}
        runs.append(record)
        if font_name not in fonts:
            embedded_font = embedded.get(font_name.casefold())
            fallback = ["Noto Serif SC", "SimSun"] if "serif" in font_name.casefold() else ["Noto Sans SC", "Microsoft YaHei"]
            fonts[font_name] = {"family": font_name, "aePostScriptName": font_name, "fallbacks": fallback}
            if embedded_font:
                fonts[font_name]["subsetFile"] = copy_font(embedded_font, root)
        key = f"text-{i + 1:03d}"
        positioned = {"text": line, "x": characters[0]["x"], "baseline": characters[0]["y"],
                      "glyphX": [item["x"] for item in characters], "glyphY": [item["y"] for item in characters]}
        if "subsetFile" in fonts[font_name] and all(item["gid"] >= 0 for item in characters):
            positioned["glyphIds"] = [item["gid"] for item in characters]
        layer = {"id": key, "type": "text", "name": line[:42], "group": "文案", "text": line, "fontId": font_name,
                 "fontSize": run["size"], "fill": color_value, "positionedText": [positioned]}
        # PDF font matrices, painted outlines, transparency and overprint are retained on the original text.
        art = assets_dir / f"{key}-ink.png"
        patch = ink.crop(bounds, art, (width_out / width, height_out / height), pad=5)
        if patch:
            ink_key = key + "-ink"
            assets[ink_key] = {"type": "image", "src": art.relative_to(root).as_posix()}
            layer["sourceInk"] = {"assetId": ink_key, **patch}
            boxes.append(bounds)
        layers.append(layer)
    atomic_json(references_dir / "matrix.json", {"page": [page.rect.width, page.rect.height], "images": matrix_records,
                                                  "fonts": fonts})
    atomic_json(references_dir / "trace.json", runs)
    project = project_doc(f"{Path(document.name).stem} · {index + 1}", (width, height), (width_out, height_out), fps,
                          duration, layers, assets, fonts)
    return save_project(root, project, {"source": document.name, "page": index + 1, "inkBoxes": boxes,
                                         "reference": reference.relative_to(root).as_posix(),
                                         "background": "assets/background.png"})


def extract_pdf(source: Path, output: Path, *, pages=None, duration=6.0, fps=DEFAULT_FPS, render_width=None,
                long_edge=LONG_EDGE):
    with open_artboards(source) as document:
        indexes = list(range(len(document))) if pages is None else [n - 1 for n in pages]
        if any(n >= len(document) or n < 0 for n in indexes):
            raise ValueError(f"page must be within 1..{len(document)}")
        results = []
        for index in indexes:
            root = output if len(indexes) == 1 else output / f"p{index + 1:02d}"
            results.append(export_page(document, index, root, duration=duration, fps=fps, render_width=render_width,
                                       long_edge=long_edge))
        return results
