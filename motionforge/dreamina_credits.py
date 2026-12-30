"""Dreamina quote decisions and a task-local ledger. Neither grants generation rights."""
from __future__ import annotations

import hashlib
import json
import math
import re
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from motionforge.io import atomic_json, read_spec, writer_lock


@dataclass(frozen=True)
class CreditPolicy:
    video: int = 100

    def __post_init__(self):
        if type(self.video) is not int or self.video < 0:
            raise ValueError("无效的视频批次限额")


CURRENT = CreditPolicy()
# Existing consent tokens stay bounded even if a future workspace policy changes.
PAID_IMAGES = "wsmedia-dreamina-explicit-paid-max-100"
EPISODE_VIDEO = "generate-this-episode-with-quoted-total-at-most-100"


def receipt_limit(receipt, *, images=False):
    ceiling = 100 if images else min(CURRENT.video, 100)
    recorded = receipt.get("maxCredits", ceiling)
    return min(ceiling, recorded) if type(recorded) is int and recorded >= 0 else 0


def policy_summary():
    return dict(video=CURRENT.video, storyVideo=receipt_limit({}), paidImages=receipt_limit({}, images=True),
                interpolation=0, scope="batch", requireQuote=True, grantsPermission=False)


def _amount(n):
    return type(n) is int and n >= 0


def quote_expired(expires):
    if expires is None:
        return False
    if isinstance(expires, str):
        try:
            parsed = datetime.fromisoformat(expires)
            return not parsed.tzinfo or parsed.timestamp() <= time.time()
        except (ValueError, OSError, OverflowError):
            return True
    if type(expires) not in (int, float) or not math.isfinite(expires):
        return True
    return (expires / 1000 if expires >= 10**12 else expires) <= time.time()


def assess_batch(items, *, policy=None, blockers=()):
    """A missing item blocks preparation. A quote ceiling isn't a settlement."""
    policy = policy or CURRENT
    costs = [r.get("minimumCreditCeiling") for r in items]
    total = sum(costs) if costs and all(map(_amount, costs)) else None
    if blockers:
        code = "batch-blocked"
    elif any(quote_expired(r.get("expiresAt")) for r in items):
        code, total = "quote-expired", None
    elif total is None:
        code = "quote-unknown"
    elif total > policy.video:
        code = "over-limit"
    elif any("creditCeiling" in r and (not _amount(r["creditCeiling"])
             or r["creditCeiling"] < cost) for r, cost in zip(items, costs)):
        code = "over-shot-limit"
    else:
        code = "within-limit"
    return dict(reasonCode=code, batchCredits=None if blockers else total, maxCredits=policy.video)


class CreditError(ValueError):
    def __init__(self, code, message):
        self.code = code
        super().__init__(message)


def _balance(entries):
    reserved = sum(row["quotedCredits"] for row in entries.values() if row["creditStatus"] == "reserved")
    settled = sum(row["actualCredits"] for row in entries.values() if row["creditStatus"] == "settled")
    return dict(reserved=reserved, settled=settled)


def _fingerprint(*values):
    return hashlib.sha256(json.dumps(values, separators=(",", ":"), sort_keys=True).encode("utf-8")).hexdigest()


def target_id(project, node, operation="video"):
    return _fingerprint(project, node, "video" if operation == "story-video" else operation)


