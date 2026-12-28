"""Layout positioned source text and editable HarfBuzz glyph runs."""

import re
import unicodedata
from dataclasses import dataclass, replace
from functools import lru_cache

import skia
import uharfbuzz as hb

from motionforge.core.font_registry import font_bytes, font_info, is_drawable, skia_face


@dataclass(frozen=True, slots=True)
class Glyph:
    font: skia.Font
    gid: int
    x: float
    y: float
    cluster: int
    block: int


@dataclass(frozen=True, slots=True)
class Layout:
    glyphs: tuple[Glyph, ...]
    bounds: tuple[float, float, float, float]
    blob: skia.TextBlob | None
    lines: tuple[str, ...]


@lru_cache(maxsize=128)
def shaping_fonts(face, size, weight):
    typeface, actual_face, actual_weight = skia_face(face, weight)
    font = skia.Font(typeface, size)
    font.setSubpixel(True)
    font.setHinting(skia.FontHinting.kNone)
    hb_face = hb.Face(font_bytes(actual_face), actual_face.index)
    hb_font = hb.Font(hb_face)
    hb.ot_font_set_funcs(hb_font)
    if actual_weight is not None:
        hb_font.set_variations({"wght": actual_weight})
    return font, hb_font, size / hb_face.upem


def blob_for(glyphs):
    if not glyphs:
        return None
    builder = skia.TextBlobBuilder()
    from itertools import groupby

    for font, run in groupby(glyphs, key=lambda glyph: glyph.font):
        group = list(run)
        builder.allocRunPos(font, [g.gid for g in group], [skia.Point(g.x, g.y) for g in group])
    return builder.make()


def choose_face(faces, char, previous=None):
    if previous is not None and (not is_drawable(char) or unicodedata.combining(char)):
        return previous
    return next((face for face in faces if ord(char) in font_info(face)[0]), faces[0])


def shape_line(text, faces, size, weight, spacing, separate=False):
    if not text:
        return [], 0.0
    runs = []
    previous = None
    start = 0
    for i, char in enumerate(text):
        face = choose_face(faces, char, previous)
        if previous is not None and face != previous:
            runs.append((start, i, previous))
            start = i
        previous = face
    runs.append((start, len(text), previous))
    glyphs, cursor = [], 0.0
    prev_cluster = None
    for start, end, face in runs:
        font, hb_font, ratio = shaping_fonts(face, size, weight)
        buf = hb.Buffer()
        buf.add_codepoints([ord(char) for char in text[start:end]])
        buf.guess_segment_properties()
        hb.shape(hb_font, buf, {"liga": not separate, "clig": not separate})
        for info, pos in zip(buf.glyph_infos, buf.glyph_positions, strict=True):
            cluster = start + info.cluster
            if prev_cluster is not None and cluster != prev_cluster:
                cursor += spacing
            glyphs.append(Glyph(font, info.codepoint, cursor + pos.x_offset * ratio, -pos.y_offset * ratio,
                                cluster, 0))
            cursor += pos.x_advance * ratio
            prev_cluster = cluster
    return glyphs, cursor


def wrapped_lines(text, maximum, measure):
    if not maximum:
        return text.split("\n")
    lines = []
    for paragraph in text.split("\n"):
        line = ""
        # Attach non-breaking clusters and Latin words before applying character-level overflow.
        tokens = re.findall(r"[A-Za-z0-9_]+|[^\S\n]+|.", paragraph)
        for token in tokens:
            if line and measure(line + token) > maximum:
                lines.append(line.rstrip())
                line = ""
            if not line and token.isspace():
                continue
            if measure(token) > maximum:
                for char in token:
                    if line and measure(line + char) > maximum:
                        lines.append(line)
                        line = ""
                    line += char
            else:
                line += token
        lines.append(line.rstrip())
    return lines


