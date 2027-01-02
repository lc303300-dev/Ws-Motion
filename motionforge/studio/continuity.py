"""Read-only joins between story, timeline, review, user decisions and external evidence."""
from collections import defaultdict
from fractions import Fraction
import math

from motionforge.agent_output import compact, digest, public
from motionforge.io import read_spec
from . import native_log as log
from .review import fingerprint, read_sheet, review_path

COLUMNS = ("key", "track", "startFrame", "endFrame", "assetId", "sourceIn", "sourceOut",
           "shotIds", "text")
FIELDS = set(COLUMNS) | {"name", "type", "group", "start", "end", "index", "enabled",
                         "sourceKey", "sourceFps", "rate", "handles", "timeRemap", "mapping",
                         "shots", "selectedAssets", "selectedMatch", "review", "external", "keep",
                         "issues", "transform", "grade", "fontId", "parent", "effects", "neighbors",
                         "overlaps", "comment", "gainDb", "duration", "decisions", "assetState"}


def _keys(values, rows):
    if not isinstance(values, list) or any(not isinstance(k, str) for k in values) or len(set(values)) != len(values):
        raise ValueError("targets、keep 使用不重复的稳定 ID 数组")
    if any(k != "duration" and k not in rows for k in values):
        raise ValueError("所选使用实例已不存在")
    return values


def baseline(spec, doc, rows, keys):
    result = {}
    for key in keys:
        if key == "duration":
            result[key] = {"duration": doc["meta"]["duration"], "fps": doc["meta"]["fps"]}
        elif key in rows:
            row = rows[key]
            result[key] = {k:log.field_value(row["item"], k) for k in row["item"]}
            result[key]["@identity"] = log.identity(spec, doc, row)
    return result


def _active(events):
    replaced = {e.get("supersedes") for e in events}
    return [e for e in events if e["kind"] in ("decision", "suggestion", "observation")
            and e["requestId"] not in replaced]


def remember(spec, key, request):
    """Record a bounded fact with its observed target. It does not approve a production action."""
    req = request.get("requestId")
    options = request.get("options")
    if not isinstance(options, dict) or options.keys() - {
            "kind", "targets", "focus", "keep", "text", "evidence", "supersedes", "shot"}:
        raise ValueError("请提供有效的决定、观察或建议")
    kind = options.get("kind")
    if kind not in {"decision", "observation", "suggestion", "withdraw"}:
        raise ValueError("kind 需要 decision、observation、suggestion 或 withdraw")
    for field in ("text", "evidence"):
        value = options.get(field, "")
        if not log.clean_text(value) or len(value) > 2000 or (field == "text" and not value.strip()):
            raise ValueError("请提供简短文字与可选的本地证据编号，勿附凭据、绝对路径或媒体")
    intent = fingerprint([key, request])
    with log.lock(spec):
        previous = log.lookup(spec, req, intent)
        if previous:
            return dict(requestId=req, state="recorded", replayed=True)
        doc = read_spec(spec)
        if fingerprint(doc) != request.get("fingerprint"):
            raise ValueError("版本已变化，请核对原决定适用范围")
        rows = log.by_key(doc)
        targets = _keys(options.get("targets", []), rows)
        keep = _keys(options.get("keep", []), rows)
        focus, shot = options.get("focus"), options.get("shot")
        if focus is not None and (focus not in targets or focus == "duration" or kind != "decision"):
            raise ValueError("focus 必须为用户决定中明确指向的目标")
        if shot is not None:
            from .story import ordered
            if not any(s["id"] == shot for s in ordered(doc)):
                raise ValueError("分镜不存在")
        supersedes = options.get("supersedes")
        if supersedes is not None or kind == "withdraw":
            old = next((e for e in _active(log.events(spec)) if e["requestId"] == supersedes), None)
            if not old or kind not in (old["kind"], "withdraw"):
                raise ValueError("只能替换相同类型的有效记录或撤回有效记录")
        entry = log.event(spec, req, kind, intent=intent, state="recorded", projectId=key,
                          fingerprint=request["fingerprint"], targets=targets, keep=keep,
                          focus=focus, shot=shot, supersedes=supersedes, text=options["text"],
                          evidence=options.get("evidence"), baseline=baseline(spec, doc, rows, targets+keep))
        log.claim(spec, entry)
        return dict(requestId=req, state="recorded", at=entry["at"])


