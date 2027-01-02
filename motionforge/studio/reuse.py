"""Project-local results and conditional lessons in the existing native journal."""
from collections import Counter
from math import isfinite
from pathlib import Path
import re

from motionforge.agent_output import compact, MAX_CHARS
from motionforge.io import read_spec
from motionforge.versions import split_key, version_key, version_name
from . import continuity, native_log as log
from .reuse_evidence import Evidence, Missing
from .review import fingerprint


SCOPE = {"type", "targets", "tool", "toolVersion", "params", "range"}
LESSON = ("when", "action", "counterexample", "check")
MODES = {"list": {"key", "type", "target", "range"}, "lessons": {"key", "source"},
         "record": SCOPE | {"summary", "evidence", "requires", "default"},
         "learn": {"sources", "guideId", *LESSON}, "withdraw": {"key"}, "plan": {"steps"}}
WRITE = {"record", "learn", "withdraw"}


def _text(value, limit=240):
    if (not log.clean_text(value) or not value.strip() or len(value) > limit
            or re.search(r"""(?i)://|\\|(?:^|\s)/|(?:^|[\s'"])\.\.?/|(?:^|\s)\S+\.(?:mp4|wav|mov|png|jpg|json)\b""", value)):
        raise ValueError("请使用简短说明或稳定编号，勿包含路径、链接、媒体或凭据")
    return value


def _ids(values, *, required=False):
    if not isinstance(values, list) or len(values) > 128 or required and not values:
        raise ValueError("请提供 1–128 个稳定编号")
    for value in values:
        log.identify(value)
    if len(values) != len(set(values)):
        raise ValueError("稳定编号不能重复")
    return values


def _span(value):
    if (not isinstance(value, list) or len(value) != 2
            or any(type(t) not in (float, int) or not isfinite(t) for t in value)
            or not 0 <= value[0] < value[1]):
        raise ValueError("range 需要左闭右开的非负秒数区间")
    return value


def scope(options):
    targets = options.get("targets")
    if not isinstance(targets, list) or not 1 <= len(targets) <= 128:
        raise ValueError("需要 1–128 个稳定使用实例、素材或镜头 ID")
    for target in targets:
        if (_text(target, 520) not in ("duration", "project")
                and not re.fullmatch(r"(?:asset|shot|layer|audio|fx):[^/].*", target)):
            raise ValueError("请提供 asset:、shot:、layer:、audio:、fx:、duration 或 project")
    if len(targets) != len(set(targets)):
        raise ValueError("targets 不能重复")
    params = options.get("params", {})
    if not isinstance(params, dict) or len(compact(params)) > 4096:
        raise ValueError("params 需要小型参数对象")
    item = {field: _text(options.get(field), 96) for field in ("type", "tool", "toolVersion")}
    if "range" in options:
        item["range"] = _span(options["range"])
    return dict(item, targets=targets, paramsHash=fingerprint(params))


