import json
import subprocess
import sys
import threading
import tempfile
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from scripts import video_index as vi
from scripts import video_batches as vb
from scripts import video_dispatch as vd


class VideoIndexTest(unittest.TestCase):
    def setUp(self):
        vi.BASE.parent.mkdir(exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=vi.BASE.parent)
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.root = base / "素材"
        self.root.mkdir()
        self.clip = self.root / "测试.MP4"
        self.clip.write_bytes(b"video")
        self.enterContext(patch.object(vi, "BASE", base / "libraries"))
        self.probe = self.enterContext(patch.object(vi, "probe", return_value=dict(
            duration=21.5, fps="30000/1001", size=[1920, 1080], codec="h264", audioTracks=1)))
        self.lib = vi.library("甲")

    def cli(self, *args):
        with patch.object(sys, "argv", ["video_index", *map(str, args)]):
            return vi.main()

    def test_edit_intake_is_read_only_and_reuses_existing_library(self):
        first = self.cli("intake", self.root, "--name", "素材库")
        self.assertEqual((first["state"], first["newFiles"]), ("index", 1))
        self.assertIn(str(self.root), first["handoff"])
        self.assertIn("素材库", first["handoff"])
        self.assertIn("--agents 24 --dispatch", first["handoff"])
        self.assertFalse(vi.BASE.exists())
        self.probe.assert_not_called()
        self.cli("scan", "素材库", self.root)
        self.assertEqual(self.cli("intake", self.root)["pendingWindows"], 2)
        batch = vi.library("素材库") / "batch.json"
        vi.save(batch, [dict(key=w["key"], segments=[dict(
            start=w["start"], end=w["end"], picture="reviewed", visual="窗户",
            sound="reviewed", audio="风声", tags=["窗户"], evidence=["video", "audio"])])
            for w in self.cli("next", "素材库")])
        self.cli("submit", "素材库", batch)
        with patch.object(vi, "save", side_effect=AssertionError("只读检查不能落盘")):
            ready = self.cli("intake", self.root)
            self.assertEqual((ready["library"], ready["state"]), ("素材库", "ready"))
            self.assertNotIn("handoff", ready)
            self.clip.write_bytes(b"changed")
            delta = self.cli("intake", self.root)
            self.assertEqual((delta["state"], delta["changedOrFailedFiles"]), ("index", 1))
            self.assertEqual(delta["currentWindows"], 0)
            self.clip.unlink()
            self.assertEqual(self.cli("intake", self.root)["state"], "empty")
        self.probe.assert_called_once()

    def test_coverage_and_resume(self):
        self.cli("scan", "甲", self.root)
        self.cli("scan", "乙", self.root)
        a, b = self.cli("next", "甲")
        page = self.cli("next", "甲", "--offset", "1", "--limit", "1", "--fields", "path")
        self.assertEqual([(r["key"],r["start"]) for r in page], [(b["key"],b["start"])])
        self.assertEqual((a["start"], a["end"], b["start"], b["end"]), (0, 20, 20, 21.5))
        row = dict(start=0, end=20, visual="园林", tags=["树木"], picture="reviewed", sound="pending",
                   evidence=["frames"], step=0.5, missing="未听原声")
        batch = self.lib / "batch.json"
        def submit():
            vi.save(batch, [{"key": a["key"], "segments": [row]}])
            return self.cli("submit", "甲", batch)
        result = submit()
        self.assertEqual((result["pending"], result["soundPending"]), (1, 2))
        self.assertEqual([r["key"] for r in self.cli("next", "甲")], [b["key"]])
        self.assertEqual([r["key"] for r in self.cli("next", "甲", "--fresh")], [b["key"]])
        hit = self.cli("find", "甲", "树木", "--fields", "visual")[0]["segment"]
        self.assertEqual((hit["visual"],hit["picture"],hit["sound"]), ("园林","reviewed","pending"))
        self.assertNotIn("tags",hit)
        row.pop("missing")
        row.update(sound="reviewed", audio="风声", evidence=["frames", "audio"])
        self.assertEqual(submit()["pending"], 1)
        self.assertEqual([x["library"] for x in self.cli("find", "ALL", "树木", "风声")], ["甲"])
        for field, value in [("start", 1), ("end", 19), ("end", 21), ("sound", "none")]:
            with self.subTest(field=field), patch.dict(row, {field: value}), self.assertRaises(ValueError):
                submit()
        self.assertEqual(self.cli("scan", "甲", self.root)["pending"], 1)
        self.assertEqual(self.probe.call_count, 2)
        self.clip.write_bytes(b"changed")
        self.assertEqual(self.cli("scan", "甲", self.root)["pending"], 2)
        self.assertEqual(self.cli("find", "ALL", "树木"), [])
        with self.assertRaises(KeyError):
            submit()

    def test_factual_fields_and_verbatim_speech(self):
        self.cli("scan", "甲", self.root)
        w = self.cli("next", "甲")[0]
        quote = dict(start=1, end=3, speaker="说话人1", text="我建议用这个镜头。")
        row = dict(start=0, end=20, visual="一人说话", tags=["人物"], picture="reviewed",
                   sound="reviewed", audio="人声", evidence=["video", "audio"], speech=[quote])
        note = dict(key=w["key"], segments=[row])
        vi.validate(w, note)
        for change in ({"use": "开场"}, {"usable": [1, 2]}, {"quality": "高"}, {"score": 1},
                       {"visual": "建议用这个镜头"}, {"tags": ["震撼"]}, {"motion": "适合做转场"},
                       {"evidence": ["audio"]}, {"evidence": ["frames", "audio"]},
                       {"speech": [{**quote, "use": "开场"}]}, {"speech": [{**quote, "end": 21}]}):
            with self.subTest(change=change), patch.dict(row, change), self.assertRaises(ValueError):
                vi.validate(w, note)
        with self.assertRaises(ValueError):
            vi.validate(w, {**note, "rating": 5})

    def test_sidecars_and_role_isolation(self):
        self.clip.with_suffix(".LRF").touch()
        self.clip.with_suffix(".SRT").touch()
        (self.root / "无原片.LRF").touch()
        refs = self.root / "参考视频"
        refs.mkdir()
        (refs / self.clip.name).write_bytes(b"video")
        status = self.cli("scan", "甲", self.root)
        self.assertEqual(status["possibleDuplicateGroups"], 1)
        self.assertEqual(len(self.cli("next", "甲", "--role", "source")[0]["sidecars"]), 2)
        self.assertEqual({x["role"] for x in self.cli("find", "甲")}, {"source"})
        self.assertEqual({x["role"] for x in self.cli("find", "甲", "--role", "all")},
                         {"reference", "source", "proxy"})

    def test_prepare_accept_and_duplicate_reuse(self):
        for sub, content in [("a", b"video"), ("b", b"other")]:
            path = self.root / sub / self.clip.name
            path.parent.mkdir()
            path.write_bytes(content)
        self.cli("scan", "甲", self.root)
        hashes = self.cli("dedupe", "甲")
        self.assertEqual((hashes["checked"], hashes["distinctHashes"]), (3, 2))
        with patch.object(vi, "packet", return_value=dict(
                pages=[str(self.clip)], audio=[], audioErrors=[])) as packet:
            first = self.cli("prepare", "甲")
            self.assertEqual(first["count"], 4)
            answers = Path(first["answers"])
            notes = vi.read(answers)
            for entry in notes:
                entry["segments"][0].update(visual="河道", tags=["水面"])
            vi.save(answers, notes)
            self.assertEqual(self.cli("prepare", "甲"), first)
            self.assertEqual(packet.call_count, 4)
            self.cli("accept", "甲", first["batch"])
            again = self.cli("prepare", "甲")
            self.assertEqual((again["count"], again["reused"]), (0, 2))
            self.assertEqual(self.cli("next", "甲", "--need", "picture"), [])
            self.assertEqual(len(self.cli("next", "甲", "--need", "sound")), 6)
            intake = self.cli("intake", self.root)
            self.assertEqual((intake["state"], intake["pendingWindows"], intake["soundPendingWindows"]),
                             ("ready", 0, 6))
            self.assertEqual(self.cli("next", "甲"), [])
            self.assertEqual(len({r["path"] for r in self.cli("find", "甲", "河道")}), 3)
            with self.assertRaises(ValueError):
                self.cli("accept", "甲", first["batch"])

    def test_batch_validation_before_writes_and_missing(self):
        self.cli("scan", "甲", self.root)
        with patch.object(vi, "packet", side_effect=OSError("无法解码")):
            first = self.cli("prepare", "甲")
        answers = Path(first["answers"])
        a, b = vi.read(answers)
        a = dict(key=a["key"], missing="无法解码")
        vi.save(answers, [a, b])
        with self.assertRaises(ValueError):
            self.cli("accept", "甲", first["batch"])
        self.assertFalse((self.lib / "notes").exists())
        vi.save(answers, [a, dict(key=b["key"], missing="无法解码")])
        self.cli("accept", "甲", first["batch"])
        self.assertEqual(self.cli("prepare", "甲")["state"], "no_fresh_windows")
        self.assertEqual(self.cli("status", "甲")["pending"], 2)
        self.assertEqual(self.cli("intake", self.root)["state"], "review")

    def test_visual_default_and_optional_audio_cache(self):
        self.cli("scan", "甲", self.root)
        with patch.object(vi, "packet", return_value=dict(
                pages=[str(self.clip)], audio=[], audioErrors=[])) as packet:
            self.cli("prepare", "甲", "--limit", 1)
            self.assertFalse(packet.call_args.kwargs["audio"])
            with patch.object(vi, "extract_audio", return_value=dict(
                    audio=[str(self.clip)], audioErrors=[])) as extract, patch.object(
                    vb, "measure", return_value=dict(wav=str(self.clip))):
                self.cli("prepare", "甲", "--limit", 1, "--audio")
                extract.assert_called_once()
            with patch.object(vb, "whisper", return_value={"asr": "test"}) as whisper:
                self.cli("prepare", "甲", "--limit", 1, "--asr")
                whisper.assert_called_once()
            batch = self.cli("prepare", "甲", "--limit", 1)
            self.assertEqual(vi.read(Path(batch["materials"]))[0]["tracks"], [])
            packet.assert_called_once()

    def test_precache_skips_active_batch_and_never_submits(self):
        self.cli("scan", "甲", self.root)
        progress = (self.lib / "progress.json").read_bytes()
        with patch.object(vi, "packet", return_value=dict(
                pages=[str(self.clip)], audio=[], audioErrors=[])) as packet:
            first = self.cli("prepare", "甲", "--limit", 1)
            answers = Path(first["answers"])
            original = answers.read_bytes()
            self.assertEqual(self.cli("precache", "甲", "--limit", 1)["cached"], 1)
            self.assertEqual(self.cli("precache", "甲")["cached"], 0)
            self.assertFalse((self.lib / "notes").exists())
            self.assertEqual((self.lib / "progress.json").read_bytes(), progress)
            self.assertEqual(answers.read_bytes(), original)
            self.assertEqual(list((self.lib / "batches").iterdir()), [answers.parent])
            notes = vi.read(answers)
            notes[0]["segments"][0].update(visual="河道", tags=["水面"])
            vi.save(answers, notes)
            self.cli("accept", "甲", first["batch"])
            second = self.cli("prepare", "甲")
            self.assertEqual(vi.read(Path(second["materials"]))[0]["start"], 20)
            self.assertEqual(packet.call_count, 2)
            self.clip.write_bytes(b"changed")
            self.assertTrue(self.cli("precache", "甲")["errors"])
            self.assertEqual(packet.call_count, 2)

    def test_continuous_previews_preserve_cuts_and_window_boundaries(self):
        import av
        import numpy as np
        with av.open(str(self.clip), "w", format="mp4") as out:
            video = out.add_stream("mpeg4", rate=10)
            video.width, video.height, video.pix_fmt = 96, 54, "yuv420p"
            for n in range(215):
                level = 230 if n == 2 or n >= 200 else 20
                frame = av.VideoFrame.from_ndarray(np.full((54, 96, 3), level, np.uint8), format="rgb24")
                frame.pts = n
                out.mux(video.encode(frame))
            out.mux(video.encode())
        self.probe.return_value["audioTracks"] = 0
        self.cli("scan", "甲", self.root)
        windows = self.cli("next", "甲")
        expected = [vi.packet(self.lib / "solo", w, .5) for w in windows]
        self.assertEqual(expected[0]["timestamps"][:3], [0, .2, .3])
        self.assertEqual(expected[0]["timestamps"][-1], 19.9)
        self.assertEqual(expected[1]["timestamps"], [20, 20.5, 21, 21.4])
        with patch.object(av, "open", wraps=av.open) as opened:
            batch = self.cli("prepare", "甲", "--workers", 1)
            self.assertFalse(batch["errors"])
            self.assertEqual(opened.call_count, 1)
            self.cli("prepare", "甲", "--workers", 2)
            self.assertEqual(opened.call_count, 1)
        actual = vi.read(Path(batch["materials"]))
        self.assertEqual([m["key"] for m in actual], [w["key"] for w in windows])
        for m, ref in zip(actual, expected, strict=True):
            self.assertEqual([Path(p).read_bytes() for p in m["pages"]],
                             [Path(p).read_bytes() for p in ref["pages"]])
        # A driver failure after some frames must discard the partial window.
        def broken(container, video):
            yield next(container.decode(video))
            raise OSError("decoder offline")
        reader = vi.PreviewReader(2, gpu=True)
        try:
            with patch.object(vi, "nvdec_frames", side_effect=broken) as decode:
                for w, ref in zip(windows, expected, strict=True):
                    pkt = vi.packet(self.lib / "retry", w, .5, reader=reader)
                    self.assertEqual(pkt["decoder"], "cpu")
                    self.assertEqual(pkt["decoderFallback"], "decoder offline")
                    self.assertEqual(pkt["timestamps"], ref["timestamps"])
                decode.assert_called_once()
        finally:
            reader.close()

    def test_auto_decoder_routes_and_reports_cached_origin(self):
        self.probe.return_value.update(codec="hevc", size=[3840, 2160])
        self.cli("scan", "甲", self.root)
        def render(folder, w, step, *, reader, **kwargs):
            return dict(pages=[str(self.clip)], audio=[], audioErrors=[],
                        decoder="nvdec480" if reader.gpu else "cpu")
        with patch.object(vi, "packet", side_effect=render) as packet:
            first = self.cli("precache", "甲", "--limit", 1)
            self.assertEqual(first["decoders"], {"nvdec480": 1})
            remaining = self.cli("prepare", "甲", "--decoder", "cpu")
            self.assertEqual(remaining["decoders"], {"nvdec480": 1, "cpu": 1})
            self.assertEqual(packet.call_count, 2)
            self.assertEqual(self.cli("prepare", "甲")["decoders"], remaining["decoders"])
            self.assertEqual(packet.call_count, 2)

    def test_nvdec_checks_presentation_order_and_tail(self):
        import av
        video = SimpleNamespace(width=3840, height=2160, codec_context=SimpleNamespace(extradata=b""))
        packets = [SimpleNamespace(size=1, pts=t) for t in (0, 2, 1)]
        packets.append(SimpleNamespace(size=0, pts=None))
        container = SimpleNamespace(demux=lambda _: iter(packets))
        def frame(t):
            return SimpleNamespace(pts=t, width=854, height=480, is_corrupt=False)
        def decode(last):
            codec = SimpleNamespace(decode=lambda p: [frame(0)] if p.pts == 0 else
                                    [frame(t) for t in last] if not p.size else [])
            codec.open = lambda: codec.options.clear()
            with patch.object(av, "CodecContext") as context:
                context.create.return_value = codec
                return [f.pts for f in vi.nvdec_frames(container, video)]
        self.assertEqual(decode([1, 2]), [0, 1, 2])
        with self.assertRaisesRegex(ValueError, "时间戳"):
            decode([2, 1])
        with self.assertRaisesRegex(ValueError, "尾帧"):
            decode([1])

    def test_sound_scope_depends_on_edit_not_library(self):
        refs = self.root / "参考视频"
        refs.mkdir()
        (refs / "参考.mp4").touch()
        self.assertIn("--audio", self.cli("intake", self.root, "--mode", "dialogue")["handoff"])
        self.cli("scan", "甲", self.root)
        windows = self.cli("next", "甲")
        a, b = [w for w in windows if w["role"] == "source"]
        for w in windows:
            row = dict(start=w["start"], end=w["end"], tags=[], visual="人物", picture="reviewed",
                       evidence=["video"], sound="pending", missing="未核实原声")
            if w == a:
                row.pop("missing")
                row.update(sound="reviewed", audio="人声", evidence=["video", "audio"])
            vi.save(vi.note_path(self.lib, w), dict(key=w["key"], segments=[row]))
        self.assertEqual(self.cli("intake", self.root)["state"], "ready")
        dialogue = self.cli("intake", self.root, "--mode", "dialogue")
        self.assertEqual((dialogue["state"], dialogue["requiredSoundWindows"], dialogue["requiredSoundPending"]),
                         ("review", 2, 1))
        self.assertEqual(dialogue["soundReviewKeys"], [b["key"]])
        mixed = ["intake", self.root, "--mode", "mixed", "--sound-key"]
        self.assertEqual(self.cli(*mixed, a["key"])["state"], "ready")
        self.assertEqual(self.cli(*mixed, b["key"])["state"], "review")
        with self.assertRaises(ValueError):
            self.cli(*mixed, "stale")

    def test_audio_measurements_and_asr_filters(self):
        path = self.root / "静音.wav"
        with wave.open(str(path), "wb") as audio:
            audio.setparams((1, 2, 16000, 0, "NONE", ""))
            audio.writeframes(bytes(32000))
        info = vb.measure(path, 20)
        self.assertTrue(info["allZero"])
        self.assertEqual(info["lowLevelRanges"], [[20, 21]])
        self.assertNotIn("sound", info)
        srt = "0\n00:00:00,100 --> 00:00:01,000\n"
        for line in ["(字幕製作:貝爾)", "(下班)", "。"]:
            self.assertFalse(vb.candidates(srt+line, [[20, 21]], 20, 21))
        self.assertFalse(vb.candidates(srt+"原话", [], 20, 21))
        self.assertEqual(vb.candidates(srt+"原话", [[20, 21]], 20, 21),
                         [dict(start=20.1, end=21, text="原话")])

    def fake_vision(self, duration=40):
        self.probe.return_value["duration"] = duration
        self.cli("scan", "甲", self.root)

        def packet(folder, w, step, **kwargs):
            path = folder / "cache" / w["key"] / "0.5" / "page-000.jpg"
            path.parent.mkdir(parents=True)
            path.write_bytes(b"mock")
            return dict(pages=[str(path)], audio=[], audioErrors=[], timestamps=[w["start"]])

        self.enterContext(patch.object(vi, "packet", side_effect=packet))
        self.access = self.enterContext(patch.object(vd.local_apps, "permission", return_value="enabled"))
        self.discovery = self.enterContext(patch.object(vd.delegation, "discover", return_value=(
            ["codex", "exec", "--", "-"], {}, dict(model="mock", effort="low"))))
        self.worker = self.enterContext(patch.object(vd, "invoke", side_effect=self.vision_reply))

    def vision_reply(self, command, env, pages, prompt):
        windows = json.loads(prompt.splitlines()[-1])
        self.assertEqual(len(pages), sum(w["pages"] for w in windows))
        self.assertNotIn(str(self.root), prompt)
        answers = [dict(key=w["key"], segments=[dict(start=w["start"], end=w["end"],
                                                       visual="蓝色", tags=["蓝色"])]) for w in windows]
        return "\n".join(map(json.dumps, [
            dict(type="item.completed", item=dict(type="agent_message", text=json.dumps(answers))),
            dict(type="turn.completed", usage=dict(input_tokens=5))]))

    def test_dispatch_24_groups_default_parallel_no_implicit_commit(self):
        self.fake_vision(2600)
        barrier = threading.Barrier(24, timeout=15)
        threads = set()

        def worker(*args):
            threads.add(threading.get_ident())
            barrier.wait()
            return self.vision_reply(*args)

        self.worker.side_effect = worker
        result = self.cli("prepare", "甲", "--dispatch")
        self.assertEqual((result["count"], result["groups"], len(threads)), (120, 24, 24))
        self.discovery.assert_called_once_with(vision=True)
        self.assertTrue(result["valid"])
        self.assertEqual(result["ready"], list(range(1, 25)))
        self.assertFalse((self.lib / "notes").exists())
        self.assertEqual(self.cli("intake", self.root)["activeBatch"]["batch"], result["batch"])
        replay = self.cli("prepare", "甲", "--dispatch", "--limit", 20)
        self.assertEqual(replay["skipped"], result["ready"])
        self.assertEqual(self.worker.call_count, 24)
        self.cli("accept", "甲", result["batch"])
        self.assertEqual(self.cli("intake", self.root)["freshWindows"], 10)

    def test_no_probe_when_disabled_and_resume_old_batch(self):
        self.fake_vision(400)
        old = self.cli("prepare", "甲", "--agents", 12, "--limit", 15)
        self.access.return_value = ""
        result = self.cli("prepare", "甲", "--dispatch")
        self.assertEqual(result["batch"], old["batch"])
        self.assertEqual(result["fallback"], list(range(1, 13)))
        self.discovery.assert_not_called()
        self.worker.assert_not_called()
        self.access.return_value = "enabled"
        self.assertTrue(self.cli("dispatch", "甲", old["batch"], "--parallel", 24)["valid"])

    def test_resume_default_24_parallel_and_unavailable_preflight(self):
        self.fake_vision(480)
        self.discovery.side_effect = ValueError("unavailable")
        result = self.cli("prepare", "甲", "--dispatch")
        self.assertEqual(result["reason"], "cli_unavailable")
        self.assertEqual(result["fallback"], list(range(1, 25)))
        self.worker.assert_not_called()
        self.discovery.side_effect = None
        barrier = threading.Barrier(24, timeout=15)
        def worker(*args):
            barrier.wait()
            return self.vision_reply(*args)
        self.worker.side_effect = worker
        resumed = self.cli("dispatch", "甲", result["batch"])
        self.assertTrue(resumed["valid"])
        self.assertEqual(resumed["submitted"], list(range(1, 25)))

    def test_unconfirmed_stops_queue_and_is_never_resent(self):
        self.fake_vision()
        self.worker.side_effect = subprocess.TimeoutExpired("codex", 300)
        result = self.cli("prepare", "甲", "--dispatch", "--parallel", 1)
        self.assertEqual((result["held"], result["fallback"]), ([1], [2]))
        self.assertEqual(self.cli("check", "甲", result["batch"])["held"], [1])
        self.worker.side_effect = self.vision_reply
        second = self.cli("dispatch", "甲", result["batch"])
        self.assertEqual((second["held"], second["submitted"]), ([1], [2]))
        self.assertFalse(second["valid"])

    def test_reject_bad_reply_and_foreign_page_without_overwriting_drafts(self):
        self.fake_vision()
        result = self.cli("prepare", "甲", "--agents", 24)
        path = Path(result["materials"])
        records = vi.read(path)
        records[0]["pages"] = [str(self.clip)]
        vi.save(path, records)
        self.worker.side_effect = None
        self.worker.return_value = "{}"
        reply = self.cli("dispatch", "甲", result["batch"])
        self.assertEqual((reply["fallback"], reply["submitted"]), ([1, 2], [2]))
        self.assertFalse(reply["valid"])
        self.assertEqual(self.cli("dispatch", "甲", result["batch"])["submitted"], [])
        self.worker.assert_called_once()

    def test_revocation_during_dispatch_drops_late_reply_and_stops_queue(self):
        self.fake_vision()
        def revoke(*args):
            self.access.return_value = ""
            return self.vision_reply(*args)
        self.worker.side_effect = revoke
        result = self.cli("prepare", "甲", "--dispatch", "--parallel", 1)
        self.assertEqual(result["submitted"], [1])
        self.assertEqual(result["fallback"], [1, 2])
        self.assertEqual(result["ready"], [])
        self.assertFalse((self.lib / "notes").exists())

    def test_invented_cut_time_requires_review(self):
        self.fake_vision(20)
        def reply(*args):
            payload, done = self.vision_reply(*args).splitlines()
            msg = json.loads(payload)
            rows = json.loads(msg["item"]["text"])
            first = rows[0]["segments"][0]
            rows[0]["segments"] = [dict(first, end=12.5), dict(first, start=12.5)]
            msg["item"]["text"] = json.dumps(rows)
            return json.dumps(msg) + "\n" + done
        self.worker.side_effect = reply
        result = self.cli("prepare", "甲", "--dispatch", "--agents", 1)
        self.assertEqual(result["fallback"], [1])
        self.assertFalse(result["valid"])

    def test_parallel_batch_no_cross_group_or_partial_commit(self):
        self.probe.return_value["duration"] = 1200
        self.cli("scan", "甲", self.root)
        def fake_packet(folder, w, step, **kwargs):
            return dict(pages=[str(self.clip)] * (1 + int(w["start"]/20) % 3), audio=[], audioErrors=[])
        with patch.object(vi, "packet", side_effect=fake_packet):
            result = self.cli("prepare", "甲", "--agents", 12)
        self.assertEqual((result["groups"], result["windows"]), (12, 60))
        self.assertNotIn("answers", result)
        base = Path(result["dispatch"]).parent
        batch = result["batch"]
        work = vi.read(base / "dispatch.json")
        self.assertEqual([task["pages"] for task in work], [10] * 12)
        files = sorted(base.glob("agent-*/answers.json"))
        self.assertEqual(len(files), 12)
        def fill(path):
            answers = vi.read(path)
            for record in answers:
                record["segments"][0].update(visual="树木", tags=["树木"], camera="背景向右移动",
                                             condition="局部泛白", uncertain="远处是否有车辆")
            vi.save(path, answers)
        with vb.ThreadPoolExecutor(max_workers=12) as pool:
            list(pool.map(fill, files[:-1]))
        self.assertEqual(list(self.cli("check", "甲", batch)["errors"]), [12])
        self.cli("split", "甲", batch)
        with self.assertRaises(ValueError):
            self.cli("split", "甲", batch, "--agents", 6)
        self.assertEqual(len(self.cli("check", "甲", batch)["ready"]), 11)
        fill(files[-1])
        original = vi.read(files[0])
        vi.save(files[0], vi.read(files[1]))
        self.assertEqual(list(self.cli("check", "甲", batch)["errors"]), [1])
        with self.assertRaises(ValueError):
            self.cli("accept", "甲", batch)
        self.assertFalse((self.lib / "notes").exists())
        vi.save(files[0], original)
        check = self.cli("check", "甲", batch)
        self.assertTrue(check["valid"])
        self.assertEqual(len(check["review"]), 60)
        self.assertEqual(self.cli("accept", "甲", batch)["stats"]["source"]["fresh"], 0)
        self.assertFalse(self.cli("find", "甲", "车辆"))
        self.assertTrue(self.cli("find", "甲", "泛白", "向右"))
        self.assertEqual(self.cli("audit", "甲")["counts"]["uncertain"], 60)
        self.assertEqual(len(list((self.lib / "notes").glob("*.json"))), 60)
        with self.assertRaises(ValueError):
            self.cli("accept", "甲", batch)

    def test_split_existing_batch_and_protect_lead_answers(self):
        self.cli("scan", "甲", self.root)
        with patch.object(vi, "packet", side_effect=OSError("不可读")):
            result = self.cli("prepare", "甲")
        batch = result["batch"]
        self.assertEqual(self.cli("split", "甲", batch, "--agents", 24)["groups"], 2)
        vi.save(Path(result["answers"]), [])
        with self.assertRaisesRegex(ValueError, "总答案"):
            self.cli("accept", "甲", batch)

    def test_time_flags_are_advisory(self):
        row = dict(start=47, end=50, visual="46.5–48.5s 举手，49至50秒放下。")
        self.assertEqual(vi.invalid_times(row), ["46.5–48.5s"])
        self.assertFalse(vi.invalid_times(dict(row, visual="47.5秒至49秒。")))