def facts(spec, doc, events=None):
    events = log.events(spec) if events is None else events
    active = _active(events)
    rows = log.by_key(doc)
    result = []
    focus = set()
    for event in active:
        saved = event["baseline"]
        latest = baseline(spec, doc, rows, saved)
        changes = {}
        for key, old in saved.items():
            if key not in latest:
                changes[key] = {"state": "removed"}
                continue
            current = latest[key]
            if current == old:
                continue
            changes[key] = dict(state="identityChanged" if current.get("@identity") != old.get("@identity")
                                else "changed", fields={k:dict(before=old.get(k), current=current.get(k))
                                for k in sorted(old.keys() | current.keys())
                                if k != "@identity" and current.get(k) != old.get(k)})
        item = {k:event[k] for k in ("kind", "requestId", "at", "text", "targets", "focus", "keep",
                                      "evidence", "shot", "supersedes", "projectId") if event.get(k)}
        if event["focus"]:
            focus.add(event["focus"])
        result.append(dict(item, differences=changes))
    status = "ambiguous" if len(focus) > 1 else "unbound"
    if len(focus) == 1:
        selected, = focus
        status = "unique"
        for entry in result:
            diff = entry["differences"].get(selected, {})
            if entry.get("focus") == selected and diff.get("state") in ("identityChanged", "removed"):
                status = diff["state"]
                break
    edits = [e for e in events if e["kind"] == "edit"]
    return dict(focus=sorted(focus), resolution=status, facts=result,
                pending=[e["requestId"] for e in edits if e["state"] == "pending"],
                lastEdit=log.summary(edits[-1]) if edits else None, origin=log.origin(spec))


def handoff_state(spec, doc):
    if not log.directory(spec).is_dir():
        return {}
    state = facts(spec, doc)
    return {k:v for k,v in state.items() if v}


def guard_digest(spec, doc, scope, rows=None):
    if scope == ["@begin"]:
        # Only the full-version batch route uses this marker. Its revision and
        # document fingerprint are checked separately, without scoped rebasing.
        from .cut_memory import environment
        return fingerprint(environment(spec, doc))
    rows = rows if rows is not None else log.by_key(doc)
    decisions = [e["requestId"] for e in _active(log.events(spec)) if e["kind"] == "decision" and
                 (not e.get("targets") or set(scope).intersection(e["targets"] + e["keep"]))]
    if any(key not in rows for key in scope):
        raise ValueError("试算目标已变化")
    return fingerprint([decisions, [(k,log.dependencies(spec, doc, rows[k])) for k in scope]])


def edit_guard(spec, project, doc, updated, request, changed, deleted):
    """Only explicit, deterministic row edits may survive an unrelated revision."""
    before, after = log.by_key(doc), log.by_key(updated)
    protect = _keys(request.get("protect", []), before)
    for key in protect:
        if key == "duration":
            if any(doc["meta"][k] != updated["meta"][k] for k in ("fps", "duration")):
                raise ValueError("操作会更改受保护的总时长或帧率")
        elif (key in changed or key in deleted or after[key]["end"] != before[key]["end"]
              or log.identity(spec, doc, before[key]) != log.identity(spec, updated, after[key])):
            raise ValueError(f"操作会更改受保护对象 {key}")
    edits = request["edits"]
    if (not request.get("fingerprint") or deleted or not changed or project == "." or
            any(e["op"] not in ("set", "trim", "roll", "shift", "move", "speed")
                or not isinstance(e.get("target"), str) for e in edits)):
        return None
    scope = sorted(set(changed + protect + [e["target"] for e in edits]) - {"duration"})
    inputs = []
    for key in scope:
        if key not in before or key not in after:
            return None
        a, b = before[key]["item"], after[key]["item"]
        if a.get("assetId") != b.get("assetId") or a.get("type") != b.get("type"):
            return None
        inputs.append([key, a, b, log.dependencies(spec, updated, after[key])])
    stamp = guard_digest(spec, doc, scope, before)
    token = fingerprint([project, request["revision"], request["fingerprint"], edits, protect,
                         doc["meta"], inputs, stamp])
    return dict(token=token, scope=scope, stamp=stamp)


def _rate(value):
    rate = Fraction(str(value)).limit_denominator(100000)
    return [rate.numerator, rate.denominator]