class CreditLedger:
    """Atomically reserve a batch by submit ID, including work under named versions."""
    def __init__(self, work):
        work = Path(work).resolve()
        root = next((p for p in (work, *work.parents) if p.name.casefold() == "02-work"), work)
        self.path = root / "dreamina-credits.json"
        self.budget = root / "dreamina-budget.json"

    def _read(self):
        data = read_spec(self.path) if self.path.exists() else {"version": 1, "entries": {}}
        if (not isinstance(data, dict) or data.get("version") != 1
                or not isinstance(data.get("entries"), dict)):
            raise CreditError("ledger-invalid", "积分记录格式异常，请核对原任务")
        for row in data["entries"].values():
            if (not isinstance(row, dict) or not _amount(row.get("quotedCredits"))
                    or row.get("creditStatus") not in ("reserved", "settled", "released")
                    or row["creditStatus"] == "settled" and not _amount(row.get("actualCredits"))):
                raise CreditError("ledger-invalid", "原任务金额或状态无法核实")
        return data

    @staticmethod
    def _match(row, account):
        if not account or row.get("accountKey") != account:
            raise CreditError("account-mismatch", "请用原即梦账号核对积分记录")

    def _check_budget(self, data, account, requests):
        if not self.budget.exists():
            if data.get("budgeted"):
                raise CreditError("budget-missing", "原项目预算缺失，请核对")
            return
        cap = read_spec(self.budget)
        if not isinstance(cap, dict) or not _amount(cap.get("limit")):
            raise CreditError("budget-invalid", "项目预算无效")
        self._match(cap, account)
        expiry = cap.get("validUntil")
        if type(expiry) not in (int, float) or not math.isfinite(expiry) or expiry <= time.time():
            raise CreditError("budget-expired", "项目预算有效期已过或无法核实")
        if (any(row.get("operation", "backgrounds") != cap.get("operation") for row in requests.values())
                or not isinstance(cap.get("pages"), list)
                or any(row["page"] not in cap["pages"] for row in requests.values())):
            raise CreditError("budget-scope", "本批镜号或操作超出项目预算范围")
        if sum(_balance(data["entries"]).values()) > cap["limit"]:
            raise CreditError("budget-exhausted", "项目预算不足，含原任务未结算的预留")
        data["budgeted"] = True

    def reserve(self, account, requests):
        """requests maps stable submit IDs to page, input fingerprint and quotedCredits."""
        if not account or not requests:
            raise CreditError("identity-missing", "缺少即梦账号或原提交号")
        if any(not key or not row.get("page") or not row.get("input") or
               not _amount(row.get("quotedCredits")) for key, row in requests.items()):
            raise CreditError("quote-unknown", "缺少提交身份、镜头依据或实际报价")
        with writer_lock(self.path):
            data = self._read()
            # A new task name or request ID must not silently repeat a charge on the same node.
            targets = {r["target"]: key for key, r in data["entries"].items()
                       if r.get("target") and r["creditStatus"] != "released"}
            for key, item in requests.items():
                row = {k: item[k] for k in ("page", "input", "quotedCredits", "target", "operation", "batch")
                       if k in item}
                target = row.get("target")
                if target and targets.setdefault(target, key) != key:
                    raise CreditError("duplicate-target", "该节点已有其他提交号，请核对原任务")
                previous = data["entries"].get(key)
                if previous is not None:
                    self._match(previous, account)
                    if any(previous.get(k) != row[k] for k in row):
                        raise CreditError("request-changed", "同一提交号的内容或报价已变，请核对原提交")
                    if previous["creditStatus"] == "settled":
                        raise CreditError("already-settled", "原提交已结算，请查询原任务")
                    if previous.get("dispatchStarted") and previous.get("evidence") != "not-submitted":
                        raise CreditError("check-original", "原提交可能已生效，请核对原任务")
                    if previous["creditStatus"] == "reserved":
                        continue
                data["entries"][key] = dict(row, accountKey=account, creditStatus="reserved",
                                            reservedAt=int(time.time()))
            self._check_budget(data, account, requests)
            atomic_json(self.path, data)
            return _balance(data["entries"])

    def begin(self, account, key, *, expected=None):
        """Claim a reservation exactly once before an uncertain external call."""
        with writer_lock(self.path):
            data = self._read()
            row = data["entries"].get(key)
            if not row or row.get("dispatchStarted") or row["creditStatus"] != "reserved":
                raise CreditError("check-original", "原预留不能重复提交，请核对已有任务")
            self._match(row, account)
            if expected is not None and any(row.get(k) != value for k, value in expected.items()):
                raise CreditError("request-changed", "本批内容或报价与原预留不同，请核实原任务")
            self._check_budget(data, account, {key: row})
            row["dispatchStarted"] = True
            atomic_json(self.path, data)

    def finish(self, account, key, *, evidence, actual=None):
        """Only an observed charge or a confirmed non-submission may free a reservation."""
        if evidence in ("not-submitted", "rejected", "cancelled") and actual is None:
            status = "released"
        elif evidence in ("operation", "statement") and _amount(actual):
            status = "settled"
        else:
            raise CreditError("settlement-unknown", "缺少实际扣费或未受理证据，保留预留")
        with writer_lock(self.path):
            data = self._read()
            row = data["entries"].get(key)
            if row is None:
                raise CreditError("identity-missing", "未找到原提交的预留")
            self._match(row, account)
            if row["creditStatus"] != "reserved":
                if row["creditStatus"] != status or row.get("actualCredits") != actual:
                    raise CreditError("settlement-conflict", "实际扣费与原结算冲突")
            else:
                row.update(creditStatus=status, evidence=evidence, updatedAt=int(time.time()))
                if actual is not None:
                    row["actualCredits"] = actual
                atomic_json(self.path, data)
            return _balance(data["entries"])

    def summary(self, key=None):
        rows = self._read()["entries"]
        result = _balance(rows)
        if key is not None:
            if key not in rows:
                raise CreditError("identity-missing", "未找到原提交的预留")
            result["receipt"] = {k: rows[key][k] for k in ("quotedCredits", "creditStatus", "actualCredits",
                                                            "dispatchStarted", "evidence") if k in rows[key]}
        return result


