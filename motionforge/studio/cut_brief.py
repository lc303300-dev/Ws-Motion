"""Small replies for the common handoff → inspect → edit → readback path."""
from motionforge.agent_output import compact, digest, public
from motionforge.handoff import quick_handoff
from motionforge.io import read_spec
from .review import fingerprint
from .runtime import tasks_root


def review_page(sheet, request):
    """Do not repeat the complete conversation, prompts and attachments on every note query."""
    from .cut_agent import paged

    result = dict(sheet)
    rounds = sheet.get("rounds", [])
    if "key" in request:
        item = next((r for r in rounds if r["id"] == request["key"]), None)
        if item is None:
            raise ValueError("找不到本版审阅轮次")
        result.pop("rounds")
        result["round"] = {k: v for k, v in item.items() if k != "notes"}
        result["notes"] = item["notes"]
    elif not request.get("details") and rounds:
        result["rounds"] = [
            dict(id=r["id"], state=r["state"], kind=(r.get("motion") or {}).get("kind", "review"),
                 notes=len(r["notes"]), **{k: True for k in ("acknowledged", "deliveryUncertain") if r.get(k)})
            for r in reversed(rounds)]
        result["roundOrder"] = "newestFirst"
        uncertain = sum(bool(r.get("deliveryUncertain")) for r in rounds)
        if uncertain:
            result["uncertainDeliveries"] = uncertain
    result = paged(result, request)
    cursor = digest([result, request.get("key"), request.get("details", False)])
    if cursor == request.get("since"):
        return {"unchanged": True}
    return dict(result, cursor=cursor)


def _handoff(data):
    # The outline already contains the timeline and canvas. Never silently drop
    # decisions, pending receipts or issues when the journal has grown large.
    out = {k: data[k] for k in ("currentVersion", "brief", "briefTruncated", "versionCount", "otherFacts") if k in data}
    if data["project"].get("title"):
        out["title"] = data["project"]["title"]
    if (data.get("shotPlan") or {}).get("path"):
        out["shotPlan"] = data["shotPlan"]["path"]
    state = data.get("continuity", {})
    for name in ("issues", "pending", "resolution", "focus", "versionFocus", "confirmedIntake",
                 "facts", "links", "origin", "lastEdit"):
        value = data.get(name, state.get(name))
        if not value or (name == "resolution" and value == "unbound"):
            continue
        if len(compact(value)) <= 700 and len(compact(out)) + len(compact(value)) <= 1700:
            out[name] = value
        else:
            out.setdefault("needsReview", {})[name] = len(value) if isinstance(value, list) else True
    if "needsReview" in out:
        out["warning"] = "未展开决定用 facts 按目标查，其余用 handoff --compact 或 workspace continuity 核对"
    return public(out)


def _rows(rows, total, offset=None):
    """Keep IDs and timing intact. Explicitly flag clipped values and omitted rows."""
    result = {"rows": []}
    size = 0
    for row in rows:
        entry = {k: row[k] for k in ("key", "track", "start", "end")}
        item = {}
        for field, value in public(row["item"]).items():
            if len(compact(value)) > 280 or len(compact(item)) > 500:
                entry.setdefault("omittedFields", []).append(field)
            else:
                item[field] = value
        if item:
            entry["item"] = item
        size += len(compact(entry))
        if result["rows"] and size > 1500:
            break
        result["rows"].append(entry)
    if offset is None:
        # A commit is never a pageable query. Use its receipt for the full key list.
        if len(result["rows"]) < total:
            result.update(totalRows=total, omittedRows=total - len(result["rows"]))
    elif offset or len(result["rows"]) < total:
        result.update(totalRows=total, offset=offset)
        end = offset + len(result["rows"])
        if end < total:
            result["nextOffset"] = end
    return result


