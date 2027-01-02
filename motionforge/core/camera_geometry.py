"""Optional calibrated camera check for one rigid shot, entirely in memory.

Assumes rectified square pixels, a centered principal point and fixed intrinsics.
All poses are relative to the first view. The first-to-last baseline has unit
length. A rigid object filling the frame is indistinguishable from camera motion.
"""
from __future__ import annotations

import math
from numbers import Real

import cv2
import numpy as np


class _Unknown(Exception):
    """Insufficient evidence for a unique camera displacement."""


def _prepare(frames, focal, exclude, subject):
    if not isinstance(focal, Real) or isinstance(focal, bool) or not math.isfinite(focal) or focal <= 0:
        raise _Unknown("invalid_focal")
    focal = float(focal)
    if not 2 <= len(frames) <= 16:
        raise _Unknown("need_2_to_16_frames")
    images, times = [], []
    for t, gray in frames:
        if (not isinstance(t, Real) or isinstance(t, bool) or not math.isfinite(t)
                or (times and t <= times[-1])):
            raise _Unknown("invalid_pts")
        if (not isinstance(gray, np.ndarray) or gray.ndim != 2 or gray.dtype != np.uint8
                or min(gray.shape) < 48 or (images and gray.shape != images[0].shape)):
            raise _Unknown("invalid_gray_frames")
        images.append(gray)
        times.append(float(t))
    height, width = images[0].shape
    if not .01 <= focal / max(width, height) <= 200:
        raise _Unknown("ill_conditioned_focal")
    scale = min(1.0, 800 / max(width, height))
    w, h = round(width * scale), round(height * scale)
    if min(w, h) < 48:
        raise _Unknown("invalid_gray_frames")
    if scale < 1:
        images = [cv2.resize(g, (w, h), interpolation=cv2.INTER_AREA) for g in images]
    k = np.array([[focal * w / width, 0, (w - 1) / 2],
                  [0, focal * h / height, (h - 1) / 2], [0, 0, 1]], dtype=np.float64)
    mask = np.full((h, w), 255, np.uint8)
    for region in (exclude,subject):
        if region is None:
            continue
        box = np.asarray(region, dtype=float)
        if (box.shape != (4,) or not np.isfinite(box).all() or (box[:2] < 0).any()
                or (box[2:] <= 0).any() or (box[:2] + box[2:] > 1 + 1e-9).any()):
            raise _Unknown("invalid_exclude")
        # Keep the local LK window off the excluded foreground at every sample.
        x0, y0 = np.floor(box[:2] * (w, h)).astype(int) - 9
        x1, y1 = np.ceil((box[:2] + box[2:]) * (w, h)).astype(int) + 9
        mask[max(0, y0):y1, max(0, x0):x1] = 0
    return images, times, k, mask


def _tracks(images, mask, quality, window):
    h, w = mask.shape
    corners = cv2.goodFeaturesToTrack(images[0], 1200, .01, max(5, min(w, h) / 60), mask=mask)
    if corners is None:
        raise _Unknown("weak_tracks")
    # Balance by area to avoid a textured subject monopolising RANSAC.
    cells = (corners.reshape(-1, 2) * (8 / w, 6 / h)).astype(int)
    counts = np.zeros((6, 8), int)
    keep = []
    for i, (x, y) in enumerate(cells):
        if counts[y, x] < 10:
            counts[y, x] += 1
            keep.append(i)
    tracks = [corners[keep].reshape(-1, 2)]
    quality["seeds"] = len(keep)
    # Attrition compounds across a long sequence. A sudden loss at any
    # individual step still vetoes the whole shot, even near the end.
    minimum = max(40, math.ceil(.2 * len(keep)))
    args = dict(winSize=(window, window), maxLevel=3,
                criteria=(cv2.TERM_CRITERIA_COUNT | cv2.TERM_CRITERIA_EPS, 24, .015))
    for previous, current in zip(images, images[1:]):
        p = tracks[-1]
        if len(p) < minimum:
            raise _Unknown("weak_tracks")
        q, ok, err = cv2.calcOpticalFlowPyrLK(previous, current, p, None, **args)
        back, rev, _ = cv2.calcOpticalFlowPyrLK(current, previous, q, None, **args)
        good = ((ok.ravel() != 0) & (rev.ravel() != 0) & (err.ravel() < 20)
                & (np.linalg.norm(back - p, axis=1) < .85)
                & (q >= 2).all(axis=1) & (q < (w - 2, h - 2)).all(axis=1))
        ix, iy = np.rint(q[good]).astype(int).T
        good[good] = mask[iy, ix] != 0
        tracks = [points[good] for points in (*tracks, q)]
        quality["tracks"] = len(tracks[-1])
        if len(tracks[-1]) < .45 * len(p):
            raise _Unknown("track_discontinuity")
    if len(tracks[-1]) < minimum:
        raise _Unknown("weak_tracks")
    if _repetitive(images[0], tracks[0]):
        raise _Unknown("repeated_texture")
    return np.stack(tracks).astype(np.float64)


