"""Project output paths and atomic UTF-8 writes."""

import json
import os
import tempfile
from pathlib import Path


def is_golden_fixture(path: Path, tasks: Path) -> bool:
    """Keep the regression fixture out of production lookup, including linked aliases."""
    root = tasks.resolve()
    for candidate in (path.absolute(), path.resolve()):
        if not candidate.is_relative_to(root):
            continue
        parts = candidate.relative_to(root).parts
        index = 2 if parts and parts[0].casefold() == "_archive" else 0
        if len(parts) > index and parts[index].casefold() == "golden":
            return True
    return False


def project_delivery_directory(project_root: Path) -> Path:
    task_root = project_root.parent if project_root.name.casefold() == "project" else project_root
    return task_root / "04-deliver"


def atomic_text(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}", suffix=".tmp")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def atomic_json(path: Path, value, *, ascii_only=False):
    atomic_text(path, json.dumps(value, ensure_ascii=ascii_only, indent=2, allow_nan=False) + "\n")
