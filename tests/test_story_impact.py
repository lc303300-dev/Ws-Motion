"""Only disposable local projects, tiny synthetic records and fake provider results."""
from concurrent.futures import ThreadPoolExecutor
from base64 import b64decode
from copy import deepcopy
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import wave

from motionforge.dreamina_credits import CreditLedger, PAID_IMAGES, target_id
from motionforge.io import atomic_json, read_spec
from motionforge.schema import Project
from motionforge.studio import api_settings, native_log, review, story_draw, story_materials, story_trace
from motionforge.studio.story_impact import report, review_ranges
from motionforge.versions import delivery_for
from tests.test_story import example


def take(key, ref, asset=None, **fields):
    return dict(id=key, taskId="task-" + key, refs=[dict(assetId=ref)],
                assetId=asset, status="ready" if asset else "pending", **fields)


def fixture():
    doc = example()
    doc["meta"]["duration"] = doc["compositions"]["main"]["duration"] = 8
    doc["assets"].update({k: dict(type="image", src=k + ".webp")
                          for k in ("old", "board", "winter", "summer", "spare")})
    doc["assets"]["voice"] = dict(type="audio", src="voice.wav", duration=2)
    doc["audio"] = dict(tracks=[dict(id="line", assetId="voice", start=2, dur=2, group="SFX")])
    doc["drama"] = [dict(name="短片", pages=dict(novel=dict(text="演员 @叶 翻过 @铭牌")),
                         materials=[
                             dict(id="badge", kind="prop", name="铭牌", assetId="ref", tasks=["T05"],
                                  candidates=[dict(taskId="ref-previous", assetId="old"),
                                              dict(taskId="other", assetId="spare")]),
                             dict(id="close", kind="shot", name="特写", assetId="board",
                                  recipe=dict(links=["badge"])),
                             dict(id="actor1", kind="character", name="叶", assetId="winter"),
                             dict(id="actor2", kind="character", name="叶", assetId="summer"),
                             dict(id="line1", kind="voice", name="旁白", assetId="voice"),
                         ])]
    doc["story"] = [
        dict(id="s1", title="选中旧版", layerId="one", episode="短片", selected="old-pick",
             takes=[take("old-pick", "old", "a"), take("alt", "ref", "b", backup=True)]),
        dict(id="s2", title="选中新版未同步", layerId="two", episode="短片", selected="new-pick",
             takes=[take("new-pick", "ref", "c"), take("waiting", "ref")]),
        dict(id="s3", title="旁白", episode="短片", takes=[take("vo", "voice", "voice", purpose="audio")]),
        dict(id="s4", title="冬装", episode="短片", takes=[take("winter-job", "winter")]),
        dict(id="s5", title="规划", episode="短片", unit="T05", takes=[]),
    ]
    doc["compositions"]["main"]["layers"][0].update(type="image", assetId="board")
    doc["compositions"]["main"]["layers"].extend([
        {"id": "disabled", "type": "image", "assetId": "ref", "in": 4, "out": 5, "enabled": False},
        {"id": "outro", "type": "image", "assetId": "summer", "in": 6, "out": 8},
    ])
    Project.model_validate(doc)
    return doc


class Local(unittest.TestCase):
    def setUp(self):
        base = Path(__file__).resolve().parents[1] / "tasks" / "_cache"
        base.mkdir(parents=True, exist_ok=True)
        temp = TemporaryDirectory(dir=base)
        self.addCleanup(temp.cleanup)
        self.tasks = Path(temp.name) / "tasks"
        self.spec = self.tasks / "demo/project/spec.json"
        self.work = self.spec.parent.parent / "02-work"
        self.doc = fixture()
        atomic_json(self.spec, self.doc)

    def inspect(self, **options):
        return report(self.spec, "demo", dict({"full": True, "limit": 128}, **options), tasks=self.tasks)

    def snapshot(self):
        return {p.relative_to(self.tasks): (p.stat().st_mtime_ns, p.read_bytes())
                for p in self.tasks.rglob("*") if p.is_file()}


