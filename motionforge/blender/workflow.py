"""Sequential Blender jobs. Keep immutable runs and a resumable, content-checked journal."""
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
from types import SimpleNamespace

from motionforge.io import atomic_json
from . import bridge
from .critique import HINTS


def locked(stream):
    # OS releases the byte lock on close or process death.
    if os.name == "nt":
        import msvcrt
        stream.seek(0)
        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode("utf-8")).hexdigest()


def parse(plan):
    doc = json.loads(plan.read_text(encoding="utf-8-sig"))
    steps = doc.get("steps") if isinstance(doc, dict) else None
    if not isinstance(steps, list) or not steps or not isinstance(doc.get("revision"), str) or not doc["revision"].strip():
        raise ValueError("需要 revision 和非空 steps")
    ids = set()
    for step in steps:
        if not isinstance(step, dict) or step.keys()-{"id","script","output","inputs","params","review","timeout","retries","reserveMiB"}:
            raise ValueError("阶段字段不正确")
        for key in ("script","id","output"):
            if not isinstance(step.get(key), str) or not step[key]:
                raise ValueError(f"缺少 {key}")
        name = step["id"]
        if name in ids or not re.fullmatch("[A-Za-z0-9_-]+", name):
            raise ValueError("阶段编号无效或重复")
        ids.add(name)
        out = Path(step["output"])
        if (out.name != step["output"] or out.name.casefold() in {"..","status.json","blender.log"}
                or ":" in out.name or Path(step["script"]).suffix.lower() != ".py"):
            raise ValueError("阶段需要 Python 脚本和单个产物文件名")
        if not isinstance(step.get("inputs", []), list) or not all(isinstance(s,str) for s in step.get("inputs", [])):
            raise ValueError("inputs 应为路径列表")
        for field, low, high in (("retries",0,3),("timeout",1,604800),("reserveMiB",0,10**9)):
            if field in step and (type(step[field]) is not int or not low <= step[field] <= high):
                raise ValueError(f"{field} 无效")
        if "review" in step:
            rule = step["review"]
            if (not isinstance(rule,dict) or out.suffix.lower() != ".blend" or
                    rule.keys()-{"frames","subject","block","groundZ","tolerance"} or not isinstance(rule.get("block",[]),list)
                    or not all(isinstance(k,str) and k in HINTS for k in rule.get("block",[]))
                    or not isinstance(rule.get("frames"),list) or not 1 <= len(rule["frames"]) <= 48
                    or not all(type(f) is int for f in rule["frames"])):
                raise ValueError("复验需要 .blend、有效 frames 和检查项")
            if "subject" in rule and (not isinstance(rule["subject"],str) or not rule["subject"]):
                raise ValueError("subject 需要有效名称")
            if ("groundZ" in rule or {"above","below"} & set(rule.get("block",[]))) and (
                    not rule.get("subject") or type(rule.get("groundZ")) not in (int,float)
                    or not math.isfinite(rule["groundZ"])):
                raise ValueError("接地检查需要 subject 与 groundZ")
            if type(rule.get("tolerance",0)) not in (int,float) or not 0 <= rule.get("tolerance",0) < math.inf:
                raise ValueError("接地容差无效")
    return doc


