"""Compose local similarities on the actual display clock and compare normalized paths."""

from __future__ import annotations

import math
from collections import Counter

import numpy as np


def _runs(ok):
    edges = np.diff(np.r_[False, ok, False].astype(int))
    return zip(np.where(edges == 1)[0], np.where(edges == -1)[0])


def _round(values, digits=4):
    return np.round(values, digits).tolist()


def _compose(pairs, aspect):
    # Track the origin of the *first* displayed frame. Zooming after a translation
    # also scales the offset. The axes are orthogonal in pixels, not frame fractions.
    z = np.array([p["zoom"] for p in pairs]).cumsum()
    r = np.array([p["roll"] for p in pairs]).cumsum()
    if np.max(abs(z)) > 3 or np.max(abs(r)) > 1440:
        return None
    basis = np.exp(z + 1j*np.deg2rad(r))
    steps = np.array([complex(p["dx"]*aspect, p["dy"]) for p in pairs])
    offset = basis * np.cumsum(steps / basis)
    return np.vstack([np.zeros(4), np.column_stack((offset.real/aspect, offset.imag, z, r))])


def _sample(t, values, at):
    return np.column_stack([np.interp(at, t, v) for v in values.T])


def _velocity(t, path):
    # A small symmetric time window suppresses pixel jitter without a frame-rate assumption.
    mid = (t[1:] + t[:-1]) * .5
    radius = min(.08, max(float(np.median(np.diff(t))), (t[-1]-t[0])*.035))
    lo, hi = np.maximum(t[0], mid-radius), np.minimum(t[-1], mid+radius)
    vel = (_sample(t, path, hi) - _sample(t, path, lo)) / (hi-lo)[:, None]
    return mid, vel


def _describe(t, path):
    mid, vel = _velocity(t, path)
    # Weight scale and roll by their effect at half a frame from the centre.
    mag = vel * [1, 1, .5, math.pi/360]
    speed = np.linalg.norm(mag, axis=1)
    step = np.diff(t)
    travel = (np.abs(mag)*step[:, None]).sum(0)
    threshold = max(.006, float(travel.max())*.10)
    participating = travel >= threshold
    axes = []
    turns = []
    active = np.zeros_like(mag, dtype=bool)
    for i, (negative, positive, axis) in enumerate((
            ("left", "right", "x"), ("up", "down", "y"),
            ("shrink", "grow", "scale"), ("ccw", "cw", "roll"))):
        if not participating[i]:
            continue
        v = mag[:, i]
        active[:, i] = np.abs(v) >= max(.004, float(np.percentile(np.abs(v), 88))*.18)
        pieces = []
        for side, sign in ((positive, 1), (negative, -1)):
            for a, b in _runs(active[:, i] & (sign*v > 0)):
                if abs(float(v[a:b] @ step[a:b])) >= max(.004, travel[i]*.14):
                    pieces.append((a, b, side))
        previous = None
        for a, b, side in sorted(pieces):
            if previous and previous != side:
                turns.append((round(float(t[a]/t[-1]), 3), axis, side))
            previous = side
            if side not in axes:
                axes.append(side)
    overlap = np.dot(step, active.sum(1) >= 2)/t[-1]
    motion = np.dot(step, speed)
    result = {"axes": axes, "overlap": round(float(overlap), 3), "travel": round(float(motion), 4)}
    if turns:
        result["turns"] = sorted(turns)[:6]
    # Missing pre/post handles or a featureless speed plateau cannot establish an event.
    onset = peak = settled = None
    if axes:
        peak_speed = float(speed.max())
        moving = np.flatnonzero(speed > max(.004, peak_speed*.15))
        if len(moving):
            a, b = moving[0], moving[-1]+1
            margin = min(.10, t[-1]*.14)
            if t[a] >= margin:
                onset = round(float(t[a]/t[-1]), 3)
            if t[-1]-t[b] >= margin:
                settled = round(float(t[b]/t[-1]), 3)
            high = np.flatnonzero(speed > .94*peak_speed)
            if high.size and mid[high[-1]]-mid[high[0]] < .32*t[-1]:
                peak = round(float(np.average(mid[high], weights=step[high])/t[-1]), 3)
    result["phase"] = [onset, peak, settled]
    return result


