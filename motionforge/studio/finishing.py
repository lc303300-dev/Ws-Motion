"""Task-local bindings, Agent observations and receipts for professional finishing.

No browser-supplied executable, script, plug-in address or file path is used here.
The host is authoritative. Readback is identified as Agent evidence throughout.
"""
from pathlib import Path
from uuid import uuid4

from motionforge.io import atomic_json, read_spec, writer_lock
from motionforge.versions import split_key, version_name
from . import local_apps, native_log
from .finishing_plan import label, names, observation, plan
from .review import fingerprint

FORMATS = local_apps.FINISHING_FORMATS
ACTIONS = {
    "list": {"useId", "includeInactive"},
    "bind": {"app", "projectId", "targetId", "label", "useId", "keep", "revision"},
    "unlink": {"id", "revision"},
    "package": {"app", "includeMedia", "source", "originalsOnly"},
    "shot": {"id", "useId"},
    "candidate": {"id", "revision", "requestId", "assetId", "sourceInFrame", "evidence"},
    "returns": {"id", "requestId"},
    "history": {"id", "limit", "offset"},
    "result": {"requestId"},
    "prepare": {"id", "operation", "revision", "requestId", "text", "targetFrame",
                "deltaFrames", "dryRun", "protect", "restoreId"},
    "observe": {"id", "projectId", "targetId", "revision", "values", "unknown", "removed",
                "hostVersion", "connectorVersion", "evidence"},
}
ACTIONS["recover"] = ACTIONS["observe"] | {"requestId", "notAccepted"}


def _app(payload):
    app = payload.get("app")
    if not isinstance(app, str) or app not in FORMATS:
        raise ValueError("请选择 ae、pr 或 jianying。")
    return app


def _file(spec, project_id):
    if split_key(project_id)[1] != version_name(spec):
        raise ValueError("版本标识与工程文件不符。")
    return native_log.checked(native_log.directory(spec).parent / "finishing.json")


def _read(file):
    try:
        data = read_spec(file)
    except FileNotFoundError:
        return dict(schemaVersion=1, versions={}, receipts={})
    if (not isinstance(data, dict) or data.get("schemaVersion") != 1
            or data.pop("checksum", None) != fingerprint(data)):
        raise ValueError("精修记录损坏或格式不兼容，请从备份恢复。")
    return data


def _version(data, key):
    return data["versions"].setdefault(key, dict(serial=0, links={}, history=[]))


def _native(spec, document, use_id):
    if not use_id:
        return fingerprint(document), False
    comps = document.get("compositions", {})
    matches = []

    def visit(cid, prefix, chain):
        for layer in comps.get(cid, {}).get("layers", []):
            path = prefix + layer["id"]
            if path == use_id:
                matches.append([*chain, layer])
            elif layer.get("compId") and use_id.startswith(path + "/"):
                visit(layer["compId"], path + "/", [*chain, layer])

    visit("main", "", [])
    visual = bool(matches)
    matches.extend([[t] for t in document.get("audio", {}).get("tracks", []) if t["id"] == use_id])
    matches.extend([[fx] for fx in document.get("adjustments", []) if fx["id"] == use_id])
    if len(matches) != 1:
        raise ValueError("原生使用位置不唯一。" if matches else "原生使用位置不存在。")
    chain = matches[0]
    asset = document.get("assets", {}).get(chain[-1].get("assetId"))
    meta = document["meta"]
    from .continuity import _asset_state
    visual = (visual and chain[-1]["type"] != "null" and all(x.get("enabled", True) for x in chain)
              and not any(x.get("timeRemap") or x.get("loop") or x.get("playbackRate", 1) <= 0 for x in chain[:-1]))
    return fingerprint([chain, asset, _asset_state(spec, asset), meta["fps"], meta["duration"]]), visual


def _link_view(spec, link, document):
    try:
        current, visual = _native(spec, document, link["useId"])
        state = "关联位置未变" if current == link["native"] else "原生内容已变化"
    except ValueError as exc:
        current, visual, state = None, False, str(exc)
    result = dict(link, nativeState=state, nativeMatches=current == link["native"],
                  canCheckShot=link["app"] == "ae" and visual and link["active"])
    result.pop("_grant", None)
    return result


def _links(spec, version, document, *, use_id="", include_inactive=False):
    return [_link_view(spec, link, document) for link in version["links"].values()
            if (not use_id or use_id == link["useId"]) and (include_inactive or link["active"])]


