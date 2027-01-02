"""Read-only task lookup and handoff from the files already on disk."""

import json
import re
import unicodedata
from pathlib import Path
from urllib.parse import unquote

from motionforge.core.defaults import DEFAULT_FPS
from motionforge.versions import (Library, delivery_for, regression_fixture_id, split_key,
                                  task_projects, version_key, versions)

TASKS = Path(__file__).resolve().parents[1] / "tasks"
BRIEF_LIMIT = 4500
COMPACT_BRIEF_LIMIT = 1200
TIMELINE_LIMIT = 16
LEDGER_ROW = re.compile(r"^\|\s*[^|]+\|\s*(.*?)\s*\|\s*\[[^\]]*\]\(([^)]+)\)\s*\|")
STATUS_HEADING = re.compile(r"^##\s*(?:当前)?接手状态[^\n]*$", re.MULTILINE)


def _extract_current_status(brief: str, limit: int) -> str:
    if not brief:
        return ""
    match = STATUS_HEADING.search(brief)
    if not match:
        return brief[:limit]
    title_match = re.search(r"^# +(.+)$", brief, re.MULTILINE)
    title_line = f"# {title_match[1].strip()}\n\n" if title_match else ""
    rest = brief[match.start():]
    next_heading = re.search(r"\n##\s+", rest[1:])
    section = rest[:next_heading.start() + 1].strip() if next_heading else rest.strip()
    combined = title_line + section
    return combined[:limit]


def _name_key(value):
    return "".join(char for char in unicodedata.normalize("NFKC", value).casefold() if char.isalnum())


def _read_json(path, issues):
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(value, dict):
            raise ValueError("expected a JSON object")
        return value
    except (OSError, ValueError) as error:
        issues.append(f"{path.name}: {error}")
        return {}


def _read_brief(path, issues):
    try:
        return path.read_text(encoding="utf-8-sig").strip()
    except (OSError, ValueError) as error:
        issues.append(f"{path.name}: {error}")
        return ""


def _ledger_titles(tasks):
    titles = {}
    ledger = tasks / "TASKS.local.md"
    if ledger.is_file():
        for line in ledger.read_text(encoding="utf-8-sig").splitlines():
            match = LEDGER_ROW.match(line)
            if match:
                title, link = match.groups()
                target = (tasks / unquote(link.removeprefix("<").removesuffix(">"))).resolve()
                task = target.parent if target.name == "00-brief.md" else target
                titles.setdefault(task, []).append(title.replace("\\|", "|"))
    return titles


def _timeline(spec):
    meta = spec.get("meta", {})
    main = spec.get("compositions", {}).get("main", {})
    layers = main.get("layers", [])
    duration = main.get("duration", meta.get("duration"))
    sections = {}
    for layer in layers:
        group = layer.get("group")
        layer_id = layer.get("id")
        key = ("group", group.split("/", 1)[0]) if group else ("layer", layer_id)
        section = sections.setdefault(key, {
            key[0]: key[1],
            "start": layer.get("in", 0),
            "end": layer.get("out") or duration,
            "exampleLayerIds": [],
        })
        section["start"] = min(section["start"], layer.get("in", 0))
        end = layer.get("out") or duration
        if end is not None:
            section["end"] = max(section["end"] or end, end)
        if not group and layer.get("name"):
            section["name"] = layer["name"]
        if len(section["exampleLayerIds"]) < 2:
            section["exampleLayerIds"].append(layer_id)
    ordered = sorted(sections.values(), key=lambda section: section["start"])
    tracks = {}
    for layer in layers:
        ltype = layer.get("type")
        if ltype == "video":
            tname = "video"
        elif ltype == "text" and (
            "字幕" in (layer.get("group") or "")
            or "caption" in (layer.get("group") or "").lower()
            or str(layer.get("id") or "").lower().startswith("caption")
            or (str(layer.get("id") or "").lower().startswith("sub") and str(layer.get("id") or "")[3:4].isdigit())
        ):
            tname = "caption"
        else:
            tname = "graphic"
        tracks[tname] = tracks.get(tname, 0) + 1
    for tr in spec.get("audio", {}).get("tracks", []):
        tname = "music" if tr.get("group") == "BGM" else "sound"
        tracks[tname] = tracks.get(tname, 0) + 1
    for fx in spec.get("adjustments", []):
        tname = fx.get("kind") or "fx"
        tracks[tname] = tracks.get(tname, 0) + 1
    return {
        "title": meta.get("title"),
        "duration": meta.get("duration"),
        "fps": meta.get("fps", DEFAULT_FPS),
        "designCanvas": meta.get("designCanvas"),
        "renderCanvas": meta.get("renderCanvas"),
        "mainLayerCount": len(layers),
        "audioTrackCount": len(spec.get("audio", {}).get("tracks", [])),
        "tracks": tracks,
        "timeline": ordered[:TIMELINE_LIMIT],
        "omittedTimelineEntries": max(0, len(ordered) - TIMELINE_LIMIT),
    }