def summarize(times, pairs, *, aspect, detail=False):
    """A path requires connected evidence. Suggest usable subwindows across gaps."""
    t = np.asarray(times, dtype=np.float64)
    if (t.ndim != 1 or len(pairs)+1 != len(t) or not np.isfinite(t).all() or
            not math.isfinite(aspect) or aspect <= 0):
        raise ValueError("Expected n timestamps and n-1 adjacent measurements")
    if len(t) < 4 or np.any(np.diff(t) <= 0):
        return {"status": "inconclusive", "reason": "timing"}
    t = t-t[0]
    dt = np.diff(t)
    gaps = dt > max(.22, np.median(dt)*3.2)
    reasons = Counter()
    ok = []
    for gap, entry in zip(gaps, pairs):
        if gap:
            reasons["gap"] += 1
        elif not entry or entry["status"] != "ok":
            reason = "gap" if not entry else "cut" if entry["status"] == "cut" else entry.get("reason", "support")
            reasons[reason] += 1
        ok.append(bool(not gap and entry and entry["status"] == "ok"))
    if reasons:
        windows = sorted(((a,b) for a,b in _runs(ok) if b-a >= 3),
                         key=lambda x: t[x[1]]-t[x[0]], reverse=True)[:3]
        return {"status": "inconclusive", "reason": "cut" if reasons["cut"] else reasons.most_common(1)[0][0],
                "lost": dict(reasons), "validFraction": round(float(np.dot(dt, ok)/t[-1]), 3),
                "rangesSec": [[round(float(times[a]),6), round(float(times[b]),6)] for a,b in windows]}
    path = _compose(pairs, aspect)
    if path is None:
        return {"status": "inconclusive", "reason": "unstable"}
    stats = _describe(t, path)
    flags = []
    for key in ("mixed", "perspective"):
        if sum(d for d,p in zip(dt,pairs) if p.get(key)) >= .12*t[-1]:
            flags.append(key)
    result = {
        "status": "measured", "duration": round(float(t[-1]), 6),
        "aspect": round(float(aspect), 5),
        "screen": {"dx": round(float(path[-1,0]),5), "dy": round(float(path[-1,1]),5),
                   "scale": round(math.exp(path[-1,2]),5), "rollDeg": round(float(path[-1,3]),3)},
        **stats, "flags": flags,
        "evidence": {"pairs": len(pairs),
                     **{key: round(float(np.median([p[key] for p in pairs])),4)
                        for key in ("support","coverage","inliers")}},
        "curve": _round(_sample(t, path, np.linspace(0., t[-1], 9))),
    }
    if detail:
        result["samples"] = _round(np.column_stack((t, path)), 6)
    return result


def compare(first, second):
    """Signed differences are second minus first. No similarity grade or style gate."""
    if any(x.get("status") != "measured" for x in (first,second)):
        return {"status": "inconclusive", "reason": "requiresTwoPaths"}
    a,b = [np.asarray(x["curve"],dtype=float) for x in (first,second)]
    if a.shape != (9,4) or a.shape != b.shape or not np.isfinite([a,b]).all():
        raise ValueError("Invalid screen path")
    ar = second["aspect"]/first["aspect"]
    flags = set(first["flags"] + second["flags"])
    if not .95 <= ar <= 1.05:
        flags.add("differentFraming")
    if set(first["axes"]) != set(second["axes"]):
        flags.add("differentAxes")
    delta = b[-1]-a[-1]
    result = {
        "status":"compared", "durationRatio":round(second["duration"]/first["duration"],4),
        "endDelta": _round(delta), "curveRmse": _round(np.sqrt(((b-a)**2).mean(0))),
        "phaseDelta":[None if x is None or y is None else round(y-x,3) for x,y in zip(first["phase"],second["phase"])],
        "overlapDelta":round(second["overlap"]-first["overlap"],3),
        "flags":sorted(flags),
    }
    if first["travel"] >= .006 and second["travel"] >= .006:
        result["travelRatio"] = round(second["travel"]/first["travel"],4)
    return result
