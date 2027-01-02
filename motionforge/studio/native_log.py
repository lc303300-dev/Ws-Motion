"""Version-local facts and write-ahead receipts. Nothing here grants permission."""
from datetime import datetime, timezone
import re
from uuid import uuid4

from motionforge.agent_output import compact, public
from motionforge.io import atomic_json, read_spec, regular_file, writer_lock
from .review import fingerprint

ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}")
# Only these fields can be copied into a reversible receipt. Never store a whole
# project, a media URL, arbitrary metadata or a user's files in the log.
REVERSIBLE = {"in", "out", "start", "end", "dur", "mediaStart", "playbackRate",
              "text", "enabled", "transform", "grade", "timeRemap", "gainDb", "opacity"}


def now():
    return datetime.now(timezone.utc).isoformat()


def directory(spec):
    root = spec.parent.parent / "02-work" / "workbench" / spec.name
    if spec.parent.name != "project" or spec.resolve() != spec or root.resolve() != root:
        raise ValueError("接力记录只支持任务内的独立工程文件")
    return root


def checked(path):
    if path.resolve() != path or (path.exists() and not regular_file(path.lstat())):
        raise ValueError("接力文件不能使用链接")
    return path


def lock(spec):
    return writer_lock(checked(directory(spec) / "writer.lock"))


def identify(request_id):
    if not isinstance(request_id, str) or not ID.fullmatch(request_id):
        raise ValueError("requestId 需要 1–96 个英文字母、数字或 ._-，首字符为字母或数字")
    return fingerprint(request_id)


def record_file(spec, request_id):
    return checked(directory(spec) / "events" / (identify(request_id) + ".json"))


def read_record(spec, file):
    data = read_spec(checked(file))
    if (not isinstance(data, dict) or data.get("schemaVersion") != 1
            or data.get("version") != spec.name or identify(data.get("requestId")) != file.stem
            or data.pop("checksum", None) != fingerprint(data)):
        raise ValueError("接力回执已损坏或不属于当前版本")
    return data


def write_record(file, event):
    atomic_json(file, dict(event, checksum=fingerprint(event)))


def claim(spec, item):
    """An explicit ID belongs to one version even if the copies start out identical."""
    file = record_file(spec, item["requestId"])
    root = directory(spec).parent
    with writer_lock(checked(root / "native.lock")):
        for folder in root.glob("spec*.json"):
            if folder != directory(spec) and checked(folder / "events" / file.name).exists():
                raise ValueError("requestId 已用于另一版本，请核对来源")
        write_record(file, item)


def lookup(spec, request_id, intent=None):
    file = record_file(spec, request_id)
    if not file.exists():
        return None
    item = read_record(spec, file)
    if intent is not None and item.get("intent") != intent:
        raise ValueError("同一个 requestId 已用于其他内容，请查原回执")
    return item


def events(spec):
    folder = directory(spec) / "events"
    if folder.resolve() != folder:
        raise ValueError("接力目录不能使用链接")
    return sorted((read_record(spec, p) for p in folder.glob("*.json")), key=lambda r: r["at"])


def event(spec, request_id, kind, **kwargs):
    return dict(schemaVersion=1, version=spec.name, requestId=request_id,
                kind=kind, at=now(), **kwargs)


def clean_text(text):
    return (isinstance(text, str) and public(text) == text and not re.search(
        r"(?i)(?:[a-z]:[\\/]|\\\\|/(?:home|users|mnt|volumes)/|data:\w+/|sk-[a-z0-9_-]{16,}|"
        r"(?:token|secret|api[_ -]?key|password|cookie|authorization|credential|signature|sig)"
        r"""["']?\s*[:=])""", text))


def lineage(source, target, doc):
    if target.parent.name != "project":
        return
    with lock(target):
        file = checked(directory(target) / "origin.json")
        atomic_json(file, dict(schemaVersion=1, source=source.name, version=target.name,
                               at=now(), fingerprint=fingerprint(doc)))


def origin(spec):
    file = checked(directory(spec) / "origin.json")
    return read_spec(file) if file.exists() else None


def by_key(doc):
    from .cut_edits import rows
    result = {}
    for row in rows(doc):
        if row["key"] in result:
            raise ValueError("时间线稳定 ID 重复，不能确定使用实例")
        result[row["key"]] = row
    return result


def asset_state(spec, asset):
    if not asset:
        return None, None
    name = asset.get("src")
    if not name:
        return "unknown", None
    try:
        path = spec.parent / name
        if not path.is_relative_to(spec.parent) or path.resolve() != path:
            return "unverified", None
        stat = path.stat()
        return "local", [stat.st_size, stat.st_mtime_ns, stat.st_ino]
    except FileNotFoundError:
        return "missing", None
    except OSError:
        return "unreadable", None


def dependencies(spec, doc, row):
    """Resolve only inputs of the affected object, without retaining paths or media bytes."""
    result, visited = [], set()
    def visit(x, comp):
        if (comp, x["id"]) in visited:
            return
        visited.add((comp, x["id"]))
        for ref in (x.get("assetId"), (x.get("sourceInk") or {}).get("assetId")):
            if ref:
                asset = doc.get("assets", {}).get(ref)
                result.append([ref, asset, asset_state(spec, asset)])
        if x.get("fontId"):
            font = doc.get("fonts", {}).get(x["fontId"], {})
            result.append([font, *[asset_state(spec, {"src":font[k]}) for k in ("file","subsetFile") if font.get(k)]])
        if x.get("parent"):
            parent = next((p for p in doc["compositions"][comp]["layers"] if p["id"] == x["parent"]), None)
            if parent:
                result.append(parent)
                visit(parent, comp)
        if x.get("compId"):
            child = doc["compositions"][x["compId"]]
            result.append(child)
            for layer in child["layers"]:
                visit(layer, x["compId"])
    visit(row["item"], "main")
    return fingerprint(result)