def _identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[\w./-]{1,256}", value):
        raise CreditError("identity-missing", "请核对原画布、节点、任务和镜号")
    return value


def check_quotes(batch):
    """Review a caller-supplied whole batch. Never return provider credentials or instructions."""
    if not isinstance(batch, dict) or not isinstance(batch.get("quotes"), list) or not batch["quotes"]:
        raise CreditError("quote-unknown", "需要完整的 quotes 报价数组")
    operation = batch.get("operation", "video")
    if operation not in ("video", "upscale", "interpolation", "story-video", "paid-images"):
        raise CreditError("unknown-operation", "无法核实报价适用范围")
    if operation == "paid-images" and batch.get("permission") != PAID_IMAGES:
        raise CreditError("permission-missing", "请核对原资料卡的付费图片回执")
    if operation == "story-video" and batch.get("permission") != EPISODE_VIDEO:
        raise CreditError("permission-missing", "请核对原视频生成回执")
    policy = CURRENT
    if operation in ("paid-images", "story-video"):
        policy = CreditPolicy(receipt_limit(batch, images=operation == "paid-images"))
    elif operation == "interpolation":
        policy = CreditPolicy(0)
    if "maxCredits" in batch:
        if not _amount(batch["maxCredits"]):
            raise CreditError("permission-missing", "本次积分上限无效")
        policy = CreditPolicy(min(policy.video, batch["maxCredits"]))
    items, blockers = [], []
    for index, quote in enumerate(batch["quotes"]):
        if not isinstance(quote, dict) or quote.get("ok", True) is not True or quote.get("batchBlockedBy"):
            blockers.append(index)
            continue
        info = quote.get("data", quote)
        if not isinstance(info, dict) or info.get("ok", True) is not True or info.get("batchBlockedBy"):
            blockers.append(index)
            continue
        item = dict(minimumCreditCeiling=info.get("totalMaxCredits"),
                    expiresAt=0 if info.get("expired") else info.get("expiresAt", info.get("quoteExpiresAt")))
        if "creditCeiling" in quote:
            item["creditCeiling"] = quote["creditCeiling"]
        items.append(item)
    decision = assess_batch(items, policy=policy, blockers=blockers)
    decision.update(operation=operation, count=len(batch["quotes"]), batchBlockedBy=blockers,
                    quotedCredits=[r["minimumCreditCeiling"] if _amount(r["minimumCreditCeiling"]) else None
                                   for r in items], submitted=False, grantsPermission=False)
    return decision


