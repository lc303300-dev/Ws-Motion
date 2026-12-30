"""No provider, model call or real project is used by these tests."""
from concurrent.futures import ProcessPoolExecutor
from contextlib import redirect_stdout
from copy import deepcopy
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from motionforge.__main__ import main
from motionforge.agent_output import alerts, public
from motionforge.dreamina_credits import (CreditError, CreditLedger, CreditPolicy, PAID_IMAGES,
                                           assess_batch, check_quotes, policy_summary, receipt_limit)
from motionforge.importers import music, video_backgrounds as bg
from motionforge.intake import approval, confirmed_summary, review_intake
from motionforge.io import atomic_json, read_spec
from motionforge.shot_plan import review_shot

ROOT = Path(__file__).resolve().parents[1]


def _reserve(work, label):
    ledger = CreditLedger(work)
    try:
        ledger.reserve("account", {label: dict(page="p01", input=label, quotedCredits=70)})
        return "ok"
    except CreditError as exc:
        return exc.code


class LocalTest(unittest.TestCase):
    def setUp(self):
        base = ROOT / "tasks" / "_cache"
        base.mkdir(exist_ok=True)
        self.task = Path(self.enterContext(TemporaryDirectory(dir=base)))
        self.work = self.task / "02-work"
        self.work.mkdir()


class IntakeTests(LocalTest):
    def test_preview_does_not_modify_legacy_or_delegate_extra_rights(self):
        raw = dict(confirmed=True, ratio="16:9", duration=8, videoBackground=False,
                   shots={"p01": {"mode": "camera"}}, note="upload!", audio={"secret": "irrelevant"})
        path = self.work / "intake.json"
        atomic_json(path, raw)
        original = path.read_bytes()
        before = deepcopy(raw)
        view = review_intake(raw)
        self.assertEqual(view["source"], "legacy-confirmed")
        self.assertEqual(view["questions"], ["music"])
        self.assertNotIn("secret", str(confirmed_summary(raw)) + str(view))
        self.assertEqual(bg.read_approval(path)["shots"]["p01"]["mode"], "camera")
        self.assertEqual(raw, before)
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(read_spec(path), raw)
        with self.assertRaises(ValueError):
            approval(dict(raw, confirmed=False))
        with self.assertRaises(ValueError):
            approval(dict(raw, shots={"p01": {"mode": "generate"}}))

    def test_music_checks_audio_consent_without_unrelated_video_fields(self):
        raw = dict(confirmed=True, duration=8, audio={"musicProvided": False, "generateMusic": True})
        atomic_json(self.work / "intake.json", raw)
        with patch.object(music, "APISettings", side_effect=AssertionError):
            self.assertFalse(music.generate(self.task, "铜管")["submitted"])
        with self.assertRaises(ValueError):
            approval(raw)

    def test_questions_do_not_grant_permission(self):
        raw = dict(ratio="9:16", duration=15, videoBackground=False,
                   audio=dict(musicProvided=False, generateMusic=False))
        self.assertEqual(review_intake(raw)["questions"], ["videoBackground", "duration", "ratio"])
        self.assertFalse(review_intake(raw, require_reply=False)["questions"])
        with self.assertRaises(ValueError):
            approval(raw)
        self.assertEqual(review_intake(dict(raw, confirmed=True))["questions"], [])
        for name in ("targetAmbiguous", "creativeChoice"):
            self.assertEqual(review_intake(dict(raw, confirmed=True, **{name: True}))["questions"], [name])
        for fields, state in ((dict(intent="discuss"), "discussion"), (dict(reviewFirst=True), "preview")):
            limited = dict(raw, confirmed=True, **fields)
            self.assertEqual(review_intake(limited)["state"], state)
            with self.assertRaises(ValueError):
                approval(limited)

    def test_scoped_intake_requires_answer_and_selected_operation(self):
        grant = dict(source="user", answered=True, backgrounds=True, upload=True, videoPages=["p02"])
        raw = dict(intakeVersion=2, specification=dict(duration=5, ratio="16:9"),
                   decisions=dict(videoBackground=True, audio={"generateSoundEffects": True}),
                   authorization=grant, shots={"p02": dict(mode="generate", prompt="海浪")})
        path = self.work / "intake.json"
        atomic_json(path, raw)
        self.assertNotIn("confirmed", bg.read_approval(path))
        self.assertTrue(confirmed_summary(raw)["answered"])
        self.assertEqual(review_intake(raw)["scope"]["videoPages"], ["p02"])
        self.assertIsNone(confirmed_summary(dict(raw, intakeVersion=99, confirmed=True)))
        for field, value in (("source", "recommendation"), ("answered", False), ("backgrounds", False),
                             ("upload", False), ("videoPages", ["p01"])):
            limited = dict(raw, confirmed=True, authorization=dict(grant, **{field: value}))
            with self.subTest(field=field), self.assertRaises(ValueError):
                bg.generate(limited, self.task, self.work, "test", 5, 24, 10)
        self.assertFalse((self.work / "video-backgrounds").exists())
        raw["decisions"]["audio"].update(musicProvided=False, generateMusic=True)
        grant["musicModel"] = "sound"
        approval(raw, operation="music")
        with self.assertRaises(ValueError):
            approval(raw, operation="music", model="suno/chirp-v5")

    def test_tools_and_check_evidence_do_not_open_apps(self):
        shot = dict(id="A", goal="粒子汇聚", evidence="已有商标", check="字形不变", covered=False,
                    needs=["geometry"], proposed="cinema", tools=["Cinema", "Motion"],
                    rationale="烘焙粒子，保留标题", verification="第 36 帧字形一致")
        result = review_shot(shot)
        self.assertEqual(result["route"], "three")
        self.assertNotIn("review", result)
        for field in ("tools", "rationale", "verification", "proposed"):
            self.assertEqual(result[field], shot[field])
        with patch("motionforge.studio.local_apps.permission", return_value=""):
            self.assertIn("review", review_shot(dict(shot, tools=["Cinema", "Blender"], override="旧工程")))


