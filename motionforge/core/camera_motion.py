"""Local, read-only screen motion. No camera or depth labels are inferred from flow."""

from __future__ import annotations

import math

import cv2
import numpy as np

from .camera_path import compare as compare, summarize


def _rect(rect):
    if (not isinstance(rect, (list, tuple)) or len(rect) != 4 or
            any(type(x) not in (int, float) or not math.isfinite(x) for x in rect)):
        raise ValueError("Expected a finite [x,y,width,height] in display fractions")
    x, y, w, h = rect
    if min(x, y) < 0 or min(w, h) <= 0 or x + w > 1.0000001 or y + h > 1.0000001:
        raise ValueError("Rectangle outside display")
    return x, y, w, h


def _mask(shape, rect, *, inside=False):
    h, w = shape
    x, y, rw, rh = rect
    mask = np.full(shape, 0 if inside else 255, np.uint8)
    mask[max(0, int(y*h)):math.ceil((y+rh)*h), max(0, int(x*w)):math.ceil((x+rw)*w)] = 255 if inside else 0
    return mask


def _corners(image, mask):
    h, w = image.shape
    # Cap the votes of a detailed foreground object without requiring a detector.
    points = cv2.goodFeaturesToTrack(image, 540, .009, max(3., min(w, h)/26), mask=mask, blockSize=5)
    if points is None:
        return np.empty((0, 2), np.float32)
    points = points.reshape(-1, 2)
    grid = (points * (6/w, 4/h)).astype(np.int32)
    cell = grid[:, 0] + grid[:, 1]*6
    if len(cell) <= 120:
        return points
    order = np.argsort(cell, kind="stable")
    first = np.unique(cell[order], return_index=True)[1]
    ranks = np.arange(len(order)) - np.repeat(first, np.diff(np.r_[first, len(order)]))
    return points[np.sort(order[ranks < 10])]


def _flow(a, b, pts):
    """Sparse LK with a forward/backward cycle check. Keep indices for subject tracks."""
    if not len(pts):
        return pts, np.zeros(0, bool)
    h, w = a.shape
    win = max(11, min(25, int(min(w, h)/10) | 1))
    options = dict(winSize=(win, win), maxLevel=3, criteria=(cv2.TERM_CRITERIA_COUNT | cv2.TERM_CRITERIA_EPS, 20, .015))
    nxt, ok, err = cv2.calcOpticalFlowPyrLK(a, b, pts, None, **options)
    back, good, _ = cv2.calcOpticalFlowPyrLK(b, a, nxt, None, **options)
    keep = ((ok.ravel() != 0) & (good.ravel() != 0) & (err.ravel() < 38.) &
            (np.square(back - pts).sum(1) < max(.8, max(w, h)*.0035)**2) &
            (nxt[:, 0] >= 1) & (nxt[:, 0] < w-1) & (nxt[:, 1] >= 1) & (nxt[:, 1] < h-1))
    return nxt, keep


