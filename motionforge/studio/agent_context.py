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


def _cache(path, brief):
    base = folder(path)
    if brief:
        base /= "brief"
        if base.resolve() != base:
            raise ValueError("选区缓存不能为链接")
    return base


def save(path, data, *, brief=False):
    # Selection queries must never evict the before/after snapshots for a render.
    base = _cache(path, brief)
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


def previous(path, token, *, brief=False):
    if not isinstance(token, str) or not re.fullmatch("[0-9a-f]{24}", token):
        raise ValueError("无效的接力 cursor")
    base = _cache(path, brief)
    file = base / (token + ".json")
    if file.resolve() != file or not file.is_file():
        raise ValueError("接力记录不存在、已过期或属于其他版本，请重新获取 context")
    data = json.loads(file.read_text(encoding="utf-8"))
    if (not isinstance(data, dict) or fingerprint(data)[:24] != token or data.get("version") != path.name
            or data.get("project") != fingerprint(str(path.parent))):
        raise ValueError("接力记录损坏，请重新获取 context")
    return data


def differences(old, new):
    from .timeline_delta import reordered

    result = {}
    for name in ("sections", "notes"):
        a, b = old[name], new[name]
        result[name] = sorted(k for k in a.keys() | b.keys() if a.get(k) != b.get(k))
    # Indices are local to layer, audio and adjustment lists. Compare surviving
    # IDs in timeline order, including when a cache writer sorted its JSON keys.
    def in_order(items):
        return dict.fromkeys(sorted(items, key=lambda k: (k.partition(":")[0], items[k][3])))

    a, b = old["rows"], new["rows"]
    common = a.keys() & b.keys()
    moved = reordered(in_order(a), in_order(b))
    changed = moved | (a.keys() ^ b.keys()) | {k for k in common if a[k][:3] != b[k][:3]}
    result["rows"] = sorted(changed)
    shifted = sum(a[k][3] != b[k][3] for k in common - changed)
    if shifted:
        result["reindexed"] = shifted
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
    return preview_page(path, doc, since, count)[0]


def _window_samples(windows):
    """Pick a frame from each overlapping group before adding extra boundaries."""
    groups = []
    for start, end in sorted(windows):
        if groups and start <= groups[-1][1]:
            groups[-1] = (start, min(end, groups[-1][1]))
        else:
            groups.append((start, end))
    return [(a + b) // 2 for a, b in groups]


def preview_page(path, doc, since, count, offset=0):
    """A deterministic order gives short changes priority and allows safe paging."""
    if type(offset) is not int or offset < 0:
        raise ValueError("验帧 offset 需要非负整数")
    old = previous(path, since)
    new = snapshot(path, doc)
    diff = differences(old, new)
    global_change = bool(diff["sections"] or (not diff["rows"] and old["fingerprint"] != new["fingerprint"]))
    if global_change and not diff["rows"]:
        if offset:
            raise ValueError("全局设置或素材已变，请从头检查")
        return None, {}  # Global settings, assets or precomps cannot be localized.
    fps, duration = doc["meta"]["fps"], doc["meta"]["duration"]
    last = frame_count(duration, fps) - 1
    windows, cuts = set(), set()
    for key in diff["rows"]:
        if key.startswith("audio:"):
            continue
        spans = []
        for data in (old, new):
            if key in data["rows"]:
                _, start, end, _ = data["rows"][key]
                a, b = max(0, frame_count(start, fps)), min(last, frame_count(end, fps)-1)
                if a <= b:
                    windows.add((a, b))
                    spans.append((a, b))
        if len(spans) == 2:
            for i, delta in ((0, -1), (1, 1)):
                if spans[0][i] != spans[1][i]:
                    for span in spans:
                        cuts.update((span[i], span[i] + delta))
        elif spans:
            a, b = spans[0]
            cuts.update((a-1, a, b, b+1))
    extras = {f for a, b in windows for f in (a, (a+b)//2, b)}
    edges = sorted(f for f in cuts if 0 <= f <= last)
    if global_change and not windows:
        if offset:
            raise ValueError("全局设置或素材已变，请从头检查")
        return None, {}
    # New titles or inserts can be much shorter than a whole-project sample
    # interval. Keep them when a global setting changed in the same transaction.
    wide = [round(last*i/7) for i in range(8)] if global_change else []
    samples = list(dict.fromkeys(_window_samples(windows) + wide + edges + sorted(extras)))
    if offset and offset >= len(samples):
        raise ValueError("验帧 offset 超出改动窗口")
    n = max(1, min(24, int(count)))
    selected = sorted(samples[offset:offset+n])
    coverage = {}
    if offset or len(samples) > n:
        from bisect import bisect_left
        covered = sum(any(a <= f <= b for f in selected) for a, b in windows)
        prefix = sorted(samples[:offset+n])
        missing = sum(1 for a, b in windows if (i := bisect_left(prefix, a)) == len(prefix) or prefix[i] > b)
        coverage = dict(windows=len(windows), onPage=covered, remainingWindows=missing,
                        frames=len(samples), offset=offset)
        if offset + n < len(samples):
            coverage["nextOffset"] = offset + n
    if global_change:
        coverage["global"] = True
    return [f/fps for f in selected], coverage