def _mapping(row, asset, fps):
    x = row["item"]
    if row["track"] not in ("sound", "music", "video"):
        return {}
    if x.get("timeRemap"):
        return dict(mapping="curve", timeRemap=x["timeRemap"])
    rate = x.get("playbackRate", 1)
    if rate <= 0 or x.get("loop"):
        return dict(mapping="loop" if x.get("loop") else "nonForward", rate=rate)
    start = x.get("mediaStart", 0)
    end = round(start + (row["end"]-row["start"])*rate, 9)
    duration = asset.get("duration")
    # Handles expressed in whole timeline frames. Never infer an unknown tail.
    handles = [math.floor(start*fps/rate+1e-6),
               math.floor((duration-end)*fps/rate+1e-6) if duration is not None else None]
    return dict(mapping="linear", rate=rate, sourceIn=start, sourceOut=end, handles=handles)


def _stories(doc, rows, active):
    from .story import ordered
    stories, detached = defaultdict(list), []
    extra = defaultdict(set)
    for decision in active:
        if decision.get("shot") and decision["kind"] == "decision":
            extra[decision["shot"]].update(k for k in decision.get("targets", []) if k in rows
                                         and decision["differences"].get(k, {}).get("state") != "identityChanged")
    for shot in ordered(doc):
        selected = next((t.get("assetId") for t in shot.get("takes", []) if t["id"] == shot.get("selected")), None)
        item = {k:shot[k] for k in ("id", "title", "summary", "selected", "layerId") if shot.get(k)}
        item["selectedAsset"] = selected
        key = "layer:" + (shot.get("layerId") or "")
        assigned = extra[shot["id"]]
        if key in rows:
            stories[key].append(dict(item, relation="timeline"))
        elif not assigned:
            detached.append(item)
        for match in sorted(assigned - {key}):
            stories[match].append(dict(item, relation="decision"))
    return stories, detached


def _notes(spec, tasks, key):
    sheet = read_sheet(review_path(spec, tasks, key), key)
    notes = {}
    for round_ in sheet.rounds:
        for note in round_.notes:
            item = notes.setdefault((note.id, note.fingerprint, note.updatedAt),
                                    note.model_dump(exclude={"images", "videos", "documents"}))
            item.setdefault("rounds", []).append(dict(id=round_.id, delivery=round_.state,
                                                       uncertain=round_.deliveryUncertain))
            item.update(round=round_.id, delivery=round_.state)
    for note in sheet.notes:
        item = notes.setdefault((note.id, note.fingerprint, note.updatedAt),
                                note.model_dump(exclude={"images", "videos", "documents"}))
        item["inSheet"] = True
    return list(notes.values())


_asset_state = log.asset_state


def _stamp(spec, key, tasks):
    # All four writers use atomic replacement. Reading a legacy project should
    # never need to create a lock file or start Studio.
    folder = log.directory(spec)
    versions = []
    for path in (spec, folder/"events", folder/"origin.json", folder.parent/"finishing.json",
                 review_path(spec, tasks, key)):
        try:
            stat = path.stat()
            versions.append((stat.st_ino, stat.st_size, stat.st_mtime_ns))
        except FileNotFoundError:
            versions.append(None)
    return versions


def view(spec, key, tasks, *, fields=None, query="", since=None, table=False):
    """Return one consistent saved view. Retry a concurrent change once."""
    for _ in range(2):
        before = _stamp(spec, key, tasks)
        result = _snapshot(spec, key, tasks, fields, query, since, table)
        if before == _stamp(spec, key, tasks):
            return result
    raise ValueError("查询期间工程或接力记录持续变化，请重新读取")


