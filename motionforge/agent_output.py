"""Bounded Agent results, independent of renderer, Studio UI and file export formats."""
from contextvars import ContextVar
import hashlib
import json
import os
from pathlib import Path
import re

from .io import atomic_json

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "tasks" / "_cache" / "agent-results"
COMMAND = ContextVar("agent_command", default=None)
MAX_CHARS = 2400
IMPORTANT = ("ok", "valid", "pass", "status", "state", "success", "error", "errors",
             "warnings", "fontWarnings", "canvasIssues", "reason", "message", "failed",
             "reasonCode", "batchBlockedBy", "batchCredits", "maxCredits", "creditStatus",
             "quotedCredits", "actualCredits",
             "requiresApproval", "minimumCreditCeiling", "budget", "credits", "cost", "submitId", "jobId",
             "output", "path", "report", "file", "projectId", "revision", "count", "total")
PRIVATE = {"apikey", "secret", "password", "accesstoken", "refreshtoken", "authorization",
           "cookie", "clientsecret", "privatekey", "token", "credentials", "bearer",
           "creditconfirmationtoken", "credittoken", "sessiontoken", "idtoken", "setcookie",
           "clientkey", "sessioncookie", "signingkey", "accountkey"}


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def digest(value):
    return hashlib.sha256(compact(value).encode("utf-8")).hexdigest()[:24]


def public(value):
    if isinstance(value, dict):
        return {str(k): public(v) for k, v in value.items()
                if re.sub("[^a-z]", "", str(k).lower()) not in PRIVATE}
    if isinstance(value, (list, tuple)):
        return [public(v) for v in value]
    if isinstance(value, str):
        if re.search(r"(?i)data:[^,\s]{0,120};base64,", value):
            return "[binary omitted]"
        return re.sub(r"(?i)(bearer\s+|(?:token|api[_-]?key|signature|password|secret|[?&]sig)\s*[=:]\s*)[^&\s]+",
                      r"\1[hidden]", value)
    return value


def cache_result(area, value):
    if CACHE.resolve() != CACHE:
        raise ValueError("报告缓存路径不能为链接")
    record = {"area": area, "data": public(value)}
    key = digest(record)
    atomic_json(CACHE / (key + ".json"), record)
    try:
        files = [p for p in CACHE.glob("*.json") if re.fullmatch("[a-f0-9]{24}", p.stem)]
        for path in sorted(files, key=lambda p: p.stat().st_mtime_ns, reverse=True)[32:]:
            if path.stem != key:
                path.unlink(missing_ok=True)
    except OSError:
        pass
    return key


def read_result(key):
    if not isinstance(key, str) or not re.fullmatch("[a-f0-9]{24}", key):
        raise ValueError("需要报告 ID")
    path = CACHE / (key + ".json")
    if not path.is_file() or path.resolve() != path:
        raise ValueError("报告不存在或已过期，请查看原始交付文件")
    record = json.loads(path.read_text(encoding="utf-8"))
    if digest(record) != key:
        raise ValueError("报告缓存校验失败")
    return record["data"]


def select_path(value, path):
    if not path:
        return value
    for token in path.removeprefix("/").split("/"):
        key = token.replace("~1", "/").replace("~0", "~")
        if isinstance(value, dict) and key in value:
            value = value[key]
        elif isinstance(value, list) and key.isdecimal() and int(key) < len(value):
            value = value[int(key)]
        else:
            raise ValueError(f"结果中没有字段 {key[:100]}")
    return value


def sample(value, width=180):
    if isinstance(value, (list, dict)):
        if len(value) <= 8 and len(compact(value)) <= width:
            return value
        if isinstance(value, list):
            return {"items": len(value)}
        return {"keys": len(value), "first": [str(k)[:48] for k in list(value)[:4]]}
    if isinstance(value, str) and len(value) > width:
        return value[:width] + "…"
    return value