class BudgetTests(LocalTest):
    def test_issues_include_blocker_without_secrets(self):
        record = dict(status="blocked", reasonCode="batch-blocked", batchBlockedBy=["p02"],
                      minimumCreditCeiling=20, creditConfirmationToken="secret", credit_token="secret")
        view = public(record)
        self.assertNotIn("secret", str(view))
        self.assertEqual(alerts(view)["firstIssues"][0]["batchBlockedBy"], ["p02"])

    def test_policy_edges_and_fixed_receipts(self):
        self.assertEqual(policy_summary()["video"], 100)
        self.assertEqual(policy_summary()["interpolation"], 0)
        self.assertFalse(policy_summary()["grantsPermission"])
        for n in (100, 350):
            for extra, expected in ((n-20, "within-limit"), (n-19, "over-limit"), (True, "quote-unknown"),
                                    (-1, "quote-unknown"), (None, "quote-unknown")):
                items = [dict(minimumCreditCeiling=x) for x in (20, extra)]
                self.assertEqual(assess_batch(items, policy=CreditPolicy(n))["reasonCode"], expected)
        with patch("motionforge.dreamina_credits.CURRENT", CreditPolicy(350)):
            self.assertEqual(receipt_limit({"maxCredits": 350}, images=True), 100)
            self.assertEqual(receipt_limit({"maxCredits": 42}), 42)
            self.assertEqual(policy_summary()["storyVideo"], 100)

    def test_cross_process_reservation_includes_versions(self):
        ledger = CreditLedger(self.work)
        atomic_json(ledger.budget, dict(accountKey="account", operation="backgrounds",
                                      pages=["p01"], limit=100, validUntil=time.time() + 120))
        with ProcessPoolExecutor(max_workers=2) as pool:
            root = self.work / "versions"
            jobs = [pool.submit(_reserve, root / label, label) for label in ("A", "B")]
            self.assertCountEqual([j.result(timeout=30) for j in jobs], ["ok", "budget-exhausted"])
        self.assertEqual(ledger.summary(), {"reserved": 70, "settled": 0})
        ledger.budget.unlink()
        self.assertEqual(_reserve(self.work, "C"), "budget-missing")

    def test_duplicate_receipts_rebind_and_account_mismatch(self):
        ledger = CreditLedger(self.work)
        item = dict(page="p01", input="hash", quotedCredits=42)
        for _ in range(2):
            self.assertEqual(ledger.reserve("account", {"id": item})["reserved"], 42)
        for account, row in (("other", item), ("account", dict(item, input="different"))):
            with self.assertRaises(CreditError):
                ledger.reserve(account, {"id": row})
        ledger.begin("account", "id")
        with self.assertRaises(CreditError):
            ledger.begin("account", "id")
        with self.assertRaises(CreditError):
            ledger.reserve("account", {"id": item})
        with self.assertRaises(CreditError):
            ledger.finish("account", "id", evidence="timeout")
        self.assertEqual(ledger.summary()["reserved"], 42)
        for _ in range(2):
            self.assertEqual(ledger.finish("account", "id", evidence="statement", actual=37),
                             dict(reserved=0, settled=37))
        with self.assertRaises(CreditError):
            ledger.finish("account", "id", evidence="statement", actual=36)
        ledger.reserve("account", {"id2": item})
        self.assertEqual(ledger.finish("account", "id2", evidence="cancelled")["reserved"], 0)

    def test_narrower_approval_and_budget_expiry(self):
        item = dict(minimumCreditCeiling=20, creditCeiling=19)
        self.assertEqual(assess_batch([item])["reasonCode"], "over-shot-limit")
        ledger = CreditLedger(self.work)
        for pages, expiry, reason in [(["p01"], 0, "budget-expired"), (["p02"], time.time()+60, "budget-scope")]:
            atomic_json(ledger.budget, dict(accountKey="account", operation="backgrounds",
                                          limit=100, pages=pages, validUntil=expiry))
            self.assertEqual(_reserve(self.work, "test"), reason)
            self.assertFalse(ledger.path.exists())


