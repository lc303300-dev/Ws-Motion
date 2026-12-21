"""Multi-frame reference matching using the MIT Colourway transform."""

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .colourway import LUMA_W, color_feats, color_grade, feature_distance


@dataclass
class Sample:
    time: float
    rgb: np.ndarray
    boxes: list


def skin_weight(x):
    """Continuous warm-tone protection, also valid when no face was detected."""
    y = x @ LUMA_W
    r, _g, b = np.moveaxis(x, -1, 0)
    cr, cb = (r - y) / 1.5748, (b - y) / 1.8556
    return (
        np.exp(-(((cr - 0.082) / 0.063) ** 2) - ((cb + 0.058) / 0.066) ** 2)
        * np.clip(cr / 0.045, 0, 1)
        * np.clip(y / 0.22, 0, 1)
    )[..., None]


def balance_yellows(x, amount):
    """Soft yellow key. Reduce saturation and move yellow-green toward amber at constant luma."""
    if not 0 <= amount <= 1:
        raise ValueError("yellowBalance must be between 0 and 1")
    r, g, b = np.moveaxis(x, -1, 0)
    chroma = x.max(-1) - x.min(-1)
    # Both red and green must exceed blue. Fade the correction out near neutrals.
    key = np.clip((np.minimum(r, g) - b) / np.maximum(chroma, 0.001), 0, 1)
    key = np.clip((key - 0.21) / 0.63, 0, 1)
    key = key * key * (3 - 2 * key) * np.clip(chroma / 0.12, 0, 1)
    # Preserve the identity of highly saturated props and flowers.
    key *= 1 - 0.47 * np.clip((chroma - 0.28) / 0.34, 0, 1)
    neutral = (x @ LUMA_W)[..., None]
    shift = np.array([0.20, -0.082, 0.22], dtype=np.float32)
    shift -= shift @ LUMA_W
    correction = 0.32 * (neutral - x) + chroma[..., None] * shift
    return np.clip(x + (amount * key)[..., None] * correction, 0, 1)


def transform(x, params, strength=1.0):
    if strength == 0:
        return x
    graded = color_grade(x, params)
    if params.get("yellowBalance", 0):
        graded = balance_yellows(graded, params["yellowBalance"])
    weight = strength * (1 - 0.56 * skin_weight(x))
    out = x + weight * (graded - x)
    if "shadowLift" in params or "highlightTrim" in params:
        # Apply a neutral luminance offset, separate from chroma protection.
        # Preserve zero, avoid a pedestal and taper the shoulder towards peak white.
        low, high = params.get("shadowLift", 0), params.get("highlightTrim", 0)
        offset = np.interp(
            x @ LUMA_W,
            [0, 0.06, 0.15, 0.35, 0.52, 0.73, 0.90, 1],
            [0, 0.58 * low, low, 0.52 * low, 0.45 * high, high, 0.75 * high, 0],
        )
        out += strength * offset[..., None].astype(np.float32)
    return np.clip(out, 0, 1)


def write_cube(path: Path, params, strength, size=45):
    b, g, r = np.mgrid[0 : 1 : complex(size), 0 : 1 : complex(size), 0 : 1 : complex(size)]
    rgb = np.stack([r, g, b], axis=-1).astype(np.float32).reshape(1, -1, 3)
    out = transform(rgb, params, strength)
    np.savetxt(
        path,
        out.reshape(-1, 3),
        fmt="%.7f",
        comments="",
        encoding="utf-8",
        header=f"LUT_3D_SIZE {size}",
    )


def features(x):
    f = color_feats(x)
    y = x @ LUMA_W
    f["p05"], f["p50"], f["p95"] = map(float, np.percentile(y, [5, 50, 95]))
    return f


def signature(samples):
    rows = [features(s.rgb[::3, ::3]) for s in samples]
    out = {}
    for key in rows[0]:
        values = np.array([f[key] for f in rows])
        if key.startswith("hue_"):
            # Red wraps around from 1 to 0. Ignore hue when there is little chroma.
            chroma = [f[key.replace("hue_", "chr_")] for f in rows]
            z = np.mean(chroma * np.exp(2j * np.pi * values))
            out[key] = float((np.angle(z) / (2 * np.pi)) % 1)
        else:
            out[key] = float(np.median(values))
    return out