def _supported_tracks(images, mask, quality):
    # Small patches are less likely to mix trajectories across depth edges.
    # Enlarge only for attrition, before fitting any model or judging geometry.
    # At a 480 px long edge the first radius is 6 px. Preserve the
    # neighbourhood in display space on small sources, down to a 9 px patch.
    start = 2 * max(4, min(6, round(max(mask.shape)/80))) + 1
    for window in range(start,18,2):
        quality["trackingWindow"] = window
        try:
            return _tracks(images, mask, quality, window)
        except _Unknown as exc:
            if str(exc) != "weak_tracks" or quality.get("seeds",0) < 40 or window == 17:
                raise


def _repetitive(image, points):
    # A whole-period slip on a lattice can pass forward/backward LK. Require
    # some distinctive neighborhoods among the surviving tracks.
    x, y = np.rint(points).astype(int).T
    offsets = np.arange(-14, 15, 2)
    rows = np.clip(y[:, None] + offsets, 0, image.shape[0] - 1)
    cols = np.clip(x[:, None] + offsets, 0, image.shape[1] - 1)
    patches = image[rows[:, :, None], cols[:, None, :]].reshape(len(x), -1).astype(np.float32)
    patches -= patches.mean(axis=1, keepdims=True)
    patches /= np.maximum(1, np.linalg.norm(patches, axis=1, keepdims=True))
    nearest, _ = cv2.batchDistance(patches, patches, cv2.CV_32F, normType=cv2.NORM_L2, K=2)
    return (nearest[:, 1] < .2).mean() > .7


def _distributed(points, size):
    xy = points / size
    cells = np.floor(xy * 4).astype(int)
    return (len(np.unique(cells[:, 0] + cells[:, 1] * 4)) >= 9
            and (np.quantile(xy, .05, axis=0) < .25).all()
            and (np.quantile(xy, .95, axis=0) > .75).all())


def _edge_check(a, b, size, accepted, quality):
    # Global consensus can select a dominant moving subject while rejecting
    # every track in the background. Check border evidence independently.
    xy = np.stack([a, b]) / size
    margin = np.minimum(xy, 1 - xy).min(axis=(0, 2))
    edge = margin < .06
    if edge.sum() < 12:
        edge = margin < .12
    if edge.sum() < 12:
        raise _Unknown("localized_support")
    support = accepted[edge].mean()
    quality["edgeSupport"] = round(float(support), 3)
    if support < .7:
        raise _Unknown("conflicting_border_motion")


def _calibration_check(f, k, end, quality):
    # K.T F K must have two equal nonzero singular values. Its right null
    # vector is the same baseline (up to sign) as the independent E solution.
    _, singular, vt = np.linalg.svd(k.T @ f @ k)
    cosine = np.clip(abs(end @ vt[-1]), 0., 1.)
    quality["axisGapDeg"] = round(math.degrees(math.acos(cosine)), 2)
    if (singular[0] <= 0 or singular[1] < .955 * singular[0]
            or cosine < math.cos(math.radians(12))):
        raise _Unknown("inconsistent_calibration_or_motion")