class CreditCommandTests(LocalTest):
    def setUp(self):
        super().setUp()
        self.nodes = [dict(submitId=f"op-{n}", nodeId=f"node-{n}", page=f"p0{n}", input="revision-2",
                           data=dict(totalMaxCredits=45, creditConfirmationToken="private"))
                      for n in [1, 2]]
        self.batch = dict(projectId="canvas", quotes=self.nodes)
        self.identity = self.enterContext(patch.object(bg.APISettings, "dreamina_account_key", return_value="account"))
        self.enterContext(patch.object(bg.APISettings, "dreamina_command", side_effect=AssertionError))

    def run_cli(self, action, payload=None, *, key=None, code=0):
        args = ["dreamina-credits", action]
        if payload is not None:
            path = self.work / "quotes.json"
            atomic_json(path, payload)
            args.append(str(path))
        if action != "check":
            args += ["--work", str(self.work)]
        if key is not None:
            args += ["--submit-id", key]
        with redirect_stdout(io.StringIO()) as stream:
            status = main(args)
        self.assertEqual(status, code, stream.getvalue())
        self.assertNotIn("private", stream.getvalue())
        return json.loads(stream.getvalue())

    def test_quote_provenance_and_narrow_limits_are_local(self):
        result = self.run_cli("check", self.batch)
        self.assertFalse(result["grantsPermission"])
        self.assertEqual(result["batchCredits"], 90)
        for name, batch in [
            ("quote-expired", dict(quotes=[dict(totalMaxCredits=20, expiresAt="2020-01-01T00:00:00Z")])),
            ("batch-blocked", dict(quotes=[self.nodes[0], dict(ok=False)])),
            ("quote-unknown", dict(quotes=[dict(totalMaxCredits=True)])),
            ("permission-missing", dict(self.batch, operation="paid-images")),
            ("over-limit", dict(self.batch, operation="interpolation")),
            ("over-limit", dict(self.batch, maxCredits=42)),
        ]:
            with self.subTest(name=name):
                self.assertEqual(self.run_cli("check", batch, code=1)["reasonCode"], name)
        self.assertEqual(check_quotes(dict(self.batch, operation="paid-images",
                                           permission=PAID_IMAGES))["maxCredits"], 100)
        self.identity.assert_not_called()
        self.assertFalse(CreditLedger(self.work).path.exists())

    def test_cli_reservation_resume_and_settlement(self):
        self.assertEqual(self.run_cli("reserve", self.batch)["reserved"], 90)
        self.assertEqual(self.run_cli("reserve", self.batch)["reserved"], 90)
        duplicate = dict(self.batch, quotes=[dict(self.nodes[0], submitId="other")])
        self.assertEqual(self.run_cli("reserve", duplicate, code=1)["reasonCode"], "duplicate-target")
        partial = dict(self.batch, quotes=self.nodes[:1])
        self.assertEqual(self.run_cli("begin", partial, key="op-1", code=1)["reasonCode"], "request-changed")
        self.identity.return_value = "other"
        self.assertEqual(self.run_cli("begin", self.batch, key="op-1", code=1)["reasonCode"], "account-mismatch")
        self.identity.return_value = "account"
        self.assertFalse(self.run_cli("begin", self.batch, key="op-1")["submitted"])
        self.assertEqual(self.run_cli("begin", self.batch, key="op-1", code=1)["reasonCode"], "check-original")
        self.assertTrue(self.run_cli("status", key="op-1")["receipt"]["dispatchStarted"])
        evidence = dict(submitId="op-1", evidence="statement", actualCredits=34)
        for _ in range(2):
            self.assertEqual(self.run_cli("reconcile", evidence, key="op-1")["settled"], 34)
        self.assertEqual(self.run_cli("reconcile", dict(submitId="op-2", evidence="not-submitted"),
                                      key="op-2")["reserved"], 0)
        self.assertNotIn("private", CreditLedger(self.work).path.read_text(encoding="utf-8"))

    def test_overage_never_reserves(self):
        self.nodes[0]["data"]["totalMaxCredits"] = 70
        self.assertEqual(self.run_cli("reserve", self.batch, code=1)["batchCredits"], 115)
        self.identity.assert_not_called()
        self.assertFalse(CreditLedger(self.work).path.exists())


