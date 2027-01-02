"""Fictional source files and receipts only. No live server, renderer or provider."""
from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from motionforge.io import atomic_json
from motionforge.schema import Project
from motionforge.studio import api_settings, continuity, cut_agent, local_apps, native_log, reuse, server, story_trace
from motionforge.studio.review import fingerprint
from motionforge.versions import delivery_for
from tests.test_story import example


SOURCE = dict(type="transcript", targets=["asset:voice"], tool="offline-asr", toolVersion="1",
              params=dict(locale="zh"), range=[0, 2])
CHECK = dict(type="layout", targets=["layer:title"], tool="layout-check", toolVersion="2")
TEXT = "02-work/checks/verified.srt"


class Reuse(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[1] / "tasks" / "_cache"
        root.mkdir(exist_ok=True, parents=True)
        self.base = Path(self.enterContext(TemporaryDirectory(dir=root))).resolve()
        self.tasks = self.base / "tasks"
        self.spec = self.tasks / "demo/project/spec.json"
        self.doc = example()
        self.doc["assets"]["voice"] = dict(type="audio", src="narration.wav", duration=2)
        self.doc["audio"] = dict(tracks=[dict(id="vo", assetId="voice", start=0, dur=2, group="SFX")])
        self.doc["fonts"] = dict(main=dict(family="Arial"))
        self.doc["compositions"]["main"]["layers"].append(
            dict(id="title", type="text", text="保留原话", fontId="main", **{"in": 0, "out": 2}))
        self.doc["story"] = [dict(id="s1", title="说话人", layerId="one",
                                  takes=[dict(id="v1", assetId="a", refs=[dict(assetId="ref")])])]
        Project.model_validate(self.doc)
        atomic_json(self.spec, self.doc)
        for asset in self.doc["assets"].values():
            (self.spec.parent / asset["src"]).write_bytes(b"fixture")
        self.check = self.tasks / "demo" / TEXT
        self.check.parent.mkdir(parents=True)
        self.check.write_text("test only", encoding="utf-8")
        self.voice = self.spec.parent / "narration.wav"
        self.enterContext(patch.object(api_settings, "SETTINGS_PATH", self.base / "settings.db"))
        self.enterContext(patch.object(local_apps, "APP_DIR", self.base / "apps"))

    def query(self, mode="list", **opts):
        return reuse.report(self.spec, "demo", dict(opts, mode=mode), tasks=self.tasks)

    def save(self, mode, rid, **opts):
        return self.query(mode, requestId=rid, fingerprint=fingerprint(self.doc), **opts)

    def bind(self, key="t1", **overrides):
        template = {} if "tool" in overrides else SOURCE
        return self.save("record", key, **{**template, "evidence": {"file": TEXT}, **overrides})

    def page(self, key):
        return self.query(key=key)["items"][0]

    def snapshot(self):
        return {p.relative_to(self.base): (p.read_bytes(), p.stat().st_mtime_ns)
                for p in self.base.rglob("*") if p.is_file()}

    def plan(self, *items):
        return self.query("plan", steps=list(items), full=True, limit=128)

    def test_relocation_matching_content_and_replacement_without_timestamp_change(self):
        self.bind()
        self.bind("layout", **CHECK)
        journal = json.dumps(native_log.events(self.spec), ensure_ascii=False)
        for text in ("verified.srt", "test only", "narration.wav", str(self.tasks)):
            self.assertNotIn(text, journal)
        self.tasks = self.base / "moved"
        shutil.copytree(self.base / "tasks", self.tasks)
        self.spec = self.tasks / "demo/project/spec.json"
        self.assertEqual(self.query()["counts"], {"matched": 2})
        moved = self.spec.parent / "relink.wav"
        (self.spec.parent / "narration.wav").rename(moved)
        self.doc["assets"]["voice"]["src"] = "relink.wav"
        self.doc["compositions"]["main"]["layers"][-1]["text"] = "保留\n原话"
        atomic_json(self.spec, self.doc)
        self.assertEqual(self.page("t1")["state"], "matched")
        self.assertEqual(self.page("layout")["reason"], "inputChanged")
        stamp = moved.stat()
        moved.write_bytes(b"another")
        os.utime(moved, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        self.assertEqual(self.page("t1")["reason"], "inputChanged")
        moved.unlink()
        self.assertEqual(self.page("t1")["reason"], "fileMissing")

    def test_paging_range_cache_eviction_and_stale_proof(self):
        self.bind()
        self.bind("t2", range=[2, 4])
        self.assertEqual(self.query(range=[2, 3])["total"], 1)
        page = self.query(limit=1)
        self.assertEqual(page["nextOffset"], 1)
        self.assertEqual(self.query(since=page["cursor"], limit=1), {"unchanged": True})
        with patch("motionforge.agent_output.read_result", side_effect=AssertionError("ephemeral cache")):
            self.check.write_bytes(b"new bytes")
            latest = self.query(limit=1, since=page["cursor"])
            self.assertEqual(latest["items"][0]["reason"], "evidenceChanged")
            self.check.unlink()
            self.assertEqual(self.page("t1")["state"], "missing")

    def test_candidate_choice_parameter_scope_and_explicit_prior_result(self):
        self.bind("original")
        self.bind("alternative")
        step = dict(SOURCE, id="asr")
        self.assertEqual(self.plan(step)["items"][0]["state"], "ambiguous")
        chosen = self.plan(dict(step, use="original"))["items"][0]
        self.assertEqual((chosen["state"], chosen["resultId"]), ("reuse", "original"))
        for change in (dict(toolVersion="3"), dict(params={"locale": "en"}), dict(range=[1, 2])):
            item = self.plan(dict(step, **change))["items"][0]
            self.assertEqual(item["state"], "localCheck")
        self.bind("secondPass", requires=["original"])
        self.assertEqual(self.plan(dict(step, previous="original"))["items"][0]["resultId"], "secondPass")
        self.save("withdraw", "withdraw1", key="original")
        self.assertEqual(self.page("secondPass")["reason"], "dependencyChanged")
        self.assertEqual(self.plan(step)["items"][0]["resultId"], "alternative")

    def test_self_report_default_and_zero_bytes_are_separate_and_never_measured(self):
        self.save("record", "claim", **SOURCE, summary="已完成")
        self.save("record", "default", **SOURCE, summary="仅为默认选项", default=True)
        self.check.write_bytes(b"")
        self.bind("empty")
        self.assertEqual(self.query()["counts"], dict(reported=1, default=1, emptyFile=1))
        self.assertEqual(self.plan(dict(SOURCE, id="asr"))["items"][0]["state"], "localCheck")
        self.assertEqual(self.plan(dict(SOURCE, id="asr", use="claim"))["items"][0]["state"], "blocked")

    def test_plan_orders_dependencies_explains_cycles_preserves_alternatives_and_does_not_write(self):
        self.bind()
        self.bind("layout", **CHECK, requires=["t1"])
        before = self.snapshot()
        with patch("subprocess.Popen", side_effect=AssertionError("execution forbidden")):
            result = self.plan(dict(CHECK, id="layout", dependsOn=["speech"]),
                dict(SOURCE, id="speech"), dict(CHECK, id="x", dependsOn=["y"]),
                dict(CHECK, id="y", dependsOn=["x"]), dict(CHECK, id="unbound", dependsOn=["absent"]),
                dict(CHECK, id="write", effect="edit"), dict(CHECK, id="deliver", effect="delivery"),
                dict(CHECK, id="lost", targets=["asset:unknown"]))
        self.assertEqual(result["items"][0]["id"], "speech")
        rows = {r["id"]: r for r in result["items"]}
        self.assertEqual(rows["layout"]["resultId"], "layout")
        self.assertEqual(rows["x"]["reason"], "dependencyCycle")
        self.assertEqual(rows["y"]["reason"], "dependencyCycle")
        self.assertEqual(rows["unbound"]["reason"], "missingStep")
        self.assertEqual(rows["write"]["state"], "edit")
        self.assertEqual(rows["deliver"]["state"], "delivery")
        self.assertEqual(rows["lost"]["state"], "missing")
        self.assertEqual((result["externalSubmissions"], result["projectWrites"]), (0, 0))
        self.assertEqual(before, self.snapshot())

    def test_disabled_unknown_quote_batch_cap_and_no_execution_or_login(self):
        def configure(enabled):
            db = sqlite3.connect(api_settings.SETTINGS_PATH)
            try:
                db.execute("CREATE TABLE IF NOT EXISTS settings(id INTEGER PRIMARY KEY, document TEXT NOT NULL)")
                doc = dict(enabled=["dreamina-cli"] if enabled else [], pool={},
                           dreaminaProfile="local", dreaminaAccounts={"local": {"key": "fixture"}})
                db.execute("INSERT OR REPLACE INTO settings VALUES(1,?)", (json.dumps(doc),))
                db.commit()
            finally:
                db.close()
        step = dict(CHECK, id="generate", service="dreamina-cli", effect="external")
        with patch.object(api_settings, "dreamina_executable", side_effect=AssertionError("probe")), \
                patch("subprocess.Popen", side_effect=AssertionError("provider")):
            configure(False)
            self.assertEqual(self.plan(step)["items"][0]["reason"], "serviceDisabled")
            configure(True)
            self.assertEqual(self.plan(step)["items"][0]["reason"], "quote-unknown")
            self.assertEqual(self.plan(dict(step, quotedCredits=12, expiresAt=0))["items"][0]["reason"], "quote-expired")
            before = self.snapshot()
            result = self.plan(dict(step, quotedCredits=55), dict(step, id="next", quotedCredits=50))
            self.assertEqual([r["reason"] for r in result["items"]], ["over-limit"] * 2)
            self.assertEqual(result["dreaminaEstimate"]["batchCredits"], 105)
            allowed = self.plan(dict(step, quotedCredits=100))
            self.assertFalse(allowed["grantsPermission"])
            self.assertTrue(allowed["items"][0]["requiresApproval"])
            self.assertEqual(before, self.snapshot())

    def test_separate_versions_and_checksum_bound_native_evidence(self):
        self.bind()
        other = self.spec.with_name("spec.v-B.json")
        atomic_json(other, self.doc)
        result = reuse.report(other, "demo/versions/B", dict(mode="plan", steps=[dict(SOURCE, id="s")]))
        self.assertEqual(result["items"][0]["state"], "localCheck")
        explicit = reuse.report(other, "demo/versions/B", dict(mode="plan", steps=[dict(SOURCE, id="s", use="t1")]))
        self.assertEqual((explicit["items"][0]["state"], explicit["items"][0]["reason"]), ("blocked", "noResult"))
        with self.assertRaises(ValueError):
            reuse.report(other, "demo", {})
        after = deepcopy(self.doc)
        after["compositions"]["main"]["layers"][-1]["text"] = "新标题"
        event = native_log.prepare(self.spec, self.doc, after, "edit", "titleEdit")
        atomic_json(self.spec, after)
        self.doc = after
        with self.assertRaisesRegex(ValueError, "unverifiedReceipt"):
            self.bind("saved", **CHECK, evidence=dict(receipt="titleEdit"))
        native_log.finish(self.spec, event)
        with self.assertRaisesRegex(ValueError, "receiptTargetMismatch"):
            self.bind("untouchedVoice", evidence=dict(receipt="titleEdit"))
        self.bind("saved", **CHECK, evidence=dict(receipt="titleEdit"))
        self.assertEqual(self.page("saved")["basis"], "editReceipt")
        native_log.record_file(self.spec, "titleEdit").unlink()
        self.assertEqual(self.page("saved")["reason"], "unverifiedReceipt")

    def test_actual_delivery_hash_and_origin_both_required(self):
        folder = delivery_for(self.spec)
        folder.mkdir()
        path = folder / "film.mp4"
        path.write_bytes(b"fake")
        origin = story_trace.capture(Project.model_validate(self.doc), "demo", 2, fingerprint(self.doc), path, {})
        atomic_json(path.with_suffix(".verify.json"), {"pass": True, "storyOrigin": origin})
        key = next(story_trace.version_entries(self.spec, "demo"))[0]["key"]
        self.bind(type="deliveryCheck", targets=["project"], evidence={"delivery": key})
        self.assertEqual(self.page("t1")["state"], "matched")
        path.write_bytes(b"swap")
        self.assertEqual(self.page("t1")["reason"], "unverifiedDelivery")

    def test_lessons_are_conditional_project_scoped_and_follow_withdrawals(self):
        def fact(rid, **options):
            return continuity.remember(self.spec, "demo", dict(requestId=rid,
                                       fingerprint=fingerprint(self.doc), options=options))
        fact("identity", kind="observation", targets=["layer:title"], text="发言人尚未明确")
        lesson = dict(sources=["identity"], when="身份未建立", action="留在说话人身上",
                      counterexample="已交代身份且要示范工序时用空镜", check="核对声音连续与所指清楚")
        self.save("learn", "speaker", **lesson)
        row = self.query("lessons", full=True)["items"][0]
        self.assertEqual(row["origins"], {"identity": "observation"})
        self.assertEqual(row["state"], "suggestion")
        self.assertEqual(len(continuity.facts(self.spec, self.doc)["facts"]), 1)
        self.doc["compositions"]["main"]["layers"][-1]["text"] = "已经交代身份"
        atomic_json(self.spec, self.doc)
        self.assertEqual(self.query("lessons")["items"][0]["state"], "checkScope")
        fact("retract", kind="withdraw", supersedes="identity", text="条件改变")
        self.assertEqual(self.query("lessons")["items"], [])
        with self.assertRaisesRegex(ValueError, "有效"):
            self.save("learn", "old", **lesson)
        fact("new", kind="suggestion", text="另一种条件")
        self.save("learn", "second", **dict(lesson, sources=["new"]))
        self.save("withdraw", "stop", key="second")
        self.assertEqual(self.query("lessons")["items"], [])

    def test_record_replay_rejects_mismatches_and_never_saves_private_paths(self):
        self.bind()
        self.assertTrue(self.bind()["replayed"])
        with self.assertRaises(ValueError):
            self.bind(params={"different": True})
        for fields in (dict(evidence={"file":"../outside.json"}), dict(summary="token=secret"),
                       dict(summary="https://example.invalid/private"), dict(summary="C:/private/folder"),
                       dict(evidence={"file":"02-work/checks/../../outside.json"})):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.bind("bad", **fields)
        self.assertIsNone(native_log.lookup(self.spec, "bad"))

    def test_cut_route_offline_read_does_not_create_log_or_cache(self):
        before = self.snapshot()
        with patch.object(server, "TASKS", self.tasks), patch.object(cut_agent, "Studio", side_effect=AssertionError):
            out = cut_agent.execute("demo", dict(action="reuse", options=dict(mode="list"), limit=1))
            self.assertEqual(out["total"], 0)
            self.assertEqual(cut_agent.execute("demo", dict(action="reuse", limit=1, since=out["cursor"])),
                             {"unchanged": True})
        self.assertEqual(before, self.snapshot())