def _plane_mask(a, b):
    _, mask = cv2.findHomography(a, b, cv2.USAC_MAGSAC, 1.5, maxIters=400, confidence=.995)
    if mask is None:
        raise _Unknown("unstable_homography")
    return mask.ravel() != 0


def _strict_planes(a, b):
    """Fit sharp layers separately. A compromise plane can obscure a two-layer animation."""
    left = len(a)
    for _ in range(2):
        if len(a) < 8:
            break
        h, _ = cv2.findHomography(a, b, cv2.RANSAC, .6, maxIters=400, confidence=.995)
        if h is None or not np.isfinite(h).all():
            break
        fit = np.linalg.norm(cv2.perspectiveTransform(a[:,None],h)[:,0] - b,axis=1) < 1.5
        a,b = a[~fit],b[~fit]
    return 1-len(a)/left


def _banded(a, b, size):
    """Check for parallel stripes that slide like a stack of flat sprites."""
    shifts = b-a
    for i in (0,1):
        vel = shifts[:,1-i]
        if np.ptp(np.quantile(vel,[.1,.9])) < 3.0:
            continue
        # Avoid arbitrary bin edges. Compare points on nearly the same row
        # or column but at least a quarter frame apart in the other dimension.
        same = np.abs(a[:,i,None]-a[None,:,i]) < max(2.,size[i]*.018)
        far = np.abs(a[:,1-i,None]-a[None,:,1-i]) > size[1-i]*.24
        x,y = np.where(same & far)
        if len(x) < max(24,.35*len(a)) or np.unique(x).size < .3*len(a):
            continue
        diff = np.linalg.norm(shifts[x]-shifts[y],axis=1)
        if np.quantile(diff,.68) < .45:
            return True
    return False


def _baseline(tracks, k, quality):
    a, b = tracks[0], tracks[-1]
    # Pure zoom, a single plane and pure rotation all admit one homography.
    flat = _plane_mask(a, b)
    quality["oneH"] = round(float(flat.mean()), 3)
    if flat.mean() >= .79:
        raise _Unknown("planar_rotation_or_zoom")
    f, fm = cv2.findFundamentalMat(a, b, cv2.USAC_MAGSAC, 1.0, .999, 600)
    e, em = cv2.findEssentialMat(a, b, k, method=cv2.USAC_MAGSAC, prob=.999,
                                 threshold=.9, maxIters=600)
    if (fm is None or em is None or e is None or f is None or e.shape != (3, 3)
            or f.shape != (3, 3) or not np.isfinite([f, e]).all()):
        raise _Unknown("unstable_epipolar_fit")
    both = (fm.ravel() != 0) & (em.ravel() != 0)
    quality["feSupport"] = round(float(both.mean()), 3)
    if both.mean() < .76 or both.sum() < 36:
        raise _Unknown("weak_epipolar_consensus")
    # Two independently moving layers can even agree on the epipolar lines.
    # Homographies must explain the epipolar inliers, not just the raw tracks.
    other = both & ~flat
    if other.sum() < 10 or other.sum() < .21 * both.sum():
        raise _Unknown("planar_rotation_or_zoom")
    two_h = 1 - (~_plane_mask(a[other], b[other])).sum() / both.sum()
    two_h = max(two_h, _strict_planes(a[both],b[both]))
    quality["twoH"] = round(float(two_h), 3)
    if two_h >= .91:
        raise _Unknown("two_plane_ambiguity")
    if _banded(a[both],b[both],k[:2,2]*2+1):
        raise _Unknown("banded_motion")

    n, r, t, pose_mask, xyz_h = cv2.recoverPose(
        e, a, b, k, distanceThresh=250., mask=both.astype(np.uint8))
    quality["positive"] = round(float(n / both.sum()), 3)
    if (n < .82 * both.sum() or n < 32 or not np.isfinite(r).all()
            or not np.isfinite(t).all() or not math.isclose(np.linalg.norm(t), 1., abs_tol=1e-6)):
        raise _Unknown("ambiguous_depth")
    end = -r.T @ t.ravel()
    _calibration_check(f, k, end, quality)
    valid = pose_mask.ravel() != 0
    if (valid.sum() != n or not np.isfinite(xyz_h[:, valid]).all()
            or np.any(np.abs(xyz_h[3, valid]) < 1e-10)):
        raise _Unknown("ambiguous_depth")
    xyz = (xyz_h[:3, valid] / xyz_h[3, valid]).T
    second = xyz @ r.T + t.ravel()
    errors = np.maximum(_error(xyz, a[valid], k), _error(second, b[valid], k))
    if not np.isfinite(errors).all():
        raise _Unknown("weak_reprojection")
    median_error = float(np.median(errors))
    quality["medianReprojPx"] = round(median_error, 3)
    good = (errors < 1.) & (xyz[:, 2] > 0) & (second[:, 2] > 0)
    if good.sum() < max(32, .68 * len(a)) or median_error > .45:
        raise _Unknown("weak_reprojection")
    valid[valid] = good
    tracks, xyz = tracks[:, valid], xyz[good]
    quality["inliers"] = len(xyz)
    size = k[:2, 2] * 2 + 1
    _edge_check(a, b, size, valid, quality)
    if not all(_distributed(points, size) for points in (tracks[0], tracks[-1])):
        raise _Unknown("localized_support")
    # Turn the second ray back into camera 0 before measuring parallax.
    u, v = (_rays(points, k) for points in (tracks[0], tracks[-1]))
    angle = np.degrees(np.arccos(np.clip((u * (v @ r)).sum(axis=1), -1, 1)))
    lower, median = np.quantile(angle, [.25, .5])
    quality["parallaxDeg"] = round(float(median), 3)
    if median < .5 or lower < .22:
        raise _Unknown("weak_parallax")
    return tracks, np.ascontiguousarray(xyz), r, end


