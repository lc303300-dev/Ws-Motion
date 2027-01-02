"""Offline camera observations for hand-picked windows of a frozen study."""

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path

import av
import cv2
import numpy as np

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from motionforge.core import camera_evidence, camera_geometry, camera_motion, camera_path, media_video
from motionforge.io import file_digest, file_version, regular_file
from motionforge.studio import camera_analysis
from scripts import reference_study as study


def engine():
    modules = camera_analysis, camera_motion, camera_path, camera_evidence, camera_geometry, media_video
    code = {m.__name__.split(".")[-1]: hashlib.sha256(Path(m.__file__).read_bytes()).hexdigest() for m in modules}
    return dict(code=code, av=av.__version__, ffmpeg=av.ffmpeg_version_info, cv2=cv2.__version__, numpy=np.__version__)


def local(path):
    if (not path.is_absolute() or path.anchor.startswith(("//", "\\\\"))
            or any(":" in p or p.endswith((".", " ")) or Path(p).is_reserved() for p in path.parts[1:])):
        raise ValueError("无效路径")
    if os.name == "nt":
        import ctypes
        if ctypes.windll.kernel32.GetDriveTypeW(path.anchor) == 4:
            raise ValueError("拒绝网络驱动器")
    study.guard(path)
    if path.exists() and not path.is_dir():
        info = path.lstat()
        if not regular_file(info) or info.st_nlink != 1:
            raise ValueError("拒绝硬链接或特殊文件")
    return path


def verify(source, row):
    # Only the first registered copy. Never walk a directory, even for a missing source.
    name = row["paths"][0]
    rel = Path(name)
    if rel.anchor or rel.as_posix() != name or "\\" in name or rel.suffix.lower() not in study.VIDEO:
        raise ValueError("清单路径异常")
    if source.is_dir():
        source = local(source / rel)
    elif name != source.name:
        raise ValueError("单文件路径异常")
    info = source.lstat()
    if not regular_file(info) or info.st_size != row["bytes"] or file_digest(source) != row["sha256"]:
        raise ValueError("原片已变化")
    return source, file_version(info)


def measure(path, params):
    # The schema requires a main composition. Only assetId is measured, on the original PTS.
    canvas = dict(width=480, height=270)
    doc = dict(schemaVersion="1.0", meta=dict(designCanvas=canvas, renderCanvas=canvas, duration=12),
               compositions=dict(main=dict(**canvas, duration=12, layers=[])),
               assets=dict(clip=dict(type="video", src=path.name)))
    options = dict(reference=dict(assetId="clip", **params), detail=True)
    try:
        return camera_analysis.report(path.parent / "spec.json", doc, options)["reference"]
    except (ValueError, OverflowError):
        return dict(status="failed", code="invalidWindow")
    except (OSError, RuntimeError, cv2.error):
        return dict(status="failed", code="analysis")


def review(source, row, windows, previous):
    def key(params):
        return json.dumps(params, sort_keys=True, allow_nan=False)

    cache = {key(w["params"]): w["result"] for w in previous
             if w["result"]["status"] in ("measured", "inconclusive")
             and w["result"].get("code") not in ("offline", "decode")}
    results, reused = [], 0
    try:
        path, stamp = verify(source, row)
        for params in windows:
            if file_version(local(path).lstat()) != stamp:
                raise ValueError("原片已变化")
            result = cache.get(key(params))
            if result is None:
                result = measure(path, params)
            else:
                reused += 1
            results.append(dict(params=params, result=result))
        if file_version(local(path).lstat()) != stamp:
            raise ValueError("原片已变化")
    except (OSError, ValueError):
        return [dict(params=p, result=dict(status="failed", code="source")) for p in windows], 0
    return results, reused


def run(batch, only=None):
    if not re.fullmatch(r"\w[\w-]{0,63}", batch) or Path(batch).is_reserved():
        raise ValueError("批次号异常")
    folder = study.ROOT / "outputs" / "reference-studies" / batch
    manifest, plan, freeze, request = (study.read(local(folder / f"{name}.json"), batch)
                                      for name in ("manifest", "plan", "freeze", "camera-windows"))
    if manifest.get("frozen") is not True or freeze != study.seal(manifest, plan):
        raise ValueError("请核对冻结记录")
    rows = {f"{batch}-{i:04d}": row for i, row in enumerate(manifest["items"], 1)}
    items = request["items"]
    if (request.keys() != {"version", "batch", "items"} or not isinstance(items, dict) or not items
            or any(k not in rows or k != rows[k]["id"] or not rows[k]["paths"] for k in items)
            or only is not None and (not only or len(set(only)) != len(only) or not set(only) <= items.keys())):
        raise ValueError("请选择已登记且有窗口的片号")
    selected = only or items
    for k in selected:
        if (not isinstance(items[k], list) or not items[k] or any(
                not isinstance(w, dict) or w.keys() - {"start", "end", "subject", "exclude", "focalWidth"}
                for w in items[k])):
            raise ValueError("仅接受原片窗口参数")
        json.dumps(items[k], allow_nan=False)
    source = local(Path(manifest["source"]))
    if (folder / "camera-results").is_relative_to(source):
        raise ValueError("研究记录必须与来源目录分开")
    version = engine()
    counts = dict(clips=len(selected), measured=0, inconclusive=0, failed=0, reused=0)
    for k in selected:
        target = local(folder / "camera-results" / f"{k}.json")
        old = study.read(target, batch) if target.exists() else None
        if old is not None and (old.get("tool") != "reference-camera" or old.get("id") != k):
            raise ValueError("目标文件不属于本工具")
        record = dict(version=1, batch=batch, tool="reference-camera", id=k, sha256=rows[k]["sha256"], engine=version)
        previous = old["windows"] if old and old["sha256"] == record["sha256"] and old["engine"] == version else []
        record["windows"], reused = review(source, rows[k], items[k], previous)
        counts["reused"] += reused
        for window in record["windows"]:
            counts[window["result"]["status"]] += 1
        if old != record:
            if (study.read(target, batch) if local(target).exists() else None) != old:
                raise ValueError("目标文件已变动")
            target.parent.mkdir(exist_ok=True)
            study.save({target: record})
    return counts


def main(argv=None):
    parser = argparse.ArgumentParser(description="按已冻结清单和 camera-windows.json 复核运镜")
    parser.add_argument("batch")
    parser.add_argument("--only", nargs="+", help="仅核验所选片号")
    args = parser.parse_args(argv)
    try:
        counts = run(args.batch, args.only)
    except (OSError, KeyError, TypeError, AttributeError, ValueError, OverflowError):
        print(json.dumps(dict(errors=1)))
        return 2
    print(json.dumps(counts))
    return int(bool(counts["failed"]))


if __name__ == "__main__":
    cv2.setNumThreads(2)
    raise SystemExit(main())