def quick_handoff(query, *, brief_limit=None, tasks=TASKS, include_fingerprint=False, bounded=True):
    """Current task and actionable constraints only. Full records stay available via handoff."""
    data = handoff(query, tasks, compact=True, brief_limit=320 if brief_limit is None else brief_limit,
                   include_fingerprint=include_fingerprint)
    if data["result"] != "found":
        return data
    result = {k: data[k] for k in ("result", "projectId", "currentVersion", "confirmedIntake",
                                    "brief", "briefTruncated", "issues", "lastEdit", "shotPlan", "continuity",
                                    "versionFocus", "fingerprint") if data.get(k)}
    project = data.get("project") or {}
    result["project"] = {k: project[k] for k in ("title", "duration", "fps", "renderCanvas", "tracks") if k in project}
    result["versionCount"] = len(data["versions"])
    if bounded:
        # begin needs the complete decision set for its cursor and projects the
        # response itself. The normal CLI and checkpoints share this budget.
        _bound_history(result)
    return result


def _bound_history(result):
    """Bound growing journals only. Preserve current brief, issues and approval state."""
    from motionforge.agent_output import compact
    remaining = 1400
    state = result.get("continuity", {})
    for name in ("pending", "focus", "versionFocus", "facts", "links", "lastEdit", "origin"):
        source = result if name == "versionFocus" else state
        if name not in source:
            continue
        value = source[name]
        size = len(compact(value))
        if size <= remaining:
            remaining -= size
        else:
            result.setdefault("needsReview", {})[name] = len(value) if isinstance(value, list) else True
            del source[name]
    if "needsReview" in result:
        result["warning"] = "接力记录未全展开，写入前用 handoff --compact 或 workspace continuity 核对"