def _snapshot(spec, key, tasks, fields, query, since, table):
    from .finishing import links_for
    fields = COLUMNS if fields is None else fields
    if (not isinstance(fields, (tuple, list)) or not fields or any(not isinstance(k, str) for k in fields)
            or len(set(fields)) != len(fields) or set(fields) - FIELDS):
        raise ValueError("请指定不重复的字段，可用 " + ", ".join(sorted(FIELDS)))
    doc = read_spec(spec)
    revision = fingerprint(doc)
    rows = log.by_key(doc)
    state = facts(spec, doc)
    shots, detached = _stories(doc, rows, state["facts"])
    links = links_for(spec, project_id=key, live_spec=doc)
    notes = _notes(spec, tasks, key)
    fps = doc["meta"]["fps"]
    meta = dict(fps=_rate(fps), startFrame=0, dropFrame=None, interval="[start,end)",
                durationFrames=round(doc["meta"]["duration"]*fps), sourceUnit="seconds")
    focus = state["focus"]
    kind, _, value = query.partition(":")
    if query and query != "focus" and (kind not in {"shot","asset","layer","audio","fx"} or not value):
        raise ValueError("query 使用 focus、shot:ID、asset:ID 或时间线稳定 ID")
    if query == "focus" and not focus:
        items = []
    else:
        items = [r for k,r in rows.items() if (not query or query == k or query == "focus" and k in focus
                 or kind == "shot" and any(s["id"] == value for s in shots[k])
                 or kind == "asset" and r["item"].get("assetId") == value)]
    data, assets, problems = [], {}, []
    linked_notes, linked_uses = set(), set()
    by_track = defaultdict(list)
    for row in sorted(rows.values(), key=lambda r:r["start"]):
        by_track[row["track"]].append(row["key"])
    neighbors = {k:keys[max(0, i-1):i] + keys[i+1:i+2] for keys in by_track.values() for i,k in enumerate(keys)}
    for row in items:
        k, x = row["key"], row["item"]
        asset_id = x.get("assetId")
        asset = doc.get("assets", {}).get(asset_id, {})
        if asset_id not in assets:
            assets[asset_id] = _asset_state(spec, asset)
        asset_state, _ = assets[asset_id]
        selected = [s["selectedAsset"] for s in shots[k] if s["selectedAsset"] and s["relation"] == "timeline"]
        ids = [s["id"] for s in shots[k]]
        match = all(a == asset_id for a in selected) if selected else None
        issues = []
        if match is False:
            issues.append("selectedAssetMismatch")
        if asset_id and asset_state in ("missing", "unreadable", None):
            issues.append("assetUnavailable")
        mapping = _mapping(row, asset, fps)
        if any(v is not None and v < 0 for v in mapping.get("handles", [])):
            issues.append("sourceRange")
        if issues:
            problems.append(dict(key=k, issues=issues))
        values = {f:x[f] for f in fields if f in x}
        values.update({f:v for f,v in row.items() if f != "item"})
        values.update(mapping, assetId=asset_id, assetState=asset_state, sourceKey=asset.get("sourceKey"),
                      sourceFps=_rate(asset["fps"]) if asset.get("fps") else None,
                      startFrame=round(row["start"]*fps), endFrame=round(row["end"]*fps),
                      duration=round(row["end"]-row["start"], 9), enabled=x.get("enabled", True),
                      shots=shots[k], shotIds=ids, selectedAssets=selected, selectedMatch=match,
                      issues=issues, neighbors=neighbors[k])
        if "overlaps" in fields:
            values["overlaps"] = [other["key"] for other in rows.values()
                                  if other["key"] != k and other["start"] < row["end"] and other["end"] > row["start"]]
        if "review" in fields or not table:
            values["review"] = [n for n in notes if n["shot"] in ids or
                                (n["fingerprint"] == revision and n["seconds"] is not None
                                 and row["start"] <= n["seconds"] < row["end"])]
            linked_notes.update(id(n) for n in values["review"])
        linked_uses.add(x["id"])
        values["decisions"] = [f["requestId"] for f in state["facts"] if f["kind"] == "decision" and
                               (k in f.get("targets", []) or f.get("shot") in ids)]
        values["keep"] = [f["requestId"] for f in state["facts"] if f["kind"] == "decision" and k in f.get("keep", [])]
        values["external"] = [link["id"] for link in links if link.get("useId") == x["id"]]
        data.append([values.get(f) for f in fields] if table else {f:values.get(f) for f in fields})
    unused = [s for s in detached if not query or kind == "shot" and s["id"] == value
              or kind == "asset" and s["selectedAsset"] == value]
    result = dict(schemaVersion=1, projectId=key, fingerprint=revision, source="saved",
                  unsaved="unknown", timebase=meta, total=len(items), complete=True,
                  query=query, data=data, issues=problems, unplaced=unused, **state)
    if query and query != "focus":
        result["matches"] = ("multiple" if len(items) > 1 else "unique" if items else
                             "unplaced" if unused else "missing")
    if not table or "external" in fields:
        result["links"] = [link for link in links if not query or not link.get("useId")
                           or link["useId"] in linked_uses]
    if not table or "review" in fields:
        result["review"] = [n for n in notes if not query or id(n) in linked_notes
                            or kind == "shot" and n["shot"] == value]
    if table:
        result["columns"] = list(fields)
    result = public(result)
    cursor = digest([key, query, fields, table, result, list(assets.items()), links, notes])
    if since == cursor:
        return {"unchanged":True, "cursor":cursor}
    return dict(result, cursor=cursor)
