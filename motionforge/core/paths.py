"""Compile SVG paths into cubic contours shared by Skia and After Effects."""

from dataclasses import dataclass
from functools import lru_cache

import skia
from fontTools.pens.basePen import BasePen
from fontTools.svgLib.path import parse_path


@dataclass(frozen=True, slots=True)
class Contour:
    start: tuple[float, float]
    curves: tuple
    closed: bool


class CubicPen(BasePen):
    def __init__(self):
        super().__init__(None)
        self.contours = []
        self.start = None
        self.curves = []

    def _moveTo(self, pt):
        if self.start is not None:
            self._endPath()
        self.start = pt

    def _lineTo(self, pt):
        self.curves.append((self._getCurrentPoint(), pt, pt))

    def _curveToOne(self, a, b, c):
        self.curves.append((a, b, c))

    def _closePath(self):
        self._end(True)

    def _endPath(self):
        self._end(False)

    def _end(self, closed):
        if self.start is not None:
            if closed and self.curves and self.curves[-1] == (self.start,) * 3:
                self.curves.pop()
            self.contours.append(Contour(self.start, tuple(self.curves), closed))
        self.curves = []
        self.start = None


@lru_cache(maxsize=512)
def contours(source: str):
    pen = CubicPen()
    parse_path(source, pen)
    pen._endPath()
    return tuple(pen.contours)


@lru_cache(maxsize=512)
def skia_path(source: str, fill_rule="nonzero"):
    path = skia.Path()
    for contour in contours(source):
        path.moveTo(*contour.start)
        start = contour.start
        for a, b, end in contour.curves:
            if a == start and b == end:
                path.lineTo(*end)
            else:
                path.cubicTo(*a, *b, *end)
            start = end
        if contour.closed:
            path.close()
    if fill_rule == "evenodd":
        path.setFillType(skia.PathFillType.kEvenOdd)
    return path


def trimmed_path(path, start, end, offset):
    if abs(end - start) >= 1:
        return path
    result = skia.Path()
    if abs(end - start) < 1e-10:
        return result
    first, last = (min(start, end) + offset) % 1, (max(start, end) + offset) % 1
    windows = [(first, last)] if first < last else [(first, 1), (0, last)]
    measure = skia.PathMeasure(path, False, 2)
    lengths = [measure.getLength()]
    while measure.nextContour():
        lengths.append(measure.getLength())
    total = sum(lengths)
    for start, stop in windows:
        measure = skia.PathMeasure(path, False, 2)
        position = 0.0
        for i, length in enumerate(lengths):
            a, b = max(0, total * start - position), min(length, total * stop - position)
            if b > a:
                measure.getSegment(a, b, result, True)
            position += length
            if i + 1 < len(lengths):
                measure.nextContour()
    result.setFillType(path.getFillType())
    return result


def morph(left, right, amount):
    """Interpolate matching SVG contours in absolute cubic coordinates."""
    def pair(p, q):
        return " ".join(str(a + (b - a) * amount) for a, b in zip(p, q, strict=True))

    commands = []
    for a, b in zip(contours(left), contours(right), strict=True):
        commands.append("M" + pair(a.start, b.start))
        for c, d in zip(a.curves, b.curves, strict=True):
            commands.append("C" + " ".join(pair(p, q) for p, q in zip(c, d, strict=True)))
        if a.closed:
            commands.append("Z")
    return " ".join(commands)
