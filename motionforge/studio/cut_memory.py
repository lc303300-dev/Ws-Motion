"""Scope active decisions and checkpoint what an Agent has already seen.

Only identifiers, counts and digests are cached. Decisions stay in the native
journal. A cursor is a read optimization, never authority to perform an edit.
"""
from motionforge.agent_output import compact, digest, public
from motionforge.io import file_version
from . import agent_context, continuity, native_log
from .review import fingerprint

SCHEMA = 2


def relevant(facts, keys):
    """Keep unscoped, story, duration, protected and conflicting facts in view."""
    if not keys:
        return facts
    scope = set(keys) | {"duration"}
    return [f for f in facts if not f.get("targets") or f.get("shot") or f.get("differences")
            or scope.intersection(f["targets"]) or scope.intersection(f.get("keep", []))]


def focus(data, keys):
    # The same focus may be confirmed dozens of times. Keep the latest evidence
    # and the number of confirmations per version and key, without merging facts.
    version_focus = data.get("versionFocus", [])
    if len(compact(version_focus)) > 700:
        grouped = {}
        for entry in version_focus:
            key = entry["projectId"], entry["focus"]
            count = grouped.get(key, {}).get("count", 0)
            grouped[key] = dict(entry, count=count + 1)
        if len(grouped) < len(version_focus):
            data = dict(data, versionFocus=list(grouped.values()))
    state = data.get("continuity", {})
    facts = state.get("facts", [])
    if not facts or not keys or len(compact(facts)) <= 700:
        return data
    selected = relevant(facts, keys)
    if len(selected) == len(facts):
        return data
    return dict(data, continuity=dict(state, facts=selected), otherFacts=len(facts) - len(selected))


def fact_page(client, request):
    from .cut_agent import page_bounds
    from .cut_edits import select

    offset, limit = page_bounds(request)
    if "key" in request and "target" in request:
        raise ValueError("请按 key 查单条，或按 target 查对应范围")
    doc = client.state["spec"]
    state = continuity.facts(client.path, doc)
    items = state["facts"]
    if "key" in request:
        items = [f for f in items if f["requestId"] == request["key"]]
        if not items:
            raise ValueError("本版没有该有效决定、观察或建议")
    elif request.get("target") is not None:
        keys = [r["key"] for r in select(doc, request["target"])]
        if not keys:
            raise ValueError("没有匹配的使用实例，请核对筛选条件")
        items = relevant(items, keys)
    items = public(items)
    token = digest([client.key, request.get("key"), request.get("target"), request.get("details", False),
                    offset, limit, items])
    if token == request.get("since"):
        return {"unchanged": True}
    page, size = [], 0
    for entry in items[offset:offset + min(limit or 8, 32)]:
        if ("key" not in request and not request.get("details")
                and len(compact(entry.get("differences", {}))) > 700):
            entry = {**entry, "differences": {k: v["state"] for k, v in entry["differences"].items()},
                     "more": "用 key 传 requestId 核对变更字段"}
        size += len(compact(entry))
        if page and size > 1800:
            break
        page.append(entry)
    out = dict(projectId=client.key, cursor=token, total=len(items), facts=page)
    if offset + len(page) < len(items):
        out["nextOffset"] = offset + len(page)
    return out


def documents(path):
    task = path.parent.parent
    journal = native_log.directory(path)
    files = {"brief": task / "00-brief.md", "task": task / "task.json",
             "intake": task / "02-work/intake.json", "shotPlan": task / "02-work/shot-plan.json",
             "review": task / "02-work/review" / path.name, "finishing": journal.parent / "finishing.json",
             "origin": journal / "origin.json"}
    stamps = {}
    for name, file in files.items():
        try:
            stamps[name] = file_version(native_log.checked(file).stat())
        except FileNotFoundError:
            continue
    return stamps


