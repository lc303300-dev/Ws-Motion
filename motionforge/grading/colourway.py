"""Colourway CPU look transform and features. Adapted from scripts/lookgrade.py
https://github.com/Gadfly-Yang/Colourway/tree/1c755f5007601de139ddb8da69221cfb63be8c0e
Only pointwise colour operations are used, to keep LUT rendering reproducible.

MIT License

Copyright (c) 2026 video-look-transfer contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""

import numpy as np

LUMA_W = np.array([0.2126, 0.7152, 0.0722], np.float32)
DIR_TEAL = np.array([-0.55, 0.12, 0.55], np.float32)
DIR_ORANGE = np.array([0.55, 0.20, -0.45], np.float32)
DIR_ROSE = np.array([0.30, -0.16, 0.06], np.float32)

CP_X = np.array([0.0, 0.12, 0.35, 0.60, 0.85, 1.0], np.float32)
CURVE_KEYS = ["black", "c1", "c2", "c3", "c4", "white"]


def tone_table(p, n=4096):
    ys = np.array([p[k] for k in CURVE_KEYS], np.float32)
    ys = np.maximum.accumulate(np.clip(ys, 0.0, 1.0))
    return np.interp(np.linspace(0, 1, n, dtype=np.float32), CP_X, ys).astype(np.float32)


def color_grade(rgb, p, table=None):
    """rgb: float32 HxWx3, display-encoded sRGB 0..1 -> graded float32."""
    if table is None:
        table = tone_table(p)
    n = table.shape[0]
    y = table[np.clip((rgb * (n - 1)).astype(np.int32), 0, n - 1)]

    luma = (y * LUMA_W).sum(-1)
    ws, wh = (1.0 - luma) ** 2, luma**2
    wm = np.exp(-(((luma - 0.30) / 0.22) ** 2))
    teal_dir = DIR_TEAL + p.get("teal_g", 0.0) * np.array([0.0, 1.0, 0.0], np.float32)
    y = (
        y
        + ws[..., None] * p["teal"] * teal_dir
        + wm[..., None] * p.get("teal_mid", 0.0) * teal_dir
        + wh[..., None] * p["orange"] * DIR_ORANGE
        + wh[..., None] * p.get("rose", 0.0) * DIR_ROSE
    )

    luma = (y * LUMA_W).sum(-1)[..., None]
    y = luma + (y - luma) * p["sat"]

    if p.get("warm_sat", 0.0) > 0:  # saturation weighted by warmness (R>B)
        luma = (y * LUMA_W).sum(-1)[..., None]
        warm = np.clip((y[..., 0] - y[..., 2]) / np.maximum(y.max(-1), 1e-3), 0.0, 1.0)[..., None]
        y = luma + (y - luma) * (1.0 + p["warm_sat"] * warm)

    ca, wa = p.get("cool_amt", 0.0), p.get("warm_amt", 0.0)
    if ca > 0 or wa > 0:  # hue-selective push: cool pixels cooler, warm pixels warmer
        mx = np.maximum(y.max(-1), 1e-3)
        ww = np.clip((y[..., 0] - y[..., 2]) / mx, 0.0, 1.0)[..., None]
        cw = np.clip((y[..., 2] - y[..., 0]) / mx, 0.0, 1.0)[..., None]
        y = y + ww * wa * DIR_ORANGE + cw * ca * DIR_TEAL

    knee, gain = p.get("knee", 0.94), p.get("knee_gain", 0.45)
    if knee < 1.0:
        y = np.where(y > knee, knee + (y - knee) * gain, y)
    return np.clip(y, 0.0, 1.0).astype(np.float32)


def _hue_chroma(rgb):
    """Chroma-weighted circular mean hue (0..1) and mean chroma of an RGB block."""
    mx, mn = rgb.max(1), rgb.min(1)
    d = mx - mn
    c = np.where(mx > 1e-4, d / np.maximum(mx, 1e-4), 0.0)
    r, g, b = rgb[:, 0], rgb[:, 1], rgb[:, 2]
    h = np.zeros(len(rgb), np.float32)
    m = d > 1e-4
    i = m & (mx == r)
    h[i] = ((g[i] - b[i]) / d[i]) % 6.0
    i = m & (mx == g)
    h[i] = ((b[i] - r[i]) / d[i]) + 2.0
    i = m & (mx == b)
    h[i] = ((r[i] - g[i]) / d[i]) + 4.0
    h = h / 6.0
    w = c
    if w.sum() < 1e-6:
        return 0.0, 0.0
    ang = h * 2 * np.pi
    hs = (np.arctan2((np.sin(ang) * w).sum(), (np.cos(ang) * w).sum()) / (2 * np.pi)) % 1.0
    return float(hs), float(c.mean())


BANDS = (("dark", 0.00, 0.25), ("mid", 0.25, 0.62), ("bright", 0.62, 1.00))


def color_feats(img):
    """Band-wise hue/chroma + saturation. Hue survives dark, near-black areas where R-B does not."""
    x = img.reshape(-1, 3).astype(np.float32)
    l = x @ LUMA_W
    order = np.argsort(l)
    n = len(l)
    out = {}
    for name, lo, hi in BANDS:
        seg = x[order[int(lo * n) : max(int(lo * n) + 1, int(hi * n))]]
        hue, chroma = _hue_chroma(seg)
        out[f"hue_{name}"] = hue
        out[f"chr_{name}"] = chroma
    mx, mn = x.max(1), x.min(1)
    out["sat"] = float(np.where(mx > 1e-4, (mx - mn) / np.maximum(mx, 1e-4), 0.0).mean())
    out["contrast"] = float(np.percentile(l, 95) - np.percentile(l, 20))
    out["luma"] = float(l.mean())
    return out


def _circ(a, b):
    d = abs(a - b) % 1.0
    return min(d, 1.0 - d)


def feature_distance(g, t):
    j = 0.0
    for name, _lo, _hi in BANDS:
        w = min(t[f"chr_{name}"], 0.35) / 0.35  # only bands that actually carry colour
        j += w * (
            2.2 * _circ(g[f"hue_{name}"], t[f"hue_{name}"])
            + 2.0 * abs(g[f"chr_{name}"] - t[f"chr_{name}"])
        )
    j += 1.2 * abs(g["sat"] - t["sat"])
    j += 0.5 * abs(g["contrast"] - t["contrast"])
    return j
