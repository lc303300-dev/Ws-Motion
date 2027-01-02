"""On-demand retrieval. No video, search service, embedding model or user profile."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

from motionforge.experience import load
from motionforge.experience_camera import checked_path

from .camera_path import compare


def _book():
    path = Path(__file__).resolve().parents[2] / "knowledge/guides/av-camera.guide.json"
    book = load(path)
    if book.get("meta",{}).get("schema") != 1:
        raise ValueError("请先核验运镜经验版本")
    return book


def exemplar(case, move):
    book = _book()
    path = checked_path(book,case,move)
    notes = book[case]["moves"][move-1]
    flags = list(path["flags"])
    if notes["basis"] != "scene":
        flags.append("limitedBackground")
    if path["evidence"].get("variableAxes"):
        flags.append("axisSensitive")
    if path["evidence"]["replay"] == "sparse":
        flags.append("sparseReplay")
    return {**path,"status":"measured","flags":flags,"origin":"portableCase",
            **{k:notes[k] for k in ("basis","shot","sec","seen","use","risk")}}


def _shape(path):
    # Compare position AND the order of increments. Returning to the start can
    # otherwise look identical to a hold. Equal phase handles differing frame rates.
    curve = np.array(path["curve"]) * [1.,1.,.5,math.pi/360]
    v = np.concatenate((curve[1:].ravel(), 2*np.diff(curve,axis=0).ravel()))
    n = np.linalg.norm(v)
    return v/max(n,.00001)


def matches(reference,count):
    """Return a few screen analogues, without ranking the creative quality of any shot."""
    if type(count) is not int or not 1 <= count <= 3:
        raise ValueError("match 需要 1–3 个本地参考动作")
    if reference.get("status") != "measured" or {"driftOrLayers","subjectLost"}.intersection(reference["flags"]):
        return []
    book = _book()
    shape = _shape(reference)
    axes = set(reference["axes"])
    choices = []
    for rid,record in book.items():
        if not rid.startswith("R") or "/" in rid:
            continue
        for item in record["moves"]:
            if item["basis"] not in ("scene","layered") or item["cross"] == "sparse":
                continue
            path = checked_path(book,rid,item["move"])
            stable = [a for a in path["axes"] if a not in path["evidence"].get("variableAxes",())]
            if axes:
                if not axes.intersection(stable):
                    continue
                cosine = float(shape @ _shape(path))
                if cosine < .55:
                    continue
            elif path["axes"] or path["travel"] > .025 or reference["travel"] > .025:
                continue
            else:
                cosine = 1.
            amplitude = abs(math.log((path["travel"]+.01)/(reference["travel"]+.01)))
            ratio = abs(math.log(path["aspect"]/reference["aspect"]))
            cost = 1-cosine + .1*amplitude + .14*ratio + .08*abs(path["overlap"]-reference["overlap"])
            if item["basis"] == "layered":
                cost += .13
            if item["cross"] == "partial" or "mixed" in path["flags"]:
                cost += .08
            if path["evidence"]["replay"] == "sparse" or path["evidence"].get("variableAxes"):
                cost += .07
            choices.append((cost,rid,item["move"],item,path))
    results,used = [],set()
    for _,rid,move,item,path in sorted(choices):
        if rid in used:
            continue
        diff = compare(reference,{"status":"measured",**path})
        stable = [a for a in item["axes"] if a not in item.get("variableAxes",())]
        if item.get("variableAxes"):
            diff["flags"].append("axisSensitive")
        if path["evidence"]["replay"] == "sparse":
            diff["flags"].append("sparseReplay")
        results.append(dict(case=rid,move=move,basis=item["basis"],axes=stable,
                            seen=item["seen"],use=item["use"],risk=item["risk"],
                            delta=diff["endDelta"],durationRatio=diff["durationRatio"],
                            flags=diff["flags"]))
        used.add(rid)
        if len(results) == count:
            break
    return results
