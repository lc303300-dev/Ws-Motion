"""MotionForge 1.0 project protocol."""

from pathlib import Path

from .project import Project, load_project, read_spec

SOURCE_STAMP = tuple(sorted((file.name, file.stat().st_mtime_ns) for file in Path(__file__).parent.glob("*.py")))

__all__ = ["Project", "load_project", "read_spec"]
