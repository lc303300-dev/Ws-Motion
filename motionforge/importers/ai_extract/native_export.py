"""Recover source-colored text ink in its real artboard coordinates."""

import math
from pathlib import Path

import numpy as np
from PIL import Image


class InkExtractor:
    def __init__(self, reference: Path, background: Path):
        with Image.open(reference) as image, Image.open(background) as base:
            self.reference = np.asarray(image.convert("RGB"))
            self.background = np.asarray(base.convert("RGB"))
        if self.reference.shape != self.background.shape:
            raise ValueError("source ink requires matching reference and background geometry")

    def crop(self, bounds, destination: Path, scale=(1.0, 1.0), *, pad=2):
        height, width, _ = self.reference.shape
        l, t, r, b = bounds
        sx, sy = scale
        x0, y0 = max(0, math.floor(l * sx) - pad), max(0, math.floor(t * sy) - pad)
        x1, y1 = min(width, math.ceil(r * sx) + pad), min(height, math.ceil(b * sy) + pad)
        if x1 <= x0 or y1 <= y0:
            return None
        crop = self.reference[y0:y1, x0:x1]
        present = np.any(crop != self.background[y0:y1, x0:x1], axis=2)
        if not present.any():
            return None
        image = np.dstack((crop, present.astype(np.uint8) * 255))
        destination.parent.mkdir(parents=True, exist_ok=True)
        Image.fromarray(image).save(destination)
        return {"x": x0 / sx, "y": y0 / sy, "width": (x1 - x0) / sx, "height": (y1 - y0) / sy}
