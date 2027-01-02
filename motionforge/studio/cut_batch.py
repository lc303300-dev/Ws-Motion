"""Conservative routing for one explicitly requested timeline transaction."""
from motionforge.agent_output import digest
from . import agent_context, continuity, cut_memory, native_log
from .cut_brief import _rows, diagnostics, readback
from .review import fingerprint

# Never infer approval from review text. Only deterministic native timeline
# edits can use this route. Generation, effects jobs and delivery stay separate.
TARGETED = {"set", "trim", "move", "shift", "roll", "speed", "delete", "left", "right", "copyGrade",
            "clone", "split", "transition", "shutter", "syncAudio", "duckAudio"}
CREATE = {"addLayer", "addAudio", "append", "insert"}
AUDIO = {"enabled", "gainDb", "fadeIn", "fadeOut"}


def _classify(doc, edits, record):
    if not isinstance(edits, list) or not 1 <= len(edits) <= 128:
        raise ValueError("请提交 1–128 项明确的时间线改动")
    rows = native_log.by_key(doc)
    reasons = set()
    seen = set()
    if record["review"]:
        reasons.add("context")
    for edit in edits:
        if (not isinstance(edit, dict) or not isinstance(edit.get("op"), str)
                or edit["op"] not in TARGETED | CREATE | {"setMeta"}):
            raise ValueError("revise 仅支持指定稳定 ID 的时间线操作，其他操作用 edit 先试算")
        op = edit["op"]
        if op == "setMeta":
            reasons.add("project")
            continue
        if op in CREATE or op in ("clone", "split"):
            item = edit.get("layer") if op == "addLayer" else edit.get("track") if op == "addAudio" else edit
            if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not item["id"].strip():
                raise ValueError("批量新增或拆分需为每个新对象指定稳定 ID")
            if op in ("append", "insert") and (not isinstance(edit.get("asset"), str)
                                               or edit["asset"] not in doc.get("assets", {})):
                raise ValueError("批量新增仅使用本版已登记素材，其他素材先核对来源")
            reasons.add("create")
            if op in CREATE:
                continue
        target = edit.get("target")
        keys = [target] if isinstance(target, str) else target
        if not isinstance(keys, list) or not keys or any(not isinstance(k, str) or k not in rows for k in keys):
            raise ValueError("revise 需要当前版本中的稳定 ID，不可使用搜索条件")
        if op == "copyGrade" and (not isinstance(edit.get("from"), str) or edit["from"] not in rows):
            raise ValueError("调色来源需为本版单个视频的稳定 ID")
        if edit["op"] != "set":
            reasons.add("timeline")
        if seen.intersection(keys):
            reasons.add("repeatedTarget")
        seen.update(keys)
        values = edit.get("values")
        if edit["op"] == "set":
            if not isinstance(values, dict) or not values:
                raise ValueError("set 需要明确写出的字段")
            if record["fields"] is not None and any(digest(k) not in record["fields"] for k in values):
                reasons.add("unseenFields")
            for key in keys:
                item = rows[key]["item"]
                if key.startswith("audio:") and set(values) <= AUDIO and all(
                        type(v) is bool if k == "enabled" else type(v) in (int, float)
                        for k, v in values.items()):
                    continue
                if (item.get("type") == "text" and set(values) == {"text"}
                        and isinstance(values["text"], str) and values["text"].strip()
                        and not item.get("positionedText") and not item.get("sourceInk")
                        and len(values["text"]) <= 280 and values["text"].splitlines() == [values["text"]]):
                    continue
                reasons.add("layoutOrStyle")
    if not seen.issubset(record["order"]):
        reasons.add("outsidePage")
    return reasons