def _agreement(a, b, transform, mask):
    # Sample common support away from the border, including areas with few keypoints.
    h, w = a.shape
    step = max(1, min(h, w)//48)
    yy, xx = np.mgrid[2:h-2:step, 2:w-2:step].astype(np.float32)
    u = transform[0, 0]*xx + transform[0, 1]*yy + transform[0, 2]
    v = transform[1, 0]*xx + transform[1, 1]*yy + transform[1, 2]
    valid = (u >= 1) & (v >= 1) & (u < w-1) & (v < h-1)
    if mask is not None:
        valid &= mask[2:h-2:step, 2:w-2:step] > 0
    if not valid.any():
        return 1., 255.
    other = cv2.remap(b, u.astype(np.float32), v.astype(np.float32), cv2.INTER_LINEAR)
    diff = cv2.absdiff(a[2:h-2:step, 2:w-2:step], other)[valid]
    return float(np.mean(diff > 30)), float(np.mean(diff))


def _projective(p, q, residual, w, h, tol):
    """Require improvement on disjoint points before reporting non-similarity evidence."""
    if len(p) < 38 or np.median(residual) < tol*.24:
        return 0.
    train = np.arange(len(p)) % 3 != 0
    hom, good = cv2.findHomography(p[train], q[train], cv2.RANSAC, tol, maxIters=250, confidence=.98)
    if hom is None or not np.isfinite(hom).all() or good.mean() < .68:
        return 0.
    predicted = cv2.perspectiveTransform(p[~train, None], hom)[:, 0]
    error = np.linalg.norm(predicted - q[~train], axis=1)
    if np.median(error) > np.median(residual[~train])*.65:
        return 0.
    # Variation of the projective divisor across one frame. A cue, never a depth estimate.
    delta = float(abs(hom[2, 0])*w + abs(hom[2, 1])*h)
    return delta if .002 <= delta <= .25 else 0.


def _reject(a, b, why, *, points=0, support=0.):
    h, w = a.shape
    step = max(1, min(w, h)//60)
    d = cv2.absdiff(a[::step, ::step], b[::step, ::step])
    # A hard break is never bridged. A fast whip or flash can also cause one.
    if float(d.mean()) > 29 and (d > 35).mean() > .34:
        return {"status": "cut", "reason": "discontinuity"}
    return {"status": "uncertain", "reason": why, "features": int(points), "support": round(float(support), 3)}


def _check_image(a):
    if (not isinstance(a, np.ndarray) or a.ndim != 2 or a.dtype != np.uint8 or
            min(a.shape) < 24 or max(a.shape) > 2048):
        raise ValueError("Expected an upright uint8 grayscale display proxy, 24–2048 px per side")


def estimate(previous, current, *, exclude=None):
    """Estimate one image transition. dx/dy use display fractions, zoom is log scale."""
    a, b = previous, current
    _check_image(a)
    _check_image(b)
    if a.shape != b.shape:
        raise ValueError("The display dimensions changed")
    h, w = a.shape
    mask = None if exclude is None else _mask(a.shape, _rect(exclude))
    return _estimate(a, b, mask)


def _estimate(a, b, mask):
    h, w = a.shape
    seed = _corners(a, mask)
    if len(seed) < 9:
        return _reject(a, b, "texture", points=len(seed))
    nxt, keep = _flow(a, b, seed)
    if mask is not None:
        indices = np.where(keep)[0]
        xy = nxt[indices].astype(np.int32)
        keep[indices] &= mask[xy[:, 1], xy[:, 0]] != 0
    p, q = seed[keep], nxt[keep]
    if len(p) < max(9, len(seed)*.21):
        return _reject(a, b, "tracks", points=len(p))
    tol = max(.88, .0038*max(w, h))
    matrix, inliers = cv2.estimateAffinePartial2D(
        p, q, method=cv2.RANSAC, ransacReprojThreshold=tol, maxIters=350, confidence=.995, refineIters=8)
    if matrix is None or not np.isfinite(matrix).all():
        return _reject(a, b, "fit", points=len(p))
    residual = np.linalg.norm(p @ matrix[:, :2].T + matrix[:, 2] - q, axis=1)
    good = (inliers.ravel() != 0) & (residual < tol*1.3)
    n, support = int(good.sum()), float(good.mean())
    if n < 9 or n < len(seed)*.19 or support < .51:
        return _reject(a, b, "competition", points=n, support=support)
    norm = p[good] / (w, h)
    cells = (norm * (4, 3)).astype(np.int32)
    coverage = len(np.unique(cells[:, 0] + cells[:, 1]*4))/12
    span = np.ptp(norm, axis=0)
    if coverage < .33 or span.min() < .24 or span.prod() < .16:
        return _reject(a, b, "coverage", points=n, support=support)
    center = np.array([(w-1)/2, (h-1)/2])
    offset = (matrix[:, :2] @ center + matrix[:, 2] - center) / (w, h)
    scale = math.hypot(matrix[0, 0], matrix[1, 0])
    angle = math.degrees(math.atan2(matrix[1, 0], matrix[0, 0]))
    if not (.75 < scale < 1.33) or abs(angle) > 25 or np.abs(offset).max() > .38:
        return _reject(a, b, "unstable", points=n, support=support)
    hot, mae = _agreement(a, b, matrix, mask)
    if hot > .46 or mae > 35 or (hot > .31 and n < len(seed)*.35):
        return _reject(a, b, "appearance", points=n, support=support)
    out = {
        "status": "ok", "dx": round(float(offset[0]), 8), "dy": round(float(offset[1]), 8),
        "zoom": round(math.log(scale), 8), "roll": round(angle, 6), "inliers": n,
        "support": round(support, 3), "coverage": round(coverage, 3),
        "error": round(float(np.median(residual[good]))/max(w, h), 6),
    }
    if (1-support) >= .16 or hot > .20:
        out["mixed"] = True
    perspective = _projective(p, q, residual, w, h, tol)
    if perspective:
        out["perspective"] = round(perspective, 5)
    return out


class _Subject:
    """Only report displacement of surviving initial features; never re-seed on another face."""

    def __init__(self, image, rect):
        self.rect = rect
        self.seed = _corners(image, _mask(image.shape, rect, inside=True))
        self.ids = np.arange(len(self.seed))
        self.points = self.seed
        self.size = np.array(image.shape[::-1])
        self.history = [self.seed]
        self.lost = len(self.seed) < 5

    def advance(self, a, b):
        if self.lost:
            return None
        points, keep = _flow(a, b, self.points)
        step = points - self.points
        if keep.any():
            center = np.median(step[keep], axis=0)
            dev = np.linalg.norm(step - center, axis=1)
            keep &= dev <= max(1.7, 3*np.median(dev[keep]))
        self.points = points[keep]
        self.ids = self.ids[keep]
        if len(self.ids) < max(5, .38*len(self.seed)):
            self.lost = True
            return None
        now = np.zeros_like(self.seed)
        now[self.ids] = self.points
        self.history.append(now)
        # Mask the union of both positions so independent motion cannot vote for the fit.
        x,y,rw,rh = self.rect
        d = np.median(self.points-self.seed[self.ids], axis=0) / self.size
        prev = np.median(self.history[-2][self.ids]-self.seed[self.ids], axis=0) / self.size
        lo = np.maximum(0, (x,y) + np.minimum(d, prev) - .012)
        hi = np.minimum(1, (x+rw,y+rh) + np.maximum(d, prev) + .012)
        return _mask(a.shape, (*lo, *(hi-lo)))

    def result(self, path):
        if self.lost or path["status"] != "measured":
            return {"status":"inconclusive", "reason":"tracks" if self.lost else "background"}
        positions = np.stack(self.history)[:,self.ids]
        displacement = (positions - positions[0]) / self.size
        d = np.median(displacement, axis=1)
        spread = np.linalg.norm(displacement[-1]-d[-1],axis=1)
        if np.median(spread) > .045:
            return {"status":"inconclusive", "reason":"competition"}
        s = path["screen"]
        c = (np.median(positions[0],axis=0) - (self.size-1)/2)
        angle = math.radians(s["rollDeg"])
        offset = complex(*c) * (s["scale"]*complex(math.cos(angle),math.sin(angle)) - 1.)
        expected = np.array([s["dx"],s["dy"]]) + np.array([offset.real, offset.imag])/self.size
        return {"status":"tracked", "features":len(self.ids),
                "screenDelta":np.round(d[-1],5).tolist(),
                "maxDrift":round(float(np.linalg.norm(d,axis=1).max()),5),
                "vsBackground":np.round(d[-1]-expected,5).tolist()}


def measure(frames, *, exclude=None, subject=None, detail=False):
    """Measure a bounded, ordered sequence. Input timestamps are absolute display seconds."""
    exclude = _rect(exclude) if exclude is not None else None
    subject = _rect(subject) if subject is not None else None
    times, pairs = [], []
    sweep = None
    # Hold a small pyramid of timestamps for an independent long-baseline check.
    # Peak storage stays below 18 display proxies even on the 240-sample path.
    anchors, stride = {}, 1
    previous = mask = tracker = None
    for seconds, image in frames:
        if len(times) >= 240:
            raise ValueError("At most 240 display samples per motion window")
        _check_image(image)
        i = len(times)
        if i % stride == 0:
            anchors[i] = image.copy()
            if len(anchors) > 16:
                stride *= 2
                anchors = {k:v for k,v in anchors.items() if k % stride == 0}
        times.append(float(seconds))
        if previous is None:
            mask = None if exclude is None else _mask(image.shape, exclude)
            sweep = None if subject is None else _mask(image.shape, subject)
            tracker = None if subject is None else _Subject(image, subject)
        else:
            if previous.shape != image.shape:
                return {"status":"inconclusive", "reason":"dimensions"}
            use = mask
            if tracker is not None:
                roi = tracker.advance(previous, image)
                if roi is not None:
                    use = roi if mask is None else cv2.bitwise_and(roi,mask)
                    sweep = cv2.bitwise_and(sweep,roi)
            pairs.append(_estimate(previous,image,use))
        previous = image
    if previous is None:
        return {"status":"inconclusive", "reason":"timing"}
    h,w = previous.shape
    result = summarize(times, pairs, aspect=w/h, detail=True)
    if result["status"] == "measured":
        from .camera_evidence import crosscheck
        anchors[len(times)-1] = previous
        picks = sorted({min(anchors, key=lambda k:abs(times[k]-at))
                        for at in np.linspace(times[0], times[-1], 5)})
        if sweep is not None:
            mask = sweep if mask is None else cv2.bitwise_and(sweep,mask)
        cross = crosscheck([anchors[k] for k in picks],
                           [result["samples"][k][1:] for k in picks], mask=mask)
        if cross["code"] != "strong":
            from .camera_geometry import _repetitive
            points = _corners(anchors[0],mask)
            if len(points) >= 9 and _repetitive(anchors[0],points):
                return {"status":"inconclusive", "reason":"repeated_texture"}
        result["evidence"]["cross"] = cross["code"]
        if cross["code"] == "disagree":
            result["flags"].append("driftOrLayers")
        if detail:
            result["checkpoints"] = {"at":picks, **cross}
        else:
            del result["samples"]
    if tracker is not None:
        result["subject"] = tracker.result(result)
        if tracker.lost and result["status"] == "measured":
            result["flags"].append("subjectLost")
    return result
