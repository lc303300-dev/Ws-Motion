"""Frame-aligned speed ramps, interoperable with the Studio's cubic timeRemap."""
import json
import math
from pathlib import Path

PRESETS = json.loads((Path(__file__).parent / "web/js/cut-presets.json").read_text(encoding="utf-8"))


def number(n):
    if type(n) not in (int, float) or not math.isfinite(n):
        raise ValueError("时间和倍率必须为有限数字")
    return n


def snap(t, fps):
    return round(math.floor(number(t) * fps + .5) / fps, 9)


def mean(points):
    return sum((b-a)*(v+w)/2 for (a, v), (b, w) in zip(points, points[1:]))


def read_speed(item):
    rate = item.get("playbackRate", 1)
    if item.get("loop") or rate <= 0:
        raise ValueError("循环和倒放镜头不能自动重映射")
    if not item.get("timeRemap"):
        return item.get("mediaStart", 0), [(0, rate), (1, rate)]
    keys = item["timeRemap"]["k"]
    start, end = item.get("in", 0), item["out"]
    error = ValueError("仅支持剪辑面板生成的正向曲线")
    if (len(keys) < 2 or abs(keys[0]["t"]-start) > 1e-6 or abs(keys[-1]["t"]-end) > 1e-6
            or item["timeRemap"].get("loop")):
        raise error
    points = []
    right = None
    for a, b in zip(keys, keys[1:]):
        ease = a.get("ease", "")
        if not ease.startswith("cubic(0.333333333,") or b["t"] <= a["t"]:
            raise error
        _, y1, x2, y2 = map(float, ease[6:-1].split(","))
        speed = (b["v"]-a["v"])/(b["t"]-a["t"])
        left = speed * 3 * y1
        if right is not None and abs(left-right) > 1e-4:
            raise error
        right = speed * 3 * (1-y2)
        if min(left, right) <= 0 or abs(x2-2/3) > 1e-6 or abs((left+right)/2-speed) > 1e-4:
            raise error
        points.append(((a["t"]-start)/(end-start), left))
    return keys[0]["v"], [*points, (1, right)]


def timed(item, start, end, source, points):
    item.update({"in": start, "out": end})
    item.pop("timeRemap", None)
    if len(points) == 2 and abs(points[0][1]-points[1][1]) < 1e-6:
        item.update(mediaStart=round(source, 9), playbackRate=round(points[0][1], 9))
        return
    item.pop("mediaStart", None)
    item.pop("playbackRate", None)
    keys = []
    for (a, v), (b, w) in zip(points, points[1:]):
        avg = (v+w)/2
        keys.append(dict(t=round(start+a*(end-start), 9), v=round(source, 9),
                         ease=f"cubic(0.333333333,{v/(3*avg):.9f},0.666666667,{1-w/(3*avg):.9f})"))
        source += (b-a)*(end-start)*avg
    item["timeRemap"] = {"k": [*keys, {"t": end, "v": round(source, 9)}]}


def crop_speed(item, start, end):
    source, points = read_speed(item)
    origin = item.get("in", 0)
    length = item["out"]-origin
    lo, hi = (start-origin)/length, (end-origin)/length
    if lo < 0 or hi > 1:
        raise ValueError("曲线镜头不能通过修剪向外延伸")

    def sample(x):
        for (a, v), (b, w) in zip(points, points[1:]):
            if x <= b:
                return v + (w-v)*(x-a)/(b-a)
        return points[-1][1]

    source += length * mean([p for p in points if p[0] < lo]+[(lo, sample(lo))])
    part = [(lo, sample(lo)), *(p for p in points if lo < p[0] < hi), (hi, sample(hi))]
    timed(item, start, end, source, [((x-lo)/(hi-lo), v) for x, v in part])


def speed(item, edit, fps, duration):
    start = item.get("in", 0)
    old = item.get("out", duration)-start
    source, initial = read_speed(item)
    span = old*mean(initial)
    if len({"rate", "duration", "points", "preset"} & edit.keys()) != 1:
        raise ValueError("变速需要 rate、duration、points 或 preset 其中一项")
    curve = "preset" in edit or "points" in edit
    if curve:
        points = PRESETS[edit["preset"]] if "preset" in edit else edit["points"]
    elif "duration" in edit:
        length = snap(edit["duration"], fps)
        if length <= 0 or edit.get("lock"):
            raise ValueError("指定时长必须大于零且未锁定时长")
        points = [(x, v*old/length) for x, v in initial]
    else:
        points = [(0, edit["rate"]), (1, edit["rate"])]
    if not 2 <= len(points) <= 128 or points[0][0] != 0 or points[-1][0] != 1:
        raise ValueError("曲线横坐标应从 0 到 1")
    previous = -1
    for x, v in points:
        if number(x) <= previous or not .099999 <= number(v) <= 10.00001:
            raise ValueError("曲线时间必须递增，速度范围 0.1–10×")
        previous = x
    locked = edit.get("lock", curve)
    length = old if locked else max(1/fps, snap(span/mean(points), fps))
    if curve and not locked:
        factor = span / (mean(points)*length)
        points = [(x, v*factor) for x, v in points]
        if any(not .099999 <= v <= 10.00001 for _, v in points):
            raise ValueError("帧对齐后倍率超出范围")
    timed(item, start, round(start+length, 9), source, points)