def handoff(query: str, tasks: Path = TASKS, *, brief_limit: int | None = None, compact: bool = False,
            include_fingerprint: bool = False):
    """Return either one task's context or a list of matches requiring disambiguation."""
    if brief_limit is not None and (type(brief_limit) is not int or brief_limit <= 0):
        raise ValueError("brief_limit must be a positive integer")
    tasks = tasks.resolve()
    query, requested_version = split_key(query.strip().replace("\\", "/"))
    lookup = _name_key(query)
    if not lookup:
        raise ValueError("provide a project name or task ID")

    ledger_titles = _ledger_titles(tasks)
    library = Library(tasks, task_projects(tasks))
    roots = [path for path in tasks.glob("*") if not path.name.startswith("_")]
    roots.extend(path for path in tasks.glob("_archive/*/*") if not path.name.startswith("_"))
    exact, partial = [], []
    direct = tasks / query
    for root in ([direct] if direct in roots and direct.relative_to(tasks).as_posix() == query else sorted(roots)):
        if not root.is_dir() or not root.resolve().is_relative_to(tasks):
            continue
        manifest_path = root / "task.json"
        spec_path = root / "project/spec.json"
        if version_key(root.relative_to(tasks).as_posix(), requested_version) in library.trashed:
            continue
        if regression_fixture_id(spec_path, tasks):
            continue
        if requested_version:
            if root.relative_to(tasks).as_posix() != query:
                continue
            spec_path = dict(versions(spec_path)).get(requested_version)
            if spec_path is None:
                continue
        brief_path = root / "00-brief.md"
        if not any(path.is_file() for path in (manifest_path, spec_path, brief_path)):
            continue
        issues = []
        manifest = _read_json(manifest_path, issues) if manifest_path.is_file() else {}
        spec = _read_json(spec_path, issues) if spec_path.is_file() else {}
        project_key = root.relative_to(tasks).as_posix()
        meta = spec.get("meta")
        spec_title = meta.get("title") if isinstance(meta, dict) else None
        ledger_names = ledger_titles.get(root.resolve(), [])
        title = manifest.get("title") or next(iter(ledger_names), None) or spec_title
        if not title and brief_path.is_file():
            heading = re.search(r"^# +(.+)$", _read_brief(brief_path, issues), re.MULTILINE)
            if heading:
                title = heading[1].strip()
        title = title or root.name
        aliases = manifest.get("aliases", [])
        if not isinstance(aliases, list):
            aliases = []
            issues.append("task.json: aliases must be an array of strings")
        names = [project_key, root.name, manifest.get("id"), title, spec_title, *ledger_names, *aliases]
        keys = {_name_key(name) for name in names if isinstance(name, str)} - {""}
        summary = {"title": title, "key": project_key, "status": manifest.get("status")}
        candidate = (summary, root, manifest, spec, issues, spec_path)
        if query.strip().replace("\\", "/") == project_key:
            exact = [candidate]
            break
        if lookup in keys:
            exact.append(candidate)
        elif any(lookup in key for key in keys):
            partial.append(candidate)

    matches = exact or partial
    if len(matches) != 1:
        return {
            "result": "ambiguous" if matches else "not_found",
            "query": query,
            "matches": [summary for summary, *_ in matches],
        }

    summary, root, manifest, spec, issues, spec_path = matches[0]
    base = summary["key"]
    paths = {}
    for name, relative in {
        "brief": "00-brief.md",
        "task": "task.json",
        "spec": spec_path,
        "intake": "02-work/intake.json",
        "shotPlan": "02-work/shot-plan.json",
        "references": "01-ref",
        "work": "02-work",
        "delivery": delivery_for(spec_path),
    }.items():
        path = root / relative
        if path.exists():
            resolved = path.resolve()
            root_resolved = root.resolve()
            paths[name] = resolved.relative_to(root_resolved).as_posix() if compact and resolved.is_relative_to(root_resolved) else str(path)
        else:
            paths[name] = None
    brief = _read_brief(root / "00-brief.md", issues) if paths["brief"] else ""
    intake = _read_json(root / "02-work/intake.json", issues) if paths["intake"] else {}
    from motionforge.intake import confirmed_summary
    history = manifest.get("history", [])
    try:
        project = _timeline(spec) if spec else None
    except (TypeError, AttributeError, KeyError, ValueError) as error:
        project = None
        issues.append(f"spec.json timeline: {error}")
    exports = manifest.get("exports", [])
    ae_exports = manifest.get("ae_exports", [])
    if compact:
        limit = COMPACT_BRIEF_LIMIT if brief_limit is None else int(brief_limit)
        brief_text = _extract_current_status(brief, limit)
        brief_truncated = len(brief_text) < len(brief)
        recorded_exports = exports[-2:] if isinstance(exports, list) else exports
        recorded_ae = ae_exports[-2:] if isinstance(ae_exports, list) else ae_exports
    else:
        limit = BRIEF_LIMIT if brief_limit is None else int(brief_limit)
        brief_text = brief[:limit]
        brief_truncated = len(brief) > limit
        recorded_exports = exports
        recorded_ae = ae_exports
    result = {
        "result": "found",
        "task": summary,
        "directory": str(root),
        "currentVersion": requested_version or library.label(base),
        "projectId": version_key(base, requested_version),
        "versions": library.entries(base) if base in library.paths else [],
        "paths": paths,
        "shotPlan": {"path": paths["shotPlan"], "action": "新增或改变画面动作前，按 knowledge/guides/shot-plan.md 复核受影响镜头"},
        "project": project,
        "confirmedIntake": confirmed_summary(intake),
        "recentHistory": history[-3:] if isinstance(history, list) else [],
        "recordedExports": recorded_exports,
        "recordedAeExports": recorded_ae,
        "brief": brief_text,
        "briefTruncated": brief_truncated,
        "issues": issues,
    }
    if spec and include_fingerprint:
        from .studio.review import fingerprint
        result["fingerprint"] = fingerprint(spec)
    if spec and (root / "02-work/workbench").is_dir():
        from .studio.continuity import handoff_state
        from .studio.finishing import links_for
        try:
            state = handoff_state(spec_path, spec)
            links = links_for(spec_path, project_id=result["projectId"], live_spec=spec)
            if links:
                state["links"] = [{k:link[k] for k in ("app", "id", "useId", "targetId", "nativeState",
                                   "observedAt", "pending") if k in link} for link in links]
            if state:
                result["continuity"] = state
        except (OSError, ValueError, KeyError, TypeError):
            issues.append("接力记录不可用，请核对 workspace continuity 与 finishing")
    if not requested_version and len(result["versions"]) > 1:
        # Compare explicit user focus across versions without opening sibling specs.
        from .studio import continuity, native_log
        matches = []
        for row in result["versions"]:
            try:
                file = Path(row["path"])
                if not native_log.directory(file).is_dir():
                    continue
                for entry in continuity._active(native_log.events(file)):
                    if entry.get("focus"):
                        matches.append(dict(projectId=row["id"], focus=entry["focus"], at=entry["at"],
                                            requestId=entry["requestId"]))
            except (ValueError, KeyError, OSError, TypeError):
                issues.append("无法核对版本决定 " + row["id"])
        if matches:
            result["versionFocus"] = matches
    if spec and (spec_path.parent / ".cache/agent-context").is_dir():
        from motionforge.studio.agent_context import last_edit
        receipt = last_edit(spec_path, spec)
        if receipt:
            result["lastEdit"] = receipt
    if compact and isinstance(exports, list) and len(exports) > len(recorded_exports):
        result["totalExports"] = len(exports)
    if compact and isinstance(ae_exports, list) and len(ae_exports) > len(recorded_ae):
        result["totalAeExports"] = len(ae_exports)
    return result