def links_for(spec: Path, *, project_id: str, use_id: str = "", live_spec: dict | None = None):
    """A native query can reuse one in-memory snapshot. No records means no spec I/O."""
    if spec.parent.name != "project":
        return []
    version = _version(_read(_file(spec, project_id)), project_id)
    if not version["links"]:
        return []
    return _links(spec, version, live_spec if live_spec is not None else read_spec(spec), use_id=use_id)


def _revision(version, key, document):
    return fingerprint([key, version["serial"], fingerprint(document)])[:24]


def _list(spec, version, key, document, payload):
    use_id = payload.get("useId", "") if payload.get("action", "list") == "list" else ""
    return dict(apps=local_apps.finishing_apps(), version=key, revision=_revision(version, key, document),
                links=_links(spec, version, document, use_id=use_id, include_inactive=payload.get("includeInactive", False)))


def _identity(link):
    return link["app"], link["projectId"], link["targetId"]


def _bind(spec, version, payload, document, now):
    use_id = label(payload.get("useId", ""), "原生使用位置", limit=512, blank=True)
    link = dict(id=uuid4().hex, app=_app(payload), label=label(payload.get("label"), "关联名称").strip(),
                projectId=label(payload.get("projectId"), "外部工程 ID").strip(),
                targetId=label(payload.get("targetId"), "目标 ID").strip(), useId=use_id,
                keep=names(payload.get("keep", []), "保留项"), native=_native(spec, document, use_id)[0],
                active=True, createdAt=now, observedAt="", source="", values={}, unknown=[],
                lastKnown={}, removed=[], changes=[], pending=[])
    for item in version["links"].values():
        if item["active"] and _identity(item) == _identity(link) and item["useId"] == use_id:
            raise ValueError("此版本已关联同一目标与使用位置，请复用原关联。")
    version["links"][link["id"]] = link
    return link


def _observe(link, payload, now):
    if any(link[field] != payload.get(field) for field in ("projectId", "targetId")):
        raise ValueError("回读的工程或目标 ID 与关联不符。")
    sample = observation(payload)
    known = {**link["lastKnown"], **link["values"]}
    values = sample["values"]
    removed = set(sample["removed"])
    unknown = (known.keys() | set(link["unknown"]) | set(sample["unknown"])) - values.keys() - removed
    changes = [dict(field=k, before=known[k], after=v) for k, v in values.items()
               if k in known and fingerprint(known[k]) != fingerprint(v)]
    changes.extend(dict(field=k, before=known[k], after=None, removed=True)
                   for k in sorted(removed & known.keys()))
    link.update(sample, source="agent", observedAt=now, changes=changes)
    link.update(unknown=sorted(unknown), lastKnown={k: known[k] for k in unknown if k in known})


def _receipt(data, key, payload):
    rid = payload.get("requestId")
    native_log.identify(rid)
    receipt = data["receipts"].get(rid)
    if receipt is not None and receipt["version"] != key:
        raise ValueError("请求号属于另一个版本，请核对来源。")
    if receipt and payload.get("action") in ("prepare", "candidate") and receipt["intent"] != _intent(payload):
        raise ValueError("请求号已用于其他内容，不能重复准备。")
    return receipt


def _intent(payload):
    return fingerprint({k: v for k, v in payload.items() if k not in ("revision", "dryRun")})


def _prepare(data, key, link, payload, now):
    if not link["observedAt"]:
        raise ValueError("请先由 Agent 核对软件中的真实目标。")
    for item in data["receipts"].values():
        if item["status"] == "pending" and _identity(item) == _identity(link):
            raise ValueError("同一外部目标已有操作待核对，请先查原结果。")
    if any(_identity(other) == _identity(link) and other["observedAt"] > link["observedAt"]
           for version in data["versions"].values() for other in version["links"].values()):
        raise ValueError("其他关联已有较新的读数，请重新核对当前目标。")
    original = None
    if payload.get("operation") == "restore":
        original = _receipt(data, key, dict(requestId=payload.get("restoreId")))
    target = plan(link, payload, original)
    same = all(fingerprint(link["values"][k]) == fingerprint(v) for k, v in target.items())
    receipt = dict(requestId=payload["requestId"], operation=payload["operation"], intent=_intent(payload),
                   version=key, createdAt=now, source="agent", before=link["values"], target=target,
                   status="alreadySatisfied" if same else "pending",
                   **{k: link[k] for k in ("id", "app", "projectId", "targetId", "useId", "keep",
                                           "hostVersion", "connectorVersion", "observedAt", "evidence")})
    if payload.get("dryRun", True):
        if not same:
            receipt["status"] = "preview"
    else:
        data["receipts"][receipt["requestId"]] = receipt
        if not same:
            link["pending"].append(receipt["requestId"])
    return receipt


