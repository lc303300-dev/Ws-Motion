"""Schema checks shared with the offline reader. This module needs only Python."""

from __future__ import annotations

import math
import re


DIRECTIONS = ("left", "right", "up", "down", "grow", "shrink", "cw", "ccw")
PAGE = 40


def _number(x, lo, hi):
    return type(x) in (int, float) and math.isfinite(x) and lo <= x <= hi


def _vector(x, count, lo, hi, *, nullable=False):
    return isinstance(x, list) and len(x) == count and all(
        (nullable and n is None) or _number(n,lo,hi) for n in x)


def _valid_path(row):
    if set(row) - {"aspect","duration","screen","axes","overlap","travel","turns","phase","flags","evidence","curve"}:
        return False
    axes = row["axes"]
    if (not isinstance(axes,list) or len(axes) != len(set(axes)) or not set(axes) <= set(DIRECTIONS)
            or not isinstance(row["flags"],list) or not set(row["flags"]) <= {"mixed","perspective"}
            or not _number(row["duration"],.25,12) or not _number(row["aspect"],.05,20)
            or not _number(row["overlap"],0,1) or not _number(row["travel"],0,100)
            or not _vector(row["phase"],3,0,1,nullable=True)):
        return False
    events = [t for t in row["phase"] if t is not None]
    if events != sorted(events):
        return False
    for t,dimension,direction in row.get("turns",[]):
        if not _number(t,0,1) or dimension not in ("x","y","scale","roll") or direction not in axes:
            return False
    evidence = row["evidence"]
    if (not _number(evidence["support"],.5,1) or not _number(evidence["coverage"],.3,1)
            or not _number(evidence["inliers"],9,540)
            or type(evidence["pairs"]) is not int or not 3 <= evidence["pairs"] <= 3000):
        return False
    curve = row["curve"]
    if (not isinstance(curve,list) or len(curve) != 9 or curve[0] != [0,0,0,0]
            or not all(_vector(k,4,-1440,1440) and abs(k[2])<=3 for k in curve)):
        return False
    final = row["screen"]
    a,b,z,r = curve[-1]
    return all(_number(final[key], predicted-error, predicted+error) for key,predicted,error in (
        ("dx",a,.00006), ("dy",b,.00006), ("scale",math.exp(z),.00006*math.exp(z)+.00001),
        ("rollDeg",r,.0006)))


def checked_path(book, case, move):
    """Never accept a user path or autoload a linked file. Cases live inside this book."""
    if (not isinstance(case,str) or not re.fullmatch(r"R[0-9]{3}",case)
            or type(move) is not int or move < 1):
        raise ValueError("需要案例 ID 和从 1 开始的动作序号")
    try:
        item = book[case]["moves"][move-1]
        entry = dict(book[f"{case}/{move}"])
        motion = entry.pop("motion")
        required = {"overlap","travel","flags"}
        if (not isinstance(motion,dict) or not required <= motion.keys() <= required | {"turns"}
                or motion.keys() & entry.keys()):
            raise ValueError("运镜字段异常")
        row = {**entry, **motion}
        if (item["move"] == move and item["axes"] == row["axes"] and _valid_path(row)
                and abs(item["sec"][1]-item["sec"][0]-row["duration"]) < .00001):
            return row
    except (KeyError,IndexError,TypeError,ArithmeticError,ValueError):
        pass
    raise ValueError(f"运镜案例缺失或记录无效 {case}/{move}")


def verify_camera(book, cases, first):
    """Ensure the camera layer is aligned to the same films and shot ordinals."""
    if (book["meta"]["schema"] != 1 or {k for k in book if k.startswith("R") and "/" not in k} != first):
        raise ValueError("运镜证据 ID 与首批分镜不一致")
    expected = set(first)
    total = shots = 0
    for rid in sorted(first):
        data = book[rid]
        moves = data["moves"]
        count = cases[rid+"/stats"]["shots"]
        stamp, seq = cases[rid+"/seq"].split("|")
        bounds = [int(stamp)]
        for part in seq.split():
            bounds.append(bounds[-1]+int(part[1:]))
        if (not isinstance(moves,list) or not 1 <= len(moves) <= 3 or data["shots"] != count or
                not all(type(data[k]) is int and data[k]>=0 for k in ("complete","partial","unknown"))
                or sum(data[k] for k in ("complete","partial","unknown")) != count):
            raise ValueError(rid+" 运镜覆盖统计无效")
        shots += count
        seen = set()
        for i, item in enumerate(moves,1):
            key = f"{rid}/{i}"
            row = checked_path(book,rid,i)
            expected.add(key)
            n = item["shot"]
            # A frame may straddle a centisecond boundary in the older edit decision list.
            if (type(n) is not int or not 1 <= n <= count or item["cross"] not in ("strong","partial","sparse")
                    or item["basis"] not in ("scene","subject","layered","unclear")
                    or row["evidence"]["cross"] != item["cross"]
                    or row["evidence"]["replay"] not in ("strong","partial","sparse")
                    or not set(row["evidence"].get("variableAxes",[])) <= set(DIRECTIONS)
                    or item.get("variableAxes") != row["evidence"].get("variableAxes")
                    or any(name not in ("onset","peak","settled") or
                           row["phase"][("onset","peak","settled").index(name)] is not None
                           for name in row["evidence"].get("variablePhase",[]))
                    or not _vector(item["sec"],2,0,86400)
                    or item["sec"][0] < bounds[n-1]/100-.055 or item["sec"][1] > bounds[n]/100+.055
                    or not all(isinstance(item[k],str) and item[k].strip() for k in ("seen","use","risk"))
                    or tuple(item["sec"]) in seen or row["duration"] <= 0):
                raise ValueError(key+" 运镜与原案例不一致")
            seen.add(tuple(item["sec"]))
            total += 1
        tags = []
        for start in range(1, count+1, PAGE):
            key = f"{rid}/flow/{1+(start-1)//PAGE}"
            page = book[key]
            expected.add(key)
            if page["first"] != start or len(page["motion"]) != min(count-start+1, PAGE):
                raise ValueError(key+" 运镜顺序无效")
            for label in page["motion"]:
                if (label not in ("unknown","partial","brief","mixed","small") and
                        not set(label.split("+")) <= set(DIRECTIONS)):
                    raise ValueError(key+" 画面方向无效")
                tags.append(label)
        if tags.count("unknown") != data["unknown"] or tags.count("partial") != data["partial"]:
            raise ValueError(rid+" 运镜覆盖标记不一致")
    if {k for k in book if k.startswith("R")} != expected:
        raise ValueError("存在未登记的运镜记录")
    return dict(cases=len(first),moves=total,shots=shots)
