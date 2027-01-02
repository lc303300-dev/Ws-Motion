"""Read-only dependency planning. Never run a step, pick the newest candidate or test a service."""
from collections import defaultdict
from contextlib import closing
import sqlite3

from motionforge.dreamina_credits import assess_batch, quote_expired
from . import api_settings, local_apps, native_log
from .reuse import SCOPE, _ids, _text, scope
from .reuse_evidence import Missing


def _switches():
    apps = local_apps.app_permissions()
    enabled = {name: "enabled" if on else "serviceDisabled" for name, on in apps.items()}
    path = api_settings.SETTINGS_PATH
    if not path.is_file():
        return enabled
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            config = api_settings.APISettings._load(db)
        for key in [*config.get("pool", {}), api_settings.DREAMINA_ID]:
            state = "enabled" if key in config["enabled"] else "serviceDisabled"
            if state == "enabled" and key == api_settings.DREAMINA_ID and not api_settings._selected(config):
                state = "accountMissing"
            enabled[key] = state
    except (sqlite3.Error, OSError, ValueError, AttributeError, KeyError, TypeError):
        pass
    return enabled


def _costs(steps, output):
    required = [k for k, step in steps.items() if step["effect"] == "external" and output[k]["state"] != "reuse"]
    if not required:
        return {}
    switches = _switches()
    paid = [steps[k] for k in required if steps[k]["service"] == api_settings.DREAMINA_ID]
    batch = assess_batch([dict(minimumCreditCeiling=s.get("quotedCredits"), expiresAt=s.get("expiresAt"))
                          for s in paid]) if paid else None
    for key in required:
        step, row = steps[key], output[key]
        service = step["service"]
        switch = switches.get(service, "serviceUnknown")
        row.update(service=service, switch=switch, requiresApproval=True)
        code = None
        if service == api_settings.DREAMINA_ID:
            code = batch["reasonCode"]
        elif service not in local_apps.APP_ACTIONS:
            if quote_expired(step.get("expiresAt")):
                code = "quote-expired"
            elif type(step.get("quotedCredits")) is not int or step["quotedCredits"] < 0:
                code = "quote-unknown"
        if code:
            row["quote"] = code
        if row["state"] == "external" and (switch != "enabled" or code not in (None, "within-limit")):
            row.update(state="blocked", reason=switch if switch != "enabled" else code)
    return {"dreaminaEstimate": batch} if batch else {}


def _candidate(index, step, candidates, requires, full):
    expected = step["scope"]
    matched, rejected = [], []
    for key in [step["use"]] if "use" in step else candidates:
        item = index.entries.get(key)
        if not item or item["kind"] != "reuse":
            reason = "noResult"
        elif list(item["requires"]) != requires:
            reason = "dependencies"
        else:
            reason = next((k for k in (*sorted(SCOPE - {"params"}), "paramsHash")
                           if item.get(k) != expected.get(k)), None)
            if not reason:
                state, why = index.status(key)
                if state == "matched":
                    matched.append(key)
                    continue
                reason = why or state
        rejected.append(dict(id=key, reason=reason))
    if len(matched) == 1:
        return dict(state="reuse", resultId=matched[0], basis=index.entries[matched[0]]["basis"])
    if matched:
        return dict(state="ambiguous", candidates=matched[:32 if full else 4], matches=len(matched))
    result = dict(state="blocked" if "use" in step else step["effect"])
    if rejected:
        result["reason"] = rejected[0]["reason"] if len(rejected) == 1 else "noMatchingResult"
        if full:
            result.update(rejected=rejected[:32], totalRejected=len(rejected))
    return result


def _step(raw):
    if not isinstance(raw, dict) or raw.keys() - SCOPE - {
            "id", "dependsOn", "previous", "use", "effect", "service", "quotedCredits", "expiresAt"}:
        raise ValueError("请核对计划步骤的字段")
    native_log.identify(raw.get("id"))
    step = dict(id=raw["id"], scope=scope(raw), effect=raw.get("effect", "localCheck"),
                dependsOn=_ids(raw.get("dependsOn", [])))
    if step["effect"] not in ("localCheck", "external", "edit", "delivery"):
        raise ValueError("effect 需要 localCheck、external、edit 或 delivery")
    if step["effect"] == "external":
        step.update(service=_text(raw.get("service"), 96), quotedCredits=raw.get("quotedCredits"),
                    expiresAt=raw.get("expiresAt"))
    elif raw.keys() & {"service", "quotedCredits", "expiresAt"}:
        raise ValueError("服务和报价只属于 external 步骤")
    for k in ("previous", "use"):
        if k in raw:
            native_log.identify(raw[k])
            step[k] = raw[k]
    return step


def plan(index, items, full=False):
    if not isinstance(items, list) or not 1 <= len(items) <= 256:
        raise ValueError("steps 需要 1–256 个有稳定 ID 的步骤")
    steps = {item["id"]: item for item in map(_step, items)}
    if len(items) != len(steps):
        raise ValueError("步骤 ID 不能重复")
    candidates = defaultdict(list)
    for item in index.active("reuse"):
        candidates[item["type"], tuple(item["targets"])].append(item["requestId"])
    output, path, cycle = {}, [], set()

    def visit(key):
        if key in output:
            return
        if key in path:
            cycle.update(path[path.index(key):])
            return
        path.append(key)
        step = steps[key]
        deps = step["dependsOn"]
        for dep in deps:
            if dep in steps:
                visit(dep)
        path.pop()
        need = step["scope"]
        row = output[key] = dict(id=key, type=need["type"], effect=step["effect"])
        if key in cycle:
            row.update(state="blocked", reason="dependencyCycle")
            return
        blocked = [k for k in deps if k not in output or output[k]["state"] != "reuse"]
        if blocked:
            reason = "missingStep" if any(k not in output for k in blocked) else "needsDependencies"
            row.update(state="blocked", reason=reason, blockedBy=blocked if full else blocked[:4])
            return
        requires = [output[k]["resultId"] for k in deps]
        if "previous" in step:
            prior = step["previous"]
            if index.status(prior)[0] != "matched" or index.entries[prior]["type"] != need["type"]:
                row.update(state="blocked", reason="previousUnavailable")
                return
            requires.append(prior)
        try:
            for target in need["targets"]:
                index.inputs.target(target)
        except Missing as exc:
            row.update(state="missing", reason=str(exc))
            return
        if requires:
            row["requires"] = requires if full else requires[:4]
        row.update(_candidate(index, step, candidates[need["type"], tuple(need["targets"])], requires, full))

    for key in steps:
        visit(key)
    return list(output.values()), dict(externalSubmissions=0, projectWrites=0, **_costs(steps, output))
