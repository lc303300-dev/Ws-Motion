"""Screen-space diagnostics on rendered frames, without a Blender dependency."""
from pathlib import Path
import tempfile

import av
import cv2
import numpy as np
from PIL import Image

from motionforge.blender.bridge import signature
from motionforge.blender.review import sheet
from motionforge.io import atomic_json


def margins(frame):
    if not any(c.is_alpha for c in frame.format.components):
        raise ValueError("视频解码后没有 Alpha 通道，请去掉 --alpha")
    mask = frame.to_ndarray(format="rgba")[:, :, 3] >= 16
    x = np.flatnonzero(mask.any(axis=0))
    y = np.flatnonzero(mask.any(axis=1))
    if not len(x):
        return None
    return [int(x[0]), int(y[0]), int(frame.width-1-x[-1]), int(frame.height-1-y[-1])]


def proxy(frame):
    scale = min(1, 384/max(frame.width, frame.height))
    rgba = frame.reformat(width=max(1, round(frame.width*scale)), height=max(1, round(frame.height*scale)),
                          format="rgba").to_ndarray()
    # Composite straight alpha onto neutral grey so hidden RGB cannot trigger cuts.
    a = rgba[:, :, 3:].astype(np.uint16)
    return ((rgba[:, :, :3]*a+64*(255-a)+127)//255).astype(np.uint8)


def transition(a, b):
    diff = cv2.absdiff(a, b)
    result = dict(change=round(float(diff.mean()), 4), active=round(float((diff.max(axis=2)>8).mean()), 5))
    gray = cv2.cvtColor(a, cv2.COLOR_RGB2GRAY)
    other = cv2.cvtColor(b, cv2.COLOR_RGB2GRAY)
    result["lumaDelta"] = round(float(other.mean()-gray.mean()), 3)
    if min(gray.shape) < 16:
        return result
    points = cv2.goodFeaturesToTrack(gray, 120, .02, 6)
    if points is not None and len(points) >= 6:
        new, status, _ = cv2.calcOpticalFlowPyrLK(gray, other, points, None)
        back, ok, _ = cv2.calcOpticalFlowPyrLK(other, gray, new, None)
        valid = (status[:, 0] & ok[:, 0]).astype(bool) & (np.linalg.norm((back-points)[:, 0], axis=1)<1.5)
        if valid.sum() >= 6:
            flow = (new-points)[valid, 0]*100/max(gray.shape)
            result.update(tracked=int(valid.sum()), drift=[round(float(v), 4) for v in np.median(flow, axis=0)],
                          speed=round(float(np.median(np.linalg.norm(flow, axis=1))), 4))
    return result


def diagnose(rows, cuts, loop):
    # Robust, local thresholds. Values are review cues, not a quality score.
    findings = []
    if not rows:
        return findings
    changes = [row["change"] for row in rows]
    for i, row in enumerate(rows):
        f = row["to"]
        if f in cuts:
            continue
        neighbors = [changes[j] for j in range(max(0, i-6), min(len(rows), i+7))
                     if j != i and rows[j]["to"] not in cuts]
        median = float(np.median(neighbors)) if neighbors else 0
        if neighbors and row["change"] > max(10, 4*median):
            findings.append(dict(kind="loopJump" if loop and f == 0 else "jump", frame=f, change=row["change"]))
        if i and row["from"] not in cuts:
            prev = rows[i-1]
            if (row["lumaDelta"]*prev["lumaDelta"] < 0 and min(abs(row["lumaDelta"]), abs(prev["lumaDelta"])) > 20
                    and abs(row["lumaDelta"]+prev["lumaDelta"]) < 10):
                findings.append(dict(kind="flash", frame=row["from"]))
            if "drift" in row and "drift" in prev:
                acceleration = float(np.linalg.norm(np.subtract(row["drift"], prev["drift"])))
                row["driftChange"] = round(acceleration, 4)
                if acceleration > 3 and np.dot(row["drift"], prev["drift"]) < 0:
                    findings.append(dict(kind="reversal", frame=row["from"], driftChange=row["driftChange"]))
    holds = []
    for row in rows:
        if row["to"] in cuts or row["to"] == 0 or row["change"] > .25 or row["active"] > .001:
            continue
        if holds and holds[-1]["end"] == row["from"]:
            holds[-1]["end"] = row["to"]
        else:
            holds.append(dict(kind="hold", frame=row["from"], end=row["to"]))
    return sorted(findings+holds, key=lambda item: item["frame"])


def analyze_video(args, work):
    source = args.source.resolve(strict=True)
    initial = signature(source)
    cuts = set(args.cuts)
    rows = []
    edges = []
    with av.open(str(source)) as media:
        if not media.streams.video:
            raise ValueError("没有视频流")
        stream = media.streams.video[0]
        fps = float(stream.average_rate or stream.guessed_rate or 0)
        count = 0
        for frame in media.decode(stream):
            if args.alpha:
                edges.append(margins(frame))
            current = proxy(frame)
            if count == 0:
                first = current
            elif current.shape != previous.shape:
                raise ValueError("视频中途改变了尺寸")
            else:
                rows.append({"from": count-1, "to": count, "time": frame.time, **transition(previous, current)})
            previous = current
            count += 1
    if count < 2 or any(not 0 < f < count for f in cuts):
        raise ValueError("至少需要两帧，切点应为首帧之后有效的零基帧号")
    if args.loop:
        rows.append({"from": count-1, "to": 0, "time": 0, **transition(previous, first)})
    findings = diagnose(rows, cuts, args.loop)
    selected = set(range(count)) if count <= 12 else {round((count-1)*i/5) for i in range(6)}
    alpha = {}
    if edges:
        valid = [(i, box) for i, box in enumerate(edges) if box is not None]
        closest = [min(valid, key=lambda item: item[1][axis]) for axis in range(4)] if valid else []
        selected.update(i for i, _ in closest)
        empty = [i for i, box in enumerate(edges) if box is None]
        selected.update(empty[:1])
        alpha = dict(minPixelsLTRB=[box[axis] for axis, (_, box) in enumerate(closest)],
                     closestFramesLTRB=[i for i, _ in closest], emptyCount=len(empty))
    for item in findings[:5]:
        selected.update(f for f in (item["frame"]-1, item["frame"], item["frame"]+1, item.get("end", -1))
                        if 0 <= f < count)
    work.mkdir(parents=True, exist_ok=True)
    job = Path(tempfile.mkdtemp(dir=work, prefix="motion-"))
    entries = []
    with av.open(str(source)) as media:
        for i, frame in enumerate(media.decode(video=0)):
            if i in selected:
                path = job/f"frame-{i}.png"
                Image.fromarray(proxy(frame)).save(path)
                entries.append((f'frame {i}', path))
    if len(entries) != len(selected) or signature(source) != initial:
        raise ValueError("视频已变化，重新执行动态检查")
    sheet(entries, job/"motion.png")
    summary = dict(source=str(source), fps=fps, frames=count, cuts=sorted(cuts), loop=args.loop,
                   report=str(job/"motion.json"), sheet=str(job/"motion.png"), findingCount=len(findings),
                   sheetFrames=sorted(selected), **alpha)
    atomic_json(job/"motion.json", dict(**summary, findings=findings, transitions=rows, marginsPixelsLTRB=edges))
    return dict(**summary, findings=findings[:20])