def begin(project, request, port, *, expected=None):
    """Read the exact saved task before inspecting a single live Studio snapshot.

    With a review fingerprint, never open another Studio or follow a changed selection.
    """
    from .cut_agent import COMPACT_ITEM_FIELDS, Studio, page_bounds
    from . import cut_memory
    from .cut_edits import select
    from motionforge.__main__ import resolve_studio_target

    if not isinstance(project, str) or not project.strip() or project == ".":
        raise ValueError("请指定完整项目版本 ID")
    offset, limit = page_bounds(request)
    if "mode" in request and request["mode"] != "delta":
        raise ValueError("begin 只支持 mode=delta 增量读取，首次读取省略 mode")
    target = request.get("target")
    if target is None and request.keys() & {"fields", "offset", "limit"}:
        raise ValueError("begin 只对 target 分页或选字段")
    if "fields" in request and (not isinstance(request["fields"], list)
                                or not all(isinstance(f, str) for f in request["fields"])):
        raise ValueError("fields 需要字符串数组")
    path, key, _ = resolve_studio_target(project)
    if key != project:
        raise ValueError("请指定完整项目版本 ID")
    stamps = cut_memory.documents(path)
    data = quick_handoff(project, tasks=tasks_root(), include_fingerprint=True, bounded=False)
    if data.get("projectId") != project or not data.get("fingerprint"):
        raise ValueError("请用 handoff 核对完整项目版本 ID 和工程状态")
    if expected is not None and data["fingerprint"] != expected:
        raise ValueError("消息发出后工程已变化，请重新核对选区")
    client = Studio(project, port, scope="timeline", autostart=expected is None)
    if (client.key != project or client.path != path or client.state["projectId"] != project
            or client.state["fingerprint"] != data["fingerprint"]):
        raise ValueError("接手记录和 Studio 版本不一致，请重新核对")
    outline = client.run({"action": "inspect", "summary": True, "limit": 4})
    result = {k: outline[k] for k in ("projectId", "revision", "fingerprint")}
    summary = {**outline["meta"], "tracks": {k: v["count"] for k, v in outline["tracks"].items()}}
    if outline["groups"]:
        summary["groups"] = [g["group"] for g in outline["groups"]]
    if "page" in outline:
        summary["totalGroups"] = outline["page"]["totals"]["groups"]
    originals = {}
    if target is not None:
        fields = request.get("fields", [*COMPACT_ITEM_FIELDS, "gainDb", "fadeIn", "fadeOut", "opacity"])
        page = client.run(dict(action="inspect", target=target, fields=fields,
                               limit=min(limit or 6, 12), offset=offset))
        result.update(_rows(page["rows"], page.get("totalRows", len(page["rows"])), offset))
        originals = {r["key"]: r["item"] for r in select(client.state["spec"], target)}
    result.update(handoff=_handoff(cut_memory.focus(data, originals)), summary=summary)
    query = [project, target, request.get("fields"), offset, limit]
    return cut_memory.checkpoint(client, request, data, result, query, originals, stamps)


def diagnostics(source, *, full=False):
    """Bound repeated diagnostics only. The receipt and review coverage stay intact."""
    from motionforge.agent_output import cache_result, sample

    items = {k: source[k] for k in ("fontWarnings", "canvasIssues", "canvasAdvisories") if source.get(k)}
    if not items or full or len(compact(items)) <= 1200:
        return items
    try:
        key = cache_result("validate", items)
    except (OSError, ValueError):
        return items  # No drill-down available. Do not lose any actionable warning.
    out = {"resultId": key, "diagnosticCounts": {k: len(v) for k, v in items.items()}}
    for name, values in items.items():
        if isinstance(values, list) and isinstance(values[0], dict):
            first = values[0]
            fields = ("composition", "layerId", "missing", "fallback", "subsetMissing", "message", "reason")
            example = {k: sample(first[k], 75) for k in fields if first.get(k)}
            out[name] = [example or sample(first, 180)]
        else:
            out[name] = sample(values, 180)
    return out


def _saved_fields(actual, expected):
    if isinstance(expected, dict) and isinstance(actual, dict):
        return {k: _saved_fields(actual[k], v) for k, v in expected.items()}
    return actual


def _saved_sets(doc, edits, changed):
    """Verify every requested field, including values already present in the document."""
    from .native_log import by_key
    current = by_key(doc)
    saved, size = {}, 0
    for edit in edits:
        key, expected = edit["target"], edit["values"]
        actual = _saved_fields(current[key]["item"], expected)
        if actual != expected:
            raise ValueError(f"{key} 的落盘字段与预期不同")
        if len(saved) < 12 and public(actual) == actual:
            length = len(compact([key, actual]))
            if length <= 500 and size + length <= 1200:
                saved[key] = actual
                size += length
    result = dict(saved=saved, totalChanged=len(changed))
    if len(saved) < len(edits):
        result.update(omittedSets=len(edits) - len(saved), matchedSets=len(edits))
    return result


