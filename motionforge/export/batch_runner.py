"""Spawn isolated per-project render workers and publish a quality-gate summary."""

import os
import re
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from multiprocessing import get_context
from pathlib import Path

from motionforge.export.bundle import submission_files
from motionforge.export.delivery import publish_movie
from motionforge.export.ffmpeg_pipe import FORMATS, MAX_RENDER_PROCESSES, render_project
from motionforge.export.verify import verify
from motionforge.io import atomic_json
from motionforge.schema import load_project, read_spec


def batch_item(spec: Path, output: Path, bitrate: float, threads: int, worker_limit=None):
    project = load_project(spec)
    root = spec.parent
    source_path = root / "source.json"
    if source_path.is_file():
        source = read_spec(source_path)
        reference = root / source["reference"]
        background = root / source["background"]
        boxes = source.get("inkBoxes")
    else:
        reference, background, boxes = None, None, None
    return render_checked(spec, project, output, bitrate, threads=threads, worker_limit=worker_limit,
                          reference=reference, ink_background=background, ink_boxes=boxes)


def render_checked(spec, project, output, bitrate, *, threads=None, worker_limit=None, frame_range=None,
                   resume_mib=0, **verification):
    """Use the same staged render and quality gates for single and batch CLI output."""
    sources = submission_files(spec, [project.model_dump(by_alias=True, exclude_none=True)])
    output = output.absolute()
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".batch-") as staging:
        pending = Path(staging) / output.name
        rendered = render_project(project, spec.parent, pending, bitrate_mbps=bitrate, threads=threads,
                                  worker_limit=worker_limit, frame_range=frame_range,
                                  **({"resume_mib":resume_mib} if resume_mib else {}))
        check = verify(pending, project, frame_range=frame_range, **verification)
        sources.verify(lambda: None)
        path, warnings = publish_movie(pending, output, check)
        rendered["output"] = str(path)
    return {"spec": str(spec), "render": rendered, "verification": check, "pass": check["pass"],
            "warnings": warnings}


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
    cpu = os.cpu_count() or 4
    threads = max(1, min(12 if workers == 1 else 4, cpu // workers))
    limit = max(1, min(MAX_RENDER_PROCESSES, cpu // 3) // workers)
    start = time.perf_counter()
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    result = [None] * len(jobs)
    requests = []
    for i, spec in enumerate(jobs):
        segment = re.sub(r"[^\w-]+", "-", spec.parent.name, flags=re.UNICODE).strip("-")[:56] or "motion"
        target = output / f"{i + 1:02d}-{segment}{FORMATS[format]}"
        requests.append((spec, target, bitrate, threads, limit))
    if workers == 1:
        for i, args in enumerate(requests):
            try:
                result[i] = batch_item(*args)
            except Exception as error:
                result[i] = {"spec": str(jobs[i]), "pass": False, "error": str(error)}
    else:
        with ProcessPoolExecutor(max_workers=workers, mp_context=get_context("spawn")) as pool:
            running = {pool.submit(batch_item, *args): i for i, args in enumerate(requests)}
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
