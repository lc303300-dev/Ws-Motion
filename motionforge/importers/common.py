"""Build a task-contained project from imported page assets."""

import hashlib
import shutil
from pathlib import Path

from PIL import Image

from motionforge.io import atomic_json
from motionforge.schema import Project


def color(rgb, opacity=1.0):
    values = [int(min(255, max(0, round(component)))) for component in rgb]
    if len(values) == 1:
        values *= 3
    if opacity < 1:
        values.append(round(opacity * 255))
    return "#" + bytes(values[:4]).hex()


def project_doc(title, canvas, render, fps, duration, layers, assets, fonts):
    return {"schemaVersion": "1.0",
            "meta": {"title": title, "designCanvas": dict(zip(("width", "height"), canvas)),
                     "renderCanvas": dict(zip(("width", "height"), render)), "fps": fps, "duration": duration,
                     "backgroundColor": "#FFFFFF", "stillWindows": [[max(0, duration - 7 / fps), duration - 1 / fps]]
                     if duration >= 8 / fps else []},
            "assets": assets, "fonts": fonts,
            "compositions": {"main": {"width": canvas[0], "height": canvas[1], "duration": duration, "layers": layers}}}


def save_project(root: Path, project, reference=None):
    Project.model_validate(project)
    atomic_json(root / "spec.json", project)
    if reference is not None:
        atomic_json(root / "source.json", reference)
    return root / "spec.json"


def image_pair(reference, background, size, root):
    assets = root / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    for src, dst in ((reference, root / "reference.png"), (background, assets / "background.png")):
        if src.resolve() == dst.resolve():
            continue
        with Image.open(src) as image:
            converted = image.convert("RGB")
            if converted.size != size:
                converted = converted.resize(size, Image.Resampling.LANCZOS)
            converted.save(dst)
    return root / "reference.png", assets / "background.png"


def copy_font(source, root):
    with source.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()[:20]
    name = digest + source.suffix.lower()
    path = root / "assets/fonts" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        shutil.copyfile(source, path)
    return path.relative_to(root).as_posix()
