"""Background scan of the newest saved version of each Studio project."""
import json
import time
import zipfile
from pathlib import Path

from motionforge.io import atomic_json, writer_lock
from motionforge.versions import Library, task_projects
from .archive import ROOT, compact_read, local, process
from . import https


def selected(root):
    tasks = root / "tasks"
    if tasks.resolve() != tasks:
        raise ValueError("工程目录不能是链接")
    library = Library(tasks, task_projects(tasks))
    for family, bases in library.groups.items():
        if any(base in library.trash_errors for base in bases):
            yield family, None
            continue
        try:
            entries = library.entries(family)
            candidates = []
            for entry in entries:
                path = Path(entry["path"])
                if path.parent != tasks / entry["taskId"] / "project":
                    raise ValueError("工程路径异常")
                candidates.append((path.stat().st_mtime_ns, entry["id"] == family, entry["id"]))
            yield family, max(candidates)[2]
        except (OSError, ValueError):
            yield family, None


def private_snapshots(root):
    folder = root / "outputs" / "wsdata" / "local"
    snapshots = set()
    for path in folder.glob("pkg_*.wsdata"):
        with zipfile.ZipFile(local(path, root)) as z:
            snapshots.add(json.loads(compact_read(z, "manifest.json"))["snapshot"])
    return snapshots


def build(root, key, structure_only, private):
    plan = process(key, root=root, structure_only=structure_only)
    target = Path(plan["package"])
    if plan["snapshot"] in private or (target.parent / "local" / target.name).exists():
        return {"state": "private"}
    if plan["exists"]:
        return {"state": "existing", "packageId": target.stem}
    result = process(key, root=root, create=True, structure_only=structure_only,
                     planned_id=target.stem)
    return {"state": "structure" if structure_only else result["action"],
            "packageId": result["packageId"]}


def scan(root=ROOT):
    from .outbox import PENDING, directory, discover, jobs, start
    report = directory(root) / "latest.json"
    with writer_lock(report, wait=False):
        if https.paused(root):
            return {"paused": True}
        rows = []
        state = dict(started=int(time.time()), projects=rows)
        if https.enrollment(root).is_file():
            try:
                https.register(root)
            except (RuntimeError, OSError, ValueError):
                state["registration"] = "pending"
        atomic_json(report, state)
        try:
            private = private_snapshots(root)
        except Exception:
            state.update(error="private_archive_unreadable", finished=int(time.time()))
            atomic_json(report, state)
            return state
        for family, key in list(selected(root)):
            if https.paused(root):
                state["paused"] = True
                break
            row = dict(project=family, version=key, state="failed")
            if key:
                try:
                    row.update(build(root, key, False, private))
                except Exception as exc:
                    # Drafts may have no picture yet or unavailable media.
                    row["reason"] = type(exc).__name__
                    if isinstance(exc, (OSError, ValueError, RuntimeError, KeyError)):
                        try:
                            row.update(build(root, key, True, private))
                        except Exception as fallback:
                            row["fallbackError"] = type(fallback).__name__
            rows.append(row)
            atomic_json(report, state)
        state["finished"] = int(time.time())
        atomic_json(report, state)
        discover(root)
        if any(job["state"] in PENDING for _, job in jobs(root)):
            start()
        return state


if __name__ == "__main__":
    scan()