class BackgroundCreditTests(LocalTest):
    def setUp(self):
        super().setUp()
        self.plan = dict(confirmed=True, videoBackground=True, duration=10, ratio="16:9",
                         audio=dict(generateSoundEffects=True), shots={})
        for page in ("p01", "p02"):
            plate = self.work / "gfx" / page
            atomic_json(plate / "gfx.json", {})
            (plate / "bg_pure.png").write_bytes(page.encode("ascii"))
            self.plan["shots"][page] = dict(mode="generate", prompt="测试")
        self.quotes = [dict(totalMaxCredits=50)] * 2
        self.confirms = []
        self.calls = []
        self.account = "account"
        self.lost = False
        self.enterContext(patch.object(bg.APISettings, "dreamina_command", side_effect=self.command))
        self.enterContext(patch.object(bg, "run_json", side_effect=self.provider))
        self.enterContext(patch.object(bg, "check_video"))
        self.enterContext(patch.object(bg, "download_video",
                                      side_effect=lambda cli, project, resource, path: path.write_bytes(b"fixture")))

    def command(self, args=(), *, expected=None):
        if expected and expected != self.account:
            raise bg.SettingsError("请切回原账号")
        return list(args), self.account

    def provider(self, args, deadline):
        action = tuple(args[:2])
        self.calls.append(action)
        if action == ("node", "quote"):
            return self.quotes.pop()
        if action == ("node", "confirm"):
            if self.confirms:
                item = self.confirms.pop(0)
                if isinstance(item, Exception):
                    raise item
                return item
            return dict(creditConfirmationToken="temporary-value")
        if action == ("node", "run") and self.lost:
            raise bg.BackgroundError("network-timeout")
        if action == ("operation", "wait"):
            return dict(state="succeeded", actualCredits=41, resourceId="00000000-0000-0000-0000-000000000001")
        return {}

    def generate(self):
        return bg.generate(self.plan, self.work / "gfx", self.work, "test", 5, 24, 60)["shots"]

    def test_whole_quote_even_when_all_shots_have_ceilings(self):
        for shot in self.plan["shots"].values():
            shot["creditCeiling"] = 80
        self.quotes = [dict(totalMaxCredits=n) for n in (50, 51)]
        rows = self.generate()
        for row in rows.values():
            self.assertEqual(row["reasonCode"], "over-limit")
            self.assertEqual(row["batchCredits"], 101)
        self.plan["shots"].pop("p02")
        self.assertEqual(self.generate()["p01"]["batchCredits"], 101)
        self.assertNotIn(("node", "confirm"), self.calls)
        self.assertNotIn(("node", "run"), self.calls)

    def test_unknown_quote_refreshes_existing_node_only(self):
        self.quotes = [{}, dict(totalMaxCredits=50)]
        rows = self.generate()
        self.assertEqual(rows["p01"]["reasonCode"], "quote-unknown")
        self.assertNotIn(("node", "run"), self.calls)
        self.calls.clear()
        self.quotes = [dict(totalMaxCredits=51)]
        self.assertEqual(self.generate()["p01"]["batchCredits"], 101)
        self.assertEqual(self.calls, [("node", "quote")])

    def test_price_change_during_confirmation_pauses_every_node(self):
        self.confirms = [dict(creditConfirmationToken="temporary-value"),
                         bg.BackgroundError("credit_required", minimum_credit=51)]
        rows = self.generate()
        self.assertEqual(rows["p01"]["reasonCode"], "quote-changed")
        self.assertNotIn(("node", "run"), self.calls)
        self.assertFalse(CreditLedger(self.work).path.exists())
        self.quotes = [dict(totalMaxCredits=51)]
        self.assertEqual(self.generate()["p02"]["reasonCode"], "over-limit")

    def test_expired_quotes_do_not_dispatch(self):
        self.quotes = [dict(totalMaxCredits=20, expiresAt=1)] * 2
        self.assertEqual(self.generate()["p01"]["reasonCode"], "quote-expired")
        self.assertNotIn(("node", "run"), self.calls)
        self.quotes = [dict(totalMaxCredits=55)] * 2
        self.assertEqual(self.generate()["p01"]["batchCredits"], 110)

    def test_uncertain_submission_recovers_original_without_resend(self):
        self.lost = True
        first = self.generate()
        ledger = CreditLedger(self.work)
        self.assertEqual(first["p01"]["reasonCode"], "check-original")
        self.assertEqual(ledger.summary(), dict(reserved=100, settled=0))
        self.assertEqual(self.calls.count(("node", "run")), 2)
        self.account = "other"
        self.assertEqual(self.generate()["p01"]["reasonCode"], "account-mismatch")
        self.assertNotIn(("operation", "wait"), self.calls)
        self.account = "account"
        for _ in range(2):
            result = self.generate()
            self.assertEqual(result["p01"]["submitId"], first["p01"]["submitId"])
            self.assertEqual(result["p01"]["actualCredits"], 41)
            self.assertEqual(ledger.summary(), dict(reserved=0, settled=82))
        self.assertEqual(self.calls.count(("operation", "wait")), 2)
        self.assertEqual(self.calls.count(("node", "run")), 2)
        for path in self.work.rglob("*.json"):
            self.assertNotIn("temporary-value", json.dumps(read_spec(path)))