def _rays(points, k):
    rays = np.c_[points, np.ones(len(points))] @ np.linalg.inv(k).T
    return rays / np.linalg.norm(rays, axis=1, keepdims=True)


def _error(xyz, points, k):
    pixels = xyz @ k.T
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.linalg.norm(pixels[:, :2] / pixels[:, 2:] - points, axis=1)


def _path(tracks, xyz, r_end, end, k, quality):
    centers, rotations = [np.zeros(3)], [np.eye(3)]
    for pixels in tracks[1:-1]:
        pixels = np.ascontiguousarray(pixels)
        ok, rv, tv, ids = cv2.solvePnPRansac(
            xyz, pixels, k, None, iterationsCount=60, reprojectionError=1.7,
            confidence=.995, flags=cv2.SOLVEPNP_EPNP)
        if not ok or ids is None or len(ids) < 24:
            raise _Unknown("weak_temporal_support")
        ids = ids.ravel()
        rv, tv = cv2.solvePnPRefineLM(xyz[ids], pixels[ids], k, None, rv, tv)
        r = cv2.Rodrigues(rv)[0]
        local = xyz @ r.T + tv.ravel()
        support = ((_error(local, pixels, k) < 1.7) & (local[:, 2] > 0)).mean()
        quality["minMidSupport"] = min(quality.get("minMidSupport", 1.), round(float(support), 3))
        if support < .75:
            raise _Unknown("weak_temporal_support")
        centers.append(-r.T @ tv.ravel())
        rotations.append(r)
    return np.array([*centers, end]), np.array([*rotations, r_end])


def _three_poses(times, centers, rotations, k):
    """Convert both world and local bases. Three cameras look along local -Z."""
    flip = np.diag([1.,-1.,-1.])
    poses = []
    for t,center,r in zip(times,centers,rotations):
        matrix = np.eye(4)
        matrix[:3,:3] = flip @ r.T @ flip
        matrix[:3,3] = flip @ center
        poses.append({"sec":round(t,7),"matrixWorld":matrix.T.ravel().round(7).tolist()})
    fov = math.degrees(2*math.atan((k[1,2]+.5)/k[1,1]))
    return {"basis":"firstCameraYUpMinusZ","baseline":1,"verticalFovDeg":round(fov,4),"poses":poses}


