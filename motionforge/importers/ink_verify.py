"""Measure vertical ink drift in imported source-coordinate text regions."""

import numpy as np


def drift(reference, actual, background, boxes, factor, offset=(0, 0)):
    ox, oy = offset
    scores = []
    for source_box in boxes:
        l, t, r, b = source_box
        x0 = max(0, int(l * factor + ox) - 3)
        y0 = max(0, int(t * factor + oy) - 6)
        x1 = min(actual.shape[1], round(r * factor + ox) + 3)
        y1 = min(actual.shape[0], round(b * factor + oy) + 6)
        if x1 <= x0 or y1 <= y0:
            continue
        bg = background[y0:y1, x0:x1].astype(np.int16)
        wanted = np.abs(reference[y0:y1, x0:x1].astype(np.int16) - bg).max(axis=2)
        drawn = np.abs(actual[y0:y1, x0:x1].astype(np.int16) - bg).max(axis=2)
        # Threshold isolated codec noise before matching the two vertical ink profiles.
        target = np.maximum(0, wanted - 12).sum(axis=1).astype(np.float64)
        output = np.maximum(0, drawn - 12).sum(axis=1).astype(np.float64)
        if target.max() == 0:
            continue
        if output.max() == 0:
            scores.append({"box": source_box, "driftPx": None, "pass": False})
            continue
        p, q = target / target.sum(), output / output.sum()
        shifts = range(-min(8, len(p) - 1), min(8, len(p) - 1) + 1)

        def error(delta):
            start, end = max(0, delta), len(p) + min(0, delta)
            a = p[start:end]
            b = q[start - delta:end - delta]
            return np.abs(a - b).sum() + (1 - a.sum()) + (1 - b.sum())

        delta = min(shifts, key=lambda s: (error(s), abs(s)))
        scores.append({"box": source_box, "driftPx": abs(delta), "pass": abs(delta) <= 2})
    maximum = max((item["driftPx"] for item in scores if item["driftPx"] is not None), default=None)
    return {"maxInkDriftPx": maximum, "inkRows": scores, "pass": all(item["pass"] for item in scores)}