def ink_bounds(glyphs):
    boxes = []
    for glyph in glyphs:
        rect = glyph.font.getBounds([glyph.gid])[0]
        if not rect.isEmpty():
            boxes.append((glyph.x + rect.left(), glyph.y + rect.top(), glyph.x + rect.right(), glyph.y + rect.bottom()))
    return ((min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))
            if boxes else (0, 0, 0, 0))


class TextShaper:
    def __init__(self, registry):
        self.registry = registry
        self.layouts = {}

    def layout(self, layer):
        # Sampled layers are short-lived. Keep a strong identity guard against id reuse.
        key = id(layer)
        cached = self.layouts.get(key)
        if cached is None or cached[0] is not layer:
            if len(self.layouts) >= 512:
                self.layouts.pop(next(iter(self.layouts)))
            self.layouts[key] = (layer, self._layout(layer))
        return self.layouts[key][1]

    def _layout(self, layer):
        positioned = layer.source_positions
        text = "".join(row.text for row in positioned) if positioned else layer.text
        faces, _ = self.registry.selection(layer.fontId, text, layer.preferFullFont)

        def shape(line):
            return shape_line(line, faces, layer.fontSize, layer.fontWeight, layer.letterSpacing,
                              bool(layer.textAnimator or positioned))

        if positioned:
            rows = [(row.text, row.x, row.baseline, row) for row in positioned]
        else:
            width = layer.maxWidth / layer.glyphScale[0] if layer.maxWidth else None
            first = layer.positionedText[0] if layer.positionedText else None
            rows = [(line, first.x if first else None,
                     (first.baseline if first else 0) + index * layer.lineHeight * layer.fontSize, None)
                    for index, line in enumerate(wrapped_lines(text, width, lambda line: shape(line)[1]))]
        glyphs, block_start = [], 0
        for row_idx, (line, left, baseline, row) in enumerate(rows):
            if row and row.glyphIds is not None:
                font, _, _ = shaping_fonts(faces[0], layer.fontSize, layer.fontWeight)
                limit = font.getTypeface().countGlyphs()
                line_glyphs = [Glyph(font, gid if gid < limit else font.unicharToGlyph(ord(line[i])), 0, 0, i, 0)
                               for i, gid in enumerate(row.glyphIds)]
                advance = 0
            else:
                line_glyphs, advance = shape(line)
            shift = {"left": 0.0, "center": -advance / 2, "right": -advance, "justify": 0.0}[layer.align]
            if left is not None:
                shift = left
            if layer.textAnimator and layer.textAnimator.by == "word":
                # Latin tokens stay together; CJK text has no whitespace requirement.
                blocks = [match.span() for match in re.finditer(r"[A-Za-z0-9_]+|[^\s]", line)]
            else:
                blocks = [(i, i + 1) for i, char in enumerate(line) if not char.isspace()]
            block_by_char = {c: i for i, (start, end) in enumerate(blocks) for c in range(start, end)}
            spaces = [i for i, char in enumerate(line) if char == " "]
            space_extra = 0.0
            if layer.align == "justify" and layer.maxWidth and spaces and row_idx < len(rows) - 1:
                space_extra = max(0.0, (layer.maxWidth / layer.glyphScale[0] - advance) / len(spaces))
            cluster_origins = {}
            for glyph in line_glyphs:
                origin = cluster_origins.setdefault(glyph.cluster, glyph.x)
                x = glyph.x + shift + space_extra * sum(i < glyph.cluster for i in spaces)
                if row and row.glyphX is not None:
                    x = row.glyphX[glyph.cluster] + glyph.x - origin
                y = row.glyphY[glyph.cluster] if row and row.glyphY is not None else baseline
                glyphs.append(replace(glyph, x=x, y=glyph.y + y,
                                      block=block_start + block_by_char.get(glyph.cluster, 0)))
            block_start += len(blocks)
        return Layout(tuple(glyphs), ink_bounds(glyphs), blob_for(glyphs), tuple(row[0] for row in rows))
