"""Project output paths and atomic UTF-8 writes."""

import json
import os
import tempfile
import time
from pathlib import Path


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
        # A Windows preview/read can hold the destination open very briefly. Retry
        # just the atomic rename, never repeat the operation that produced the file.
        for delay in (.01, .025, .05, .1, None):
            try:
                os.replace(name, path)
                break
            except PermissionError:
                if os.name != "nt" or delay is None:
                    raise
                time.sleep(delay)
    finally:
        Path(name).unlink(missing_ok=True)


def atomic_json(path: Path, value, *, ascii_only=False):
    atomic_text(path, json.dumps(value, ensure_ascii=ascii_only, indent=2, allow_nan=False) + "\n")