def prepare(client, request):
    """Validate the supplied begin cursor and derive protection from active decisions only."""
    path, doc = client.path, client.state["spec"]
    record = agent_context.previous(path, request["since"], brief=True)
    if (record.get("schema") != cut_memory.SCHEMA or record.get("fingerprint") != client.state["fingerprint"]
            or record.get("revision") != client.state["revision"]
            or request.get("fingerprint", record["fingerprint"]) != record["fingerprint"]
            or request.get("revision", record["revision"]) != record["revision"]
            or client.key != client.state["projectId"]):
        raise ValueError("begin 和当前版本不同，请重新读取")
    events = native_log.events(path)
    if any(e["kind"] == "edit" and e["state"] == "pending" for e in events):
        raise ValueError("本版尚有未核实回执，请先查 receipt")
    env = cut_memory.environment(path, doc, events=events)
    if env != record["env"]:
        raise ValueError("决定、审阅、资料或素材已变化，请重新 begin")
    reasons = _classify(doc, request["edits"], record)
    protect = continuity._keys(request.get("protect", []), native_log.by_key(doc))
    keep = [k for e in continuity._active(events) if e["kind"] == "decision" for k in e["keep"]]
    protect = list(dict.fromkeys(protect + keep))
    return dict(reasons=reasons, stamp=fingerprint(env), protect=protect, request=request)


def route(batch, base, updated, edits, changed, deleted):
    """After the normal compiler and trial, choose a preview or a single commit."""
    from .cut_agent import dry_run_preview

    req = batch["request"]
    reasons = set(batch["reasons"])
    if base.get("fontWarnings"):
        reasons.add("fonts")
    preview_id = fingerprint([base["projectId"], base["revision"], base["fingerprint"],
                              req["requestId"], req["since"], batch["stamp"], edits,
                              batch["protect"], fingerprint(updated), base.get("fontWarnings")])
    if "previewId" in req and req["previewId"] != preview_id:
        raise ValueError("试算后改动内容或保护范围不同，请重新试算")
    if not req.get("dryRun", True) and (not reasons or "previewId" in req):
        return None
    trial = dry_run_preview(updated, edits, changed, full=bool(req.get("details")))
    proposed = trial["proposed"]
    details = {k: base[k] for k in ("projectId", "revision", "fingerprint")}
    details.update(diagnostics(base, full=bool(req.get("details"))))
    out = dict(details, dryRun=True, requestId=req["requestId"], previewId=preview_id,
               reasons=sorted(reasons), operations=len(edits))
    if "meta" in trial:
        out["meta"] = trial["meta"]
    if req.get("details"):
        out.update(rows=proposed, deleted=deleted)
    else:
        out.update(_rows(proposed, len(changed)))
        if deleted:
            out.update(deleted=deleted[:12], totalDeleted=len(deleted))
    return out


def revise(project, request, port):
    from .cut_agent import Studio, _intent, _local

    if (not isinstance(project, str) or not project.strip() or not request.get("requestId")
            or not request.get("since") or type(request.get("revision", 0)) is not int
            or ("edits" in request) == ("sets" in request)):
        raise ValueError("revise 需要完整版本、begin 的 since、唯一 requestId 和 edits 或 sets 之一")
    native_log.identify(request["requestId"])
    keyed = "sets" in request
    if keyed:
        values = request["sets"]
        if (not isinstance(values, dict) or not 1 <= len(values) <= 128
                or not all(isinstance(k, str) and isinstance(v, dict) for k, v in values.items())):
            raise ValueError("sets 需要 1–128 组稳定 ID 与字段对象")
        request = dict(request)
        request.pop("sets")
        request["edits"] = [dict(op="set", target=k, values=values[k]) for k in sorted(values)]
    if not request.get("dryRun", True):
        replay = _local(project, "revise", dict(request, verify=True))
        if replay:
            return replay
    client = Studio(project, port, scope="timeline", autostart=False)
    if client.key != project or client.key == ".":
        raise ValueError("请指定完整工程版本")
    if not client.state.get("batchGuard"):
        raise ValueError("当前 Studio 尚不支持批量决定检查，未写入。可用 edit 分步试算并核实决定。")
    batch = prepare(client, request)
    args = dict(requestId=request["requestId"], edits=request["edits"],
                revision=client.state["revision"], fingerprint=client.state["fingerprint"])
    # No possible write before route() has classified the actual compiled changes.
    result = client.run(dict(args, action="apply", verify=True, protect=batch["protect"]),
                        extend_intent=_intent(client.key, request), batch=batch)
    if result.get("dryRun"):
        return result
    return readback(client.path, result, {"check": True, **request}, keyed=keyed)
