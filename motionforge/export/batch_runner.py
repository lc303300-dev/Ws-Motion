"""Spawn isolated per-project render workers and publish a quality-gate summary."""

import os
import re
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from multiprocessing import get_context
from pathlib import Path

from motionforge.export.ffmpeg_pipe import FORMATS, render_project
from motionforge.export.verify import verify
from motionforge.io import atomic_json
from motionforge.schema import load_project, read_spec


def batch_item(spec: Path, output: Path, bitrate: float, threads: int):
    project = load_project(spec)
    root = spec.parent
    rendered = render_project(project, root, output, bitrate_mbps=bitrate, threads=threads)
    source_path = root / "source.json"
    if source_path.is_file():
        source = read_spec(source_path)
        reference = root / source["reference"]
        background = root / source["background"]
        boxes = source.get("inkBoxes")
    else:
        reference, background, boxes = None, None, None
    check = verify(output, project, reference=reference, ink_background=background, ink_boxes=boxes)
    atomic_json(output.with_suffix(".verify.json"), check)
    return {"spec": str(spec), "render": rendered, "verification": check, "pass": check["pass"]}


def expand(paths):
    specs = []
    for path in paths:
        if path.is_dir():
            direct = path / "spec.json"
            values = [direct] if direct.is_file() else sorted(path.rglob("spec.json"))
            specs.extend(file.resolve() for file in values)
        else:
            specs.append(path.resolve(strict=True))
    unique = list(dict.fromkeys(specs))
    if not unique:
        raise ValueError("no project specs were selected")
    return unique


def batch(paths, output: Path, *, workers=3, format="mp4", bitrate=25.0):
    if workers < 1 or workers > 4:
        raise ValueError("workers must be between 1 and 4")
    jobs = expand(paths)
    workers = min(workers, len(jobs))
    threads = max(1, min(4, (os.cpu_count() or 4) // workers))
    start = time.perf_counter()
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    result = [None] * len(jobs)
    with ProcessPoolExecutor(max_workers=workers, mp_context=get_context("spawn")) as pool:
        running = {}
        for i, spec in enumerate(jobs):
            segment = re.sub(r"[^\w-]+", "-", spec.parent.name, flags=re.UNICODE).strip("-")[:56] or "motion"
            target = output / f"{i + 1:02d}-{segment}{FORMATS[format]}"
            running[pool.submit(batch_item, spec, target, bitrate, threads)] = i
        for future in as_completed(running):
            i = running[future]
            try:
                result[i] = future.result()
            except Exception as error:
                result[i] = {"spec": str(jobs[i]), "pass": False, "error": str(error)}
    report = {"pass": all(item["pass"] for item in result), "clips": len(jobs), "workers": workers,
              "seconds": round(time.perf_counter() - start, 3), "jobs": result}
    atomic_json(output / "batch-report.json", report)
    return report