def _requests(batch, decision):
    project = _identifier(batch.get("projectId"))
    rows = {}
    for item, cost in zip(batch["quotes"], decision["quotedCredits"], strict=True):
        key, node = _identifier(item.get("submitId")), _identifier(item.get("nodeId"))
        if key in rows:
            raise CreditError("duplicate-id", "同批提交号重复，请核对原报价")
        # Bind only to caller-designated source identity, never save a raw prompt or quote body.
        rows[key] = dict(page=_identifier(item.get("page")), input=_fingerprint(_identifier(item.get("input"))),
                         target=target_id(project, node, decision["operation"]),
                         quotedCredits=cost, operation=decision["operation"])
    receipt = _fingerprint(rows)
    for row in rows.values():
        row["batch"] = receipt
    return rows


def credit_action(action, payload=None, *, work=None, submit_id=None):
    if action in ("check", "reserve") and submit_id is not None:
        raise CreditError("unknown-operation", "整批操作不接受单独的提交号")
    if action in ("begin", "reconcile") and not submit_id:
        raise CreditError("identity-missing", "请传入原始 --submit-id")
    if action == "check":
        return check_quotes(payload)
    if work is None:
        raise CreditError("identity-missing", "请指定当前任务的 --work 目录")
    root = Path(work).absolute()
    tasks = Path(__file__).resolve().parents[1] / "tasks"
    if (root.name != "02-work" or not root.is_dir() or not root.is_relative_to(tasks)
            or root.resolve() != root):
        raise CreditError("identity-missing", "必须使用仓库内任务原有的 02-work 目录")
    ledger = CreditLedger(root)
    if action == "status":
        return dict(submitted=False, **ledger.summary(submit_id))
    if not isinstance(payload, dict):
        raise CreditError("identity-missing", "请传入原报价或结算凭证")
    if action != "reconcile":
        decision = check_quotes(payload)
        if decision["reasonCode"] != "within-limit":
            return decision
        requests = _requests(payload, decision)
    from motionforge.studio.api_settings import APISettings
    account = APISettings().dreamina_account_key()
    if payload.get("accountKey", account) != account:
        raise CreditError("account-mismatch", "报价与已选即梦账号不符")
    if action == "reserve":
        ledger.reserve(account, requests)
    elif action == "begin":
        if submit_id not in requests:
            raise CreditError("identity-missing", "请指定本批原始 --submit-id")
        ledger.begin(account, submit_id, expected=requests[submit_id])
    elif action == "reconcile":
        if not submit_id or payload.get("submitId") != submit_id:
            raise CreditError("identity-missing", "回执与指定提交号不符")
        ledger.finish(account, submit_id, evidence=payload.get("evidence"), actual=payload.get("actualCredits"))
    else:
        raise CreditError("unknown-operation", "无效的积分记录操作")
    return dict(action=action, submitted=False, grantsPermission=False, **ledger.summary(submit_id))


def add_command(commands, report):
    def run(args):
        try:
            data = read_spec(args.record) if args.record else None
            result = credit_action(args.action, data, work=args.work, submit_id=args.submit_id)
        except CreditError as exc:
            report(dict(status="blocked", reasonCode=exc.code, reason=str(exc), submitted=False))
            return 1
        report(result)
        return int(result.get("reasonCode", "within-limit") != "within-limit")

    cmd = commands.add_parser("dreamina-credits", help="本地核对整批报价、查询或登记预留与结算，不提交生成")
    cmd.add_argument("action", choices=("check", "status", "reserve", "begin", "reconcile"))
    cmd.add_argument("record", nargs="?", type=Path, help="整批报价或结算凭证 JSON，格式见 intake-credits 指南")
    cmd.add_argument("--work", type=Path, help="任务原始 02-work 目录，各版本共用")
    cmd.add_argument("--submit-id", help="原始提交号")
    cmd.set_defaults(handler=run)