def execute(args):
    root = args.work.resolve()
    plan = args.plan.resolve()
    journal = root/"workflow.json"
    if journal.is_symlink() or journal == plan:
        raise ValueError("工作目录或计划路径冲突")
    if args.status:
        return json.loads(journal.read_text(encoding="utf-8"))
    doc = parse(plan)
    root.mkdir(parents=True, exist_ok=True)
    with (root/".workflow.lock").open("a+b") as lock:
        locked(lock)
        state = {"plan": str(plan), "steps": {}}
        if journal.exists():
            state = json.loads(journal.read_text(encoding="utf-8"))
            if state.get("plan") != str(plan):
                raise ValueError("该目录已关联其他计划")
        if state.get("revision") != doc["revision"]:
            state.pop("previous", None)
            state["steps"] = {}
        state.update(revision=doc["revision"], order=[s["id"] for s in doc["steps"]])
        state.pop("error", None)
        state.pop("reused", None)
        state["steps"] = {k:v for k,v in state["steps"].items() if k in state["order"]}
        state["previous"] = {k:v for k,v in state.get("previous", {}).items() if k in state["order"]}
        artifacts, keys, reused = {}, [], []
        for step in doc["steps"]:
            name = step["id"]
            record = state["steps"].get(name, {})
            state.update(current=name, status="checking")
            atomic_json(journal, state)
            try:
                script = (plan.parent/step["script"]).resolve(strict=True)
                inputs = [(plan.parent/p).resolve(strict=True) for p in step.get("inputs", [])]
                def hashes():
                    return {str(p): bridge.digest(p) for p in [script,*inputs]}
                initial = hashes()
                key = fingerprint([doc["revision"], step, initial, keys])
                # Allow A/B comparisons without rendering A twice. Keep only
                # references to immutable runs, never copies of the scenes.
                previous = state["previous"].setdefault(name, [])
                if record.get("status") == "done" and record.get("key") != key:
                    previous.insert(0, record)
                candidate = next((r for r in [record, *previous]
                                  if r.get("status") == "done" and r.get("key") == key), {})
                previous[:] = [r for r in previous if r.get("key") != key][:4]
                path = Path(candidate.get("path","")).resolve()
                if (candidate and path.is_relative_to(root)
                        and path.is_file() and bridge.digest(path) == candidate["sha256"]
                        and ("review" not in step or Path(candidate.get("report","")).is_file())):
                    record = state["steps"][name] = candidate
                    reused.append(name)
                else:
                    record = state["steps"][name] = dict(key=key, status="running", attempts=[])
                    payload = json.dumps(dict(inputs=list(map(str,inputs)), artifacts=artifacts,
                                              output=step["output"], params=step.get("params",{})))
                    for i in range(1+step.get("retries",0)):
                        if shutil.disk_usage(root).free < step.get("reserveMiB",0)*1024**2:
                            raise ValueError("剩余磁盘空间低于预留量")
                        attempt = dict(start=time.time())
                        record["attempts"].append(attempt)
                        state.update(status="running")
                        atomic_json(journal, state)
                        try:
                            run = bridge.launch(root, ["-b","--disable-autoexec","-P",script,"--",payload],
                                                [], timeout=step.get("timeout"))
                            attempt["log"] = run["log"]
                            folder = Path(run["log"]).parent
                            path = folder/step["output"]
                            if (not path.is_file() or path.is_symlink() or not path.stat().st_size
                                    or path.resolve().parent != folder.resolve()):
                                raise ValueError("未在本次运行目录生成指定文件")
                            break
                        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
                            attempt["error"] = str(exc)
                            if i == step.get("retries",0):
                                raise
                    if initial != hashes():
                        raise ValueError("执行期间输入发生变化")
                    record.update(path=str(path), sha256=bridge.digest(path))
                    if "review" in step:
                        from .review import analyze
                        rule = step["review"]
                        result = analyze(SimpleNamespace(action="review", work=root, source=path, scene=None,
                            size=640, samples=4, subject=rule.get("subject"), frames=rule["frames"],
                            views=None, ground_z=rule.get("groundZ"), tolerance=rule.get("tolerance",.001),
                            previous=None, timeout=step.get("timeout")))
                        record.update(report=result["report"], checks=result["checks"])
                        blocked = set(rule.get("block",["empty"])) & {c["issue"] for c in result["checks"]}
                        if blocked:
                            raise ValueError("复验未通过 "+", ".join(sorted(blocked)))
                    record.update(status="done", end=time.time())
                keys.append([key, record["sha256"]])
                artifacts[name] = str(path)
                atomic_json(journal, state)
            except BaseException as exc:
                state.update(status="stopped", error=str(exc))
                if record.get("status") == "running":
                    record.update(status="stopped")
                atomic_json(journal, state)
                raise
        state.pop("error", None)
        state.update(status="done", current=None, reused=reused)
        atomic_json(journal, state)
        return dict(journal=str(journal), artifacts=artifacts, reused=reused)
