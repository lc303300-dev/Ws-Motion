"""One-shot offline delivery jobs. No desktop, audio device, network or DAW."""

from pathlib import Path
import tempfile
import time
import re
from .build import digest, render
from .score import read, save, validate, Clock


def prepare(plan):
    config = read(plan)
    root = plan.parent.resolve()
    if config.get("version") != 1 or not config.get("versions"):
        raise ValueError("Expected version 1 and at least one delivery")

    def relative(name):
        f = (root / name).resolve(strict=True)
        if Path(name).is_absolute() or not f.is_relative_to(root) or not f.is_file():
            raise ValueError(f"Invalid input {name}")
        return f

    names = set()
    jobs = []
    for entry in config["versions"]:
        name = entry["id"]
        if (
            not re.fullmatch("[A-Za-z0-9][A-Za-z0-9_-]{0,63}", name)
            or Path(name).is_reserved()
            or name.casefold() in names
        ):
            raise ValueError("Reserved or duplicate job name")
        names.add(name.casefold())
        b, s, t = map(
            relative, [entry["brief"], entry["score"], entry.get("template") or config["template"]]
        )
        brief, score, palette = read(b), read(s), read(t)
        validate(brief, score, palette)
        if Clock(brief, score)(score["length_beats"]) != brief["duration_samples"]:
            raise ValueError(f"{name}: score and brief differ in length")
        jobs.append((name, b, s, t))
    return jobs


def produce(plan, target, archive=False):
    started = time.perf_counter()
    jobs = prepare(plan)
    if target.exists():
        raise FileExistsError("Choose a new output directory")
    target.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        stage = Path(tmp) / "production"
        stage.mkdir()
        out = {"version": 1, "backend": "offline", "plan_sha256": digest(plan), "versions": []}
        for name, b, s, t in jobs:
            version = stage / name
            result = render(
                plan.parent, version, None, None, s, t, b, cache_dir=target.parent / ".stems"
            )
            info = dict(
                id=name,
                master=name + "/master.wav",
                preview=name + "/preview.mp3",
                sha256=digest(version / "master.wav"),
                render_seconds=result["seconds"],
                cache_hits=result["cache_hits"],
                integrated_lufs=result["integrated_lufs"],
                true_peak_dbtp=result["true_peak_dbtp"],
                samples=result["decoded_samples"],
            )
            if archive:
                from .handoff import pack

                zipfile = stage / (name + ".zip")
                info.update(archive=zipfile.name, archive_sha256=pack(version, zipfile)["sha256"])
            out["versions"].append(info)
        out["seconds"] = round(time.perf_counter() - started, 3)
        save(stage / "deliveries.json", out)
        stage.rename(target)
    return out
