"""Selection checkpoints, scoped decisions and one atomic edit per review."""
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from fastapi import HTTPException

from motionforge.agent_output import compact
from motionforge.io import atomic_json, read_spec
from motionforge.studio import agent_context, cut_agent, mcp_server, native_log
from tests import test_workbench as fixtures


class BatchTests(TestCase):
    def setUp(self):
        self.task = fixtures.Workbench()
        self.addCleanup(self.task.doCleanups)
        self.task.setUp()
        self.cut = self.task.cut
        self.spec = self.task.spec
        self.original = self.task.doc

    def draft(self, *edits, name="batch", target=None):
        if target is None:
            target = list(dict.fromkeys(e["target"] for e in edits))
        start = self.cut("begin", target=target)
        return dict(since=start["cursor"], revision=start["revision"], fingerprint=start["fingerprint"],
                    requestId=name, edits=list(edits))

    def prepare_media(self):
        from scripts.probe_agent_continuity import write_sources
        for layer in self.original["compositions"]["main"]["layers"]:
            if layer["type"] == "text":
                layer["text"] = "Before"
        atomic_json(self.spec, self.original)
        write_sources(self.spec)
        self.task.reopen()

    def test_delta_returns_changed_rows_and_removes_keys(self):
        query = dict(target={"track": "sound"}, fields=["enabled"])
        start = self.cut("begin", **query)
        self.assertTrue(self.cut("begin", **query, since=start["cursor"], mode="delta")["unchanged"])
        self.cut("apply", edits=[dict(op="set", target="audio:sfx", values=dict(enabled=False))],
                 requestId="A1", **self.task.state())
        after = self.cut("begin", **query, since=start["cursor"], mode="delta")
        self.assertTrue(after["delta"])
        self.assertNotIn("summary", after)
        self.assertEqual([r["key"] for r in after["rows"]], ["audio:sfx"])
        self.assertFalse(after["rows"][0]["item"]["enabled"])
        self.assertNotIn("title", after["handoff"])
        legacy = self.cut("begin", **query, since=start["cursor"])
        self.assertIn("summary", legacy)
        self.assertEqual(len(legacy["rows"]), 2)
        self.cut("apply", edits=[dict(op="delete", target="audio:sfx")],
                 requestId="A2", **self.task.state())
        last = self.cut("begin", **query, since=after["cursor"], mode="delta")
        self.assertEqual(last["pageKeys"], ["audio:voice"])
        self.assertEqual(last["summary"]["tracks"]["sound"], 1)
        self.assertTrue(self.cut("begin", target="layer:a", since=start["cursor"], mode="delta")["reset"])

    def test_cache_is_version_local_and_does_not_store_content(self):
        query = dict(target="layer:caption1")
        start = self.cut("begin", **query)
        base = agent_context.folder(self.spec)
        record = base / "brief" / (start["cursor"] + ".json")
        text = record.read_text(encoding="utf-8")
        self.assertNotIn("风来了", text)
        self.assertNotIn("wave.mp4", text)
        other = cut_agent.execute("coast/versions/副版",
                                  dict(action="begin", mode="delta", since=start["cursor"], **query))
        self.assertTrue(other["reset"])
        record.write_text("{}", encoding="utf-8")
        got = self.cut("begin", **query, since=start["cursor"], mode="delta")
        self.assertTrue(got["reset"])
        self.assertEqual(got["rows"], start["rows"])
        with patch.object(agent_context, "save", side_effect=OSError("disk full")):
            result = self.cut("begin", **query)
            self.assertIn("disk full", result["cacheWarning"])
            self.assertNotIn("cursor", result)
            self.assertEqual(result["rows"], start["rows"])
        with self.assertRaises(ValueError):
            self.cut("begin", mode="write")

    def test_never_offer_a_checkpoint_during_a_brief_change(self):
        from motionforge.studio import cut_brief
        original = cut_brief.quick_handoff

        def concurrent_update(*args, **kwargs):
            data = original(*args, **kwargs)
            (self.spec.parent.parent / "00-brief.md").write_text("请保留原字幕", encoding="utf-8")
            return data

        with patch.object(cut_brief, "quick_handoff", concurrent_update):
            with self.assertRaisesRegex(ValueError, "接手期间"):
                self.cut("begin", target="layer:caption1")
        self.assertEqual(self.cut("begin")["handoff"]["brief"], "请保留原字幕")

    def test_changed_media_and_brief_signal_without_spec_edits(self):
        start = self.cut("begin", target="layer:a")
        (self.spec.parent / "wave.mp4").write_bytes(b"synthetic")
        brief = self.spec.parent.parent / "00-brief.md"
        brief.write_text("只动标题", encoding="utf-8")
        after = self.cut("begin", target="layer:a", since=start["cursor"], mode="delta")
        self.assertEqual(after["sourceChanges"], ["brief", "media"])
        self.assertEqual(after["handoff"]["brief"], "只动标题")
        brief.unlink()
        cleared = self.cut("begin", target="layer:a", since=after["cursor"], mode="delta")
        self.assertIn("brief", cleared["clearedHandoff"])

    def test_relevant_facts_include_keep_general_and_withdrawal(self):
        for index in range(8):
            self.task.remember(rid=f"D{index}", target="layer:b", targets=["layer:b"],
                               keep=[], text="只处理第二段" * 15)
        self.task.remember(rid="Global", targets=[], focus=None, keep=[], text="风格保持")
        self.task.remember(rid="Keep", targets=["layer:a"], focus=None, keep=["audio:sfx"], text="保留提示音")
        page = self.cut("begin", target="audio:sfx")
        self.assertEqual(page["handoff"]["otherFacts"], 8)
        self.assertNotIn("needsReview", page["handoff"])
        self.assertEqual(page["handoff"]["versionFocus"][0]["count"], 8)
        self.assertEqual([f["requestId"] for f in page["handoff"]["facts"]], ["Global", "Keep"])
        selected = self.cut("facts", target="audio:sfx", limit=1)
        self.assertEqual(selected["nextOffset"], 1)
        self.assertTrue(self.cut("facts", target="audio:sfx", limit=1, since=selected["cursor"])["unchanged"])
        more = self.cut("facts", target="audio:sfx", limit=1, offset=selected["nextOffset"])
        self.assertEqual(more["facts"][0]["requestId"], "Keep")
        self.assertEqual(self.cut("facts", key="D1")["facts"][0]["targets"], ["layer:b"])
        self.cut("remember", requestId="retract", fingerprint=page["fingerprint"],
                 options=dict(kind="withdraw", supersedes="Keep", text="撤回"))
        with self.assertRaises(ValueError):
            self.cut("facts", key="Keep")
        changed = self.cut("begin", target="audio:sfx", since=page["cursor"], mode="delta")
        self.assertEqual(changed["sourceChanges"], ["history"])
        self.assertEqual(len(changed["handoff"]["facts"]), 1)

    def test_compact_mapping_pins_revision_and_replays_after_cache_eviction(self):
        start = self.cut("begin", target={"track":"sound"})
        fields = {"audio:voice":{"gainDb":-3}, "audio:sfx":{"enabled":False}}
        request = dict(since=start["cursor"], sets=fields, requestId="levels", dryRun=False, check=False)
        for invalid in (dict(fingerprint="bad"), dict(revision=2), dict(revision=False),
                        dict(sets={}), dict(sets=[]), dict(edits=[]), dict(since="../")):
            with self.assertRaises(ValueError):
                self.cut("revise", **dict(request, **invalid))
        changed = self.cut("revise", **request)
        self.assertTrue(changed["verified"])
        self.assertNotIn("check", changed)
        self.assertEqual(changed["saved"], fields)
        self.cut("undo", revision=1)
        with self.assertRaisesRegex(ValueError, "当前版本不同"):
            self.cut("revise", **dict(request, requestId="other"))
        record = agent_context.folder(self.spec) / "brief" / (start["cursor"] + ".json")
        record.unlink()
        with self.assertRaisesRegex(ValueError, "过期"):
            self.cut("revise", **dict(request, requestId="next"))
        replay = self.cut("revise", **request)
        self.assertTrue(replay["replayed"])
        self.assertFalse(replay["verified"])
        self.assertEqual(read_spec(self.spec), self.original)

    def test_unseen_fields_require_trial_and_new_input_is_detected(self):
        start = self.cut("begin", target="audio:voice", fields=["assetId"])
        args = dict(since=start["cursor"], sets={"audio:voice":{"gainDb":2}}, requestId="gain", dryRun=False)
        trial = self.cut("revise", **args)
        self.assertIn("unseenFields", trial["reasons"])
        (self.spec.parent/"voice.wav").write_bytes(b"fixture")
        with self.assertRaisesRegex(ValueError, "素材已变化"):
            self.cut("revise", previewId=trial["previewId"], **args)
        self.assertEqual(read_spec(self.spec), self.original)

    def test_new_write_after_disconnect_does_not_relaunch_studio(self):
        args = self.draft(dict(op="set", target="audio:sfx", values=dict(enabled=False)))
        with patch("motionforge.__main__._port_open", return_value=False), \
                patch("motionforge.__main__.ensure_studio") as launch:
            with self.assertRaisesRegex(ValueError, "disconnected"):
                self.cut("revise", **args, dryRun=False)
            launch.assert_not_called()
        self.assertIsNone(native_log.lookup(self.spec, args["requestId"]))

    def test_positioned_and_multi_line_text_need_review(self):
        self.prepare_media()
        self.original["compositions"]["main"]["layers"][-1]["positionedText"] = [
            dict(text="Before", x=20, baseline=30)]
        atomic_json(self.spec, self.original)
        self.task.reopen()
        for target, text in (("layer:caption1", "Short"), ("layer:title", "One\rTwo")):
            args = self.draft(dict(op="set", target=target, values=dict(text=text)))
            trial = self.cut("revise", dryRun=False, **args)
            self.assertIn("layoutOrStyle", trial["reasons"])
        self.assertEqual(self.task.state()["revision"], 0)

    def test_legacy_studio_refuses_new_guard_but_keeps_classic_route(self):
        start = self.cut("begin", target="audio:sfx")
        original = cut_agent.Studio.call

        def legacy(client, route, data=None, **query):
            response = original(client, route, data, **query)
            if route == "project":
                response.pop("batchGuard", None)
            return response

        with patch.object(cut_agent.Studio, "call", legacy):
            with self.assertRaisesRegex(ValueError, "未写入"):
                self.cut("revise", since=start["cursor"], sets={"audio:sfx":{"enabled":False}},
                         requestId="old", dryRun=False)
            state = self.task.state()
            self.assertEqual(state["revision"], 0)
            trial = self.cut("edit", dryRun=True, edits=[dict(op="set", target="audio:sfx",
                                                             values={"enabled":False})], **state)
            self.assertTrue(trial["dryRun"])

    def test_added_decision_after_read_without_changes_to_project(self):
        start = self.cut("begin", target="audio:sfx")
        self.task.remember(target="layer:b", keep=["audio:sfx"], rid="keep-after-read")
        with self.assertRaisesRegex(ValueError, "已变化"):
            self.cut("revise", since=start["cursor"], sets={"audio:sfx":{"enabled":False}}, requestId="old",
                     dryRun=False)
        self.assertIsNone(native_log.lookup(self.spec, "old"))

    def test_changed_decision_target_requires_preview_even_with_unique_focus(self):
        self.task.remember(target="audio:sfx", targets=["audio:sfx"], focus="audio:sfx", keep=[])
        self.cut("apply", edits=[dict(op="set", target="audio:sfx", values=dict(gainDb=-4))],
                 requestId="prior", **self.task.state())
        start = self.cut("begin", target="audio:sfx")
        self.assertEqual(start["handoff"]["resolution"], "unique")
        self.assertIn("audio:sfx", start["handoff"]["facts"][0]["differences"])
        trial = self.cut("revise", since=start["cursor"], requestId="later", dryRun=False,
                         sets={"audio:sfx":{"gainDb": -6}})
        self.assertIn("context", trial["reasons"])
        self.assertEqual(self.task.state()["revision"], 1)

    def test_fast_explicit_changes_commit_once_and_replay_without_studio(self):
        args = self.draft(dict(op="set", target="audio:sfx", values=dict(enabled=False)),
                          dict(op="set", target="audio:voice", values=dict(gainDb=-3)))
        trial = self.cut("revise", **args)
        self.assertTrue(trial["dryRun"])
        self.assertEqual(trial["reasons"], [])
        self.assertEqual(read_spec(self.spec), self.original)
        ack = self.cut("revise", **args, dryRun=False)
        self.assertTrue(ack["verified"])
        self.assertEqual(ack["revision"], 1)
        self.assertEqual(len(ack["rows"]), 2)
        with patch.object(cut_agent.Studio, "call", side_effect=AssertionError("must not retry")):
            replay = self.cut("revise", **args, dryRun=False)
            self.assertTrue(replay["replayed"] and replay["verified"])
        self.cut("undo", revision=1)
        self.assertEqual(read_spec(self.spec), self.original)

    def test_complex_first_response_preview_cannot_be_reused_with_other_edits(self):
        trim = dict(op="trim", target="layer:b", end=11.5)
        args = self.draft(trim, dict(op="set", target="audio:sfx", values=dict(enabled=False)))
        trial = self.cut("revise", dryRun=False, **args)
        self.assertTrue(trial["dryRun"])
        self.assertIn("timeline", trial["reasons"])
        self.assertIsNone(native_log.lookup(self.spec, args["requestId"]))
        self.assertEqual(read_spec(self.spec), self.original)
        with self.assertRaisesRegex(ValueError, "试算"):
            self.cut("revise", dryRun=False, previewId=trial["previewId"],
                     **dict(args, edits=[dict(trim, end=11)]))
        ack = self.cut("revise", dryRun=False, previewId=trial["previewId"], **args)
        self.assertTrue(ack["verified"])
        self.assertEqual(len(ack["rows"]), 2)
        self.assertEqual(self.task.state()["revision"], 1)

    def test_locked_keep_and_suggestion_do_not_grant_permission(self):
        self.task.remember()
        args = self.draft(dict(op="set", target="audio:sfx", values=dict(enabled=False)))
        with self.assertRaisesRegex(ValueError, "保护"):
            self.cut("revise", dryRun=False, **args)
        self.assertEqual(self.task.state()["revision"], 0)
        self.assertIsNone(native_log.lookup(self.spec, args["requestId"]))

    def test_audio_only_and_suggestions(self):
        self.prepare_media()
        self.task.remember(kind="suggestion", focus=None, keep=["audio:sfx"])
        args = self.draft(dict(op="set", target="audio:sfx", values=dict(gainDb=-5)))
        with patch("motionforge.renderer.skia_engine.Renderer", side_effect=AssertionError("audio only")):
            saved = self.cut("revise", **args, dryRun=False)
        self.assertTrue(saved["verified"])
        self.assertTrue(saved["check"]["listen"])
        self.assertTrue(saved["check"]["valid"])
        self.assertEqual(saved["check"]["scope"], "noVisualSpecChanges")
        self.assertNotIn("output", saved["check"])
        with patch("motionforge.__main__.review_sheet", side_effect=AssertionError("no repeats")):
            replay = self.cut("revise", **args, dryRun=False)
            self.assertNotIn("check", replay)
            self.assertTrue(replay["replayed"] and replay["verified"])

    def test_small_edit_io_stays_compact_and_incremental(self):
        self.prepare_media()
        target = dict(target=["audio:voice", "audio:sfx"], fields=["gainDb", "enabled"])
        page = self.cut("begin", **target)
        changes = {"audio:voice":{"gainDb":-2}, "audio:sfx":{"enabled":False}}
        saved = self.cut("revise", requestId="compact", since=page["cursor"], dryRun=False, sets=changes)
        self.assertEqual(saved["saved"], changes)
        self.assertTrue(saved["verified"] and saved["check"]["valid"])
        delta = self.cut("begin", mode="delta", since=page["cursor"], **target)
        self.assertEqual(delta["rows"], self.cut("begin", **target)["rows"])
        self.assertLess(len(compact(page)) + len(compact(saved)), 1250)
        self.assertLess(len(compact(delta)), len(compact(page)))
        self.assertLess(len(compact(self.cut("begin", mode="delta", since=delta["cursor"], **target))), 180)

    def test_insert_and_delete_do_not_resample_unrelated_reindexed_layers(self):
        layers = self.original["compositions"]["main"]["layers"]
        for i in range(80):
            layers.append(dict(id=f"sub{i}", type="text", fontId="body", text="Before",
                               **{"in": i/8, "out": i/8+1/24}))
        self.prepare_media()
        layer = dict(id="intro", type="text", fontId="body", text="One frame",
                     **{"in": 11, "out": 11+1/24})
        for i, edit in enumerate((dict(op="addLayer", index=0, layer=layer),
                                  dict(op="delete", target="layer:intro"))):
            args = dict(edits=[edit], since=self.cut("begin")["cursor"], requestId=f"caption-{i}", dryRun=False)
            trial = self.cut("revise", **args)
            result = self.cut("revise", **args, previewId=trial["previewId"])
            self.assertTrue(result["verified"] and result["check"]["valid"])
            self.assertEqual(result["check"]["times"], [11-1/24, 11, 11+1/24])
            self.assertNotIn("coverage", result["check"])
            delta = self.cut("context", since=result["before"])
            self.assertEqual(delta["changes"], {"layer:intro": "removed" if i else "added"})
            self.assertEqual(delta["reindexed"], len(layers))
        self.assertEqual(read_spec(self.spec), self.original)

    def test_relative_order_change_survives_index_compaction(self):
        from copy import deepcopy
        doc = deepcopy(self.original)
        layers = doc["compositions"]["main"]["layers"]
        layers[0], layers[1] = layers[1], layers[0]
        layers.insert(0, dict(layers[-1], id="start"))
        old, new = [agent_context.snapshot(self.spec, data) for data in (self.original, doc)]
        old["rows"] = dict(sorted(old["rows"].items()))
        diff = agent_context.differences(old, new)
        self.assertEqual(diff["rows"], ["layer:a", "layer:b", "layer:start"])
        self.assertEqual(diff["reindexed"], 3)

    def test_many_one_frame_changes_covered_and_paged(self):
        layers = self.original["compositions"]["main"]["layers"]
        keys = [f"layer:sub{i}" for i in range(14)]
        for i, key in enumerate(keys):
            layers.append(dict(id=key.split(":")[1], type="text", text="Hi", fontId="body",
                               **{"in": i*.75 + 0.5, "out": i*.75 + 0.5 + 1/24}))
        self.prepare_media()
        start = self.cut("begin", target=keys, fields=["text"], limit=12)
        self.assertEqual(len(start["rows"]), 12)
        args = dict(requestId="sub", since=start["cursor"], revision=start["revision"],
                    fingerprint=start["fingerprint"], edits=[dict(op="set", target=keys, values={"text":"New"})])
        trial = self.cut("revise", **args, dryRun=False)
        self.assertIn("outsidePage", trial["reasons"])
        saved = self.cut("revise", **args, dryRun=False, previewId=trial["previewId"])
        check = saved["check"]
        self.assertTrue(saved["verified"] and check["valid"])
        self.assertEqual(check["scope"], "changed")
        self.assertTrue(Path(check["output"]).is_file())
        self.assertEqual(check["coverage"]["remainingWindows"], 2)
        first_page = Path(check["output"]).read_bytes()
        follow = dict(project="coast", validate=True, since=saved["before"], fingerprint=saved["fingerprint"],
                      offset=check["coverage"]["nextOffset"])
        last = mcp_server._call_tool("wsmotion_project_contact_sheet", follow)
        self.assertNotEqual(last["output"], check["output"])
        self.assertEqual(first_page, Path(check["output"]).read_bytes())
        from motionforge import __main__ as cli
        with patch.object(cli, "report") as report:
            args = cli.parser().parse_args(["contact-sheet", str(self.spec), "--since", saved["before"],
                                            "--offset", str(follow["offset"]), "--fingerprint", saved["fingerprint"],
                                            "--validate", "--count", str(check["coverage"]["count"]),
                                            "--columns", str(check["coverage"]["columns"])])
            self.assertEqual(args.handler(args), 0)
            self.assertEqual(report.call_args.args[0]["times"], last["times"])
        self.assertEqual(last["coverage"]["remainingWindows"], 0)
        self.assertNotIn("nextOffset", last["coverage"])
        self.assertEqual(check["times"] + last["times"], [i*.75 + .5 for i in range(14)])
        self.assertLess(len(compact(saved)), 2100)
        self.cut("undo", revision=1)
        self.assertEqual(read_spec(self.spec), self.original)
        with self.assertRaisesRegex(ValueError, "工程已变化"):
            mcp_server._call_tool("wsmotion_project_contact_sheet", follow)

    def test_repeated_warnings_keep_full_report_and_do_not_hide_receipt_or_coverage(self):
        from motionforge.agent_output import read_result
        from motionforge.studio.cut_brief import diagnostics
        warnings = [dict(layerId=f"sub{i}", missing="缺字", fallback=False) for i in range(200)]
        args = self.draft(dict(op="set", target="layer:title", values=dict(text="Edited")))
        with patch("motionforge.agent_output.CACHE", self.task.tasks / "reports"), \
                patch("motionforge.core.font_registry.FontRegistry.warnings", return_value=warnings):
            trial = self.cut("revise", **args, dryRun=False)
            self.assertIn("fonts", trial["reasons"])
            self.assertEqual(trial["diagnosticCounts"]["fontWarnings"], 200)
            self.assertEqual(read_result(trial["resultId"])["fontWarnings"], warnings)
            detail = self.cut("revise", **args, details=True)
            self.assertEqual(detail["previewId"], trial["previewId"])
            self.assertEqual(detail["fontWarnings"], warnings)
            report = dict(scope="validationFailed", validation=dict(valid=False, fontWarnings=warnings,
                          canvasIssues=["odd"] * 500))
            with patch("motionforge.__main__.review_sheet", return_value=report):
                ack = self.cut("revise", **args, dryRun=False, previewId=trial["previewId"])
            self.assertTrue(ack["verified"])
            self.assertEqual(ack["resultId"], trial["resultId"])
            self.assertNotIn("fontWarnings", ack["check"])
            self.assertFalse(ack["check"]["valid"])
            self.assertEqual(ack["check"]["scope"], "validationFailed")
            self.assertEqual(ack["check"]["diagnosticCounts"]["canvasIssues"], 500)
            self.assertLess(len(compact(ack)), 1600)
        with patch("motionforge.agent_output.cache_result", side_effect=OSError("no cache")):
            self.assertEqual(diagnostics({"fontWarnings": warnings})["fontWarnings"], warnings)

    def test_check_failed_is_distinct_from_failed_save(self):
        args = self.draft(dict(op="set", target="audio:sfx", values=dict(enabled=False)))
        with patch("motionforge.__main__.review_sheet", side_effect=RuntimeError("offline")):
            result = self.cut("revise", **args, dryRun=False)
        self.assertTrue(result["verified"])
        self.assertEqual(result["check"]["status"], "failed")
        self.assertIn("勿重复提交", result["check"]["warning"])
        self.assertTrue(self.cut("revise", **args, dryRun=False)["replayed"])
        self.assertEqual(self.task.state()["revision"], 1)

    def test_add_check_to_regular_apply_and_do_not_lose_receipt(self):
        self.prepare_media()
        args = dict(edits=[dict(op="trim", target="layer:b", end=11.5)],
                    requestId="cut2", **self.task.state())
        with self.assertRaises(ValueError):
            self.cut("apply", check=True, **args)
        saved = self.cut("apply", check=True, verify=True, **args)
        self.assertTrue(saved["verified"] and saved["check"]["valid"])
        times = saved["check"]["times"]
        self.assertIn(11.5, times)
        self.assertIn(11.5-1/24, times)
        self.assertNotIn("listen", saved["check"])
        self.assertTrue(self.cut("apply", verify=True, **args)["replayed"])

    def test_off_page_changes_and_unsupported_writes_require_review(self):
        edit = dict(op="set", target="audio:sfx", values={"enabled":False})
        args = self.draft(edit, target="audio:voice")
        draft = self.cut("revise", **args, dryRun=False)
        self.assertIn("outsidePage", draft["reasons"])
        for invalid in (dict(action="export"), dict(op="storySync"), dict(op="patch", operations=[]),
                        dict(op="copyGrade", target="layer:a", **{"from":{"search":"a"}}),
                        dict(op="insert", id="ext", asset=["bad"]),
                        dict(edit, target={"track":"sound"})):
            with self.assertRaises(ValueError):
                self.cut("revise", dryRun=False, **dict(args, edits=[invalid]))
        self.assertEqual(read_spec(self.spec), self.original)

    def test_new_layer_track_and_global_settings_cover_a_single_frame(self):
        self.prepare_media()
        start = self.cut("begin")
        layer = dict(id="subQuick", type="text", fontId="body", text="One frame",
                     **{"in":1.25, "out":1.25+1/24})
        track = dict(id="extra", assetId="sfx", group="SFX", start=1, dur=1)
        edits = [dict(op="setMeta", values={"title":"Test v2"}),
                 dict(op="addLayer", layer=layer), dict(op="addAudio", track=track)]
        args = dict(edits=edits, since=start["cursor"], requestId="new", dryRun=False)
        with self.assertRaisesRegex(ValueError, "稳定 ID"):
            self.cut("revise", **dict(args, edits=[dict(op="addLayer", layer=dict(layer,id=""))]))
        with self.assertRaisesRegex(ValueError, "已登记"):
            self.cut("revise", **dict(args, edits=[dict(op="append", asset="external", id="another")]))
        trial = self.cut("revise", **args)
        self.assertEqual(trial["reasons"], ["create","project"])
        self.assertEqual(trial["meta"]["title"], "Test v2")
        self.assertEqual(read_spec(self.spec), self.original)
        result = self.cut("revise", previewId=trial["previewId"], **args)
        self.assertEqual(result["meta"], {"title":"Test v2"})
        self.assertTrue(result["verified"] and result["check"]["valid"])
        self.assertTrue(result["check"]["listen"])
        self.assertEqual(result["check"]["scope"], "global")
        self.assertIn(1.25, result["check"]["times"])
        self.assertIn(0, result["check"]["times"])
        self.assertIn(12 - 1/24, result["check"]["times"])
        self.cut("undo", revision=result["revision"])
        self.assertEqual(read_spec(self.spec), self.original)

    def test_noop_single_verification_no_render_and_project_protection(self):
        edit = dict(op="set", target="layer:title", values=dict(text="岸"))
        args = self.draft(edit, name="noop")
        preview = self.cut("revise", **args)
        result = self.cut("revise", **args, dryRun=False, previewId=preview["previewId"])
        self.assertEqual(result["revision"], 0)
        self.assertEqual(result["check"], dict(scope="noChanges"))
        self.task.remember(rid="length", keep=["duration"])
        start = self.cut("begin")
        with self.assertRaisesRegex(ValueError, "受保护"):
            self.cut("revise", since=start["cursor"], requestId="duration",
                     edits=[dict(op="setMeta", values={"duration":14})], dryRun=False)
        self.assertEqual(read_spec(self.spec), self.original)

    def test_no_preview_or_write_for_outdated_ticket_after_review_change(self):
        start = self.cut("begin", target="audio:sfx")
        path = self.spec.parent.parent / "02-work" / "review" / self.spec.name
        atomic_json(path, dict(projectId="coast", notes=[], rounds=[], revision=1))
        with self.assertRaisesRegex(ValueError, "审阅"):
            self.cut("revise", since=start["cursor"], requestId="after-note",
                     sets={"audio:sfx":{"enabled":False}}, dryRun=False)
        delta = self.cut("begin", target="audio:sfx", mode="delta", since=start["cursor"])
        self.assertEqual(delta["sourceChanges"], ["review"])
        self.assertEqual(read_spec(self.spec), self.original)

    def test_stored_fields_for_every_key_even_when_reply_is_capped(self):
        from motionforge.studio.cut_brief import _saved_sets
        edits = [dict(op="set",target="layer:title",values={"transform":{"x":100}})]
        self.assertEqual(_saved_sets(self.original, edits, [])["saved"]["layer:title"], {"transform":{"x":100}})
        bad = edits + [dict(op="set",target="layer:a",values={"mediaStart":3})]
        with self.assertRaisesRegex(ValueError, "预期不同"):
            _saved_sets(self.original, bad, [])

    def test_review_grid_keeps_three_column_reference_size(self):
        from motionforge.studio.cut_brief import review_grid
        self.assertEqual(review_grid(dict(width=1920,height=1080)), dict(columns=3,count=12))
        self.assertEqual(review_grid(dict(width=1080,height=1920)), dict(columns=3,count=6))
        self.assertEqual(review_grid(dict(width=1440,height=1440)), dict(columns=3,count=6))

    def test_change_between_begin_and_trial_and_before_commit(self):
        edit = dict(op="set", target="audio:sfx", values=dict(enabled=False))
        args = self.draft(edit)
        self.task.remember(rid="D1", keep=[])
        with self.assertRaisesRegex(ValueError, "已变化"):
            self.cut("revise", dryRun=False, **args)
        args = self.draft(edit)
        original = cut_agent.Studio.call

        def update(client, route, data=None, **query):
            if route == "spec/patch":
                self.task.remember(rid="D2", keep=["audio:sfx"])
            return original(client, route, data, **query)

        with patch.object(cut_agent.Studio, "call", update):
            with self.assertRaises(HTTPException) as error:
                self.cut("revise", dryRun=False, **args)
            self.assertEqual(error.exception.status_code, 409)
        self.assertEqual(read_spec(self.spec), self.original)
        self.assertIsNone(native_log.lookup(self.spec, args["requestId"]))