class Impact(Local):
    def test_selection_timeline_history_plan_inflight_and_downstream_are_distinct(self):
        before = self.snapshot()
        result = self.inspect(key="badge")
        self.assertEqual(result["counts"], dict(selected=2, inFlight=1, spare=1, downstream=1,
                                                plan=2, timeline=3))
        rows = result["items"]
        self.assertEqual({r["takeId"]: r["version"] for r in rows if r["kind"] == "selected"},
                         {"old-pick": "replaced", "new-pick": "current"})
        self.assertEqual([r["taskId"] for r in rows if r["kind"] == "inFlight"], ["task-waiting"])
        self.assertTrue(next(r for r in rows if r["kind"] == "spare")["backup"])
        self.assertTrue(next(r for r in rows if r.get("target") == "layer:two")["indirect"])
        self.assertEqual(result["visibility"], "unverified")
        self.assertEqual(review_ranges(self.doc, cards=["badge"]), [
            dict(target="layer:one", start=0, end=2), dict(target="layer:two", start=2, end=4)])
        self.assertEqual(self.inspect(kind="timeline", key="badge")["items"][1]["frames"], [0, 50])
        self.assertEqual(self.snapshot(), before)

    def test_actor_names_audio_and_unused_looks_have_distinct_scopes(self):
        self.assertEqual(review_ranges(self.doc, cards=[]), [])
        self.assertEqual(self.inspect(cards=[])["total"], 0)
        first = self.inspect(key="actor1")
        self.assertEqual(first["counts"], {"inFlight": 1})
        self.assertEqual(first["warnings"], {"ambiguousMentions": 1})
        self.assertEqual(review_ranges(self.doc, cards=["actor1"]), [])
        self.assertEqual(review_ranges(self.doc, cards=["line1"]), [dict(target="audio:line", start=2, end=4)])
        self.assertEqual(review_ranges(self.doc, cards=["actor2"]), [dict(target="layer:outro", start=6, end=8)])
        self.doc["drama"].append(dict(self.doc["drama"][0], name="新集"))
        with self.assertRaisesRegex(ValueError, "跨集"):
            review_ranges(self.doc, cards=["badge"])
        self.assertEqual(len(review_ranges(self.doc, cards=["badge"], episode="短片")), 2)
        with self.assertRaisesRegex(ValueError, "ID"):
            review_ranges(self.doc, cards=["铭牌"])

    def test_movie_evidence_survives_later_selection_without_claiming_visibility(self):
        folder = delivery_for(self.spec)
        folder.mkdir()
        movie = folder / "early.mp4"
        movie.write_bytes(b"fictional")
        origin = story_trace.capture(Project.model_validate(self.doc), "demo", 5, review.fingerprint(self.doc), movie, {})
        atomic_json(movie.with_suffix(".verify.json"), {"pass": True, "storyOrigin": origin})
        atomic_json(folder / "wrong.verify.json",
                    {"pass": True, "storyOrigin": dict(origin, project="demo/versions/other")})
        self.doc["story"][0].update(selected="alt", takes=[dict(self.doc["story"][0]["takes"][1], backup=False)])
        atomic_json(self.spec, self.doc)
        with patch.object(story_trace, "file_digest", side_effect=AssertionError("unexpected full read")):
            rows = self.inspect(kind="delivery", key="badge")["items"]
        self.assertEqual(len(rows), 2)
        old = next(r for r in rows if r.get("shot") == "s1")
        self.assertEqual((old["takeId"], old["fileState"], old["basis"], old["sameEdit"]),
                         ("old-pick", "recorded", "recordedRef", False))
        def states():
            return {r["fileState"] for r in self.inspect(kind="delivery", key="badge", delivery=old["delivery"])["items"]}
        self.assertEqual(states(), {"verified"})
        movie.write_bytes(b"replaced!")
        self.assertEqual(states(), {"changed"})
        movie.unlink()
        self.assertEqual(states(), {"missing"})
        with self.assertRaisesRegex(ValueError, "快照"):
            self.inspect(kind="delivery", key="badge", delivery="wrong.mp4")

    def test_output_is_paged_and_options_do_not_accept_actions(self):
        page = self.inspect(full=False, limit=1)
        self.assertEqual(page["nextOffset"], 1)
        self.assertEqual(len(page["items"]), 1)
        self.assertEqual(page["total"], sum(page["counts"].values()))
        self.assertNotIn("prompt", json.dumps(page))
        for options in ({"limit": True}, {"offset": -1}, {"cards": "badge"}, {"mode": "submit"},
                        {"mode": "recovery", "resubmit": True}, {"key": "badge", "cards": ["badge"]}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.inspect(**options)

    def test_offline_agent_route_and_cross_version_guard(self):
        from motionforge.studio import cut_agent, server
        with patch.object(server, "TASKS", self.tasks), patch.object(cut_agent, "Studio", side_effect=AssertionError):
            result = cut_agent.execute("demo", dict(action="impact", options=dict(key="badge"), limit=1))
            self.assertEqual((result["projectId"], result["nextOffset"]), ("demo", 1))
        for key in ("other", "demo/versions/b"):
            with self.assertRaisesRegex(ValueError, "版本"):
                report(self.spec, key, tasks=self.tasks)


class Drafts(Local):
    def save(self, key, edit, *, finish=True):
        old = deepcopy(self.doc)
        edit(self.doc)
        with native_log.lock(self.spec):
            event = native_log.prepare(self.spec, old, self.doc, "edit", key)
            atomic_json(self.spec, self.doc)
            if finish:
                native_log.finish(self.spec, event)

    def test_disconnect_rechecks_only_original_receipts_and_changed_targets(self):
        self.save("g1", lambda d: d["story"][0].update(title="手工标题"))
        self.save("g2", lambda d: [s.update(title="独立镜头" + s["id"]) for s in d["story"][1:3]])
        self.save("g3", lambda d: d["story"][3].update(title="第三组"), finish=False)
        plan = [dict(requestId="g3", shots=["s4"], dependsOn=["g2"]),
                dict(requestId="g2", shots=["s2", "s3"]),
                dict(requestId="g1", shots=["s1"]),
                dict(requestId="next", shots=["s5"], planned=True, dependsOn=["g3"]),
                dict(requestId="lost", shots=["s6"])]
        before = self.snapshot()
        with patch.object(native_log, "lookup", wraps=native_log.lookup) as lookup, \
                patch.object(native_log, "finish", side_effect=AssertionError("unexpected write")):
            result = self.inspect(mode="drafts", groups=plan)
            self.assertEqual(lookup.call_count, len(plan))
        self.assertEqual(result["counts"], dict(completed=3, unknown=2, remaining=1))
        self.assertEqual(next(r["next"] for r in result["items"] if r["shot"] == "s4"), "recover")
        self.assertEqual(self.snapshot(), before)
        native_log.result(self.spec, "g3", recover=True)
        self.doc["story"][1]["title"] = "用户改过第二组第一镜"
        self.doc["story"].reverse()
        atomic_json(self.spec, self.doc)
        statuses = {r["shot"]: r["status"] for r in self.inspect(mode="drafts", groups=plan)["items"]}
        self.assertEqual(statuses, dict(s1="completed", s2="conflict", s3="completed", s4="conflict",
                                        s5="remaining", s6="unknown"))
        receipt = native_log.lookup(self.spec, "g1")
        self.assertNotIn("手工标题", json.dumps(receipt, ensure_ascii=False))
        self.assertNotIn("storyDrafts", native_log.summary(receipt))

    def test_reference_change_invalidates_dependent_card_and_shot_only(self):
        self.save("card", lambda d: d["drama"][0]["materials"][1].update(description="先看铭牌"))
        self.save("two", lambda d: [s.update(title="稿" + s["id"]) for s in d["story"][:3]])
        self.doc["drama"][0]["materials"][0]["description"] = "替换铭牌"
        atomic_json(self.spec, self.doc)
        self.assertEqual(self.inspect(mode="drafts", key="card")["counts"], {"conflict": 1})
        self.assertEqual(self.inspect(mode="drafts", key="two")["counts"], {"completed": 1, "conflict": 2})
        other = [dict(requestId="two", shots=["not-in-receipt"])]
        self.assertEqual(self.inspect(mode="drafts", groups=other)["counts"], {"unknown": 1})
        for bad in ([dict(requestId="a", dependsOn=["b"])], [dict(requestId="a", dependsOn=["a"])],
                    [dict(requestId="a", cards=["badge"])], [dict(requestId="a", shots=["s1", "s1"])]):
            with self.assertRaises(ValueError):
                self.inspect(mode="drafts", groups=bad)

    def test_legacy_corrupt_and_formal_linked_receipts_never_authorize_partial_replay(self):
        def edit(doc):
            doc["story"][0]["title"] = "联动"
            doc["audio"]["tracks"][0]["gainDb"] = -4
        self.save("linked", edit)
        self.assertEqual(self.inspect(mode="drafts", key="linked")["counts"], {"completed": 1})
        self.doc["audio"]["tracks"][0]["gainDb"] = -2
        atomic_json(self.spec, self.doc)
        self.assertEqual(self.inspect(mode="drafts", key="linked")["items"][0]["reason"], "linkedTransaction")
        path = native_log.record_file(self.spec, "linked")
        receipt = native_log.lookup(self.spec, "linked")
        receipt.pop("storyDrafts")
        native_log.write_record(path, receipt)
        self.assertEqual(self.inspect(mode="drafts", key="linked")["counts"], {"unknown": 1})
        atomic_json(path, {"invalid": True})
        self.assertEqual(self.inspect(mode="drafts", key="linked")["items"][0]["receipt"], "unreadable")


class Recovery(Local):
    def setUp(self):
        super().setUp()
        self.account = "a" * 64
        self.submit = "submitted-1"
        self.task = self.doc["story"][1]["takes"][1]
        self.task.update(provider="即梦", submitId=self.submit, originProject="demo", status="generating")
        atomic_json(self.spec, self.doc)
        self.ledger = CreditLedger(self.work)
        self.ledger.reserve(self.account, {self.submit: dict(page="first", input="before", quotedCredits=50,
                              target=target_id("project-a", "node_original"), operation="story-video")})
        self.ledger.begin(self.account, self.submit)
        self.original = self.work / "film/first.json"
        self.info = dict(projectId="project-a", submitId=self.submit, videoNodeId="node_original",
                         prompt="private text", url="https://example.invalid/signed?token=hidden")
        self.settings = self.work / "settings.sqlite3"
        with patch.object(api_settings, "SETTINGS_PATH", self.settings):
            self.configure(True)
        for attr, value in (("SETTINGS_PATH", self.settings), ("dreamina_executable", lambda: "fixture")):
            mock = patch.object(api_settings, attr, value)
            mock.start()
            self.addCleanup(mock.stop)

    def configure(self, enabled, account=None):
        config = dict(enabled=["dreamina-cli"] if enabled else [], dreaminaProfile="user",
                      dreaminaAccounts=dict(user=dict(key=account or self.account)))
        db = sqlite3.connect(self.settings)
        try:
            db.execute("CREATE TABLE IF NOT EXISTS settings(id INTEGER PRIMARY KEY, document TEXT NOT NULL)")
            db.execute("INSERT OR REPLACE INTO settings VALUES (1, ?)", (json.dumps(config),))
            db.commit()
        finally:
            db.close()

    def decision(self):
        result = self.inspect(mode="recovery", key=self.submit)
        self.assertEqual(result["externalSubmissions"], 0)
        text = json.dumps(result)
        for token in (self.account, "private text", "signed?", "example.invalid", str(self.tasks)):
            self.assertNotIn(token, text)
        return result["items"][0]

    def test_dropped_response_expiry_and_interrupted_retrieval_are_not_failed_generations(self):
        row = self.decision()
        self.assertEqual((row["generation"], row["settlement"], row["next"]), ("unknown", "reserved", "checkReceipt"))
        atomic_json(self.original, self.info)
        self.assertEqual(self.decision()["next"], "queryOriginal")
        self.info["resourceId"] = "a0000000-0000-0000-0000-000000000001"
        atomic_json(self.original, self.info)
        row = self.decision()
        self.assertEqual((row["generation"], row["retrieval"], row["next"]),
                         ("result", "missing", "retrieveOriginal"))
        atomic_json(self.original, dict(self.info, urlExpired=True))
        self.assertEqual(self.decision()["next"], "queryOriginal")
        self.ledger.finish(self.account, self.submit, evidence="operation", actual=32)
        self.original.with_suffix(".mp4").write_bytes(b"unverified local file")
        row = self.decision()
        self.assertEqual((row["settlement"], row["actualCredits"], row["adoption"], row["next"]),
                         ("settled", 32, "unselected", "verifyLocal"))
        self.assertEqual(self.doc, read_spec(self.spec))

    def test_disabled_or_changed_provider_origin_and_account_never_transfer_authorization(self):
        atomic_json(self.original, self.info)
        with patch.object(api_settings, "dreamina_executable", side_effect=AssertionError("probe")):
            self.configure(False)
            self.assertEqual(self.decision()["reason"], "serviceDisabled")
            self.configure(True, account="other")
            self.assertEqual(self.decision()["reason"], "accountMismatch")
            self.configure(True)
            atomic_json(self.original, dict(self.info, projectId="project-b"))
            self.assertEqual(self.decision()["reason"], "sourceConflict")
            self.task["provider"] = "another"
            atomic_json(self.spec, self.doc)
            self.assertEqual(self.decision()["reason"], "unboundProviderOrTarget")
            self.task["originProject"] = "demo/versions/other"
            atomic_json(self.spec, self.doc)
            self.assertEqual(self.decision()["next"], "checkVersion")

    def test_two_recovery_calls_zero_dispatch_or_writes_even_with_confirmed_failure(self):
        atomic_json(self.original, dict(self.info, state="failed"))
        before = self.snapshot()
        with patch("subprocess.Popen", side_effect=AssertionError("no external process")), \
                patch.object(CreditLedger, "begin", side_effect=AssertionError("no new generation")), \
                patch.object(api_settings.APISettings, "dreamina_command", side_effect=AssertionError("no login")), \
                ThreadPoolExecutor(max_workers=2) as pool:
            rows = list(pool.map(lambda _: self.decision(), range(2)))
        self.assertEqual(rows[0], rows[1])
        self.assertEqual(rows[0]["next"], "reviewFailure")
        self.assertEqual(before, self.snapshot())
        self.original.unlink()
        self.ledger.finish(self.account, self.submit, evidence="not-submitted")
        self.assertEqual(self.decision()["next"], "reviewAuthorization")

    def test_local_original_recovery_is_repeatable_without_probe_submission_or_settlement(self):
        atomic_json(self.original, dict(self.info, resourceId="a0000000-0000-0000-0000-000000000001"))
        self.original.with_suffix(".mp4").write_bytes(b"synthetic")
        opts = dict(mode="recovery", key=self.submit, verifyLocal=True)
        before = self.snapshot()
        with patch("motionforge.studio.story_recovery._decode",
                   return_value=dict(decoded="video", frames=2, duration=2.0)), \
                patch("subprocess.Popen", side_effect=AssertionError("execution")), \
                patch("socket.create_connection", side_effect=AssertionError("network")), \
                patch.object(api_settings, "dreamina_executable", side_effect=AssertionError("probe")), \
                patch.object(api_settings.APISettings, "dreamina_command", side_effect=AssertionError("provider")), \
                patch.object(CreditLedger, "begin", side_effect=AssertionError("submission")), \
                patch.object(CreditLedger, "finish", side_effect=AssertionError("settlement")), \
                ThreadPoolExecutor(max_workers=2) as pool:
            a, b = pool.map(lambda _: self.inspect(**opts), range(2))
        self.assertEqual(a, b)
        self.assertEqual(before, self.snapshot())
        self.assertEqual((a["projectWrites"], a["externalSubmissions"], a["creditWrites"]), (0, 0, 0))
        row = a["items"][0]
        self.assertEqual([row[k] for k in ("retrieval", "next", "settlement", "adoption")],
                         ["checkedLocal", "reviewCandidate", "reserved", "unselected"])
        self.assertFalse(row["candidate"]["registered"])
        self.assertEqual(row["candidate"]["assetId"], "story-" + row["candidate"]["sha256"][:32])
        atomic_json(self.original, dict(self.info, state="failed"))
        self.assertEqual(self.inspect(**opts)["items"][0]["reason"], "conflictingEvidence")
        atomic_json(self.original, dict(self.info, input="different"))
        self.assertEqual(self.inspect(**opts)["items"][0]["reason"], "sourceConflict")
        atomic_json(self.original, self.info)
        self.task["prompt"] = "changed"
        atomic_json(self.spec, self.doc)
        with patch("motionforge.studio.story_recovery._decode", side_effect=AssertionError("different inputs")):
            self.assertEqual(self.inspect(**opts)["items"][0]["reason"], "sourceConflict")
        with self.assertRaisesRegex(ValueError, "key"):
            self.inspect(mode="recovery", verifyLocal=True)

    def test_local_audio_is_decoded_and_truncation_is_not_a_candidate(self):
        path = self.spec.parent / "voice.wav"
        with wave.open(str(path), "wb") as stream:
            stream.setparams((1, 2, 8000, 0, "NONE", "NONE"))
            stream.writeframes(bytes(32000))
        opts = dict(mode="recovery", key="task-vo", verifyLocal=True)
        row = self.inspect(**opts)["items"][0]
        self.assertTrue(row["candidate"]["registered"])
        self.assertEqual(row["candidate"]["decoded"], "audio")
        self.assertEqual(row["candidate"]["duration"], 2)
        self.assertEqual(row["settlement"], "unknown")
        path.write_bytes(path.read_bytes()[:40])
        self.assertEqual(self.inspect(**opts)["items"][0]["retrieval"], "invalid")
        token = "story-" + row["candidate"]["sha256"][:32]
        self.doc["assets"][token] = self.doc["assets"]["voice"]
        self.doc["story"][2]["takes"][0]["assetId"] = token
        atomic_json(self.spec, self.doc)
        self.assertEqual(self.inspect(**opts)["items"][0]["reason"], "assetContentChanged")

    def test_old_material_batch_only_collects_registered_slots_without_picking(self):
        receipt = "a" * 32
        card = self.doc["drama"][0]["materials"][0]
        card["recipe"] = dict(links=[])
        atomic_json(self.spec, self.doc)
        jobs = story_materials.jobs(self.doc, "短片", ["badge"], receipt, root=self.spec.parent)
        ident = jobs[0]["taskId"]
        context = dict(project="demo", episode="短片", kind="drama", stage="materials", draw=jobs,
                       drawing=dict(permission=PAID_IMAGES, route="wsmedia"))
        item = dict(id=receipt, state="queued", createdAt="2026-01-01T00:00:00Z", motion=context,
                    fingerprint="fixture", notes=[])
        atomic_json(review.review_path(self.spec, self.tasks, "demo"), dict(projectId="demo", rounds=[item]))
        self.assertEqual(self.inspect(mode="recovery", key=ident)["items"][0]["next"], "storyDrawStatus")
        manifest = dict(image_provider="dreamina-image", concurrency=1, groups=[
            dict(id=ident, prompt="private", image_ratio="1:1", reference_images=[])])
        job = story_draw.job_key(manifest)
        atomic_json(story_draw._path(self.spec.parent, receipt, job), manifest)
        folder = self.work / "results" / job / ident
        folder.mkdir(parents=True)
        (folder / (ident + "-01.png")).write_bytes(b"not decoded")
        before = self.snapshot()
        with patch.object(story_draw, "OUTPUT_ROOT", self.work / "results"), \
                patch.object(story_draw, "_manifest", side_effect=AssertionError("no new job")):
            row = self.inspect(mode="recovery", key=receipt, job=job)["items"][0]
            self.assertEqual((row["next"], row["adoption"]), ("verifyLocal", "unselected"))
            self.assertEqual(self.snapshot(), before)
            options = dict(mode="recovery", key=receipt, job=job, verifyLocal=True)
            self.assertEqual(self.inspect(**options)["items"][0]["retrieval"], "invalid")
            (folder / (ident + "-01.png")).write_bytes(b64decode(
                "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII="))
            before = self.snapshot()
            row = self.inspect(**options)["items"][0]
            self.assertEqual(row["candidate"]["decoded"], "image")
            self.assertEqual(row["adoption"], "unselected")
            self.assertEqual(self.snapshot(), before)
            card["description"] = "用户修改"
            atomic_json(self.spec, self.doc)
            row = self.inspect(mode="recovery", key=receipt, job=job)["items"][0]
            self.assertEqual(row["reason"], "targetConflict")
            with self.assertRaisesRegex(ValueError, "批次"):
                self.inspect(mode="recovery", key=receipt, job="f" * 24)