def _recover(receipt, link, payload, now):
    if (not receipt or receipt["id"] != link["id"]
            or receipt["requestId"] not in link["pending"]):
        raise ValueError("未找到此目标的待核对请求。")
    _observe(link, payload, now)
    expected = {**receipt["before"], **receipt["target"]}
    if payload.get("notAccepted"):
        expected = receipt["before"]
    mismatch = [k for k, v in expected.items()
                if k not in link["values"] or fingerprint(link["values"][k]) != fingerprint(v)]
    mismatch.extend(k for k in ("hostVersion", "connectorVersion") if link[k] != receipt[k])
    receipt.update(checkedAt=now, checkEvidence=link["evidence"], unresolved=mismatch)
    if not mismatch:
        receipt["status"] = "notAccepted" if payload.get("notAccepted") else "matched"
        link["pending"].remove(receipt["requestId"])


def _history(version, payload):
    offset, limit = payload.get("offset", 0), payload.get("limit", 20)
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("请提供有效起点，单页最多 100 项。")
    rows = [event for event in reversed(version["history"]) if not payload.get("id") or event["id"] == payload["id"]]
    return dict(total=len(rows), offset=offset, events=rows[offset:offset + limit])


def _ae_link(version, payload):
    link = version["links"].get(label(payload.get("id"), "关联 ID"))
    if not link or not link["active"] or link["app"] != "ae" or not link["useId"]:
        raise ValueError("请指定 AE 中与原生单镜对应的有效关联。")
    return link


def _shot_request(spec, file, key, action, payload, live_spec):
    from . import finishing_shot as shot
    data = _read(file)
    version = _version(data, key)
    document = live_spec if live_spec is not None else read_spec(spec)
    if action == "shot":
        if ("useId" in payload) == ("id" in payload):
            raise ValueError("请指定一处原生使用或一个 AE 关联。")
        use_id = (_ae_link(version, payload)["useId"] if "id" in payload
                  else label(payload["useId"], "原生使用位置", limit=512))
        _native(spec, document, use_id)
        return dict(shot.shot(spec, key, document, use_id), fingerprint=fingerprint(document))
    if action == "returns":
        items = []
        if "requestId" in payload:
            receipt = _receipt(data, key, payload)
            if not receipt or receipt["operation"] != "candidate":
                raise ValueError("找不到此版本的回传候选。")
            if "id" in payload and payload["id"] != receipt["id"]:
                raise ValueError("回传候选与指定关联不符。")
        for item in data["receipts"].values():
            if (item["version"] != key or item["operation"] != "candidate" or
                    any(k in payload and item[k] != payload[k] for k in ("id", "requestId"))):
                continue
            readback = shot.readback(spec, document, item)
            link = version["links"][item["id"]]
            if not link["active"] or not _link_view(spec, link, document)["nativeMatches"]:
                readback.pop("trialEdit", None)
            items.append(readback)
        return dict(version=key, candidates=items, fingerprint=fingerprint(document))

    # Decode and hash outside both writer locks. Compare the exact same file and
    # version again at commit, even if another Agent finished while we waited.
    previous = _receipt(data, key, payload)
    if previous:
        return dict(receipt=previous, replayed=True)
    if payload.get("revision") != _revision(version, key, document):
        raise ValueError("版本已变化，请重新核对。")
    link = _ae_link(version, payload)
    if not _link_view(spec, link, document)["nativeMatches"]:
        raise ValueError("原生使用位置或内容已变化，请重新核对。")
    media, stamp = shot.candidate(spec, document, link, payload)
    with writer_lock(native_log.checked(file.with_suffix(".lock"))), native_log.lock(spec):
        data = _read(file)
        previous = _receipt(data, key, payload)
        if previous:
            return dict(receipt=previous, replayed=True)
        version = _version(data, key)
        document = read_spec(spec)
        link = _ae_link(version, payload)
        if (payload["revision"] != _revision(version, key, document)
                or not _link_view(spec, link, document)["nativeMatches"]):
            raise ValueError("核对期间工程或关联已变化。")
        shot.check_stamp(spec, document, media, stamp)
        now, rid = native_log.now(), payload["requestId"]
        receipt = dict(requestId=rid, operation="candidate", intent=_intent(payload), version=key,
                       createdAt=now, source="localAsset", status="registered",
                       **media,
                       **{k: link[k] for k in ("id", "app", "projectId", "targetId", "useId")})
        data["receipts"][rid] = receipt
        link.setdefault("returns", []).append(rid)
        version["serial"] += 1
        version["history"].append(dict(action="candidate", at=now, id=link["id"], requestId=rid))
        atomic_json(file, dict(data, checksum=fingerprint(data)))
        return dict(receipt=receipt, replayed=False, revision=_revision(version, key, document))


