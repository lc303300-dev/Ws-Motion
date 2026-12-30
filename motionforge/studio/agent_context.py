"""Version-local, content-addressed outlines. No media, secrets or chat history."""
import json
import re

from motionforge.core.timebase import frame_count
from motionforge.io import atomic_json
from motionforge.schema import read_spec
from .cut_edits import rows
from .review import fingerprint
from .runtime import tasks_root


def dependency_stamp(root, doc):
    # Stat only project-local references. No file contents or external originals.
    names = set()
    for asset in doc.get("assets", {}).values():
        names.update(asset.get(k) for k in ("src", "inputLut", "cameraSync"))
    for font in doc.get("fonts", {}).values():
        names.update(font.get(k) for k in ("file", "subsetFile"))
    names.update(item.get("lut") for item in doc.get("adjustments", []))
    for comp in doc["compositions"].values():
        names.update((layer.get("grade") or {}).get("inputLut") for layer in comp.get("layers", []))
    stamps = {}
    for name in names:
        if not name:
            continue
        try:
            file = (root / name).resolve()
            if file.is_relative_to(root):
                stat = file.stat()
                stamps[name] = [stat.st_size, stat.st_mtime_ns, stat.st_ino]
        except OSError:
            stamps[name] = None
    return fingerprint(stamps)


def snapshot(path, doc):
    # Separate global metadata and nested compositions from main timeline items.
    main = doc["compositions"]["main"]
    comps = dict(doc["compositions"], main={k:v for k,v in main.items() if k != "layers"})
    audio = {k:v for k,v in doc.get("audio", {}).items() if k != "tracks"}
    other = dict(doc, compositions=comps, audio=audio, adjustments=[])
    task = path.parent.parent
    notes = {}
    for key in ("00-brief.md", "task.json", "02-work/intake.json", "02-work/review/" + path.name):
        file = task/key
        if file.is_file() and file.resolve().is_relative_to(task):
            notes[key] = fingerprint(file.read_text(encoding="utf-8-sig", errors="replace"))
    if path.parent.name == "project" and (task/"02-work/workbench").is_dir():
        from . import native_log
        # Undo may bring the document back to the exact same state. Only additional
        # facts, not the existence of intervening edits, invalidate the notes.
        facts = [e for e in native_log.events(path) if e["kind"] != "edit"]
        if facts:
            notes["decisions"] = fingerprint(facts)
        external = native_log.checked(native_log.directory(path).parent / "finishing.json")
        if external.is_file():
            TASKS = tasks_root()
            from .finishing import links_for
            from motionforge.versions import version_key, version_name
            if task.is_relative_to(TASKS):
                version = version_key(task.relative_to(TASKS).as_posix(), version_name(path))
                links = links_for(path, project_id=version, live_spec=doc)
                if links:
                    notes["finishing"] = fingerprint(links)
    timeline = {r["key"]: [fingerprint(r["item"]), r["start"], r["end"], r["index"]]
                for r in rows(doc)}
    sections = {k:fingerprint(v) for k,v in other.items()}
    sections["mediaFiles"] = dependency_stamp(path.parent, doc)
    return dict(version=path.name, project=fingerprint(str(path.parent)), fingerprint=fingerprint(doc),
                notes=notes, rows=timeline, sections=sections)


def folder(path):
    TASKS = tasks_root()
    root = path.resolve().parent
    cache = root / ".cache" / "agent-context" / fingerprint(path.name)[:16]
    if not root.is_relative_to(TASKS.resolve()) or cache.resolve() != cache:
        raise ValueError("接力缓存仅支持本工作区任务")
    return cache


def save(path, data):
    base = folder(path)
    token = fingerprint(data)[:24]
    file = base / (token + ".json")
    if file.is_symlink():
        raise ValueError("缓存不能为链接")
    # Replacing atomically also repairs a corrupted cache on a fresh checkpoint.
    atomic_json(file, data)
    # Bound retained history. Only our own named cache entries are disposable.
    try:
        files = [f for f in base.glob("*.json") if re.fullmatch("[0-9a-f]{24}[.]json", f.name)]
        for old in sorted(files, key=lambda f: f.stat().st_mtime_ns, reverse=True)[24:]:
            if old != file:
                old.unlink(missing_ok=True)
    except OSError:
        pass
    return token