def distance(f, ref):
    return float(
        feature_distance(f, ref)
        + 1.5 * abs(f["p95"] - ref["p95"])
        + abs(f["p50"] - ref["p50"])
        + 2 * abs(f["p05"] - ref["p05"])
    )


def fit(samples, ref):
    """Bounded coordinate search on the used shots, starting at identity."""
    pixels = np.concatenate([s.rgb[::6, ::6].reshape(-1, 3) for s in samples])
    x = pixels[:: max(1, len(pixels) // 12000)].reshape(1, -1, 3)
    p = {
        "black": 0.0,
        "c1": 0.12,
        "c2": 0.35,
        "c3": 0.60,
        "c4": 0.85,
        "white": 1.0,
        "sat": 1.0,
        "teal": 0.0,
        "teal_mid": 0.0,
        "orange": 0.0,
        "knee": 0.94,
        "knee_gain": 0.65,
    }
    # Keep endpoints stable, and allow either warm or cool shadows.
    limits = {
        "c1": (0.09, 0.16),
        "c2": (0.30, 0.41),
        "c3": (0.55, 0.66),
        "c4": (0.79, 0.90),
        "sat": (0.84, 1.24),
        "teal": (-0.035, 0.045),
        "teal_mid": (-0.02, 0.025),
        "orange": (-0.03, 0.055),
    }

    def score(q):
        y = transform(x, q)
        return distance(features(y), ref) + 2 * float(np.mean(abs(y - x)))

    best = score(p)
    for fraction in (0.35, 0.16, 0.07):
        for key, (lo, hi) in limits.items():
            start = p[key]
            for sign in (1, -1):
                value = round(min(hi, max(lo, start + sign * fraction * (hi - lo))), 6)
                candidate = {**p, key: value}
                result = score(candidate)
                if result < best - 0.0001:
                    p, best = candidate, result
    return p


def drift(sample, after):
    x = sample.rgb
    delta = (after - x) * 255
    face = 0.0
    for l, t, r, b in sample.boxes:
        patch = delta[t:b, l:r]
        if patch.size:
            face = max(face, float(abs(np.median(patch, axis=(0, 1))).max()))

    def clip(a):
        return float(np.mean((a.min(-1) < 0.005) | (a.max(-1) > 0.995)))

    return {
        "face": round(face, 3),
        "clipIncrease": round(clip(after) - clip(x), 6),
        "lumaChange": round(float(np.mean(delta @ LUMA_W)), 3),
    }


def safe(measure):
    return (
        measure["face"] <= 12
        and measure["clipIncrease"] <= 0.01
        and abs(measure["lumaChange"]) <= 14
    )


def propose(samples, ref):
    train, check = samples[::2], samples[1::2]
    params = fit(train, ref)

    # Choose the strongest safe improvement on training samples, then independently
    # veto on the other timestamps. Never force a change just because a LUT exists.
    def evaluate(batch, strength):
        scores, checks = [], []
        for s in batch:
            y = transform(s.rgb, params, strength)
            scores.append(distance(features(y[::3, ::3]), ref))
            checks.append(drift(s, y))
        return {
            "strength": strength,
            "distance": round(float(np.mean(scores)), 5),
            "safe": all(map(safe, checks)),
            "checks": checks,
        }

    trials = [evaluate(train, k) for k in (0.0, 0.25, 0.5, 0.75, 1.0)]
    choice = min((v for v in trials if v["safe"]), key=lambda v: v["distance"])
    baseline = evaluate(check, 0.0)
    test = evaluate(check, choice["strength"])
    reason = "matched"
    if choice["distance"] >= trials[0]["distance"] * 0.98:
        reason = "no reliable gain"
    elif not test["safe"] or test["distance"] > baseline["distance"]:
        reason = "validation veto"
    return {
        "params": params,
        "strength": choice["strength"] if reason == "matched" else 0.0,
        "reason": reason,
        "train": trials,
        "validation": [baseline, test],
    }