def readback(path, result, request, *, keyed=False):
    """Read the committed file once. Never retry or turn a post-write failure into a new edit."""
    from .cut_agent import COMPACT_ITEM_FIELDS, _project_row
    from .cut_edits import select

    receipt = result.get("receipt") or {}
    out = {k: result[k] for k in ("projectId", "revision", "fingerprint", "before", "cursor", "canUndo",
                                  "cacheWarning", "replayed") if k in result}
    out.update(diagnostics(result, full=bool(request.get("details"))))
    out.update(requestId=request["requestId"], state=receipt.get("state", "unknown"), verified=False)
    try:
        if out["state"] != "verified" or receipt.get("requestId") != out["requestId"]:
            raise ValueError("回执尚未核实")
        doc = read_spec(path)
        if fingerprint(doc) != receipt["after"] or result.get("fingerprint", receipt["after"]) != receipt["after"]:
            raise ValueError("工程在提交后发生变化")
        out["fingerprint"] = receipt["after"]
        if result.get("replayed"):
            # The request ID can be recognized offline, without a current Studio revision.
            out.update(verified=True, changed=receipt["changed"][:12], totalChanged=len(receipt["changed"]))
            return out
        edits = request["edits"]
        fields = {k for e in edits if e["op"] in ("set", "clone") for k in e.get("values", {})}
        if any(e["op"] != "set" for e in edits):
            fields.update(COMPACT_ITEM_FIELDS)
        changed = result["changed"]
        meta_keys = {k for e in edits if e["op"] == "setMeta" for k in e["values"]}
        if meta_keys:
            out["meta"] = public({k: doc["meta"][k] for k in sorted(meta_keys)})
        if keyed and not request.get("details"):
            out.update(_saved_sets(doc, edits, changed))
        else:
            rows = select(doc, changed[:12])
            out.update(_rows([_project_row(r, fields=list(fields)) for r in rows], len(changed)))
        if result["deleted"]:
            out.update(deleted=result["deleted"][:12], totalDeleted=len(result["deleted"]))
        if result["sections"] and not changed and not result["deleted"]:
            out.update(sections=result["sections"][:12], totalSections=len(result["sections"]))
        out["verified"] = True
    except (OSError, KeyError, ValueError, TypeError, IndexError) as error:
        out["warning"] = f"{str(error)[:160]}，勿重复提交，先查 receipt"
    if out["verified"] and request.get("check"):
        out["check"] = check_saved(path, out, result, doc["meta"].get("renderCanvas") or {},
                                   full=bool(request.get("details")))
    return out


def review_grid(canvas):
    """Keep the resolution of a normal three-frame single-clip check on each row."""
    from math import ceil
    width, height = canvas.get("width", 0), canvas.get("height", 0)
    if not width or not height:
        return dict(count=3, columns=3)
    edge, pad, label, columns = 1536, 8, 22, 3
    tile_width = (edge - pad) // columns - pad
    scale = max(.05, min(.35, tile_width / width))
    # Round up so a renderer rounding to an even pixel never forces a further shrink.
    tile_height = ceil(height * scale) + 2
    rows = max(1, min(4, (edge-pad) // (tile_height+pad+label)))
    return dict(columns=columns, count=columns*rows)


def check_saved(path, out, result, canvas, *, full=False):
    """Validate and sample once after a verified write. Never replay an effect on failure."""
    if result["receipt"].get("before") == out["fingerprint"]:
        return {"scope": "noChanges"}
    check = {}
    if any(k.startswith("audio:") for k in result["changed"] + result["deleted"]):
        check["listen"] = True
    try:
        from motionforge.__main__ import review_sheet
        grid = review_grid(canvas)
        sheet = review_sheet(path, validate=True, expected=out["fingerprint"], since=out.get("before"),
                             **grid)
        check.update({k: sheet[k] for k in ("scope", "output", "times", "coverage") if sheet.get(k)})
        if "coverage" in check:
            check["coverage"].update(grid)
        validation = sheet["validation"]
        check["valid"] = validation["valid"]
        check.update(diagnostics({k: v for k, v in validation.items() if v != result.get(k)}, full=full))
        if not check["valid"]:
            check["warning"] = "改动已落盘，校验未通过。请核对问题，勿重复提交。"
        return check
    except Exception as exc:
        # Media readers and renderer plug-ins may raise backend-specific errors.
        # This boundary is strictly after commit and disk verification.
        return {**check, "status": "failed", "warning": f"改动已落盘，验收失败，勿重复提交。{str(exc)[:200]}"}
