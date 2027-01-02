"""Check drift independently of adjacent-frame LK using separated SIFT matches."""

from __future__ import annotations

import math

import cv2
import numpy as np


def _fit(a,b,shape):
    h,w = shape
    points,desc = a
    other,target = b
    if desc is None or target is None or len(target) < 2:
        return None
    matches = cv2.BFMatcher(cv2.NORM_L2).knnMatch(desc,target,k=2)
    ok = [first for first,second in matches if first.distance < second.distance*.74]
    if len(ok) < 9:
        return None
    p = np.float32([points[m.queryIdx].pt for m in ok])
    q = np.float32([other[m.trainIdx].pt for m in ok])
    m,inliers = cv2.estimateAffinePartial2D(p,q,method=cv2.RANSAC,ransacReprojThreshold=1.6,
                                           confidence=.997,maxIters=500,refineIters=15)
    if m is None or not np.isfinite(m).all() or inliers.sum() < 8 or inliers.mean() < .50:
        return None
    # Sufficiently distributed anchors. A single logo or corner cannot confirm a move.
    if cv2.contourArea(cv2.convexHull(p[inliers[:,0]>0]))/(w*h) < .08:
        return None
    center = np.array([(w-1)*.5,(h-1)*.5])
    s = m[:2,:2]
    return s@center + m[:2,2] - center, complex(s[0,0],s[1,0])


def crosscheck(images, positions, *, mask=None):
    """Check up to four spans. A mismatch may reflect real parallax or a moving object."""
    if not 2 <= len(images) <= 5 or len(positions) != len(images):
        raise ValueError("Use two to five gray images and their corresponding screen positions")
    h,w = images[0].shape
    sift = cv2.SIFT_create(nfeatures=420,contrastThreshold=.017,edgeThreshold=10)
    descriptors = [sift.detectAndCompute(image,mask) for image in images]
    errors = []
    for j,(z,y) in enumerate(zip(positions, positions[1:])):
        result = _fit(descriptors[j],descriptors[j+1],(h,w))
        if result is None:
            errors.append(None)
            continue
        delta,factor = result
        expected = np.exp(y[2]-z[2]+1j*math.radians(y[3]-z[3]))
        step = complex(y[0]*w,y[1]*h) - complex(z[0]*w,z[1]*h)*expected
        err = math.hypot(abs(step-complex(*delta))/max(w,h),abs(expected-factor)*.45)
        errors.append(round(err,5))
    valid = [x for x in errors if x is not None]
    status = "sparse"
    if valid and max(valid) > .015:
        status = "disagree"
    elif len(valid) >= 3 and max(valid) < .010:
        status = "strong"
    elif len(valid) >= 2 and max(valid) < .015:
        status = "partial"
    return {"code":status,"difference":errors}
