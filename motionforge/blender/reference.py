"""Fit a pinhole camera and intersect reference pixels with a measured plane."""
import json
import math

import cv2
import numpy as np

from motionforge.io import atomic_json


def points(data, columns, minimum):
    array = np.asarray(data, dtype=np.float64)
    if array.ndim != 2 or len(array) < minimum or array.shape[1] != columns or not np.isfinite(array).all():
        raise ValueError(f"需要至少 {minimum} 个有效的 {columns} 维点")
    return array


def solve(doc):
    if not isinstance(doc, dict):
        raise ValueError("参考数据需要 JSON 对象")
    world = points(doc.get("world"), 3, 6)
    image = points(doc.get("pixels"), 2, 6)
    if len(world) != len(image) or np.linalg.matrix_rank(world-world.mean(axis=0)) < 2:
        raise ValueError("控制点须一一对应且不共线")
    width, height = doc["size"]
    focal = float(doc["focalPx"])
    limit = float(doc.get("maxErrorPx", 3))
    if not all(math.isfinite(n) and n > 0 for n in (width,height,focal,limit)):
        raise ValueError("尺寸、焦距及误差限须为正")
    k = np.array([[focal,0,width/2],[0,focal,height/2],[0,0,1]], np.float64)
    ok, r, t, inliers = cv2.solvePnPRansac(world, image, k, None, iterationsCount=500,
                                             reprojectionError=limit, confidence=.999)
    if not ok or inliers is None or len(inliers) < max(6, math.ceil(.7*len(world))):
        raise ValueError("可靠控制点不足，请复查点位与焦距")
    idx = inliers.ravel()
    r, t = cv2.solvePnPRefineLM(world[idx], image[idx], k, None, r, t)
    rotation = cv2.Rodrigues(r)[0]
    origin = -rotation.T @ t.ravel()
    predicted = cv2.projectPoints(world,r,t,k,None)[0].reshape(-1,2)
    errors = np.linalg.norm(predicted-image, axis=1)
    if (np.any(((world[idx]-origin) @ rotation[2]) <= 0)
            or not np.isfinite(errors).all() or errors[idx].max() > limit):
        raise ValueError("相机解不可靠，控制点位于相机后或超出误差限")
    matrix = np.eye(4)
    matrix[:3,:3] = rotation.T @ np.diag([1,-1,-1])
    matrix[:3,3] = origin
    result = dict(size=[width,height], matrixWorld=matrix.tolist(), sensorWidthMm=36,
                  lensMm=36*focal/width, errorsPx=errors.tolist(), inliers=idx.tolist(),
                  excluded=sorted(set(range(len(world)))-set(idx.tolist())),
                  rmsPx=float(np.sqrt(np.mean(errors[idx]**2))), reference=doc.get("reference"))
    if "measure" in doc:
        pixels = points(doc["measure"], 2, 1)
        plane = points([doc["plane"]], 4, 1)[0]
        normal, offset = plane[:3], plane[3]
        rays = np.column_stack((pixels, np.ones(len(pixels)))) @ np.linalg.inv(k).T @ rotation
        denom = rays @ normal
        if np.any(abs(denom) <= 1e-7*np.linalg.norm(normal)*np.linalg.norm(rays,axis=1)):
            raise ValueError("射线与测量平面平行")
        depths = -(origin @ normal+offset)/denom
        if np.any(depths <= 0):
            raise ValueError("测量平面交点不在相机前方")
        xyz = origin+rays*depths[:,None]
        result.update(measured=xyz.tolist(), segments=np.linalg.norm(np.diff(xyz,axis=0),axis=1).tolist())
    return result


def triangulate(views, limit=3.):
    """Each view has its own camera controls and the same ordered detail landmarks."""
    if not isinstance(views,list) or len(views) < 2 or not 0 < limit < math.inf:
        raise ValueError("多视角测量需要两组以上观测和正误差限")
    fits, observed, origins, directions = [], [], [], []
    for view in views:
        fit = solve(view)
        xy = points(view["landmarks"], 2, 1)
        if observed and len(observed[0]) != len(xy):
            raise ValueError("各视角待测点数量不一致")
        matrix = np.asarray(fit["matrixWorld"])
        offsets = (xy-np.array(fit["size"])/2)/float(view["focalPx"])
        rays = np.column_stack((offsets[:,0],-offsets[:,1],-np.ones(len(xy)))) @ matrix[:3,:3].T
        directions.append(rays/np.linalg.norm(rays,axis=1,keepdims=True))
        origins.append(matrix[:3,3])
        observed.append(xy)
        fits.append(fit)
    rays = np.asarray(directions)
    projectors = np.eye(3)-rays[...,None]*rays[...,None,:]
    normal = projectors.sum(axis=0)
    if np.any(np.linalg.cond(normal) > 1e4):
        raise ValueError("机位基线不足，射线近乎平行")
    rhs = np.einsum("vnij,vj->ni",projectors,np.asarray(origins))
    xyz = np.linalg.solve(normal,rhs[...,None])[...,0]
    for fit, view, xy in zip(fits,views,observed):
        matrix = np.asarray(fit["matrixWorld"])
        local = (xyz-matrix[:3,3]) @ matrix[:3,:3]
        if np.any(local[:,2] >= 0):
            raise ValueError("交会点在相机后方")
        predicted = np.array(fit["size"])/2 + local[:,:2]*[-1,1]*float(view["focalPx"])/local[:,2:]
        error = np.linalg.norm(predicted-xy,axis=1)
        if not np.isfinite(error).all() or np.any(error > limit):
            raise ValueError("多视角交会误差过大，请核对对应关系")
        fit["landmarkErrorsPx"] = error.tolist()
    return dict(views=fits, measured=xyz.tolist(),
                segments=np.linalg.norm(np.diff(xyz,axis=0),axis=1).tolist())


def measure(args):
    if args.output.exists() or args.output.is_symlink() or args.output.suffix.lower() != ".json":
        raise ValueError("需要新的 JSON 文件")
    try:
        doc = json.loads(args.source.read_text(encoding="utf-8-sig"))
        if isinstance(doc,dict) and "views" in doc:
            result = triangulate(doc["views"],float(doc.get("maxErrorPx",3)))
        else:
            result = solve(doc)
    except (KeyError, TypeError, cv2.error, OverflowError) as exc:
        raise ValueError(f"参考数据有误 {exc}") from exc
    atomic_json(args.output, result)
    if "views" in result:
        return dict(output=str(args.output.resolve()), views=len(result["views"]),
                    maxErrorPx=max(max(v["landmarkErrorsPx"]) for v in result["views"]))
    return dict(output=str(args.output.resolve()), rmsPx=result["rmsPx"], excluded=result["excluded"])