def _arc(centers, directions):
    """Test a common center of attention AND a curved camera path.

    A truck with a compensating pan also has intersecting optical axes. It
    lacks the measured sagitta relative to the endpoint chord.
    """
    end = centers[-1]
    if (len(centers) < 4 or abs(end[2]) > .45
            or directions[-1, 2] > math.cos(math.radians(9))):
        return "unknown"
    normal = np.eye(3) - directions[:, :, None] * directions[:, None, :]
    target = np.linalg.solve(normal.sum(axis=0), (normal @ centers[..., None]).sum(axis=0)).ravel()
    rays = target - centers
    radii = np.linalg.norm(rays, axis=1)
    if np.min(radii) < 1 or np.min((rays * directions).sum(axis=1) / radii) < .9998:
        return "unknown"
    # Looking toward the target, a circular move bows away from it.
    outward = (end @ target) * end - target
    distance = np.linalg.norm(outward)
    if distance < .5 or abs(end @ target - .5) > .09:
        return "unknown"
    fraction = centers @ end
    middle = (fraction > .2) & (fraction < .8)
    if middle.sum() < 2 or np.min(np.diff(fraction)) < -.03:
        return "unknown"
    s = fraction[middle]
    sag = np.sqrt(distance**2 + s * (1 - s)) - distance
    predicted = s[:, None] * end + sag[:, None] * (outward / distance)
    error = np.linalg.norm(centers[middle] - predicted, axis=1)
    return "centered_target_consistent" if np.max(error / sag) < .5 else "unknown"


def analyze(frames, *, focal, exclude=None, subject=None, detail=False) -> dict:
    """Check 2–16 (PTS seconds, uint8 gray) pairs, given focal length in pixels.

    Exclude normalized foreground [x,y,w,h] boxes throughout. Report endpoint
    camera displacement along first-view right/down/forward, never image flow.
    Reprojection errors refer to the working resolution (long edge <= 800).
    """
    result = {"status": "unknown", "scale": "unknown"}
    quality = {}
    try:
        images, times, k, mask = _prepare(frames, focal, exclude, subject)
        result.update(spanSec=[times[0], times[-1]], quality=quality)
        tracks = _supported_tracks(images, mask, quality)
        tracks, xyz, r, end = _baseline(tracks, k, quality)
        centers, rotations = _path(tracks, xyz, r, end, k, quality)
        # Camera orientation in the first view is R.T = Ry(yaw) Rx(pitch) Rz(roll).
        yaw = math.atan2(r[2, 0], r[2, 2])
        pitch = math.atan2(-r[2, 1], math.hypot(r[2, 0], r[2, 2]))
        roll = math.atan2(r[0, 1], r[1, 1])
        axis = int(np.argmax(np.abs(end)))
        names = (("left", "right"), ("up", "down"), ("backward", "forward"))
        move = names[axis][int(end[axis] > 0)] if abs(end[axis]) >= .8 else "oblique"
        result.update(status="relative", cameraUnitXYZ=end.round(4).tolist(),
                      axes="first_camera_right_down_forward", move=move,
                      yawRightDeg=round(math.degrees(yaw), 2),
                      pitchUpDeg=round(math.degrees(pitch), 2),
                      rollCwDeg=round(math.degrees(roll), 2),
                      arcEvidence=_arc(centers, rotations[:,2]))
        if detail:
            result["three"] = _three_poses(times,centers,rotations,k)
    except _Unknown as exc:
        result["reason"] = str(exc)
    except (ValueError, TypeError, OverflowError, np.linalg.LinAlgError, cv2.error):
        result["reason"] = "invalid_or_unstable_geometry"
    return result