class Index:
    def __init__(self, spec, project, doc):
        self.inputs = Evidence(spec, project, doc)
        events = log.events(spec)
        self.facts = {e["requestId"]: e for e in continuity._active(events) if e["projectId"] == project}
        self.entries = {e["requestId"]: e for e in events if e["kind"] in ("reuse", "lesson")
                        and e.get("projectId") == project}
        self.withdrawn = {e.get("supersedes") for e in events if e["kind"] == "withdraw"
                          and e.get("projectId") == project}
        self.states = {}

    def active(self, kind):
        for key, entry in self.entries.items():
            if entry["kind"] == kind and key not in self.withdrawn:
                if kind == "lesson" and any(src not in self.facts for src in entry["sources"]):
                    continue
                yield entry

    def status(self, key):
        if key not in self.states:
            self.states[key] = ("stale", "dependencyCycle")
            try:
                self.states[key] = self._check(key)
            except Missing as exc:
                self.states[key] = ("missing", str(exc))
        return self.states[key]

    def _check(self, key):
        item = self.entries.get(key)
        if not item or item["kind"] != "reuse":
            return "missing", "noResult"
        if key in self.withdrawn:
            return "stale", "withdrawn"
        for dep, stamp in item["requires"].items():
            if self.status(dep)[0] != "matched" or fingerprint(self.entries[dep]) != stamp:
                return "stale", "dependencyChanged"
        for target, stamp in item["inputs"].items():
            if self.inputs.target(target) != stamp:
                return "stale", "inputChanged"
        if "evidence" not in item:
            return item["basis"], None
        current = self.inputs.evidence(item["evidence"], saved=True)
        if current["proof"] != item["proof"]:
            return "stale", "evidenceChanged"
        return ("emptyFile" if current["basis"] == "emptyFile" else "matched"), None

    def describe(self, entry, full):
        key = entry["requestId"]
        if entry["kind"] == "lesson":
            row = {k: entry[k] for k in (*LESSON, "sources", "guideId") if k in entry}
            facts = [self.facts[src] for src in entry["sources"]]
            changed = any(fact["baseline"] != continuity.baseline(
                self.inputs.spec, self.inputs.doc, self.inputs.rows, fact["baseline"]) for fact in facts)
            if full:
                row["origins"] = {f["requestId"]: f["kind"] for f in facts}
            elif len(row["sources"]) > 4:
                row.update(sourceCount=len(row["sources"]), sources=row["sources"][:4])
            return dict(row, id=key, state="checkScope" if changed else "suggestion")
        state, reason = self.status(key)
        row = {k: entry[k] for k in ("type", "targets", "summary", "range", "basis") if k in entry}
        if full:
            row.update({k: entry[k] for k in ("tool", "toolVersion", "paramsHash", "fingerprint",
                                             "inputs", "requires", "proof", "at") if k in entry})
            source = entry.get("evidence", {})
            row.update({k: source[k] for k in ("receipt", "delivery") if k in source})
        elif len(row["targets"]) > 4:
            row.update(targetCount=len(row["targets"]), targets=row["targets"][:4])
        if reason:
            row["reason"] = reason
        return dict(row, id=key, state=state)


def _result(index, opts):
    item = scope(opts)
    item["inputs"] = {k: index.inputs.target(k) for k in item["targets"]}
    item["requires"] = {}
    for key in _ids(opts.get("requires", [])):
        if index.status(key)[0] != "matched":
            raise ValueError("依赖结果缺失、已失效或只有自述")
        item["requires"][key] = fingerprint(index.entries[key])
    if "summary" in opts:
        item["summary"] = _text(opts["summary"])
    if type(opts.get("default", False)) is not bool:
        raise ValueError("default 需要布尔值")
    if "evidence" in opts:
        if opts.get("default"):
            raise ValueError("默认值和实物依据分别记录")
        item.update(index.inputs.evidence(opts["evidence"], targets=item["targets"]))
    elif "summary" not in item:
        raise ValueError("请提供已有依据或明确标记为自述的摘要")
    else:
        item["basis"] = "default" if opts.get("default") else "reported"
    return item


def _lesson(index, opts):
    sources = _ids(opts.get("sources"), required=True)
    if any(k not in index.facts for k in sources):
        raise ValueError("请引用本版仍有效的观察、建议或决定 ID")
    lesson = {k: _text(opts.get(k)) for k in LESSON}
    if "guideId" in opts:
        lesson["guideId"] = _text(opts["guideId"], 96)
    return dict(lesson, sources=sources)


def _save(spec, project, opts):
    request = opts.get("requestId")
    log.identify(request)
    intent = fingerprint([project, opts])
    mode = opts["mode"]
    prior = log.lookup(spec, request, intent)
    if prior:
        return dict(id=request, state=prior["state"], replayed=True)
    index = Index(spec, project, read_spec(spec))
    if opts.get("fingerprint") != index.inputs.version:
        raise ValueError("请先核对当前完整版本与 fingerprint")
    if mode == "record":
        kind, payload = "reuse", _result(index, opts)
    elif mode == "learn":
        kind, payload = "lesson", _lesson(index, opts)
    else:
        key = opts.get("key")
        log.identify(key)
        if key not in index.entries or key in index.withdrawn:
            raise ValueError("只能撤回本版有效结果或经验条目")
        kind, payload = "withdraw", dict(supersedes=key)
    # Keep expensive source hashing outside the writer lock, then recheck the inputs.
    with log.lock(spec):
        previous = log.lookup(spec, request, intent)
        if previous:
            return dict(id=request, state=previous["state"], replayed=True)
        if fingerprint(read_spec(spec)) != index.inputs.version:
            raise ValueError("检查期间工程版本已变化")
        watched = set(payload.get("sources", ())) | set(payload.get("requires", ()))
        if kind == "withdraw":
            watched.add(payload["supersedes"])
        if watched and any(e.get("supersedes") in watched for e in log.events(spec)):
            raise ValueError("引用的依据已经更新或撤回")
        index.inputs.unchanged()
        event = log.event(spec, request, kind, state="withdrawn" if kind == "withdraw" else "recorded",
                          projectId=project, fingerprint=index.inputs.version, intent=intent, **payload)
        log.claim(spec, event)
    return dict(id=request, state=event["state"], **({"basis": event["basis"]} if "basis" in event else {}))