def previous(path, token):
    if not isinstance(token, str) or not re.fullmatch("[0-9a-f]{24}", token):
        raise ValueError("无效的接力 cursor")
    base = folder(path)
    file = (base / (token + ".json")).resolve()
    if file.parent != base or not file.is_file():
        raise ValueError("接力记录不存在、已过期或属于其他版本，请重新获取 context")
    data = json.loads(file.read_text(encoding="utf-8"))
    if fingerprint(data)[:24] != token or data["version"] != path.name:
        raise ValueError("接力记录损坏，请重新获取 context")
    return data


def differences(old, new):
    result = {}
    for name in ("sections", "notes", "rows"):
        a, b = old[name], new[name]
        result[name] = sorted(k for k in a.keys() | b.keys() if a.get(k) != b.get(k))
    return result


def record_change(path, before, after, operation):
    # Cache failure must never make a successful write look like a failed edit.
    try:
        old, new = snapshot(path, before), snapshot(path, after)
        changed = differences(old, new)
        result = {"before": save(path, old), "cursor": save(path, new)}
        record = dict(result, operation=operation, changed=changed["rows"][:12], count=len(changed["rows"]),
                      sections=changed["sections"], fingerprint=new["fingerprint"])
        atomic_json(folder(path) / "last-edit.json", record)
        return result
    except (OSError, ValueError, KeyError, TypeError) as err:
        return {"cacheWarning": str(err)[:160]}


def last_edit(path, doc):
    try:
        receipt = folder(path) / "last-edit.json"
        if receipt.is_file() and not receipt.is_symlink() and receipt.stat().st_size < 65536:
            record = json.loads(receipt.read_text(encoding="utf-8"))
            if isinstance(record, dict) and record.get("fingerprint") == fingerprint(doc):
                return {k:record[k] for k in ("operation", "before", "changed", "count", "sections")}
    except (OSError, KeyError, ValueError):
        pass
    return None


def checkpoint(path, project_id, since=None, *, offset=0, limit=12):
    from motionforge.handoff import quick_handoff
    TASKS = tasks_root()
    if project_id == ".":
        raise ValueError("请指定任务或命名版本")
    old = previous(path, since) if since is not None else None
    data = snapshot(path, read_spec(path))
    if since == fingerprint(data)[:24]:
        return {"unchanged": True, "cursor": since}
    token = save(path, data)
    out = {"projectId": project_id, "cursor": token, "fingerprint": data["fingerprint"]}
    if old is not None:
        diff = differences(old, data)
        keys = diff.pop("rows")
        out.update({k:v for k,v in diff.items() if v})
        out["changes"] = {k: ("added" if k not in old["rows"] else "removed" if k not in data["rows"]
                              else "changed") for k in keys[offset:offset+limit]}
        if offset or len(keys) > limit:
            out["totalChanges"] = len(keys)
        if not diff["notes"]:
            return out
    summary = quick_handoff(project_id, tasks=TASKS)
    return {**summary, **out}


def affected_times(path, doc, since, count):
    old = previous(path, since)
    new = snapshot(path, doc)
    diff = differences(old, new)
    if diff["sections"] or (not diff["rows"] and old["fingerprint"] != new["fingerprint"]):
        return None  # Cannot localize changes in global settings, assets or precomps.
    fps, duration = doc["meta"]["fps"], doc["meta"]["duration"]
    last = frame_count(duration, fps) - 1
    frames = set()
    for key in diff["rows"]:
        if key.startswith("audio:"):
            continue
        for data in (old, new):
            if key in data["rows"]:
                _, start, end, _ = data["rows"][key]
                a, b = max(0, frame_count(start, fps)), min(last, frame_count(end, fps)-1)
                if a <= b:
                    frames.update((a, (a+b)//2, b))
    selected = sorted(frames)
    n = max(1, min(24, int(count)))
    if len(selected) > n:
        selected = [selected[round(i*(len(selected)-1)/max(1, n-1))] for i in range(n)]
    return [f/fps for f in selected]