def environment(path, doc, *, state=None, events=None):
    """Recheck the same inputs at begin, preview and under the Studio write lock."""
    if state is None:
        events = native_log.events(path) if events is None else events
        active = continuity._active(events)
        pending = [e["requestId"] for e in events if e["kind"] == "edit" and e["state"] == "pending"]
    else:
        active, pending = state.get("facts", []), state.get("pending", [])
    return dict(documents(path), media=agent_context.dependency_stamp(path.parent, doc),
                history=digest([[(f["requestId"], f["at"]) for f in active], pending]))


def _delta(out, old, new):
    result = {k: out[k] for k in ("projectId", "revision", "fingerprint", "cursor")}
    result["delta"] = True
    if old["summary"] != new["summary"]:
        result["summary"] = out["summary"]
    keep = {"needsReview", "issues", "warning", "pending"}
    changed = {k: v for k, v in out["handoff"].items()
               if k in keep or old["handoff"].get(k) != new["handoff"][k]}
    if changed:
        result["handoff"] = changed
    cleared = sorted(old["handoff"].keys() - new["handoff"].keys())
    if cleared:
        result["clearedHandoff"] = cleared
    rows = [r for r in out.get("rows", []) if old["rows"].get(r["key"]) != new["rows"][r["key"]]]
    if rows:
        result["rows"] = rows
    if old["order"] != new["order"]:
        # Replace the visible list. A key leaving a filtered page need not have been deleted.
        result["pageKeys"] = new["order"]
    if old["page"] != new["page"]:
        result["page"] = new["page"]
    changes = sorted(k for k in old["env"].keys() | new["env"].keys()
                     if old["env"].get(k) != new["env"].get(k))
    if changes:
        result["sourceChanges"] = changes
    if old["record"] != new["record"] and not changed and not cleared:
        result["historyChanged"] = True
    if old["fingerprint"] != new["fingerprint"] and not rows:
        result["otherChanges"] = True
    return result


def checkpoint(client, request, data, result, query, originals, stamps):
    prior = request.get("since")
    path = client.path
    state = data.get("continuity", {})
    flags = result["handoff"]
    env = environment(path, client.state["spec"], state=state)
    if {k: v for k, v in env.items() if k not in ("history", "media")} != stamps:
        raise ValueError("接手期间任务资料已变化，请重新 begin")
    # A target may have changed since the user made a decision even if there
    # is exactly one focus. Keep that conflict on the preview path.
    conflict = any(f.get("differences") for f in flags.get("facts", []) if f.get("kind") == "decision")
    record = dict(
        version=path.name, project=fingerprint(str(path.parent)), schema=SCHEMA, query=digest(query),
        revision=result["revision"], fingerprint=result["fingerprint"], env=env, record=digest(data),
        fields=[digest(k) for k in request["fields"]] if "fields" in request else None,
        summary=digest(result["summary"]), handoff={k: digest(v) for k, v in flags.items()},
        rows={r["key"]: digest([r, originals[r["key"]]]) for r in result.get("rows", [])},
        order=[r["key"] for r in result.get("rows", [])],
        page={k: result.get(k) for k in ("offset", "nextOffset", "totalRows")},
        review=bool(conflict or flags.keys() & {"briefTruncated", "issues", "needsReview", "pending"}
                    or flags.get("resolution") not in (None, "unique", "unbound")
                    or any(r.get("omittedFields") for r in result.get("rows", []))))
    token = fingerprint(record)[:24]
    old = None
    if prior:
        try:
            old = agent_context.previous(path, prior, brief=True)
        except (OSError, ValueError):
            pass  # A cold or evicted checkpoint always yields a complete fresh selection.
        if old is not None and prior == token:
            return dict(projectId=client.key, revision=result["revision"],
                        fingerprint=result["fingerprint"], unchanged=True)
    try:
        result["cursor"] = agent_context.save(path, record, brief=True)
    except (OSError, ValueError) as error:
        # A cache error may fall back to a full read. A changed input may not.
        return dict(result, cacheWarning=str(error)[:160])
    if request.get("mode") == "delta" and prior:
        if old and old.get("schema") == record["schema"] and old.get("query") == record["query"]:
            return _delta(result, old, record)
        result["reset"] = True
    return result
