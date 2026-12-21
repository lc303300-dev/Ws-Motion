"""Reference-relative exposure checks in 8-bit display luma, independent of look distance."""

from statistics import median

import numpy as np

from .colourway import LUMA_W


def measure(rgb, boxes):
    """Face patches and the rest of the picture. Exclude likely subtitle and edge strips."""
    y = (rgb @ LUMA_W) * 255
    h, w = y.shape
    outside = np.zeros_like(y, dtype=bool)
    outside[h // 20 : h - h // 10, :] = True
    faces = []
    for l, t, r, b in boxes:
        if not (0 <= l < r <= w and 0 <= t < b <= h):
            raise ValueError("Face rectangle outside sample")
        faces.append(np.percentile(y[t:b, l:r], [50, 90]))
        dx, dy = (r - l) // 2, (b - t) // 2
        outside[max(0, t - dy) : b + dy, max(0, l - dx) : r + dx] = False
    env = y[outside]
    if env.size < 0.05 * y.size:
        raise ValueError("Insufficient non-face pixels for exposure check")
    light = {
        "darkFraction": round(float(np.mean(env < 255 * 0.12)), 5),
        "outsideP25": round(float(np.percentile(env, 25)), 2),
        "outsideP50": round(float(np.median(env)), 2),
    }
    if faces:
        light.update(
            faceP50=round(float(np.median(np.array(faces)[:, 0])), 2),
            faceP90=round(float(np.max(np.array(faces)[:, 1])), 2),
        )
        light["separation"] = round(light["faceP50"] - light["outsideP50"], 2)
    return light


def summary(rows):
    return {
        key: round(float(median(row[key] for row in rows if key in row)), 5)
        for key in sorted(set().union(*rows))
    }


def profile(samples):
    return summary([measure(s.rgb, s.boxes) for s in samples])


def violations(before, after, target):
    """Only veto worsening an existing mismatch, never force day/night equivalence."""
    failures = []
    # Distance margins accommodate H.264 rounding and small detector patches.
    for key, margin in (
        ("outsideP25", 3),
        ("darkFraction", 0.035),
        ("faceP90", 5),
        ("faceP50", 5),
        ("separation", 6),
    ):
        if key not in target or key not in before:
            continue
        old = abs(before[key] - target[key])
        new = abs(after[key] - target[key])
        if new > old + margin:
            failures.append(key)
    return failures


def review(before, after, target):
    # Use scene medians as well as worst-frame checks, so systematic small changes count.
    b, a = summary(before), summary(after)
    issues = set(violations(b, a, target))
    for x, y in zip(before, after, strict=True):
        issues.update(violations(x, y, target))
    if (
        "separation" in b
        and "separation" in target
        and b["separation"] > target["separation"] + 12
        and a["separation"] > b["separation"] + 2
    ):
        issues.add("excessSeparation")
    return {
        "before": b,
        "after": a,
        "faceFrames": sum("faceP50" in x for x in before),
        "frames": len(before),
        "violations": sorted(issues),
    }