def page(value, *, path="", fields=None, offset=0, limit=8, since=None, scope="", complete_record=False):
    """Return one page. A field projection over a list applies to each row."""
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 50:
        raise ValueError("offset >= 0, limit 1–50")
    if fields is not None and (not isinstance(fields, list) or not all(isinstance(k, str) for k in fields)):
        raise ValueError("fields 需要字符串数组")
    value = select_path(value, path)
    if fields:
        def project(row):
            if not isinstance(row, dict):
                raise ValueError("fields 只用于对象或对象列表")
            return {k:row[k] for k in fields if k in row}
        value = [project(row) for row in value] if isinstance(value, list) else project(value)
    if complete_record and isinstance(value,dict):
        scope=[scope,"record"]
    cursor = digest([scope, path, fields, offset, limit, value])
    if since == cursor:
        return {"unchanged": True}
    out = {"cursor":cursor}
    if isinstance(value, str):
        size = min(1800, limit * 200)
        out.update(data=value[offset:offset+size], total=len(value))
        if offset + size < len(value):
            out["nextOffset"] = offset + size
        return out
    if not isinstance(value, (list, dict)):
        return dict(out, data=value)
    mapping = isinstance(value, dict)
    # A bounded guide is an authored record. Its evidence and child selectors
    # must survive unchanged even where a generic object preview would sample.
    keep=complete_record and mapping and len(compact(value))<=1600
    keys = list(value) if mapping else range(len(value))
    data = {} if mapping else []
    for key in keys[offset:offset+limit]:
        item = value[key]
        if not mapping and isinstance(item, dict):
            priority = ("id", "sessionId", "mode", "seq", "busy", "stale", "focused", "selected",
                        "status", "state", "error", "requiresApproval", "minimumCreditCeiling")
            names = [k for k in priority if k in item] + [k for k in item if k not in priority]
            item = {k:sample(item[k], 100) for k in names[:12]}
            if len(value[key]) > 12:
                item["_moreFields"] = len(value[key])-12
            if len(compact(item)) > 1400:
                item = sample(value[key])
        elif not keep:
            item = sample(item, 400)
        if data and len(compact(data))+len(compact(item)) > MAX_CHARS:
            break
        if mapping:
            data[key] = item
        else:
            data.append(item)
    out.update(data=data, total=len(value))
    if offset + len(data) < len(value):
        out["nextOffset"] = offset + len(data)
    return out


def alerts(value):
    """Keep nested failures, approval gates and credit requests visible even on large batches."""
    from collections import Counter
    statuses = Counter()
    issues = []
    gates = []

    def visit(node, location):
        if isinstance(node, dict):
            state = node.get("status", node.get("state"))
            if isinstance(state, str):
                statuses[state[:64]] += 1
            problem = any(node.get(k) for k in ("error","errors","warnings","fontWarnings","reason",
                                                "minimumCreditCeiling","failed","requiresApproval"))
            gate = (node.get("requiresApproval") or node.get("minimumCreditCeiling") is not None
                    or isinstance(state, str) and state.lower() in ("needs-credit", "blocked"))
            if gate or problem or any(node.get(k) is False for k in ("valid","ok","pass","success")) or (
                    isinstance(state, str) and state.lower() in ("failed","error","fallback","needs-credit","blocked")):
                bucket = gates if gate else issues
                bucket.append({"at":location[:160], **{k:sample(node[k], 90) for k in IMPORTANT if k in node}})
            for k, v in node.items():
                visit(v, f"{location}/{k}")
        elif isinstance(node, list):
            for i, item in enumerate(node):
                visit(item, f"{location}/{i}")
    visit(value, "")
    out = {}
    if statuses:
        out["statuses"] = dict(statuses.most_common(10))
    if gates:
        out["approvalOrBlockedCount"] = len(gates)
    if gates or issues:
        out.update(issueCount=len(gates)+len(issues), firstIssues=(gates[:2]+issues[:2])[:2])
    return out


def brief(value, area=None):
    area = area or COMMAND.get()
    if not area or len(compact(value)) <= MAX_CHARS:
        return value
    clean = public(value)
    out = {"area":area, "summary":True, **alerts(clean)}
    if isinstance(clean, dict):
        for key in IMPORTANT:
            if key in clean:
                out[key] = sample(clean[key])
        out["fields"] = list(clean)[:24]
        out["totalFields"] = len(clean)
    elif isinstance(clean, list):
        out["total"] = len(clean)
    try:
        out["resultId"] = cache_result(area, clean)
    except (OSError, ValueError):
        # Never ask an Agent to repeat a side effect to recover its receipt.
        return clean
    return out


def external_json(command, **kwargs):
    """Only aggregate complete JSON on noninteractive operations. Never replay commands."""
    import subprocess
    import sys
    if not COMMAND.get():
        return subprocess.run(command, encoding="utf-8", **kwargs).returncode
    run = subprocess.run(command, stdout=subprocess.PIPE, encoding="utf-8", errors="replace", **kwargs)
    try:
        data = json.loads(run.stdout)
    except (ValueError, TypeError):
        sys.stdout.write(run.stdout or "")
    else:
        print(compact(brief(public(data))))
    return run.returncode


def progress(index, total, stride=1, steps=8):
    """Sample verbose frame counters, never checks or failure messages."""
    if os.environ.get("MOTIONFORGE_RAW") == "1" or not COMMAND.get():
        return True
    return index <= 0 or index >= total-1 or (index * steps // total != (index-stride) * steps // total)