def request(spec: Path, payload: dict, *, project_id: str, live_spec: dict | None = None):
    """Persist only local facts. No return value grants permission for an external action."""
    if not isinstance(payload, dict):
        raise ValueError("请提供精修操作。")
    action = payload.get("action", "list")
    if not isinstance(action, str) or action not in ACTIONS or payload.keys() - ACTIONS[action] - {"action"}:
        raise ValueError("未知的精修操作或参数。")
    for flag in ("dryRun", "includeInactive", "notAccepted", "includeMedia", "originalsOnly"):
        if flag in payload and type(payload[flag]) is not bool:
            raise ValueError(f"{flag} 需要布尔值。")
    file = _file(spec, project_id)
    if action in ("shot", "candidate", "returns"):
        return _shot_request(spec, file, project_id, action, payload, live_spec)
    if action == "package":
        from .finishing_package import preflight
        return preflight(spec, project_id, _app(payload), payload, live_spec)
    if action in ("list", "history", "result"):
        data = _read(file)
        version = _version(data, project_id)
        if action == "result":
            return dict(receipt=_receipt(data, project_id, payload), reserved=False)
        if action == "history":
            return _history(version, payload)
        return _list(spec, version, project_id, live_spec if live_spec is not None else read_spec(spec), payload)

    # The task-wide lock covers duplicate reservations across named copies.
    # Native writes also take the per-version lock before changing the spec.
    with writer_lock(native_log.checked(file.with_suffix(".lock"))), native_log.lock(spec):
        data = _read(file)
        version = _version(data, project_id)
        receipt = None
        if action in ("prepare", "recover"):
            receipt = _receipt(data, project_id, payload)
            if receipt and action == "prepare":
                return dict(receipt=receipt, reserved=False)
            if receipt and action == "recover" and receipt["status"] != "pending":
                if receipt["operation"] == "candidate" or any(
                        receipt[f] != payload.get(f) for f in ("id", "projectId", "targetId")):
                    raise ValueError("请求号与目标不符。")
                return dict(receipt=receipt, reserved=False)
        document = read_spec(spec)
        revision = _revision(version, project_id, document)
        if (payload.get("revision") != revision or
                (live_spec is not None and fingerprint(live_spec) != fingerprint(document))):
            raise ValueError("工程或关联已变化，请刷新后核对目标。")
        now = native_log.now()
        if action == "bind":
            link = _bind(spec, version, payload, document, now)
        else:
            link = version["links"].get(label(payload.get("id"), "关联 ID"))
            if not link or not link["active"]:
                raise ValueError("该版本没有此有效关联。")
        event = dict(action=action, at=now, id=link["id"])
        grant = None
        if action == "unlink":
            if link["pending"]:
                raise ValueError("请先核对未完成操作，解除关联不会撤销外部修改。")
            link["active"] = False
        elif action in ("observe", "recover", "prepare"):
            grant = local_apps.permission(_app(link))
            if not grant:
                raise ValueError("本机应用未启用，只能查看历史和使用文件交付。")
            if action == "prepare":
                if not _link_view(spec, link, document)["nativeMatches"]:
                    raise ValueError("原生使用位置或内容已变化，请重新关联。")
                if link.get("_grant") != fingerprint(grant):
                    raise ValueError("请在当前授权下重新核对外部目标。")
                receipt = _prepare(data, project_id, link, payload, now)
                if payload.get("dryRun", True):
                    return dict(dryRun=True, receipt=receipt, reserved=False, revision=revision)
            elif action == "recover":
                _recover(receipt, link, payload, now)
            else:
                _observe(link, payload, now)
            if action != "prepare":
                link["_grant"] = fingerprint(grant)
                event.update({field: link[field] for field in ("source", "hostVersion", "connectorVersion",
                             "evidence", "changes", "unknown", "removed", "values")})
            if receipt:
                event.update(requestId=receipt["requestId"], status=receipt["status"])
        version["serial"] += 1
        version["history"].append(event)
        if grant is not None and grant != local_apps.permission(link["app"]):
            raise ValueError("软件授权已变化，请重新核对。")
        atomic_json(file, dict(data, checksum=fingerprint(data)))
        if receipt:
            return dict(receipt=receipt, reserved=action == "prepare" and receipt["status"] == "pending",
                        revision=_revision(version, project_id, document))
        return dict(_list(spec, version, project_id, document, payload), id=link["id"])
