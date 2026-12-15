"""Measurable review hints. Never grade artistic merit or edit source files."""
import math

import numpy as np
from PIL import Image

HINTS = {
    "empty": "核对相机、渲染可见性与合成器 Alpha",
    "dark": "检查曝光、主光和材质，确认暗部是否有意",
    "bright": "查看高光细节、曝光与发光强度",
    "flat": "检查明暗层次、雾和材质对比",
    "edge": "检查透明轮廓是否需要留边",
    "outside": "检查主体中心与相机裁剪范围",
    "above": "核对主体最低点与指定水平支撑面的间隙",
    "below": "检查主体是否穿过指定水平支撑面",
}


def _coverage(image):
    w, h = image.size
    alpha = image.getchannel("A")
    lo, hi = alpha.getextrema()
    if hi < 16:
        return {"empty": True}
    if lo >= 16:
        return {"noClearBackground": True}
    x0, y0, x1, y1 = alpha.point(lambda a: 255 if a >= 16 else 0).getbbox()
    margins = [x0/w, y0/h, (w-x1)/w, (h-y1)/h]
    return dict(marginsLTRB=[round(v, 4) for v in margins], touchesEdge=min(margins) == 0)


def coverage(path):
    with Image.open(path) as source:
        return _coverage(source.convert("RGBA"))


def evaluate(sample, directory, ground=None, tolerance=.001):
    path = directory/sample["image"]
    with Image.open(path) as source:
        image = source.convert("RGBA")
        sample["coverage"] = cover = _coverage(image)
        rgba = np.asarray(image)
    visible = rgba[rgba[:, :, 3] >= 16, :3]
    issues = []
    if not len(visible):
        issues.append("empty")
    else:
        y = visible.astype(np.float32) @ np.array([.2126, .7152, .0722], np.float32)
        low, high = np.percentile(y, [5, 95])
        sample["lumaP05P95"] = [round(float(v), 2) for v in (low, high)]
        if high <= 10:
            issues.append("dark")
        elif low >= 245:
            issues.append("bright")
        elif high-low < 5:
            issues.append("flat")
        if cover.get("touchesEdge"):
            issues.append("edge")
    camera = sample.get("camera") or {}
    if camera.get("centerInFrame") is False:
        issues.append("outside")
    if ground is not None:
        if not camera.get("bounds") or not math.isfinite(ground) or not 0 <= tolerance < math.inf:
            raise ValueError("接地检查需要主体包围盒、有效地面高度和非负容差")
        gap = camera["bounds"][0][2]-ground
        sample["groundGap"] = gap
        if abs(gap) > tolerance:
            issues.append("above" if gap > 0 else "below")
    sample["issues"] = issues


def changes(old, new):
    before, after = set(old["issues"]), set(new["issues"])
    return dict(frame=new["frame"], appeared=sorted(after-before),
                cleared=sorted(before-after), remaining=sorted(before & after))