def identity(spec, doc, row):
    x = row["item"]
    asset = x.get("assetId")
    return fingerprint([row["key"], x.get("type"), asset, dependencies(spec, doc, row),
                        doc["meta"]["fps"], doc["meta"]["duration"]])


def field_value(item, name):
    if name not in item:
        return {"missing": True}
    value = item[name]
    if name in REVERSIBLE and len(compact(value)) <= 4096 and clean_text(compact(value)) and public(value) == value:
        return {"value": value}
    return {"digest": fingerprint(value)}


def changes(spec, before, after):
    old, new = by_key(before), by_key(after)
    keys = sorted(old.keys() | new.keys())
    changed = {}
    reversible = True
    for key in keys:
        if key not in old or key not in new:
            changed[key] = {"state": "added" if key in new else "removed"}
            reversible = False
            continue
        a, b = old[key]["item"], new[key]["item"]
        if a == b:
            continue
        fields = {}
        for field in sorted(a.keys() | b.keys()):
            if field in a and field in b and a[field] == b[field]:
                continue
            pair = {"before": field_value(a, field), "after": field_value(b, field)}
            if field not in REVERSIBLE or any("digest" in v for v in pair.values()):
                reversible = False
            fields[field] = pair
        changed[key] = dict(state="changed", identity=identity(spec, after, new[key]), fields=fields)
    sections = sorted(k for k in before.keys() | after.keys()
                      if k not in before or k not in after or before[k] != after[k])
    # Reordering / nested compositions / global settings are not a row patch.
    def rest(doc):
        main = doc["compositions"]["main"]
        comps = dict(doc["compositions"], main={k:v for k,v in main.items() if k != "layers"})
        audio = {k:v for k,v in doc.get("audio", {}).items() if k != "tracks"}
        return dict(doc, compositions=comps, audio=audio, adjustments=[])
    reversible = bool(changed and reversible and list(old) == list(new) and rest(before) == rest(after)
                      and sum(len(delta["fields"]) for delta in changed.values()) <= 128)
    return dict(changes=changed, sections=sections, reversible=reversible)


def prepare(spec, before, after, operation, request_id=None, intent=None):
    """Caller owns the version lock until the spec and verification are published."""
    explicit = request_id is not None
    request_id = request_id if explicit else uuid4().hex
    file = record_file(spec, request_id)
    existing = lookup(spec, request_id, intent)
    if existing and (existing["state"] != "notApplied" or existing["before"] != fingerprint(before)
                     or existing["after"] != fingerprint(after)):
        raise ValueError("requestId 已发起，请先查原结果，不能重复提交")
    data = event(spec, request_id, "edit", operation=operation, intent=intent, state="pending",
                 attempt=existing.get("attempt", 1)+1 if existing else 1,
                 before=fingerprint(before), after=fingerprint(after), **changes(spec, before, after))
    if explicit and {"story", "drama"}.intersection(data["sections"]):
        from .story_drafts import changed_drafts
        data["storyDrafts"] = changed_drafts(before, after)
    if explicit:
        claim(spec, data)
    else:
        write_record(file, data)
    return data


def finish(spec, data):
    verified = dict(data, state="verified", verifiedAt=now())
    write_record(record_file(spec, data["requestId"]), verified)
    return verified


def summary(data):
    return {k:data[k] for k in ("kind", "requestId", "state", "operation", "at", "before", "after",
                                "verifiedAt", "reversible") if k in data} | {"changed": list(data.get("changes", {}))}


def result(spec, request_id, *, recover=False):
    def inspect():
        data = lookup(spec, request_id)
        if data is None:
            return dict(requestId=request_id, state="unknown")
        if data["kind"] != "edit":
            return data
        current = fingerprint(read_spec(spec))
        matched = current == data["after"]
        if recover and matched and data["state"] == "pending":
            data = finish(spec, data)
        return dict(data, current=current, matchesCurrent=matched)
    if recover:
        with lock(spec):
            return inspect()
    return inspect()


def inverse(spec, doc, request_id):
    data = lookup(spec, request_id)
    if not data or data["state"] != "verified" or not data.get("reversible"):
        raise ValueError("该回执不支持独立恢复，请核对版本或 Studio 撤销历史")
    rows = by_key(doc)
    ops = []
    for key, delta in data["changes"].items():
        row = rows.get(key)
        if not row or identity(spec, doc, row) != delta["identity"]:
            raise ValueError("恢复目标已删除、换源或时间基准已变")
        base = {"layer": "/compositions/main/layers", "audio": "/audio/tracks",
                "fx": "/adjustments"}[key.split(":")[0]]
        for field, pair in delta["fields"].items():
            if field not in REVERSIBLE or field_value(row["item"], field) != pair["after"]:
                raise ValueError(f"{key} 的 {field} 又有调整，未覆盖")
            path = f"{base}/{row['index']}/{field}"
            if "missing" in pair["before"]:
                ops.append(dict(op="remove", path=path))
            else:
                ops.append(dict(op="add", path=path, value=pair["before"]["value"]))
    return ops
