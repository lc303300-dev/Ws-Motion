"""Caption projections and reversible source-range review on synthetic clocks."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

from motionforge.core.animation import source_time
from motionforge.core.timebase import CUT_EPSILON
from motionforge.schema import Project
from motionforge.studio.cut_edits import compile_edits
from motionforge.studio.cut_retime import timed
from motionforge.studio.source_cues import report
from motionforge.studio.state import apply_patch


def video(key, start, stop, source=0, **kw):
    return {"id": key, "type": "video", "assetId": "camera", "in": start, "out": stop, "mediaStart": source, **kw}


def document(*layers, fps=30, duration=10, source_duration=12):
    size = dict(width=320, height=180)
    return dict(schemaVersion="1.0", meta=dict(designCanvas=size, renderCanvas=size, fps=fps, duration=duration),
                fonts=dict(face=dict(family="Arial")),
                assets=dict(camera=dict(type="video", src="camera.mp4", duration=source_duration, fps=30),
                            mic=dict(type="audio", src="voice.wav", duration=source_duration)),
                compositions=dict(main=dict(**size, duration=duration, layers=list(layers))))


def cue(key="line", start=3, end=4, text="原话，保留中文标点。", **kw):
    return dict(id=key, start=start, end=end, text=text, **kw)


def register(*entries, asset="camera", **kw):
    return dict(op="cueSource", source="talk", asset=asset, version="take-1", language="zh",
                entries=list(entries) or [cue()], **kw)


def bind(target):
    return dict(op="cueBind", target=target, source="talk")


def rows(doc):
    return {x["cueRef"]["target"]: x for x in doc["compositions"]["main"]["layers"] if x.get("cueRef")}


def edit(doc, *edits):
    updated, patch, _, _ = compile_edits(doc, list(edits))
    assert apply_patch(doc, patch) == updated
    return updated


def read(doc, mode="entries", **options):
    return report(None, doc, dict(mode=mode, source="talk", **options))


def intervals(doc):
    return {r["target"]: r["frames"] for r in read(doc)["items"][0]["instances"]}


class CaptionProjection(unittest.TestCase):
    def test_split_reuse_and_monotone_ramp_have_the_reference_frame_edges(self):
        ramp = video("ramp", 7, 9)
        timed(ramp, 7, 9, 2, [(0, 1), (1, 2)])
        doc = document(video("A", 0, 2, 2), video("B", 4, 6, 2, playbackRate=1.5), ramp)
        self.assertNotIn("cue", Project.model_validate(doc).model_dump_json())
        revised = edit(doc, register(), bind("layer:A"), bind("layer:B"), bind("layer:ramp"))
        self.assertEqual(intervals(revised), {"layer:A": [30, 60], "layer:B": [140, 160], "layer:ramp": [235, 254]})
        split = edit(revised, dict(op="clone", target="layer:A", id="repeat", delta=2),
                     dict(op="split", target="layer:A", at=1.5, id="tail"))
        self.assertEqual(intervals(split), {"layer:A": [30, 45], "layer:tail": [45, 60], "layer:repeat": [90, 120],
                                            "layer:B": [140, 160], "layer:ramp": [235, 254]})
        self.assertEqual(split["cueSources"], revised["cueSources"])
        self.assertEqual(len(split["cueSources"]["talk"]["entries"]), 1)
        self.assertEqual(rows(revised)["layer:A"]["id"], rows(split)["layer:A"]["id"])

    def test_edit_gap_keeps_source_text_and_remaps_the_last_segment(self):
        doc = edit(document(video("A", 0, 5)), register(cue(start=3.5)), bind("layer:A"))
        self.assertEqual(intervals(doc), {"layer:A": [105, 120]})
        shortened = edit(doc, dict(op="split", target="layer:A", at=1, id="gap"),
                         dict(op="split", target="layer:gap", at=3, id="B"), dict(op="delete", target="layer:gap"),
                         dict(op="move", target="layer:B", start=1))
        self.assertEqual(intervals(shortened), {"layer:B": [45, 60]})
        self.assertEqual(shortened["cueSources"], doc["cueSources"])
        self.assertEqual(rows(edit(shortened, dict(op="delete", target="layer:B"))), {})

    def test_local_breaks_preserve_source_words_and_corrected_instances(self):
        doc = edit(document(video("A", 0, 2, 2), video("B", 4, 6, 2)), register(), bind("layer:A"), bind("layer:B"))
        main_id = "layer:" + rows(doc)["layer:A"]["id"]
        local = edit(doc, dict(op="cueOverride", target="layer:B", entry="line", text="原话，\n保留中文标点。",
                               style=dict(fontSize=15, fill="#FFFF00", y=115)),
                     dict(op="set", target=main_id, values=dict(transform=dict(opacity=68))))
        fixed = edit(local, dict(op="cueFix", source="talk", entry="line", text="校对后的原话。", status="checked"))
        a, b = rows(fixed)["layer:A"], rows(fixed)["layer:B"]
        self.assertEqual(a["text"], "校对后的原话。")
        self.assertEqual(a["transform"]["opacity"], 68)
        self.assertEqual(b["text"], "原话，\n保留中文标点。")
        self.assertEqual((b["transform"]["y"], b["fontSize"], b["fill"]), (115, 15, "#FFFF00"))
        info = read(fixed)
        self.assertEqual(info["revision"], 2)
        self.assertEqual(info["items"][0]["text"], "原话，保留中文标点。")
        self.assertEqual(info["items"][0]["correction"], a["text"])
        hidden = edit(fixed, dict(op="cueOverride", target="layer:B", entry="line", hidden=True))
        self.assertFalse(rows(hidden)["layer:B"]["enabled"])
        self.assertTrue(rows(hidden)["layer:A"]["enabled"])
        restored = edit(hidden, dict(op="cueOverride", target="layer:B", entry="line", clear=True))
        self.assertEqual(rows(restored)["layer:B"]["text"], a["text"])
        self.assertEqual(rows(restored)["layer:B"]["fill"], "#FFFFFF")
        self.assertEqual(rows(restored)["layer:B"]["transform"]["y"], a["transform"]["y"])

    def test_integer_fractional_and_split_frame_clocks_match_source_time(self):
        for fps in (25, 30, 24000 / 1001, 30000 / 1001):
            with self.subTest(fps=fps):
                layer = video("plate", round(11/fps, 9), round(70/fps, 9), .1, playbackRate=1.5)
                entries = [cue("x", .1, .55), cue("y", .55, 1.175), cue("z", 1.175, 4)]
                doc = edit(document(layer, fps=fps), register(*entries), bind("layer:plate"))
                source = Project.model_validate(doc).compositions["main"].layers[0]
                seen = set()
                for output in read(doc)["items"]:
                    a, b = output["instances"][0]["frames"]
                    expected = [i for i in range(11, 70)
                                if output["start"] <= source_time(source, i / fps, 12, 30) + CUT_EPSILON < output["end"]]
                    self.assertEqual(list(range(a, b)), expected)
                    self.assertTrue(seen.isdisjoint(expected))
                    seen.update(expected)
                self.assertEqual(seen, set(range(11, 70)))

    def test_speed_edit_and_crop_reflow_existing_captions(self):
        doc = edit(document(video("A", 0, 2, 2)), register(), bind("layer:A"))
        fast = edit(doc, dict(op="speed", target="layer:A", rate=2))
        self.assertEqual(intervals(fast), {"layer:A": [15, 30]})
        ramp = edit(doc, dict(op="speed", target="layer:A", points=[[0, 1], [1, 2]]))
        self.assertEqual(intervals(ramp), {"layer:A": [25, 44]})
        cut = edit(ramp, dict(op="split", target="layer:A", at=1, id="B"))
        self.assertEqual(intervals(cut), {"layer:A": [25, 30], "layer:B": [30, 44]})
        invisible = edit(fast, dict(op="trim", target="layer:A", end=.5))
        self.assertEqual(rows(invisible), {})
        again = edit(invisible, dict(op="trim", target="layer:A", end=1))
        self.assertEqual(rows(again)["layer:A"]["id"], rows(fast)["layer:A"]["id"])

    def test_independent_dialogue_is_one_native_layer_over_picture_cuts(self):
        doc = document(video("A", 0, 1), video("B", 1, 2), video("C", 2, 4))
        doc["audio"] = dict(tracks=[dict(id="voice", group="SFX", assetId="mic", start=0, dur=4, mediaStart=2)])
        linked = edit(doc, register(cue(start=2.5, end=5), asset="mic"), bind("audio:voice"))
        self.assertEqual(intervals(linked), {"audio:voice": [15, 90]})
        b_roll = edit(linked, dict(op="split", target="layer:B", at=1.5, id="insert"))
        self.assertEqual(rows(b_roll), rows(linked))
        audio_split = edit(linked, dict(op="split", target="audio:voice", at=1.5, id="second"))
        self.assertEqual(intervals(audio_split), {"audio:voice": [15, 45], "audio:second": [45, 90]})
        from motionforge.export.interview import captions
        self.assertTrue(captions(Project.model_validate(linked).compositions["main"].layers[-1]))

    def test_linked_production_sound_follows_picture_speed(self):
        doc = document(video("A", 0, 2, 1, playbackRate=1.5))
        doc["audio"] = dict(tracks=[dict(id="voice", group="SFX", assetId="mic", start=0, dur=2,
                                         mediaStart=2, syncLayerId="A")])
        linked = edit(doc, register(asset="mic"), bind("audio:voice"))
        self.assertEqual(intervals(linked), {"audio:voice": [20, 40]})

    def test_audio_reference_during_a_batch_defers_only_the_temporary_projection(self):
        import numpy as np
        from unittest.mock import patch
        from motionforge.studio import rhythm

        doc = document(video("A", 0, 2, 2))
        doc["audio"] = dict(tracks=[dict(id="voice", group="SFX", assetId="mic", dur=2)])
        linked = edit(doc, register(), bind("layer:A"))
        animate = dict(op="animate", target="layer:A", path="transform.x", expression="ref(time)*10",
                       reference=dict(target="audio:voice", path="level"))
        sound = np.zeros((2 * rhythm.RATE, 2))
        sound[rhythm.RATE:rhythm.RATE + rhythm.HOP] = 1
        move = dict(op="move", target="layer:A", start=.5)
        with patch.object(rhythm, "decode", return_value=sound):
            changed = compile_edits(linked, [move, animate], root=Path("."))[0]
            self.assertEqual(intervals(changed), {"layer:A": [45, 75]})
            layer = Project.model_validate(changed).compositions["main"].layers[0]
            self.assertEqual(max(key.v for key in layer.transform.x.k), 10)
            rows(changed)["layer:A"]["in"] = .25
            with self.assertRaisesRegex(ValueError, "cueFix"):
                rhythm.analyze(changed, Path("."), dict(target="audio:voice"))

    def test_actual_text_pixels_are_present_only_at_projected_times(self):
        from motionforge.renderer.skia_engine import Renderer
        doc = document(duration=2)
        doc["audio"] = dict(tracks=[dict(id="voice", group="SFX", assetId="mic", dur=2)])
        linked = edit(doc, register(cue(start=.5, end=1, text="A clean cut."), asset="mic"), bind("audio:voice"))
        directory = Path(__file__).resolve().parents[1] / "tasks" / "_cache"
        directory.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=directory) as temp, Renderer(Project.model_validate(linked), Path(temp)) as r:
            self.assertFalse(any(r.rgba(.25, alpha=True)))
            self.assertTrue(any(r.rgba(.5, alpha=True)[3::4]))
            self.assertFalse(any(r.rgba(1, alpha=True)))

    def test_temporary_render_and_isolation_snapshots_keep_text_without_stale_bindings(self):
        from io import BytesIO
        from motionforge.export.ffmpeg_pipe import _stream_frames
        from motionforge.export.movie_range import export_canvas, hide_layers, mute
        from motionforge.schema.cue_links import playback_snapshot
        from motionforge.studio.motion_check import isolated

        doc = document(duration=2)
        doc["audio"] = dict(tracks=[dict(id="voice", group="SFX", assetId="mic", dur=2)])
        linked = edit(doc, register(cue(start=.5, end=1, text="A clean cut."), asset="mic"), bind("audio:voice"))
        project = Project.model_validate(linked)
        for snapshot in (playback_snapshot(hide_layers(project, text=True)),
                         playback_snapshot(export_canvas(project, "native", 25)), isolated(project, 0, 0)):
            rebuilt = Project.model_validate_json(snapshot.model_dump_json(by_alias=True))
            self.assertFalse(rebuilt.cueSources)
            self.assertIsNone(rebuilt.audio.tracks[0].cueBinding)
            self.assertIsNone(rebuilt.compositions["main"].layers[0].cueRef)
            self.assertEqual(rebuilt.compositions["main"].layers[0].text, "A clean cut.")
        serial, workers = BytesIO(), BytesIO()
        for pipe, count in ((serial, 1), (workers, 2)):
            _stream_frames(mute(project), Path("."), pipe, 4, count, True, None, None,
                           first_frame=14, startup_frames=0, pool_budget=2 * 1024**2)
        self.assertEqual(workers.getvalue(), serial.getvalue())
        self.assertFalse(any(serial.getvalue()[:320 * 180 * 4]))
        self.assertTrue(any(serial.getvalue()[320 * 180 * 4:]))
        self.assertTrue(project.cueSources and project.audio.tracks[0].cueBinding)

    def test_native_edit_invalid_reference_and_changed_asset_are_not_silently_overwritten(self):
        doc = edit(document(video("A", 0, 2, 2)), register(), bind("layer:A"))
        key = "layer:" + rows(doc)["layer:A"]["id"]
        for change in (dict(op="delete", target=key), dict(op="move", target=key, start=.5),
                       dict(op="set", target=key, values={"text": "手改"}), dict(op="clone", target=key)):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "cueFix.*cueOverride"):
                edit(doc, change)
        edited = deepcopy(doc)
        rows(edited)["layer:A"]["out"] = 1.75
        with self.assertRaisesRegex(ValueError, "cueFix"):
            Project.model_validate(edited)
        changed = deepcopy(doc)
        changed["assets"]["camera"]["src"] = "replacement.mp4"
        with self.assertRaisesRegex(ValueError, "版本"):
            Project.model_validate(changed)
        with self.assertRaisesRegex(ValueError, "不一致"):
            edit(doc, dict(op="cueSource", source="talk", clear=True))
        detached = edit(doc, dict(op="cueBind", target="layer:A", source=None),
                        dict(op="cueSource", source="talk", clear=True))
        self.assertEqual(rows(detached), {})
        self.assertNotIn("cueSources", detached)

    def test_pending_bad_clocks_and_duplicates_reject_without_mutation(self):
        for attrs in (dict(loop=True), dict(playbackRate=-1), dict(playbackRate=0),
                      dict(timeRemap={"k": [dict(t=0, v=2), dict(t=2, v=2)]}),
                      dict(timeRemap={"k": [dict(t=0, v=0, ease="hold"), dict(t=2, v=4)]}),
                      dict(timeRemap={"k": [dict(t=1, v=0), dict(t=2, v=4)]})):
            doc = document(video("A", 0, 2, **attrs))
            original = deepcopy(doc)
            with self.subTest(attrs=attrs), self.assertRaises(ValueError):
                edit(doc, register(), bind("layer:A"))
            self.assertEqual(doc, original)
        with self.assertRaisesRegex(ValueError, "ID 不可重复"):
            edit(document(), register(cue(), cue()))
        with self.assertRaisesRegex(ValueError, "重叠"):
            edit(document(), register(cue("A"), cue("B")))
        with self.assertRaisesRegex(ValueError, "超出原片"):
            edit(document(), register(cue(end=20)))
        missing = document(video("A", 0, 2, 2))
        del missing["assets"]["camera"]["fps"]
        with self.assertRaisesRegex(ValueError, "帧率"):
            edit(missing, register(), bind("layer:A"))


def remove(key):
    return dict(entry=key, action="remove", confirmed=True)


class SpeechPlan(unittest.TestCase):
    def setUp(self):
        self.doc = edit(document(source_duration=5), register(
            cue("head", 0, .5, "开录。", status="checked"),
            cue("a", 1, 2, "这个嘛。", status="checked"),
            cue("b", 2, 3, "嗯哼。", status="checked"),
            cue("line", 3.5, 4, "正文。", status="pending"),
            cue("tail", 4, 5, "收尾。", status="checked")))

    def test_final_deletion_and_multiple_removals_have_no_prefix_error(self):
        original = deepcopy(self.doc)
        times = [.999, 1, 2, 2.999, 3, 3.001, 3.5, 5]
        for extra, expected in (([], [.999, None, None, None, 1, 1.001, 1.5, 3]),
                                ([remove("head")], [.499, None, None, None, .5, .501, 1, 2.5])):
            decisions = [remove("b"), *extra, remove("a")]
            plan = read(self.doc, "map", times=times, decisions=decisions)
            self.assertEqual([p["output"] for p in plan["times"]], expected)
            self.assertEqual(plan["removed"]["items"][-1], [1, 3])
            self.assertEqual(plan["outputDuration"], expected[-1])
            back = read(self.doc, "map", decisions=decisions, outputTimes=[t for t in expected if t is not None])
            self.assertEqual([p["source"] for p in back["outputTimes"]], [.999, 3, 3.001, 3.5, 5])
            self.assertTrue(plan["dryRun"])
            self.assertEqual(plan["modelCalls"], 0)
        self.assertEqual(self.doc, original)

    def test_no_deletion_head_tail_and_reversal(self):
        original = read(self.doc, "map", times=[0, 3.5, 5])
        self.assertEqual(original["kept"]["items"], [dict(source=[0, 5], output=[0, 5])])
        self.assertEqual([p["output"] for p in original["times"]], [0, 3.5, 5])
        trimmed = read(self.doc, "map", decisions=[remove("head"), remove("tail")], times=[0, .499, .5, 3.999, 4],
                       outputTimes=[0, 3.5])
        self.assertEqual([p["output"] for p in trimmed["times"]], [None, None, 0, 3.499, None])
        self.assertEqual([p["source"] for p in trimmed["outputTimes"]], [.5, 4])
        self.assertEqual(trimmed["kept"]["items"], [dict(source=[.5, 4], output=[0, 3.5])])
        self.assertEqual(read(self.doc, "map", decisions=[]), read(self.doc, "map"))

    def test_no_inferred_deletions_on_malformed_partial_or_sensitive_results(self):
        entries = [
            cue("name", 0, 1, "陈晓到了。", status="checked"),
            cue("number", 1, 2, "费用是 13 万。", status="checked"),
            cue("neg", 2, 3, "他没答应。", status="checked"),
            cue("unknown", 3, 4, "", status="failed"),
            cue("unsure", 4, 5, "可能。", status="uncertain"),
            cue("fresh", 5, 6, "这句还待听。"),
            cue("dup", 6, 7, "好。", status="checked"),
            cue("malformed", 7, 8, "哦。", status="checked"),
            cue("protected", 8, 9, "他到了。", status="checked", protected=True),
            cue("absent", 9, 10, "并未审核。", status="checked"),
            cue("candidate", 10, 11, "可选。", status="checked"),
        ]
        doc = edit(document(), register(*entries))
        decisions = [remove(e["id"]) for e in entries[:7]]
        decisions.extend([remove("dup"), dict(entry="malformed", action="remove", confirmed="yes"),
                          remove("protected"), dict(entry="candidate", action="remove"), None, remove("missing")])
        plan = read(doc, "map", decisions=decisions, terms=["陈晓"])
        self.assertEqual(plan["removed"]["total"], 0)
        self.assertEqual(plan["untouchedCount"], 1)
        self.assertEqual(plan["unknownDecisions"], 2)
        self.assertTrue(all(row["action"] == "keep" and row["review"] for row in plan["decisions"]["items"]))
        flags = {r["entry"]: r["flags"] for r in plan["decisions"]["items"]}
        self.assertIn("protected", flags["name"])
        self.assertIn("number", flags["number"])
        self.assertIn("negation", flags["neg"])
        self.assertIn("unconfirmed", flags["candidate"])
        self.assertEqual(read(doc)["items"][3]["text"], "")

    def test_passages_share_one_synopsis_and_do_not_expand_a_whole_transcript(self):
        entries = [cue(f"c{i}", i, i + 1, "保留此处的中文标点和原话。" * 2,
                       status="pending" if i in {2, 3, 180} else "checked", paragraph=f"p{i//10}") for i in range(240)]
        doc = edit(document(source_duration=241), register(*entries, synopsis="原声口述"))
        page = read(doc, "plan", context=1, limit=2)
        self.assertEqual((page["total"], page["checked"], page["nextOffset"]), (3, 237, 2))
        self.assertEqual(page["passages"], [dict(paragraph="p0", entries=["c2", "c3"])])
        self.assertEqual([r["id"] for r in page["items"]], ["c1", "c2", "c3", "c4"])
        self.assertEqual([r["contextOnly"] for r in page["items"]], [True, False, False, True])
        self.assertEqual(page["synopsis"], "原声口述")
        self.assertLess(page["textCharacters"], page["sourceCharacters"] // 30)
        distant = read(doc, "plan", context=1, limit=3)
        self.assertEqual([r["id"] for r in distant["items"]][-3:], ["c179", "c180", "c181"])
        self.assertEqual(len(distant["items"]), 7)
        self.assertEqual(distant["modelCalls"], 0)
        narrow = read(doc, "plan", context=4, range=[180, 181])
        self.assertEqual([r["id"] for r in narrow["items"]], ["c180"])

    def test_scoped_lookup_pagination_and_version_guards(self):
        row = report(None, self.doc, {})["items"][0]
        self.assertEqual((row["version"], row["revision"], row["entries"]), ("take-1", 1, 5))
        self.assertEqual(read(self.doc, range=[2, 3])["items"][0]["id"], "b")
        self.assertEqual(read(self.doc, entry="line")["items"][0]["text"], "正文。")
        corrected = edit(self.doc, dict(op="cueFix", source="talk", entry="line", text="修订。", status="checked"))
        self.assertEqual(read(corrected, "plan")["total"], 0)
        self.assertEqual(read(corrected, "plan", includeChecked=True)["total"], 5)
        with self.assertRaisesRegex(ValueError, "版本"):
            read(corrected, "map", decisions=[remove("line")], revision=1)
        for kwargs in (dict(limit=65), dict(offset=-1), dict(context=5), dict(includeChecked=1), dict(unknown=True)):
            with self.assertRaises(ValueError):
                read(self.doc, "plan", **kwargs)
        for times in ([True], [-.01], [5.01], [float("nan")]):
            with self.assertRaises(ValueError):
                read(self.doc, "map", times=times)

    def test_long_sentences_are_paged_whole_and_omitted_context_is_explicit(self):
        long = "没有漏掉这一句。" * 250
        doc = edit(document(), register(*(cue(f"p{i}", i, i + 1, long) for i in range(10)), synopsis="语义摘要。"))
        first = read(doc, "plan", limit=10, context=4)
        self.assertLessEqual(first["textCharacters"], 8192)
        self.assertGreater(first["omittedContext"], 0)
        self.assertTrue(all(item["text"] == long for item in first["items"]))
        taken = [r["id"] for r in first["items"] if not r["contextOnly"]]
        next_page = read(doc, "plan", offset=first["nextOffset"], limit=1, context=0)
        self.assertEqual(next_page["items"][0]["id"], "p" + str(len(taken)))