def _matches(entry, opts):
    if opts.get("key") and entry["requestId"] != opts["key"]:
        return False
    if opts.get("source") and opts["source"] not in entry["sources"]:
        return False
    if opts.get("target") and opts["target"] not in entry["targets"]:
        return False
    if opts.get("type") and opts["type"] != entry["type"]:
        return False
    if "range" in opts and "range" in entry:
        a, b = opts["range"]
        x, y = entry["range"]
        return a < y and x < b
    return True


def _read(index, opts, base):
    mode, full = base["mode"], opts.get("full", False)
    offset, limit = opts.get("offset", 0), opts.get("limit", 6)
    if "range" in opts:
        _span(opts["range"])
    for k in ("key", "source"):
        if k in opts:
            log.identify(opts[k])
    for k in ("type", "target"):
        if k in opts:
            _text(opts[k], 520)
    if mode == "plan":
        from .reuse_plan import plan
        rows, extra = plan(index, opts.get("steps"), full)
        base.update(extra)
    else:
        kind = "lesson" if mode == "lessons" else "reuse"
        rows = [r for r in index.active(kind) if _matches(r, opts)]
    page, size = [], 0
    for entry in rows[offset:offset+limit]:
        item = entry if mode == "plan" else index.describe(entry, full)
        size += len(compact(item))
        if not full and page and size > MAX_CHARS - 500:
            break
        page.append(item)
    index.inputs.unchanged()
    base.update(items=page, total=len(rows), offset=offset, fingerprint=index.inputs.version,
                counts=dict(Counter(r["state"] for r in (rows if mode == "plan" else page))))
    if offset + len(page) < len(rows):
        base["nextOffset"] = offset + len(page)
    cursor = fingerprint([base, {k: v for k, v in opts.items() if k not in ("since", "mode")}])[:24]
    return {"unchanged": True} if opts.get("since") == cursor else dict(base, cursor=cursor)


def report(spec, project, options=None, *, tasks=None):
    """Only explicit record/learn/withdraw write a native log entry. Never change the project."""
    spec = Path(spec).absolute()
    if not isinstance(project, str) or not project:
        raise ValueError("请核对完整工程版本")
    base, _ = split_key(project)
    if (base == "." or Path(base).name != spec.parent.parent.name
            or (spec.name != "spec.json" and not version_name(spec))
            or version_key(base, version_name(spec)) != project
            or (tasks is not None and Path(tasks).absolute() / base != spec.parent.parent)):
        raise ValueError("请核对完整工程版本")
    log.directory(spec)
    opts = {} if options is None else options
    if not isinstance(opts, dict):
        raise ValueError("reuse options 需要对象")
    mode = opts.get("mode", "list")
    if not isinstance(mode, str) or mode not in MODES:
        raise ValueError("请核对 reuse mode")
    common = {"requestId", "fingerprint"} if mode in WRITE else {"limit", "offset", "full", "since"}
    if opts.keys() - MODES[mode] - common - {"mode"}:
        raise ValueError("请核对复用操作字段，查询和保存分开执行")
    out = dict(projectId=project, mode=mode, grantsPermission=False)
    if mode in WRITE:
        return {**out, **_save(spec, project, opts)}
    if (type(opts.get("limit", 6)) is not int or not 1 <= opts.get("limit", 6) <= 128
            or type(opts.get("offset", 0)) is not int or opts.get("offset", 0) < 0
            or type(opts.get("full", False)) is not bool):
        raise ValueError("请提供 limit 1–128、非负 offset 和布尔值 full")
    return _read(Index(spec, project, read_spec(spec)), opts, out)
